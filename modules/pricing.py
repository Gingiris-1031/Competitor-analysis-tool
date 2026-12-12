"""定价页分析模块 — 自动抓取定价结构、功能矩阵、定价策略"""
import asyncio
import re
import unicodedata
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup, Comment

from . import tinyfish
from .i18n import _T

_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}

# Common pricing page paths to probe
_PRICING_PATHS = [
    "/pricing", "/plans", "/pricing/", "/plans/",
    "/upgrade", "/subscribe", "/#pricing", "/#plans",
]

# Price regex: $9.99, $2,100/mo, €12, free, etc.  Supports comma-separated thousands.
_PRICE_RE = re.compile(
    r'(?:free|\$\s*\d[\d,]*(?:\.\d{1,2})?|€\s*\d[\d,]*(?:\.\d{1,2})?|£\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*\s*(?:USD|EUR|GBP))',
    re.IGNORECASE,
)
_PRICE_AMOUNT_RE = re.compile(
    r'(?:[$€£]\s*\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*\s*(?:USD|EUR|GBP))',
    re.IGNORECASE,
)
_PRICE_SYMBOL_RE = re.compile(r'^\s*[$€£]\s*$')
_QUESTION_HEADING_RE = re.compile(
    r'^(?:how|what|why|can|do|does|is|are|will|when)\b',
    re.IGNORECASE,
)
_BILLING_HEADING_RE = re.compile(
    r'\b(?:billed|billing|monthly|annually|yearly|per\s+(?:month|year|user|seat))\b|/\s*(?:mo|month)\b',
    re.IGNORECASE,
)
_METERED_UNIT_PRICE_RE = re.compile(
    r'\bper\s+(?!(?:user|seat|month|year|workspace|site|account|project)\b)[\w-]+'
    r'|/\s*(?!(?:mo|month|yr|year|user|seat|workspace|site)\b)[a-z0-9]+',
    re.IGNORECASE,
)
_DISCOUNT_PRICE_RE = re.compile(r'[$€£]\s*\d[\d,.]*\s*off\b', re.IGNORECASE)
_MARKETING_HEADING_WORDS = {
    "start", "try", "get", "write", "draw", "plan", "build", "launch",
    "create", "discover", "explore", "connect", "learn", "collaborate",
    "everything", "unlimited", "all", "once", "today", "now", "join",
    "save", "book", "call", "contact", "schedule", "talk", "upgrade", "downgrade",
    "starts", "starting", "hurry",
}
_FREE_PLAN_NAME_RE = re.compile(
    r'free(?:\s+(?:plan|tier|forever|edition|version|account|starter))?',
    re.IGNORECASE,
)
_DOLLAR_RE = re.compile(r'\$\s*(\d[\d,]*(?:\.\d{1,2})?)')
# "3.9% + $0.40" style payment / marketplace pricing.
_TXN_FEE_RE = re.compile(r'(\d{1,2}(?:\.\d{1,2})?)\s*%\s*\+\s*\$\s*(\d+(?:\.\d{1,2})?)')
# A dollar amount explicitly billed per period or per seat.
_RECURRING_RE = re.compile(
    r'\$\s*\d[\d,]*(?:\.\d{1,2})?\s*(?:/|per\s+|a\s+)\s*(?:mo\b|month|user|seat|member)',
    re.IGNORECASE,
)
_FREE_TRIAL_RE = re.compile(
    r'free\s+trial|try\s+(?:it\s+)?free\s+for|\d+[- ]day\s+(?:free\s+)?trial|\d+\s+days?\s+free\b',
    re.IGNORECASE,
)


_SAVINGS_WORDS = ("save", "saving", "compared", "lose", "cost you", "instead of")


def _has_recurring_price(plain: str) -> bool:
    """True when a real per-period/per-seat price is stated (not savings copy)."""
    for m in _RECURRING_RE.finditer(plain):
        before = plain[max(0, m.start() - 40):m.start()].lower()
        if not any(w in before for w in _SAVINGS_WORDS):
            return True
    return False


def _find_transaction_fee(plain: str) -> dict | None:
    """Return the headline per-transaction fee when the page states one."""
    lower = plain.lower()
    if "transaction" not in lower and "per sale" not in lower and "no monthly fee" not in lower:
        return None
    matches = list(_TXN_FEE_RE.finditer(plain))
    if not matches:
        return None
    # Pages that compare providers list several fees; the site's own fee is
    # the one repeated most often (title, hero and FAQ).
    counts: dict[tuple, int] = {}
    for m in matches:
        key = (float(m.group(1)), float(m.group(2)))
        counts[key] = counts.get(key, 0) + 1
    percent, fixed = max(counts, key=lambda k: (counts[k], -matches.index(
        next(m for m in matches if (float(m.group(1)), float(m.group(2))) == k))))
    return {"percent": percent, "fixed_usd": fixed}


_PERIOD_AFTER_RE = re.compile(r'\s*(?:usd)?\s*(?:/|per\s+|a\s+)?\s*(mo\b|month|yr\b|year|annual|lifetime|one[- ]time)', re.I)


def _card_prices(text: str) -> list[tuple[float, str]]:
    """Each $ amount in a card with its billing period.

    month, year (a yearly total), annual_rate (a per-month figure paid yearly), once, or "" when unstated.
    A "billed annually" label belongs to the nearest amount; on a tie, to the one after it (labels head what they describe).
    """
    spans = []
    for m in _DOLLAR_RE.finditer(text):
        after = _PERIOD_AFTER_RE.match(text[m.end():m.end() + 30])
        spans.append((m, after.group(1).lower() if after else "", m.end() + (after.end() if after else 0)))
    labelled = set()
    for lab in re.finditer(r"(?:billed|paid)\s+(?:annually|yearly)", text, re.I):
        prev = [k for k, (m, _, end) in enumerate(spans) if end <= lab.start()]
        nxt = [k for k, (m, _, _) in enumerate(spans) if m.start() >= lab.end()]
        d_prev = lab.start() - spans[prev[-1]][2] if prev else float("inf")
        d_next = spans[nxt[0]][0].start() - lab.end() if nxt else float("inf")
        if prev or nxt:
            labelled.add(prev[-1] if d_prev < d_next else nxt[0])
    out, billed_totals, billed_monthly = [], [], set()
    for k, (m, word, _) in enumerate(spans):
        # Only the words since the previous amount, so "$120 annually $15/month" does not make $15 yearly.
        before = text[max(0, m.start() - 20, spans[k - 1][2] if k else 0):m.start()]
        tail = text[m.end():m.end() + 30]
        if word in ("lifetime", "one-time", "one time"):
            period = "once"
        elif k in labelled:
            period = "annual_rate" if word in ("mo", "month") else "year"
        elif (word in ("yr", "year", "annual") or re.search(r"(?:billed|annually|yearly|per year)\W*$", before, re.I)
                or re.match(r"\s*(?:billed\s+)?(?:annually|yearly)", tail, re.I)):
            period = "year"
        elif word in ("mo", "month"):
            period = "month"
        else:
            period = ""
        if period == "year" and re.search(r"billed(?:\s+at)?\W*$", before, re.I):
            billed_totals.append(_parse_price(m.group(1)))
        if re.match(r"\W*billed\s+monthly", text[spans[k][2]:spans[k][2] + 20], re.I):
            billed_monthly.add(k)
        out.append((_parse_price(m.group(1)), period))
    # "$8.99/month ... Billed $107.88 Annually": the monthly figure is the billed yearly total spread over 12 months.
    return [(v, "annual_rate") if period == "month" and k not in billed_monthly and v
            and any(0.95 <= y / (12 * v) <= 1.05 for y in billed_totals) else (v, period)
            for k, (v, period) in enumerate(out)]


def _add_tier(tiers: list, tier: dict) -> None:
    """Monthly and annual tabs repeat each plan name: fold them into one tier per plan."""
    named = [t for t in tiers if t["name"] == tier["name"]]
    if tier.get("annual_only"):
        rate = tier.get("price_annual_monthly")
        if any(t.get("price_annual_monthly") == rate for t in named):
            return
        target = next((t for t in named if not t.get("annual_only") and not t.get("price_annual_monthly")), None)
        if target:
            target["price_annual_monthly"] = rate
        else:
            tiers.append(tier)
        return
    if any(not t.get("annual_only") and t["price_monthly"] == tier["price_monthly"] for t in named):
        return
    annual = next((t for t in named if t.get("annual_only")), None)
    if annual:
        tier["price_annual_monthly"] = tier.get("price_annual_monthly") or annual["price_annual_monthly"]
        tiers[tiers.index(annual)] = tier
    else:
        tiers.append(tier)  # e.g. Personal Pro and Commercial Pro


def _parse_price(s: str) -> float:
    """Parse a price string like '2,100.00' or '19' into a float."""
    return float(s.replace(',', ''))


def _sane_tiers(tiers: list) -> list:
    def monthly_price(tier):
        value = tier.get("price_monthly")
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    clean = []
    for tier in tiers:
        name = str(tier.get("name") or "")
        price = monthly_price(tier)
        if re.search(r"\bfree\b", name, re.I) and price is not None and price > 0:
            continue
        clean.append(tier)

    ordered = []
    for tier in clean:
        name = str(tier.get("name") or "")
        price = monthly_price(tier)
        if re.search(r"enterprise|custom", name, re.I) and price is not None:
            previous = [monthly_price(item) for item in ordered]
            previous = [value for value in previous if value is not None]
            if previous and price < max(previous):
                continue
        ordered.append(tier)

    by_price = {}
    for index, tier in enumerate(ordered):
        price = monthly_price(tier)
        if price is not None:
            by_price.setdefault(price, []).append((index, tier))

    drop = set()
    for same_price in by_price.values():
        short = any(len(str(tier.get("name") or "").split()) < 3 for _, tier in same_price)
        if short:
            drop.update(index for index, tier in same_price
                        if len(str(tier.get("name") or "").split()) >= 3)
    return [tier for index, tier in enumerate(ordered) if index not in drop]


async def analyze_pricing(url: str, product_name: str) -> dict:
    """抓取定价页，提取定价结构"""
    base = url.rstrip("/")
    if not base.startswith("http"):
        base = "https://" + base

    # Try pricing paths + homepage as fallback
    candidates = [base + p for p in _PRICING_PATHS] + [base]

    # Strategy 0: TinyFish first (Chromium-rendered, handles JS-heavy pages).
    # Batch top candidates in a single API call (free tier, 10 URLs/request).
    # Falls through to httpx if TinyFish unavailable, returns no pricing
    # signal, or returns an empty result set.
    if tinyfish.is_available():
        try:
            batch = await tinyfish.fetch_batch_html(candidates[:6], timeout=25.0)
            for pricing_url in candidates:
                r = batch.get(pricing_url)
                if not r:
                    continue
                html = r.get("text") or ""
                if not html:
                    continue
                soup = BeautifulSoup(html, "html.parser")
                plain = soup.get_text(separator="\n", strip=True)
                lower = plain.lower()
                has_price = any(x in lower for x in [
                    "$", "€", "£", "/month", "/mo", "/year", "/yr",
                    "free plan", "pro plan", "enterprise", "pricing", "subscribe",
                ])
                if not has_price:
                    continue
                result = _extract_pricing(soup, plain, pricing_url, product_name)
                if result.get("tiers"):
                    return result
        except Exception:
            pass  # fall through to httpx

    async with httpx.AsyncClient(timeout=10, follow_redirects=True, headers=_HEADERS) as client:
        for pricing_url in candidates:
            try:
                resp = await client.get(pricing_url)
                if resp.status_code != 200:
                    continue
                text = resp.text
                soup = BeautifulSoup(text, "html.parser")
                plain = soup.get_text(separator="\n", strip=True)

                # Check if page has pricing signals
                lower = plain.lower()
                has_price = any(x in lower for x in [
                    "$", "€", "£", "/month", "/mo", "/year", "/yr",
                    "free plan", "pro plan", "enterprise", "pricing", "subscribe",
                ])
                if not has_price:
                    continue

                result = _extract_pricing(soup, plain, pricing_url, product_name)
                if result.get("tiers"):
                    return result
            except Exception:
                continue

    return {"found": False, "source_url": None, "tiers": [], "model": "unknown"}


def _extract_pricing(soup: BeautifulSoup, plain: str, source_url: str, product_name: str) -> dict:
    """从 HTML 提取定价结构"""
    fee = _find_transaction_fee(plain)
    no_monthly = re.search(r"no\s+(?:setup\s+fees?,?\s+(?:and\s+|no\s+)?)?monthly\s+(?:fees?|charges?|subscriptions?)", plain, re.I)
    if fee and (not _has_recurring_price(plain) or no_monthly):
        return _transaction_fee_pricing(fee, plain, source_url)

    tiers = []
    
    # Strategy 1: find price cards / plan sections
    # Look for elements that contain a price amount
    tiers = _sane_tiers(_find_price_cards(soup))

    # Strategy 2: regex scan the full text for price patterns
    if not tiers:
        tiers = _sane_tiers(_regex_extract_tiers(plain))

    # Determine pricing model
    lower = plain.lower()
    if "open source" in lower or "self-host" in lower or "self host" in lower:
        model = "open-source"
    elif "usage" in lower and (
        re.search(r"\bcredits?\b(?!\s*card)", lower) or "token" in lower or "api call" in lower
    ):
        model = "usage-based"
    elif any(t.get("price_monthly") == 0 for t in tiers) and len(tiers) > 1:
        model = "freemium"
    elif tiers and all(t.get("price_monthly", 1) > 0 for t in tiers):
        model = "subscription"
    else:
        model = "freemium"

    free_plan = any(
        t.get("price_monthly") == 0 or "free" in t.get("name", "").lower()
        for t in tiers
    )
    free_trial = bool(_FREE_TRIAL_RE.search(plain))

    # Extract annual discount if present
    annual_discount = None
    annual_match = re.search(r'save\s+(\d+)%|(\d+)%\s+off.*?annual|annual.*?save\s+(\d+)%', plain, re.IGNORECASE)
    if annual_match:
        pct = next(g for g in annual_match.groups() if g)
        annual_discount = f"{pct}% off with annual billing"

    # Key pricing signals
    insights = []
    prices = [t["price_monthly"] for t in tiers if t.get("price_monthly") and t["price_monthly"] > 0]
    if prices:
        if min(prices) < 10:
            insights.append(_T(f"Entry price ${min(prices):.0f}/mo — below the category average, good for acquisition",
                               f"入门定价 ${min(prices):.0f}/月，低于行业均价，利于获客"))
        if max(prices) > 50:
            insights.append(_T(f"Top tier ${max(prices):.0f}/mo — clear enterprise-customer positioning",
                               f"高端套餐 ${max(prices):.0f}/月，有明确企业客户定位"))
        if len(prices) >= 3:
            insights.append(_T(f"{len(tiers)} pricing tiers — a classic 'sandwich' structure nudging users to the middle plan",
                               f"共 {len(tiers)} 个定价层级，典型'三明治'结构引导用户选中间档"))
    if free_plan:
        insights.append(_T("Has a free plan — clear PLG strategy", "有免费套餐，PLG 策略明显"))
    if free_trial:
        insights.append(_T("Offers a free trial — lowers the payment barrier", "提供免费试用，降低付费门槛"))
    if annual_discount:
        insights.append(annual_discount)

    return {
        "found": bool(tiers),
        "source_url": source_url,
        "model": model,
        "free_plan": free_plan,
        "free_trial": free_trial,
        "annual_discount": annual_discount,
        "tiers": tiers,
        "insights": insights,
    }


def _transaction_fee_pricing(fee: dict, plain: str, source_url: str) -> dict:
    pct, fixed = fee["percent"], fee["fixed_usd"]
    label = f"{pct:g}% + ${fixed:.2f}"
    no_monthly = "no monthly fee" in plain.lower()
    insights = [_T(
        f"Usage-based: {label} per successful transaction" + (", no monthly fee" if no_monthly else ""),
        f"按交易抽成：每笔成功交易 {label}" + ("，无月费" if no_monthly else ""),
    )]
    return {
        "found": True,
        "source_url": source_url,
        "model": "transaction-fee",
        "free_plan": False,
        "free_trial": False,
        "annual_discount": None,
        "transaction_fee": {**fee, "label": label, "no_monthly_fee": no_monthly},
        "tiers": [{
            "name": _T("Per transaction", "按笔收费"),
            "price_monthly": None,
            "price_annual_monthly": None,
            "fee_percent": pct,
            "fee_fixed_usd": fixed,
            "features": [],
            "highlight": True,
        }],
        "insights": insights,
    }


def _find_price_cards(soup: BeautifulSoup) -> list:
    """尝试从 HTML 结构中识别定价卡片"""
    tiers = []

    def is_blocking_heading(text: str) -> bool:
        heading = text.strip()
        return (
            heading.endswith(("?", "？"))
            or bool(_QUESTION_HEADING_RE.search(heading))
            or bool(heading.split() and heading.split()[0].lower() in _MARKETING_HEADING_WORDS)
        )

    def is_plan_heading(text: str) -> bool:
        heading = text.strip()
        if (
            not heading
            or heading.endswith(("?", "？"))
            or _QUESTION_HEADING_RE.search(heading)
            or _BILLING_HEADING_RE.search(heading)
            or heading[0].isdigit()
            or unicodedata.category(heading[0]) == "Sc"
            or heading.split()[0].lower() in _MARKETING_HEADING_WORDS
        ):
            return False
        return True
    
    # Look for common pricing card patterns
    # Many sites use aria-labels or headings near price elements
    price_elements = []
    for el in soup.find_all(string=True):
        if isinstance(el, Comment) or el.find_parent(["script", "style"]):
            continue
        anchor_text = str(el).strip()
        free_only_anchor = bool(re.search(r"\bfree\b", anchor_text, re.I)) and not _PRICE_AMOUNT_RE.search(anchor_text)
        if free_only_anchor and (
            len(anchor_text) > 30 or not _FREE_PLAN_NAME_RE.fullmatch(anchor_text)
        ):
            continue
        if len(anchor_text) > 120 or _DISCOUNT_PRICE_RE.search(anchor_text):
            continue
        parent_text = el.parent.get_text(separator=" ", strip=True) if el.parent else anchor_text
        grandparent_text = (
            el.parent.parent.get_text(separator=" ", strip=True)
            if el.parent and el.parent.parent
            else parent_text
        )
        if _METERED_UNIT_PRICE_RE.search(f"{parent_text} {grandparent_text}"):
            continue
        if _PRICE_RE.search(anchor_text) or _PRICE_SYMBOL_RE.fullmatch(anchor_text):
            price_elements.append(el)
    
    for el in price_elements[:40]:
        anchor_text = str(el).strip()
        free_only_anchor = bool(re.search(r"\bfree\b", anchor_text, re.I)) and not _PRICE_AMOUNT_RE.search(anchor_text)
        if free_only_anchor and (
            len(anchor_text) > 30 or not _FREE_PLAN_NAME_RE.fullmatch(anchor_text)
        ):
            continue
        parent = el.parent
        if not parent:
            continue
        
        # Walk up to find a "card" container (up to 5 levels)
        card = parent
        blocked_card = False
        for _ in range(5):
            if card.parent and card.parent.name in ("div", "section", "article", "li", "p", "header", "td"):
                card = card.parent
                card_text = card.get_text(separator=" ", strip=True)
                raw_headings = card.find_all(["h1", "h2", "h3", "h4", "h5", "strong", "b"])
                # Card should have a plan name-ish heading
                headings = [
                    heading for heading in raw_headings
                    if is_plan_heading(heading.get_text(strip=True))
                ]
                if (
                    raw_headings
                    and not headings
                    and any(is_blocking_heading(heading.get_text(strip=True)) for heading in raw_headings)
                    and _card_prices(card_text)
                ):
                    blocked_card = True
                    break
                if len(headings) == 1 and _card_prices(card_text):
                    break
            else:
                break
        if blocked_card:
            continue
        
        card_text = card.get_text(separator="\n", strip=True)
        if len(card_text) < 20 or len(card_text) > 3000:
            continue
        
        # Extract price from card.  Do not turn generic "try for free"
        # marketing copy into a Free plan: a wrong pricing card destroys more
        # trust than an explicit "no public pricing verified" result.
        # Yearly totals ("Billed $479.88 annually") and lifetime prices are not monthly prices.
        card_prices = _card_prices(card_text)
        monthly = [v for v, period in card_prices if period in ("month", "")]
        annual_rates = [v for v, period in card_prices if period == "annual_rate"]
        if not monthly and not annual_rates:
            continue
        if free_only_anchor and (not monthly or any(value != 0 for value in monthly)):
            continue
        distinct = sorted(set(monthly))
        if len(distinct) > 2 or len(set(annual_rates)) > 1:
            continue  # a container holding several plans, not one plan card
        price = monthly[0] if monthly else annual_rates[0]
        
        # Extract name from headings — prefer short, plan-name-like headings
        headings = [
            heading for heading in card.find_all(["h1", "h2", "h3", "h4", "h5", "strong", "b"])
            if is_plan_heading(heading.get_text(strip=True))
        ]
        if len(headings) != 1:
            continue
        plan_name = "Plan"
        for h in headings:
            txt = h.get_text(strip=True)
            words = txt.split()
            # Good plan name: short (1–3 words), no marketing copy keywords
            if 1 <= len(words) <= 3 and len(txt) <= 30:
                plan_name = txt
                break
        else:
            # Fallback: use first heading truncated
            fallback = headings[0].get_text(strip=True)
            if len(fallback.split()) > 3:
                continue
            plan_name = fallback[:30]
        
        # A generic page heading (or no nearby heading) is not enough
        # evidence to label a price as a plan.
        if (
            plan_name == "Plan"
            or not is_plan_heading(plan_name)
            or re.search(r'[$€£]\s*\d', plan_name)
        ):
            continue
        
        # Extract feature bullets
        features = []
        for li in card.find_all("li")[:10]:
            txt = li.get_text(strip=True)
            if txt and len(txt) < 100 and txt not in features:
                features.append(txt)
        
        tier = {
            "name": plan_name,
            "price_monthly": price,
            "price_annual_monthly": None,
            "features": features[:8],
            "highlight": "free" in plan_name.lower() or price == 0,
        }
        
        # Two monthly prices in one card: the lower is the annual-billing rate, if it is a plausible discount.
        if annual_rates:
            tier["price_annual_monthly"] = annual_rates[0]
            if not monthly:
                tier["annual_only"] = True
        elif len(distinct) == 2 and distinct[0] > 0 and distinct[1] <= distinct[0] * 2:
            tier["price_annual_monthly"] = distinct[0]
            tier["price_monthly"] = distinct[1]
        
        _add_tier(tiers, tier)
    
    # Dedupe by price
    seen = set()
    deduped = []
    for t in tiers:
        key = (t["name"], t["price_monthly"])
        if key not in seen:
            seen.add(key)
            deduped.append(t)
    
    return deduped[:6]  # max 6 tiers


def _regex_extract_tiers(plain: str) -> list:
    """Fallback: regex scan for plan+price patterns in plain text"""
    plan_keywords = ["free", "starter", "basic", "pro", "plus", "premium", "business",
                     "team", "enterprise", "growth", "scale", "ultimate", "individual"]
    
    tiers = []
    lines = plain.split("\n")

    def is_plan(line: str) -> bool:
        line_lower = line.lower().strip()
        if line_lower.startswith("free ") and not re.match(
            r"free\s+(?:plan|tier|forever|edition|version|account|starter)\b",
            line_lower,
        ):
            return False
        return bool(line_lower) and len(line_lower) <= 80 and any(
            kw == line_lower or line_lower.startswith(kw) for kw in plan_keywords)

    for i, line in enumerate(lines):
        if not is_plan(line):
            continue
        
        # Look for a price in surrounding lines (±5)
        # Only lines after the plan name, so the previous plan's price is not picked up;
        # yearly totals and lifetime prices are not monthly prices.
        window = [line]
        for nxt in lines[i + 1:i + 8]:
            if is_plan(nxt):
                break
            window.append(nxt)
        window_text = " ".join(window)
        prices = _card_prices(window_text)
        monthly = [v for v, period in prices if period in ("month", "")]
        annual_rates = [v for v, period in prices if period == "annual_rate"]

        # Same fail-closed rule as card extraction: plan labels alone are
        # insufficient evidence for a real free tier.
        if not monthly and not annual_rates:
            continue
        price = monthly[0] if monthly else annual_rates[0]
        tier = {
            "name": line.strip()[:40],
            "price_monthly": price,
            "price_annual_monthly": annual_rates[0] if annual_rates else None,
            "features": [],
            "highlight": price == 0,
        }
        if not monthly:
            tier["annual_only"] = True
        _add_tier(tiers, tier)
    
    return tiers[:5]
