"""Collect evidence for the brand and competitors. Each source has its own timeout; a failure becomes a gap."""
import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import aisa
from .evidence import Registry, blocked_reason


def domain_of(url: str) -> str:
    host = urlparse(url if "://" in url else "https://" + url).hostname or ""
    return host.lower().removeprefix("www.")


def _scope_prefix(ent: dict) -> str:
    if not ent.get("page"):
        return ""
    path = urlparse(ent["page"]).path.rstrip("/") or "/"
    return f"【{domain_of(ent['url'])} 整站数据，不只是 {path}】 "


def _handle(value) -> str:
    url = value.get("url") if isinstance(value, dict) else str(value or "")
    m = re.search(r"(?:twitter|x)\.com/([A-Za-z0-9_]{1,15})", url or "")
    return m.group(1) if m else ""


def _known(value) -> bool:
    return value not in (None, "", "N/A", "None", 0) and str(value).strip() not in ("", "N/A")


async def _timed(coro, seconds):
    try:
        return await asyncio.wait_for(coro, seconds), None
    except asyncio.TimeoutError:
        return None, "timeout"
    except Exception as exc:  # a broken source must not sink the report
        return None, type(exc).__name__


async def _site(reg: Registry, ent: dict):
    from modules.website import analyze_website
    name, url = ent["name"], ent["url"]
    page = ent.get("page")
    scoped = bool(page)
    dom = domain_of(url)
    prefix = _scope_prefix(ent)
    if scoped:
        reg.gap(name, "scope", f"{page} 是 {dom} 下的产品页，流量、关键词、SEO 数据只能按 {dom} 整站取得",
                f"正文必须写成「{dom} 整站」，不能写成 {page} 这个产品本身的流量、关键词或优势")
        reg.gap(name, "site_history", f"{page} 是 {dom} 下的一个产品页，域名历史存档属于 {dom} 整站，不是这个产品页的历史",
                f"A3 版本对比只能用当前产品页；不能把 {dom} 早年的转型或打法写成 {page} 的")
    fetch_url = page or url
    data, err = await _timed(analyze_website(fetch_url), 70)
    if err or not isinstance(data, dict):
        reg.gap(name, "site_current", f"我方抓取官网失败（{err}），不代表网站打不开", "A1/A3 置信度下降")
        return {}
    cur = data.get("current_site") or {}
    bad = blocked_reason(cur.get("title"), cur.get("slogan"), cur.get("meta_description")) if not cur.get("error") else "fetch_error"
    if bad:
        reg.gap(name, "site_current", f"我方没抓到官网内容（{bad}：被拦截、超时或返回验证页），不代表网站打不开或缺少标题",
                "A1 只能依赖其它来源")
    else:
        feats = [k for k, v in (cur.get("features") or {}).items() if v]
        nav = [n.get("text") if isinstance(n, dict) else str(n) for n in (cur.get("nav_links") or [])][:12]
        parts = [("标题", cur.get("title")), ("首屏主张", cur.get("slogan")), ("描述", cur.get("meta_description")),
                 ("区块数", cur.get("section_count")), ("结构", ", ".join(map(str, (cur.get("structure_summary") or [])[:10]))),
                 ("导航", ", ".join(map(str, nav))), ("页面具备", ", ".join(feats))]
        # A field we could not read is left out, so it is never reported as missing from the site.
        reg.add(name, "site_current", "｜".join(f"{k}：{v}" for k, v in parts if _known(v)), fetch_url, source="官网实抓")
    social = cur.get("social_links") or {}
    if social:
        links = {p: (v.get("url") if isinstance(v, dict) else v) for p, v in social.items()}
        reg.add(name, "social_links", prefix + "官网挂出的官方账号：" + "；".join(f"{p}: {u}" for p, u in links.items()),
                fetch_url, source="官网页脚/导航链接")
    if scoped:
        return {"social": social}

    snapshots = data.get("deep_timeline") or []

    def date_key(value):
        return re.sub(r"\D", "", str(value or "")[:10])

    owner_key = date_key(data.get("current_owner_since"))
    owner_filtered = [
        snap for snap in snapshots
        if date_key(snap.get("date"))
        and (not owner_key or date_key(snap.get("date")) >= owner_key)
    ]

    def empty_snapshot(snap):
        if "section_count" not in snap:
            return False
        section_count = snap["section_count"]
        structure = snap.get("structure_summary") or []
        return (section_count in (None, 0, "0")
                and not str(snap.get("meta_description") or "").strip()
                and not any(str(part or "").strip() for part in structure))

    content_snapshots = [snap for snap in owner_filtered if not empty_snapshot(snap)]
    tokens = {
        token for text in (name, dom.split(".", 1)[0])
        for token in re.findall(r"[a-z0-9]+", text.lower()) if len(token) >= 3
    }
    matching = []
    for snap in content_snapshots:
        text = " ".join(str(snap.get(field) or "") for field in ("title", "slogan", "meta_description")).lower()
        if any(token in text for token in tokens):
            matching.append(snap)
    earliest_match = min((date_key(snap.get("date")) for snap in matching), default=None)
    kept = [
        snap for snap in content_snapshots
        if (earliest_match is None or date_key(snap.get("date")) >= earliest_match)
        and not blocked_reason(snap.get("title"), snap.get("slogan"), snap.get("meta_description"))
    ]
    dropped = sum(
        1 for snap in snapshots
        if not date_key(snap.get("date"))
        or (owner_key and date_key(snap.get("date")) < owner_key)
        or (earliest_match and date_key(snap.get("date")) < earliest_match)
        or empty_snapshot(snap)
    )
    if dropped:
        reg.gap(name, "site_history",
                f"{dropped} 份 {dom} Wayback 存档未通过日期、所有权、名称或页面内容筛选，已排除",
                f"不能把已排除的存档写成{name}的历史")
    for snap in kept:
        reg.add(name, "site_history",
                f"{snap.get('date')} 存档：标题：{snap.get('title')}｜首屏主张：{snap.get('slogan')}｜"
                f"区块数：{snap.get('section_count')}｜结构：{', '.join(map(str, (snap.get('structure_summary') or [])[:8]))}",
                snap.get("archive_url") or "", date=str(snap.get("date") or "")[:10], source="Wayback 存档")
    if not kept:
        reg.gap(name, "site_history", "没有可用的历史存档（或存档均为验证页/停放页）", "A3 版本对比只能用当前版本")
    if kept:
        earliest = min(kept, key=lambda snap: date_key(snap.get("date")))
        first_kept_date = str(earliest.get("date") or "")[:10]
        reg.add(name, "site_history", f"Wayback 最早有效存档：{first_kept_date}（不等于上线日期）",
                f"https://web.archive.org/web/*/{domain_of(url)}", source="Wayback 索引", confidence="medium")
    return {"social": social}


async def _pricing(reg: Registry, ent: dict):
    from modules.pricing import analyze_pricing
    scoped = bool(ent.get("page"))
    page_specific = False
    if scoped:
        data, err = await _timed(analyze_pricing(ent["page"], ent["name"]), 45)
        if isinstance(data, dict) and data.get("found") and data.get("tiers"):
            page_specific = True
        else:
            data, err = await _timed(analyze_pricing(ent["url"], ent["name"]), 45)
    else:
        data, err = await _timed(analyze_pricing(ent["url"], ent["name"]), 45)
    if err or not isinstance(data, dict) or not data.get("found"):
        reg.gap(ent["name"], "pricing", f"未抓到定价（{err or '页面无价格'}）", "定价对比降为低置信度")
        return
    tiers = []
    for t in data.get("tiers") or []:
        if t.get("fee_percent") is not None:
            tiers.append(f"{t.get('name')}: {t.get('fee_percent')}% + ${t.get('fee_fixed_usd')}/笔")
        else:
            if t.get("annual_only"):
                tiers.append(f"{t.get('name')}: 仅年付，折合每月 {t.get('price_annual_monthly')}")
                continue
            annual = f"，年付折合 {t.get('price_annual_monthly')}" if t.get("price_annual_monthly") else ""
            tiers.append(f"{t.get('name')}: 月付 {t.get('price_monthly')}{annual}")
    free_plan = "有" if data.get("free_plan") else "定价页未列出"
    free_trial = "有" if data.get("free_trial") else "定价页未提及"
    prefix = _scope_prefix(ent) if scoped and not page_specific else ""
    source_url = data.get("source_url") or (ent["page"] if page_specific else ent["url"])
    reg.add(ent["name"], "pricing", prefix + f"收费模式：{data.get('model')}｜免费版：{free_plan}｜试用：{free_trial}｜"
            + "；".join(tiers[:6]), source_url, source="定价页实抓")


def _last_full_month(audit_date: str) -> str:
    y, m = int(audit_date[:4]), int(audit_date[5:7])
    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return f"{y}-{m:02d}"


async def _traffic(reg: Registry, ent: dict, client: aisa.AisaClient):
    dom = domain_of(ent["url"])
    month = _last_full_month(reg.audit_date)
    rows, err = await client.channels(dom, month)
    if err or not rows or not sum(r["visits"] for r in rows):
        reg.gap(ent["name"], "channels", f"Similarweb 渠道数据缺失（{err or '0 访问'}）", "最有效渠道只能用搜索与社媒信号推断")
        return
    src = "Similarweb（经 AIsa，全球，第三方估算）"
    total = sum(r["visits"] for r in rows)
    reg.add(ent["name"], "channels", _scope_prefix(ent) + f"{month} 全渠道月访问估算 {round(total):,}；渠道占比：" + "；".join(
        f"{r['channel']} {r['share']:.1%}（{round(r['visits']):,}）" for r in rows),
        f"https://www.similarweb.com/website/{dom}/#traffic-sources", date=month, source=src, confidence="medium")


# Country databases are probed against apex and www hosts; the most populated overview wins.
SEMRUSH_DBS = ("us", "uk", "ca", "au", "in", "de", "fr", "es", "it", "nl", "br", "mx", "jp", "kr", "sg", "id", "my",
               "ph", "th", "vn", "ae", "sa", "tr", "ru", "pl")
# ccTLDs sold as generic domains say nothing about the market.
_GENERIC_TLDS = {"ai", "io", "co", "me", "tv", "ly", "so", "gg", "fm", "to", "cc", "ws", "sh", "app", "dev"}


def _num(value) -> float:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def semrush_dbs(dom: str, market_db: str | None = None) -> list[str]:
    tld = dom.rsplit(".", 1)[-1]
    home = {"gb": "uk"}.get(tld, tld) if len(tld) == 2 and tld not in _GENERIC_TLDS else ""
    return list(dict.fromkeys(d for d in (market_db, home, *SEMRUSH_DBS) if d))


def _semrush_hosts(dom: str) -> list[str]:
    return [dom] if dom.lower().startswith("www.") else [dom, f"www.{dom}"]


async def best_semrush_db(client: aisa.AisaClient, dom: str, market_db: str | None = None):
    """(database, overview, databases that answered); database is "" when none has organic keywords.
    Lookups that failed (budget, HTTP, transport) are left out of the answered list."""
    dbs = semrush_dbs(dom, market_db)
    probes = [(host, db) for db in dbs for host in _semrush_hosts(dom)]
    found = await asyncio.gather(*[client.seo_overview(host, db) for host, db in probes])
    answered = list(dict.fromkeys(db for (_, db), (ov, err) in zip(probes, found) if ov or err in (None, "empty")))
    ranked = [(_num(ov.get("Organic Traffic")), _num(ov.get("Organic Keywords")), -k, db, ov)
              for k, ((_, db), (ov, _)) in enumerate(zip(probes, found))
              if ov and _num(ov.get("Organic Keywords")) > 0]
    if not ranked:
        return "", None, answered
    *_, db, ov = max(ranked)
    return db, ov, answered


async def _seo(reg: Registry, ent: dict, client: aisa.AisaClient, report_db: str, *,
               probe: tuple | None = None, brand_name: str = ""):
    dom = domain_of(ent["url"])
    if probe is not None:
        db, ov, dbs = probe
        if not db and not dbs:
            reg.gap(ent["name"], "seo", "Semrush 查询没有完成，不知道这个域名有没有被收录",
                    "SEO 现状只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」")
            return
        if not db:
            reg.gap(ent["name"], "seo", f"Semrush {len(dbs)} 个国家库（{'、'.join(d.upper() for d in dbs[:3])} 等）都没有收录这个域名的自然搜索词，"
                    "只说明体量低于第三方收录门槛，不代表没有搜索流量",
                    "SEO 现状只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」")
            return
    else:
        db = report_db
        hosts = _semrush_hosts(dom)
        found = await asyncio.gather(*(client.seo_overview(host, db) for host in hosts))
        ranked = [(_num(ov.get("Organic Traffic")), _num(ov.get("Organic Keywords")), -k, ov)
                  for k, (ov, _) in enumerate(found) if ov]
        if ranked:
            *_, ov = max(ranked)
            err = None
        else:
            ov = None
            err = next((err for _, err in found if err and err != "empty"), "empty")
        if err and err != "empty":
            reg.gap(ent["name"], "seo", "Semrush 查询没有完成，不知道这个域名有没有被收录",
                    "SEO 现状只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」")
            return
        if err == "empty" or not ov or _num(ov.get("Organic Keywords")) <= 0:
            if ent.get("role") == "competitor":
                reg.gap(ent["name"], "seo",
                        f"Semrush {db.upper()} 库没有收录 {dom} 的自然搜索词；为了和{brand_name}可比，没有换用其他国家库",
                        "该竞品的 SEO 只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」")
            else:
                reg.gap(ent["name"], "seo", f"Semrush {db.upper()} 库没有收录这个域名的自然搜索词",
                        "SEO 现状只能用官网和网页搜索推断，不能写成「没有搜索数据」或「0 流量」")
            return
        dbs = []

    host = (ov or {}).get("Domain") or dom
    src = f"Semrush（经 AIsa，{db.upper()} 库，第三方估算）"
    link = f"https://www.semrush.com/analytics/overview/?q={host}&db={db}"
    if ent.get("role") == "brand":
        comparison = (f"按 {len(dbs)} 个国家库比较，这个域名在 {db.upper()} 库数据最多；"
                      f"本报告所有竞品都用 {db.upper()} 库对比")
    else:
        comparison = f"与{brand_name}使用同一个 {db.upper()} 库，数字可直接对比"
    prefix = _scope_prefix(ent)
    reg.add(ent["name"], "seo", prefix + f"自然关键词 {ov.get('Organic Keywords')} 个；自然流量估算 {ov.get('Organic Traffic')}/月；"
            f"流量价值 ${ov.get('Organic Cost')}；付费关键词 {ov.get('Adwords Keywords')} 个；Semrush 排名 {ov.get('Rank')}；"
            + comparison, link, source=src, confidence="medium")
    (kw, _), (comp, _) = await asyncio.gather(client.organic_keywords(host, db), client.organic_competitors(host, db))
    if kw:
        reg.add(ent["name"], "keywords", prefix + "排名关键词（词｜排名｜月搜索量｜CPC｜落地页）：" + "；".join(
            f"{k.get('Keyword')}｜{k.get('Position')}｜{k.get('Search Volume')}｜${k.get('CPC')}｜{k.get('Url')}" for k in kw),
            link, source=src, confidence="medium")
    if comp:
        reg.add(ent["name"], "seo_competitors", prefix + "Semrush 自然搜索竞争域名（域名｜相关度｜共同词）：" + "；".join(
            f"{c.get('Domain')}｜{c.get('Competitor Relevance')}｜{c.get('Common Keywords')}" for c in comp),
            link, source=src, confidence="medium")


async def _social(reg: Registry, ent: dict, client: aisa.AisaClient, site: dict):
    handle = _handle((site.get("social") or {}).get("twitter"))
    if not handle:
        reg.gap(ent["name"], "social_x", "官网没有挂 X 账号链接，本次未搜索非官方账号", "A6 的 X 分析缺失")
        return
    prefix = _scope_prefix(ent)
    prof, err = await client.x_profile(handle)
    if err or not prof:
        reg.gap(ent["name"], "social_x", f"X @{handle} 资料获取失败（{err}）", "A6 粉丝与互动缺失")
        return
    url = f"https://x.com/{handle}"
    reg.add(ent["name"], "social_x", prefix + f"X @{handle}：粉丝 {prof.get('followers')}，关注 {prof.get('following')}，"
            f"累计发帖 {prof.get('statusesCount')}，注册于 {prof.get('createdAt')}，简介：{prof.get('description')}",
            url, source="X 资料（经 AIsa）")
    posts, err = await client.x_recent(handle)
    if not posts:
        reg.gap(ent["name"], "posts", f"X 近期帖子获取失败（{err}）", "互动率与 TOP3 缺失")
        return
    followers = prof.get("followers") or 0
    eng = [((p.get("likes") or 0) + (p.get("replies") or 0) + (p.get("reposts") or 0)) for p in posts]
    dates = [p["date"] for p in posts if p.get("date")]
    rate = (sum(eng) / len(eng) / followers) if followers else None
    reg.add(ent["name"], "posts", prefix + f"最近 {len(posts)} 条帖子（{dates[-1] if dates else '?'} 至 {dates[0] if dates else '?'}）："
            f"平均互动（赞+评+转）{sum(eng) / len(eng):.1f}" + (f"，平均互动率 {rate:.2%}" if rate is not None else ""),
            url, source="X 帖子（经 AIsa）", confidence="medium")
    for p in sorted(posts, key=lambda p: -((p.get("likes") or 0) + (p.get("reposts") or 0)))[:3]:
        reg.add(ent["name"], "posts", prefix + f"高互动帖（{p.get('date')}）：赞 {p.get('likes')}、转 {p.get('reposts')}、评 {p.get('replies')}、"
                f"浏览 {p.get('views')}｜{p.get('text')}", p.get("url") or url, date=str(p.get("date") or "")[:16],
                source="X 帖子（经 AIsa）")


PRODUCT_CONTEXT = re.compile(r"\b(ai|app|apps|saas|software|startup|platform|tool|tools|api|developer|developers|founder|pricing|subscription)\b")


def _about(text: str, name: str, dom: str) -> bool:
    """A result counts only if it names the domain, or names the product in a software context."""
    if dom.lower() in text:
        return True
    return name.lower() in text and bool(PRODUCT_CONTEXT.search(text))


def _namesake_site(url: str, dom: str) -> bool:
    """waffo.com is not waffo.ai: a same-name site on another domain is likely a different company."""
    host = domain_of(url or "")
    if not host or host == dom or host.endswith("." + dom):
        return False
    return host.split(".")[-2 if host.count(".") else 0] == dom.split(".")[0]


async def _mentions(reg: Registry, ent: dict, client: aisa.AisaClient):
    name, dom = ent["name"], domain_of(ent["url"])
    queries = {"reviews": f'"{dom}" review OR reddit OR complaints', "launch": f'"{name}" "{dom}" launch OR funding OR "product hunt"',
               "alternatives": f'"{name}" alternatives vs'}
    results = await asyncio.gather(*[client.web_search(q, 6) for q in queries.values()])
    found = 0
    for (kind, _), (rows, err) in zip(queries.items(), results):
        for r in rows:
            text = f"{r.get('title')} {r.get('snippet')} {r.get('url')}".lower()
            if not _about(text, name, dom) or _namesake_site(r.get("url"), dom):
                continue  # drop results about a namesake (e.g. Chevy Bolt for bolt.new)
            found += 1
            reg.add(name, "web_" + kind, f"{r.get('title')}｜{r.get('snippet')}", r.get("url") or "",
                    date=str(r.get("age") or ""), source="网页搜索结果（第三方页面摘要）", confidence="medium")
    if not found:
        reg.gap(name, "web_reviews", "搜索未返回与该主体相关的评价/发布/替代方案页面", "A8 用户抱怨缺失")


async def collect(brand: dict, competitors: list[dict], *, market_db: str | None = None, use_similarweb: bool | str = True,
                  data_budget_usd: float = 4.0) -> dict:
    """``use_similarweb``: True for every entity, "brand" for the own product only, False for none."""
    audit_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    reg = Registry(audit_date)
    client = aisa.AisaClient(budget_usd=data_budget_usd)
    entities = [dict(brand, role="brand")] + [dict(c, role="competitor") for c in competitors]
    has_aisa = aisa.available()
    brand_probe = None
    if has_aisa and brand.get("url"):
        brand_probe = await best_semrush_db(client, domain_of(brand["url"]), market_db)
        report_db = (brand_probe[0] or market_db or
                     (semrush_dbs(domain_of(brand["url"])) or ["us"])[0] or "us")
    else:
        report_db = market_db or "us"

    async def one(ent):
        if not ent.get("url"):
            reg.add(ent["name"], "brand_brief", ent.get("description") or "客户未提供产品描述", source="客户提供（未经核实）",
                    confidence="medium")
            reg.gap(ent["name"], "site_current", "客户尚无公开官网，我方现状只来自客户自述", "B 部分基线置信度为中")
            return
        site_task = asyncio.create_task(_site(reg, ent))
        others = [asyncio.create_task(_pricing(reg, ent)),
                  asyncio.create_task(_seo(reg, ent, client, report_db,
                                           probe=brand_probe if ent["role"] == "brand" else None,
                                           brand_name=brand["name"])),
                  asyncio.create_task(_mentions(reg, ent, client))]
        site = await site_task
        if use_similarweb is True or (use_similarweb == "brand" and ent["role"] == "brand"):
            others.append(asyncio.create_task(_traffic(reg, ent, client)))
        else:
            reg.gap(ent["name"], "channels", "未采集全渠道占比（直接/社交/引荐），流量只用 Semrush 自然与付费搜索估算",
                    "最有效渠道的判断置信度最高为中")
        await asyncio.gather(_social(reg, ent, client, site), *others)

    if not has_aisa:
        reg.gap("全部", "traffic", "AISA_API_KEY 未配置：流量、SEO、社媒、口碑数据均未采集", "A4–A8 置信度大幅下降")
        live = [e for e in entities if e.get("url")]
        await asyncio.gather(*[_site(reg, e) for e in live], *[_pricing(reg, e) for e in live])
    else:
        await asyncio.gather(*[one(e) for e in entities])
    reg.items.sort(key=lambda i: (i["entity"], i["kind"]))
    for n, item in enumerate(reg.items, 1):
        item["id"] = f"E{n}"
    return {"audit_date": audit_date, "entities": entities, "registry": reg,
            "data_cost_usd": round(client.spent, 3), "provider_calls": client.calls}


def registry_json(reg: Registry) -> str:
    return json.dumps({"items": reg.items, "gaps": reg.gaps}, ensure_ascii=False, indent=1)
