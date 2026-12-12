# Analook decision log

Newest first. Each entry: decision (who decided, quoted verbatim), data,
change, and what happened afterwards. Fill in "After" when the result is in.

## Who decides

| Matter | Who decides |
|---|---|
| Prices, new products, real ad spend, deleting customer data, legal pages, merging PRs | Ask Iris first |
| Copy, layout, new landing pages, small reversible fixes (as PRs) | Devin does it, then reports |
| Support replies, returning credits for failed jobs | Devin handles |

---

## D23 · 2026-12-12 · 「X alternatives & competitors」 page type (5 noindex samples), hot-product pages use the free-preview version, limited paid dofollow links

- **Decision (Iris):** On the page plan, "没啥问题"; hot-product pages: "预览版，约 $0.5 一份"; links: "限量买 dofollow，每批先报价"; Ads: "投放先放放".
- **Data:** bench2026 Google-keyword overlap measures shared ranking queries, where tutorial and content sites dominate (for example, w3schools for Sentry), not product competition. Alternatives are editor-picked and measured separately with DataForSEO ($0.72 for five samples). Across 180 companies, US monthly searches are "X alternatives" 37,490 versus "X competitors" 12,860, so one page targets both.
- **Change:** `scripts/build_competitor_pages.py` writes sample pages at `/competitors/{slug}.html` for Canva, Zendesk, Calendly, OpenRouter, and Base44; pages remain noindex until `reviewed_by` is set.
- **After:** Index in batches after the 12/19 pSEO first-week data; the full 180-page run costs about $10–15, ask first.

---

## D22 · 2026-12-12 · Paywall: $15 top-up text, hide unaffordable credit unlock, link a full sample plan

- **Decision (Iris):** 「1/3/4/5你直接推进」 (1 = conversion funnel diagnosis).
- **Data:** PostHog since 2026-12-10 (after D3 preview): 8 external people saw the paywall (US 3, JP 2, SG 2, TW 1), 1 `checkout_started` (`plan_unlock`), 0 purchases; 4 `preview_reminder_sent`, 0 email link clicks; 5 of the 8 stayed 2–17 minutes on the page after the paywall.
- **Change:** The EN and ZH locked growth-plan preview say top-ups start at $15, hide the credit-unlock button only when a balance check succeeds and is below the unlock cost, and link to the full shared Lovable vs Bolt plan with `sample_plan_clicked` tracking.
- **After:** (paywall → checkout and `sample_plan_clicked` two weeks after release)

---

## D21 · 2026-12-12 · Framer vs Wix Semrush host and pricing sanity

- **Decision (Iris):** "没事 再给你5美金 再跑一遍吧 引擎是不是还是要修一下"
- **Data:** AIsa's Semrush US overview measures exact hosts: `wix.com` has 20 keywords / 91 traffic, `www.wix.com` has 250,434 / 1,755,845, and `framer.com` has 35,644 / 160,541. Pricing extraction read Framer's Free $20 and Enterprise $20 below Pro $30, and Wix's Free-domain $29 plus a verbose duplicate at Business Elite's $159.
- **Change:** Probe apex and `www` for each Semrush database and use the best exact-host result throughout SEO evidence. Remove positive-price Free labels, downward Enterprise/Custom tiers, and verbose duplicate-price tiers.
- **After:** Framer vs Wix rerun scored 83, sellable, 0 redlines, $3.28; Wix measured on www.wix.com (250,434 keywords / 1,755,845 traffic), Framer tiers Free $0 / Basic $10 / Pro $30. Manual check found "Wix has no free plan" written from a pricing page that just didn't list it, so pricing evidence now says "free plan unlisted / trial not detected" instead of "no". Decision (Iris): "加免费版规则，再补跑一次（可能要再加约 $2）"

---

## D20 · 2026-12-12 · MCP quick scans can be shared

- **Decision (Iris):** "quick scan能不能也做成可分享的啊"
- **Change:** MCP `share_report` accepts completed quick scans from `analyze_competitor`; sharing remains owner-only and requires Pro or Team. Full reports still need a score of 70+ and no unresolved redlines.
- **Caution:** Quick scans have no 70-point gate, so DMs should be checked before sending a share link.
- **After:** (check whether shared quick scans are useful to recipients)

---

## D19 · 2026-12-12 · v2 统一竞品 Semrush 国家库并标注整站产品范围

- **Decision (Iris):** 「同一份对比里，所有竞品都用被分析产品所在国家的库（这里是美国），然后重跑 Vercel 这份。这是引擎的问题，以后别的报告也会碰到。」；「竞品名写成「GitHub（含 Copilot）」，标明流量是 github.com 整站的」
- **Data:** Per-domain Semrush selection can mix country-database baselines within one comparison; a product page's domain-wide traffic and SEO evidence is not product-specific, and older domain archives can predate the product.
- **Change:** Resolve one Semrush database from the brand and use it for every entity; retain product pages alongside parent-domain URLs, label whole-domain evidence, and exclude unrelated or pre-product archives from product history.
- **After:** (verify on the next approved report; no real report was run for this fix)

---

## D18 · 2026-12-12 · pSEO batch 1: 27 company pages and 6 category lists, unindexed until reviewed

- **Decision (Iris):** "pseo你也继续做吧" with companies.json (30 companies, 6 categories); on who writes the analysis, "你直接写吧 报告质量你比较擅长".
- **Data:** template-only pages failed the SOP gate (186 of 435 page pairs above 70% similarity). With a hand-written, sourced analysis per company (3–4 paragraphs, about 7,900 words in total) every page passes: at least 977 words, highest pair similarity 0.698. Keyword counts in the provider data fell a median 64% between March and May 2026 while estimated visits fell 9%, so the pages call this an index change, not lost rankings.
- **Change:** `scripts/build_pseo.py` builds /reports/{company}.html and /lists/{category}.html from data/pseo/. Cursor, Linear and Vercel keep their current-engine teardown pages. Pages stay `noindex,follow` and out of sitemap-reports.xml and sitemap-lists.xml until `reviewed_by` is set; both hang off sitemap_index.xml. The traffic checker tool comes in a separate PR. The dataset has 6 categories, not the 10 in the SOP.
- **After:** (impressions and CTA clicks 28 days after the pages are indexed; no expansion before then)

---

## D17 · 2026-12-12 · Shareable v2 reports and per-product short links

- **Decision (Iris):** "把 /report/qs-xxx 开放成公开页（或加个分享开关），再让 /go/ 短链支持 query 透传（/go/x-zh?u=notion-1212）。这样每个产品一条独立短链，既能看到报告，又能按内容追踪"
- **Change:** `/report/` routes for v2 growth-plan IDs redirect to the shared growth-plan view; the existing `ga-` audit redirect stays unchanged. On `/go/`, `u` becomes `utm_term` because PostHog drops non-`utm_*` query parameters; `r` lands on that report's shared page. Sharing remains opt-in through the existing Pro share toggle; reports are not public by default.
- **After:** (measure visits and report views by short-link content tag)

---

## D16 · 2026-12-12 · MCP can create no-login share links

- **Decision (Iris):** 「这个你搞一下」, answering: the share endpoint only accepted a web sign-in, not an MCP key, which broke the "recipient opens the report without signing in" DM flow.
- **Change:** new MCP tool `share_report(job_id, enabled?, lang?)`. It uses the same rules as the web Share button (owner only, report passed the 70-point bar, Pro/Team plan) through one shared function, so the two cannot drift.
- **After:** (fill in once agents use it)

## D15 · 2026-12-12 · /reports/ lists only current-engine reports

- **Decision (Iris):** asked "https://www.anyrival.com/reports/ 这里的报告都是用新引擎跑的么"; on the plan to drop old reports from the list, mark them as old, and rerun Cursor/Linear/Vercel with the new engine after a cost check, "可以的".
- **Data:** all 60 gallery rows were old-engine reports (2026-10-31 to 2026-12-07) with no evidence IDs and no red-line check; v2 reports are saved `is_public=False`, so none could appear. A v2 full plan costs about $3.3 (data $1.3, model $2.0).
- **Change:** the gallery, its SSR cards, ItemList schema and `/api/public-reports` read `modules/featured_reports.py`, a hand-picked list of shared v2 reports (Lovable vs Bolt for now). Old `/report/{id}` pages stay online and in the sitemap, with a notice that an earlier engine made them and a link to a current plan.
- **After:** reruns passed on 2026-12-12: Linear vs Atlassian (incl. Jira) 78 (gp-c9215d1b9c) and Vercel vs Netlify 76 (gp-c087d1ce47), both zero redlines; Cursor failed twice, so no new Cursor page was published.

## D14 · 2026-12-12 · Preview reminder email and one AnyRival email look

- **Decision (Iris):** on timing, "不是应该预览生成后没离开打开，就发吗🤔 比如30分钟"; sender "发件人名用「Iris at AnyRival」：可以"; replies "统一用 iris.wei@gingiris.com"; on QQ "(AD)", "中文版发给QQ邮箱的，为啥要加AD"; on looks, "后续所有邮件都用咱们的品牌方案优化一下吧" and "优先确保打开率 在打开率保证的前提下让邮件更美观"; on links, "你调研一下 加哪些好使 因为我感觉一定要能提供价值"; final draft "没啥问题".
- **Data:** about 5 people a month reach the paywall, so 2–3 reminders a week and no A/B test. Apple Mail Privacy Protection inflates opens, so opens are not a metric. One main button beats three or more (median CTR +62%, Newsletrix Q1 2026); many links push mail toward Promotions (MailTester 2026).
- **Change:** `modules/email_brand.py` is the shared look (green rule, text wordmark, one bordered card, black button, no images, no web fonts, plain-text part) and sender `Iris at AnyRival <notify@mail.anyrival.com>`, Reply-To iris.wei@gingiris.com. Growth Audit ready, Autopilot weekly and Autopilot no-credit emails use it; the partner and ops alerts move to mail.anyrival.com. `modules/preview_reminder.py` checks every 5 minutes and emails a registered user about 30 minutes after a growth-plan preview if it is still locked: at most one per preview and one per user per 7 days; skipped after unlock, refund, opt-out, or when the user already owns that full plan; no countdown, discount or "(AD)". Links: open the preview (`src=preview_reminder`), the Lovable vs Bolt sample, a P.S. partner link, unsubscribe (GET and one-click POST). Resend open and click tracking stay off; events are `preview_reminder_sent`, `email_link_clicked`, `email_unsubscribed`. It stays off until `PREVIEW_REMINDER_SINCE` and `EMAIL_POSTAL_ADDRESS` are set.
- **After:** (clicks, unlocks, payments, unsubscribes and complaints four weeks after launch)

## D13 · 2026-12-12 · Credit top-ups first; subscriptions cancel at period end

- **Decision (Iris):** "我估计咱们大部分用户应该都会直接充值credit 我建议可以把充值credit这个部分强调一下", then "可以的" to: top-ups first on pricing, top-up as the main paywall action, and the industry cancellation rule.
- **Data:** PostHog, last 30 days: 12 paywall views by 5 people, 1 checkout started, 0 purchases. Ahrefs, Semrush, Similarweb and SpyFu all let users cancel anytime; the plan runs to the end of the paid period and the current period is not refunded (SpyFu refunds within 30 days, Semrush within 7 days of first purchase).
- **Change:** The pricing hero shows the four top-up packs ("Buy credits, no subscription", never expire); subscriptions move below as "Use it every month? Subscribe and save". The locked-preview paywall links to top-ups. The account page shows the renewal date and a Cancel subscription button that calls Clink `POST /subscription/{id}/cancel` with `cancelImmediately: false`; the subscription ID is now recorded on each subscription credit grant. FAQ: cancel anytime, plan stays active to period end, current period not refunded, bought credits never expire.
- **After:** (paywall → checkout rate and top-up vs subscription share four weeks after release)

---

## D12 · 2026-12-12 · Rename Analook to AnyRival (www.anyrival.com)

- **Decision (Iris):** "确定改名", then "改名叫 AnyRival了".
- **Data:** In English the old name reads as "anal + look" or "pro-ana". Branded Google clicks since April: 172, of which 167 came from brand searches, so little search equity is at risk. USPTO search for ANYRIVAL / ANY RIVAL: 0 results; Google "anyrival": 0 results; GitHub, npm and PyPI names free (checked 2026-12-12). anyrival.com is registered in the Vercel team gingiris-projects with auto-renewal, expiring 2027-12-11.
- **Change:** Visible name, canonical, hreflang, sitemap, og:url and JSON-LD URLs move to AnyRival and https://www.anyrival.com. Title: "AnyRival — Similarweb Alternative for Competitor Research"; the one-liner is unchanged. For 12 months the footer, contact page and llms.txt say "AnyRival (formerly Analook)" / "AnyRival（原 Analook）", and Organization and SoftwareApplication JSON-LD carry `"alternateName": "Analook"`. Page GET/HEAD requests on analook.com and www.analook.com (and the anyrival.com apex) get one 301 to the same path and query on www.anyrival.com; `/api/*` (including the Polar and Clink webhooks), `/mcp`, and the auth return (`?code=`) are not redirected. Kept for now: `auth.analook.com` (one Supabase custom domain per project), `mail.analook.com` until Resend verifies mail.anyrival.com, browser storage keys, internal identifiers, the PostHog `site` property, and the MCP registry ID `io.github.Gingiris-1031/analook`.
- **Sign-in handoff:** browser storage is per domain, so a session saved on www.analook.com is not visible on www.anyrival.com. Iris chose "要，做一个登录交接，放进 #73": until 2027-12-12, the first time a signed-out visitor on anyrival.com opens sign-in, the browser goes once through `www.analook.com/auth-handoff.html`, which sends the saved session in the URL fragment to `www.anyrival.com/auth-handoff.html`; that page loads no analytics, saves the session, drops the fragment and returns to the original page. With no saved session the sign-in box opens as usual.
- **After:** (GSC change of address, indexed URLs on the new domain and branded clicks four weeks after the switch)

---

## D11 · 2026-12-12 · Homepage: "The Similarweb alternative that tells you what to do next"

- **Decision (Iris):** "执行文档见这个 一句话介绍也在里面；其他页面优化按照你之前的设计来", then "没啥问题了 推吧". On the launch video: "视频建议放，但不要直接挂在首页当自动播放的大视频。"
- **Data:** PostHog, last 14 days before the change: about 50 visitors on the English homepage scrolled 33% on average, Chinese homepage 15%. The hero card was the fictional "Orbit Notes" example. Serpstat (US): "similarweb alternative" 590/mo, KD 27; "similarweb alternatives" 390/mo; "cheap similarweb alternative" has almost no volume. Similarweb's pricing page (checked 2026-12-12) starts at $125/mo billed yearly, $129 monthly, so "1/7 the price" and "better" are not used.
- **Change:** EN and ZH homepages use the one-liner, title, meta description, eyebrow, subtitle and "Get the free verdict / 免费看结论" button from the SEO/GEO execution document. The hero shows the real Lovable vs Bolt verdict card (score 76, 0 redlines, 52 evidence items) linked to its shared report. Below it: Gingiris project logos labelled as projects the Gingiris team has worked with (not Analook customers), four product tabs, three steps, why it can be trusted, sample reports, MCP, pricing, FAQ (FAQPage JSON-LD matches the text) and a closing CTA. The v20 launch video (EN on `/`, `/compare/similarweb.html` and `/alternatives/similarweb.html`, ZH on `/zh/`) is a click-to-load poster with a transcript and VideoObject JSON-LD; the English VideoObject points at https://youtu.be/2evNWlLjgpo.
- **Review fixes (2026-12-12):** "1,000+ reports generated" is backed by the production `reports` table: 1,027 completed of 1,037 rows since 2026-04-27. Verdict-card timing, 5 production runs of the v2 preview (Lovable/Bolt, Linear/Asana, Notion/Coda, Cursor/Windsurf, Canva/Figma): 55.9, 56.3, 62.2, 59.3, 62.3 s, median 59.3 s. Iris: "那就写60秒吧", so the homepage, meta, FAQ, pricing and llms.txt say about 60 seconds. llms.txt now uses the Similarweb-alternative definition, Team 1,000 credits, top-ups from $15 and 10 data sources. SoftwareApplication JSON-LD lists Free $0, Pro $29/month and Team $99/month offers.
- **Performance (2026-12-12):** Tailwind is prebuilt into `static/css/tailwind.css` (`scripts/build_tailwind.sh`, rerun after adding Tailwind classes) instead of the Play CDN; English pages no longer load LXGW WenKai and Chinese pages load per-page subsets (`scripts/build_wenkai_subsets.py`, rerun after changing Chinese copy); text responses are gzipped and versioned static files are cached for a year.
- **After:** (compare homepage scroll depth and homepage → preview start a week after release)

---

## D10 · 2026-12-11 · Workspace entry: product tabs, free-verdict button, header balance, plan comparison

- **Decision (Iris):** approved the next-step order: "合并吧" after "合并后我接着做第 2 条" (tabs, "免费看结论" button, balance in the header, comparison table).
- **Data:** PostHog, 2026-12-04 to 12-11: about 65 visitors, 4 signups, 7 paywall views, 0 payments. New visitors saw "生成增长方案" next to "250 积分", although their first run is a free preview.
- **Change:** the workspace shows four tabs (growth plan, product audit, open-source diagnosis, weekly Autopilot). Visitors who are signed out, or signed in with a free preview left and under 250 credits, see "免费看结论 / See the free verdict" with a note that the verdict card and A0 come first and the full plan unlocks for $15. `/api/credits/balance` returns `free_preview_available`. Pages whose header has no sign-in widget show the balance next to the header button. The pricing page has a Free / Pro / Team comparison table.
- **After:** (compare workspace → preview start and paywall → payment rates a week after release)

---

## D9 · 2026-12-10 · $15 entry pack; one report on its own: Growth Audit $10, full plan $15

- **Decision (Iris):** "最小的充值包改成15美金吧；单份报告10美金能做吗" → "那就增长诊断10美金 完整报告15美金？" Margin floor: "利润率60%以上".
- **Data (estimates, to recheck with a week of per-report cost records):** Growth Audit $2–4 per run, full plan $4–6. Clink fee 3.9% + $0.30. Growth Audit at $10: ~63% margin at $3 cost, ~53% at $4. Full plan at $15: ~61% at $5 cost, ~67% at $4. $15 / 150 credits: ~67% at the costliest use.
- **Change:** top-up packs start at $15 / 150 credits (the $10 pack is retired; in-flight checkouts are still credited). `audit_once` ($10) grants the 110 credits of one Growth Audit and the page starts it after payment. `plan_unlock` ($15) is sold only against the buyer's own locked free preview, grants the 235 unlock credits once per preview, and the page unlocks it after payment.
- **Known trade-off:** 250 credits for a full plan list at $25, so the $15 unlock undercuts packs and Pro for that one report. Kept because it is limited to one preview per account.
- **After:** (recheck margins with a week of cost records)

---

## D8 · 2026-12-10 · Semrush database follows each site's country

- **Decision (Iris):** "按网站所在国家选 Semrush 数据库" / "这个感觉需要整体优化一下 这个问题还蛮要命的"
- **Data:** Every report read Semrush's US database. authenticpackaging.in: US 1 keyword / 0 traffic, IN 22 keywords / 24 traffic; mitracakra.digital, alamin-law.com and q-milk.com only have data in ID, SA and RU.
- **Change:** Each domain's overview is checked in 25 country databases plus its own ccTLD ($0.001 each) and the database with the most organic traffic, then keywords, is used for keywords and competitors. Data caps go up to cover the probes: quick scan $0.4 → $0.5, free preview $0.5 → $0.6. Reports made before the change are no longer served from the 30-day cache. The evidence names the database. If none has data, the gap says it is below Semrush's threshold, and quick-scan findings that call it "no search data" are dropped.
- **After:** (fill in after rerunning the five sites)

## D7 · 2026-12-10 · Sign-in runs on auth.analook.com

- **Decision (Iris):** "彻底： Supabase 升级 Pro（$25/月），再加自定义域名（$10/月），把登录域名换成 auth.analook.com" / "我去supabase那里付费吧"
- **Data:** Google's consent screen and security email named `miscpkgclgixmqjftscl.supabase.co` instead of Analook.
- **Change:** Supabase custom domain `auth.analook.com` activated; Google callback `https://auth.analook.com/auth/v1/callback` added (the old supabase.co callback stays). Every page now points Supabase at `auth.analook.com`; the browser keeps the old session key so nobody is signed out.
- **After:** (fill in after checking Google and code sign-in in both languages)

---

## D6 · 2026-12-10 · Email sign-in uses one-time codes; no passwords

- **Decision (Iris):** "我建议全部改成验证码登陆" / "密码根本记不住😂" / "Devin也是没有密码，直接验证码登陆，我觉得这样比较友好+安全"
- **Data:** a user who had signed up with Google tried to register the same email with a password, got a silent fake success, then "Invalid login credentials".
- **Change:** the sign-in modal asks for an email, sends a 6-digit code (valid 15 minutes) and signs in or creates the account; Google stays. Password sign-in and sign-up are removed from the UI. Supabase templates show only `{{ .Token }}`; the sign-in link is left out so mail scanners cannot use the code up.
- **After:** (fill in after a week of sign-up data)

---

## D5 · 2026-12-10 · Autopilot checks are paid in credits; Team gets 1,000 credits

- **Decision:** Iris, asked whether Pro makes money ("咱们pro能赚钱吗 我好怀疑"), picked "每次巡检扣 110 积分（推荐）", then: "Team版本赶紧优化一下 把利润率控制在60%以上"
- **Data:** AIsa spend reconstructed from daily usage and production jobs: full plan about $3–6, Growth Audit $2–3, quick scan up to $0.4 (data cap), free preview $0.39 measured. Credits sell at $0.083 (Pro) and $0.099 (Team) and cost about $0.02–0.027 each to serve. Clink charges 3.9% + $0.30 per payment. Autopilot audits were free to the user: 3 weekly products on Pro cost $26–39 a month against $29 of revenue, and Team allowed 30 products daily (over $2,000 a month). On 2026-12-10 there were 0 Autopilot subscriptions and 0 Team accounts.
- **Change:** every Autopilot check charges the Growth Audit price (110 credits) and is refunded if the audit fails or misses the quality bar; with too few credits the period is skipped (not counted as a failure) and the user gets an email. Team drops from 1,200 to 1,000 credits a month at $99, so the worst-case gross margin is about 68% (about 60% if an audit costs $4). Pro stays $29 / 350 credits (about 62% worst case). Each finished v2 job now stores its data spend and an estimated model spend beside the report, so these figures can be replaced with measured ones.
- **After:** after a week of stored costs, recompute the per-credit cost; if a Growth Audit costs more than $3, revisit Pro credits and the larger top-up packs.

## D4 · 2026-12-10 · Retire the legacy engine; AIsa is the only model and data provider

- **Decision:** Iris: "旧版本就可以删了"; "直接全部都是新的 旧版本不用保留"; on the migration: "开始做吧"
- **Data:** every new report (growth plan, Growth Audit, quick scan, OSS diagnosis; web and MCP) already ran on the v2 engine. The old engine was still reachable through Growth Autopilot (0 subscriptions on 2026-12-10), Q&A and translation on pre-v2 reports, and two debug endpoints. Those paths were the only users of DeepSeek, DataForSEO, SerpAPI, UnifAPI and OrcaRouter.
- **Change:** Autopilot now runs a v2 Growth Audit each period (not billed), diffs the 3 next actions and 3 things to avoid from its conclusion card, and writes the recap with the v2 LLM. Q&A on old reports is removed; old reports stay readable, shareable and downloadable, and only translations already saved can still be switched. About 9,000 lines of legacy code deleted; balance checks cover AIsa, OpenRouter, TinyFish, Resend, GitHub and Polar.
- **After:** DataForSEO, DeepSeek, SerpAPI, UnifAPI and OrcaRouter usage should stay at $0 after deploy; then their keys can be removed from Fly and the accounts left to lapse.

## D3 · 2026-12-10 · Free preview = verdict card + A0, the rest behind the paywall

- **Decision:** Iris: "现在30积分能看整体报告的10%吗 余下的让用户付费解锁"; "或者你可以出第一章节 + 关键结论，放在最开头，然后触发paywall引导付费"; on the plan: "可以 按照这个做吧 成本控制在1美金每个用户"
- **Data:** the old preview only ran the quick scan (3 findings, under $0.4) and wrote no report, so there was nothing to show beyond the first take. Two real preview runs on 2026-12-10 (Lovable × Bolt EN, Notion × Obsidian ZH): data $0.24, LLM about $0.14 (27K in / 3–4K out tokens, 3 calls), 82–95 s.
- **Change:** a growth plan started without enough credits (still 15 credits) now writes the verdict card and A0 decision summary from the evidence table, with no Similarweb and a $0.5 data cap. The page shows the card and A0 first, then the paywall; budget, owner, metric and stop rule of the 3 actions and the other 16 chapters stay locked. Unlock price unchanged (235 credits). One free preview per account; a failed, refunded preview does not count.
- **After:** compare paywall → checkout and preview → unlock rates against the week before the switch.

## D2 · 2026-12-09 · PostHog moves to Iris's own project

- **Decision:** Iris: "历史数据你全部保存一份 后续都改到新项目吧"
- **Data:** the old PostHog project (key `phc_syZTd93…`, set up in August) is
  not in any account Iris can log into, so nobody here can read its funnel.
- **Change:** browser and server now send to project 803308 in Iris's PostHog
  organization "Gingiris" (`static/js/posthog.js`, Fly `POSTHOG_API_KEY`).
- **After:** history before the switch stays in the old project until its owner
  invites iris.wei@gingiris.com or exports it. Funnels count from the switch.

## D2 · 2026-12-10 · One owner page per search query; real template download

- **Decision:** Iris, on adding Analook to the unified SEO/GEO plan: "analook.com新版本更新好了 seo/geo一起做吧 也纳入你的统一规划"; on the plan: "没啥问题 你直接推进"
- **Data:** GSC 2026-09-01..12-08: 17 of 18 clicks came from the brand query "analook"; non-brand pages sit at positions 40-90. Live Google top 100 on 2026-12-09: no Analook page for competitor analysis tools / template, competitive intelligence tools, competitive benchmarking or spyfu/crayon alternatives. Two pages each targeted "best competitor analysis tools" (/research and /blog) and "competitive intelligence tools" (/research market map and /blog list). The top 8 results for "competitor analysis template" are all downloadable templates; ours had no download.
- **Change:** /research/best-competitor-analysis-tools-2026 301 → /blog/best-competitor-analysis-tools-2026 (the blog page held the better positions; the research copy had no backlinks). The research market map now targets "competitive intelligence software"; the blog list keeps "competitive intelligence tools". The template article offers a blank 17-column CSV and its title targets "competitor analysis template".
- **After:** check on 2026-12-24 (GSC lag included): impressions and position for "competitor analysis template", "competitive intelligence software" and "best competitor analysis tools"; template downloads (`seo_cta_click` placement `template_download`).

## D1 · 2026-12-09 · Server-side funnel events and a written funnel

- **Decision:** Iris, after reading the web.cafe AI-driven operations guide: "可以"
- **Data:** Clink payments, Google signups and credit use never reached
  PostHog; a buyer who closed the checkout tab was lost from the funnel.
- **Change:** `purchase_completed`, `signup_completed`, `credits_charged`,
  `credits_refunded`, `subscription_canceled` sent by the server; funnel defined
  in `docs/funnel.md`.
- **After:** check in one week whether PostHog purchases match Clink orders,
  then pick the step with the largest drop as the first thing to test.
