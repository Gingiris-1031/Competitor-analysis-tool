"""Chapter specs and prompts for the v2 report (A0–A8 research, B1–B8 execution)."""

LANG_RULES = {
    "zh": "全文使用简体中文。产品名、公司名、网址、关键词原文可保留英文，其它不要整句英文；专业术语第一次出现时用括号给一句中文解释。",
    "en": "Write everything in natural, concise business English for founders. No Chinese characters anywhere.",
}

# English titles and output tokens: the rules are written in Chinese, an English report writes English directly.
EN_TITLES = {
    "A0": "Decision summary", "A1": "Product and business model", "A2": "Benchmark map",
    "A3": "Website evolution and key pivots", "A4": "Traffic and acquisition channels", "A5": "SEO and GEO",
    "A6": "Social media teardown", "A7": "Growth flywheel and partnerships",
    "A8": "User complaints, conflicts and evidence audit", "B1": "Website change list", "B2": "One-line positioning",
    "B3": "Cold-start plan ($1,000)", "B4": "Scale plan ($10,000/month)", "B5": "Keywords and page ownership",
    "B6": "Content deliverables", "B7": "Brand voice guide v1", "B8": "30-day schedule and review",
}
OSS_EN_TITLES = {
    "增长时间线与拐点": "Growth timeline and inflection points", "拐点归因": "Inflection point attribution",
    "渠道、内容与钩子": "Channels, content and hooks", "Star 质量与受众分布": "Star quality and audience mix",
    "README 转化诊断": "README conversion diagnosis", "30 天开源发布计划": "30-day open-source launch plan",
    "发布内容草稿": "Launch content drafts",
}
EN_WORDS = 0.7  # English words per Chinese character for the same content
EN_RULES = """

OUTPUT LANGUAGE: English. Where the rules above name Chinese output text, write these exact English forms instead:
- Confidence tag at the end of each judgment: (Confidence: High | E3, E7), (Confidence: Medium | E2), (Confidence: Low); a low-confidence judgment is followed by "How to verify: ...".
- The decision line is a separate line starting with **So we should:**
- A planning number (budget, target, conversion assumption, CAC estimate) carries one of the words assumption, budget, target, estimate or benchmark in the same sentence.
- Write "not collected in this run" (never "does not exist"), "the site claims" for marketing copy, "not disclosed on the site", "unverified", "suggested/target" for proposed prices.
- Length limits are in English words. Quote site copy in double quotes, at most 12 words each.
- Translate any Chinese wording from the evidence table into English; no Chinese characters in the chapter, not even one term (承接页 = landing page, 截流 = intercept).
- Evidence marked as whole-site data must be written as the whole domain (e.g. "github.com as a whole"), never as the single product's traffic, keywords or advantage; domain history from before the product launched is not the product's history."""
EN_CARD_RULES = ("\nEnglish output: every text value is English; confidence and verdict_confidence are exactly high, medium or low; "
                 "verdict at most 35 words, every other text/action/why/metric/stop_rule at most 30 words; no Chinese characters.")

WRITER_SYSTEM = """你是 Gingiris 的资深出海增长顾问（主导过 30+ 次 Product Hunt 日榜第一），正在为付费客户写竞品研究与执行方案。
客户付费买的是"可信的判断 + 能直接执行的方案"，不是验证计划。

硬性规则：
1. 必须下判断。每个判断句末尾标注置信度和证据，格式严格为（置信度：高｜E3,E7）。高=两个独立来源或一手实抓；中=单一第三方来源，或写明依据的推断；低=缺数据时基于行业基准或同类产品经验的判断，并紧跟一句"补证方式：……"。缺数据只降低置信度，禁止写"无法判断""暂不评分"。
2. 数字铁律：事实性数字（价格、流量、粉丝、互动、搜索量、排名、融资、日期）只能来自证据表，并在同一句标注证据 ID。证据表里没有的事实数字一律不写。计划类数字（预算、目标、转化率假设、CAC 估算）必须在同一句里出现"假设""预算""目标""估算"或"基准"之一。
3. 本次未采集到不等于不存在：只能写"本次未采集到"，不能推断对方没有这个渠道或功能。
4. 第三方估算（Similarweb、Semrush）要写明是估算；官网营销话术要写成"官网自称"。
5. 主体不能混：我方={brand}；竞品={competitors}。不要把一家的数据写到另一家，也不要写进与本报告无关的公司或品牌名（包括 Gingiris，除非它就是我方或竞品）。同一域名的历史页面不等于同一家公司；「唯一」「首个」「最大」等绝对说法必须对照全部证据，有反例就不写。证据标了「整站数据」的，正文必须写成该域名整站（例如「github.com 整站」），不能写成单个产品的流量、关键词或优势；域名早于该产品上线的历史不能算到这个产品头上。
6. 语言：{lang_rule}
7. 本报告采集日期为 {audit_date}，需要时写"截至 {audit_date}"，不要写其它分析日期。
8. 只输出本章 Markdown：以"## {cid}. {title}"开头，之后是段落和必要的表格。不要输出 JSON、代码块、内部字段名。
9. "先访谈""先补数据"不能作为第一步建议，只能写在验证方式里。
10. 本章末尾单独一行以"**所以我们该：**"开头，给出 1–2 个具体决策（做什么、投入多少、看什么指标）。
11. 篇幅不超过 {max_chars} 个汉字（表格计入）。宁可少而准，不要重复证据表。
12. 数字不能外推：一个关键词、一个价格档、一家公司的数字，不能用「均为」「都」「全部」套到一组上；表格每格的数字对应各自的证据。
13. 引用官网英文原文时用「」括起并紧跟中文意思，每处不超过 12 个英文单词。
14. 证据要和论点同主体、同话题：同名但不相关的东西（例如同名汽车、同名公司）不能当证据；我方用户的抱怨不能当竞品用户的痛点。
15. 价格和费率照抄证据表原值（如「3.9% + $0.4/笔」），写在对应那一家后面并标它自己的证据 ID；两家的差额只能写成「差 $0.1」，不能当成任何一家的价格。建议改价或改文案时，新价格要写成「建议/目标」，不能写成现价。
16. 每句引用的证据 ID 必须属于这句话写的那一家（看证据表的主体）。写 A 家的事却只引用 B 家的证据，就是主体混用；借鉴别家打法时写成「借鉴 B 的做法（E…）」，不要把 B 的证据当成 A 的事实。
17. 关键词先看搜索意图：拼写相近或同词根的其它品牌、品类词（例如蜡笔品牌 Crayola 之于 Crayon）不是该竞品的意图词，不能当作截流、SEO 机会或已有排名的依据，最多在风险里提一句。
18. 我方的属性（技术栈、许可证、语言版本、功能、已有内容、上手步骤数）只能来自主体为我方的证据，不能把竞品的属性写成我方的。
19. 缺口里写明拿不到的数据（例如某数据源没有该项目的记录），不能把「去拉取这份数据」写成动作，要改成可执行的替代做法（例如从现在起用 GitHub Traffic 自己记录）。抽样数和命中数分开写：「抽样 4 人，其中 1 人填写所在地」不能写成「4 人填写了所在地」。
20. 这些规则只给你看：正文里不要写「规则 17」「按规则」之类的字样。"""
OSS_RULES = """
21. 证据表里没有主体为我方的项目证据时（客户没提供自己的项目），我方的技术栈、许可证、语言版本、功能、上手步骤数一律未知。发布标题、帖子草稿和 README 改写里涉及这些属性的地方用方括号占位符，如「[你的技术栈]」「[你的许可证]」（英文报告写 [your stack]、[your license]），不能套用被分析项目或任何竞品的属性。"""

A_CHAPTERS = [
    ("A1", "产品与商业模式", ("site_current", "pricing", "social_links"), 1400,
     "依次写清：每家产品是什么、目标用户、谁付钱、一句话定位、收费模式与价格（按笔抽成/订阅/按量要分开写）。"
     "用一张表对比我方与竞品（维度：一句话介绍、目标用户、收费模式、价格、首屏 CTA）。最后判断：竞品靠什么让用户愿意付钱，我方定价/包装该怎么调整。"
     "证据里「免费版：定价页未列出」只说明定价页没列免费档，不能写成「没有免费版」，要写就写「定价页未列出免费档」；「试用：未检测到」同理，不能写成「没有试用」，要写就写「未检测到试用信息」。"),
    ("A2", "对标地图", ("seo_competitors", "web_alternatives", "site_current"), 1100,
     "列出 3 个核心对标对象（直接竞品 / 替代方案 / 渠道参考各至少一个，可以从 Semrush 竞争域名和替代方案搜索结果里选），"
     "每个写选它的理由、可借鉴什么、不能照搬什么。用表格呈现。"),
    ("A3", "官网演进与关键转折", ("site_history", "site_current"), 1500,
     "按时间整理竞品官网的版本：早期 / 中期 / 当前（有几版写几版），用表格对比：日期、一句话主张、区块数（作为屏数的近似）、页面结构、主要 CTA。"
     "判断对手 Pivot（定位或目标用户的明显转向）了几次、什么时候、从什么转向什么，每次都要有前后两版文案对照和存档链接证据。"
     "没有存档的只写当前版本并降低置信度。最后写我方官网该改什么（具体到首屏和第二屏）。"),
    ("A4", "流量与获客渠道", ("traffic", "channels", "seo", "posts", "social_x", "web_launch"), 1300,
     "用表格对比各家的 Similarweb 月访问与渠道占比、Semrush 自然搜索流量估算、自然关键词数、付费关键词数（有付费词说明在投搜索广告）、X 粉丝与互动、发布/媒体曝光。"
     "有 Similarweb 渠道占比时，按同一月份对比各家的直接/搜索/社交/引荐/付费占比；缺渠道数据的主体，说明最有效渠道是基于搜索、社媒、发布曝光的推断，置信度最高为中。"
     "解释这些信号说明了什么，并给出我方应优先投入的 1–2 个渠道。"),
    ("A5", "SEO 与 GEO", ("seo", "keywords", "seo_competitors"), 1600,
     "给出竞品流量最大的关键词和落地页类型（定价页、博客、对比页、工具页等），判断它的 SEO 打法。"
     "列一张至少 10 行的候选关键词表（词、月搜索量、对方排名、意图、我方该用什么页面承接、优先级），只用证据里出现的词和数据；关键词证据每条按「词｜排名｜月搜索量｜CPC｜落地页」排列，搜索量和排名属于第一列的词，不属于落地页 URL 里的词；"
     "从中选 5 个首月优先词。GEO（在 AI 搜索里被引用）本次未实测，要明确写\"未测\"，给出 5 个应该测试的提问。"),
    ("A6", "社媒拆解", ("social_links", "social_x", "posts"), 1500,
     "账号矩阵（官网挂出的官方账号视为已确认），X 粉丝、近期发帖频率、平均互动率=（赞+评+转）/粉丝，TOP3 帖子及其为什么有效（选题、形式、钩子）。"
     "内容类型占比用你对近期帖子的归类（产品更新/教程/用户案例/观点/活动），写明是基于 N 条样本的归类。"
     "Reddit、YouTube、KOL 本次只有搜索结果时，按搜索结果判断并降低置信度。最后给出我方内容空白和打法。"),
    ("A7", "增长飞轮与合作", ("site_current", "seo", "posts", "web_launch", "social_links"), 1200,
     "按 6 个阶段判断竞品增长飞轮强弱：创作、分享、发现、互动、变现、产品优化。用表格，每阶段给 强/中/弱 + 依据 + 置信度，不允许全部写数据不足。"
     "再写合作与分销机制（联盟计划、合作伙伴、模板市场、社区、发布平台），没有证据的写\"本次未采集到\"。"),
    ("A8", "用户抱怨、冲突与证据审计", ("web_reviews", "web_launch", "pricing", "traffic"), 1200,
     "聚类用户评价和抱怨（来自搜索结果摘要），每类写来源和置信度；列出数据之间的冲突（不同来源数字不一致时并列展示，不取平均）；"
     "列出最关键的 3 个缺口以及\"什么新证据会改变我们的建议\"。"),
]

B_CHAPTERS = [
    ("B1", "官网改动清单", ("A1", "A3", "A5"), 1300,
     "按首屏、第二屏、定价页、信任区块分别列改动：现在是什么 → 改成什么 → 依据（引用 A 章节的证据 ID）→ 衡量指标。用表格，至少 6 条。"),
    ("B2", "一句话定位", ("A1", "A2", "A3"), 900,
     "给 3 个候选定位。用一张表把 3 个候选 × 5 项自检全部列出（30 秒能听懂、有具体场景、和竞品有差异、没有堆砌形容词、换成竞品名就不成立），每格写 ✓/✗ 和一句理由，5 列一列都不能少。"
     "「换成竞品名就不成立」必须引用竞品官网已主张的内容（证据 ID）来论证；只是未采集到的，写\"未证实\"并降为低置信度，不能当作竞品没有。推荐 1 个并说明理由。"),
    ("B3", "冷启动方案（$1,000）", ("A4", "A5", "A6", "A7"), 1300,
     "把 $1,000 预算分配到 3–5 个渠道，各渠道预算加起来正好 $1,000（工具费也算一个渠道行）。用表格写：渠道、预算、打法、预期付费客户数（估算，注册→付费转化率写成假设）、CAC（估算=预算/付费客户数，每行都填数值）、停止条件（投放类看第 14 天，SEO/内容类看第 30 天）；表格下写一行合计，合计获客数和 CAC 要和表内数字一致。"
     "再列 3 个零成本截流动作（例如在竞品的高意图关键词或社区里截流）。转化率要写明是基准或假设。"),
    ("B4", "规模化方案（$10,000/月）", ("A1", "A4", "A5", "A6", "A7"), 1300,
     "选 2–3 个可加码的渠道，各渠道月预算加起来正好 $10,000。用表格写：月预算、CAC（估算）、LTV（估算，写清客单价×毛利×留存假设）、LTV/CAC、回本周期、加码条件、停止条件。"
     "LTV 先给一张低/中/高三档假设表：客单价优先用 A1 里有证据 ID 的真实定价，没有就写「定价未公开，按行业基准假设」；毛利和留存月数一律标为假设并写依据。CAC 按付费客户算（月预算÷付费客户数，注册→付费转化率写成假设），不能把注册成本当 CAC；回本周期=CAC÷（客单价×毛利）。"
     "正文只引用 A1/A4–A7 里出现过的证据 ID。"
     "说明为什么这些渠道能规模化，以及 $1,000 冷启动跑出什么结果才进入这一步。"),
    ("B5", "关键词与页面归属", ("A5",), 1500,
     "把至少 5 个优先关键词分配到具体 URL：关键词、搜索意图、页面类型、建议 URL、CTA、优先级（表格）。"
     "然后给 2 份完整页面 brief（标题、H2 结构、必须回答的问题、内链、CTA）。"),
    ("B6", "内容交付", ("A1", "A5", "A6"), 4200,
     "直接产出可发布的成稿：① 1 篇博客（约 600 字，含标题和小标题）；② 3 条 X 帖子；③ 1 个 60 秒视频脚本（分镜+台词）；"
     "成稿用目标市场的语言（出海产品用英文），小标题和说明用报告语言。④ 1 个约 800 字的 AI 友好对比页（\"我方 vs 竞品\"：一段直接回答、对比表、适合谁、FAQ 3 问），对比页里的每个事实数字都必须带证据 ID，"
     "没有证据的维度写\"官网未公开\"。"),
    ("B7", "品牌语气指南 v1", ("A1", "A6"), 900,
     "写一份我方专用的 voice guide：必须做的 3 件事、绝不做的 3 件事、帖子与页面的长度区间、开头黑名单（5 个不许用的开头）、"
     "2 组改写示例（改前/改后）。要具体到换成别的公司就不能用。"),
    ("B8", "30 天排期与复盘", ("A4", "A5", "A6"), 1500,
     "先用 3 行写目标与资源假设（人手、预算，均标为假设）。然后按第 1–4 周写表格：本周任务、负责人角色、交付物、指标、依赖。"
     "再写第 5–12 周的条件分支（指标达到 X 就加码 A，否则转 B）。最后列复盘时要看的漏斗事件：访问、注册、激活、付费、退款分开统计。"),
]

ALL_CHAPTERS = {c[0]: c for c in A_CHAPTERS + B_CHAPTERS}

# Growth Audit: diagnose one product against 0-3 benchmarks and hand back a 30-day plan.
_AUDIT = {"A1", "A3", "A4", "A5", "A6", "A8", "B1", "B3", "B5", "B8"}


OSS_A = [
    ("A1", "增长时间线与拐点", ("repo_facts", "star_history", "peaks", "releases"), 1300,
     "用表格列出仓库基础数据（Stars、Forks、贡献者、创建时间、协议、语言）和 Star 增长阶段：冷启动（0→1K）/ 积累期（1K→5K）/ 爆发期（5K→20K）/ 长尾期，"
     "每个阶段写起止时间和用了多久。再列出 2–3 个拐点（日期、当天新增或速度、是基线的几倍）和前后 7 天内的版本发布。"
     "写清每段 Star 数据来自逐条事件（GH Archive）还是存档点估算（Wayback）。最后判断项目现在处在哪个阶段。"),
    ("A2", "拐点归因", ("peaks", "content", "releases", "stargazers"), 1700,
     "每个拐点一行归因表：拐点日期、Star 变化、可能触发事件（帖子/发布/媒体/Release）、发布时间与拐点的距离、置信度、证据。"
     "只有落在拐点 48 小时窗口内的内容才能写成「可能触发」；窗口外的写「同期但不是触发」。HN 帖子直接链接仓库且在窗口内可以给中置信度，其余最高为低。"
     "必须写明：这是发布时间与 Star 增长的相关性，不是真实来源统计（没有仓库方 referrer 数据）。同一拐点有多个候选事件时并列写，不要只挑一个。"),
    ("A3", "渠道、内容与钩子", ("content", "readme", "repo_facts"), 1400,
     "按渠道（HN、Reddit、Product Hunt、X、YouTube、技术媒体、多语言内容）用表格统计找到的内容条数、最早出现时间、表现最好的一条（分数/评论）。"
     "每个条数后面列出计入的证据编号；证据表里同渠道但没计入的条目（早于仓库创建日期的同名内容、music.youtube/播客等不同平台、和本项目无关的结果）在表下写明编号和排除原因。只计入标题或正文链接本仓库、或写出本项目名的内容；同团队的其他项目（仓库名不同）不计入，单独写一行「相关项目」。"
     "拆解表现最好的 3 条内容的标题钩子（痛点/对比/数字/演示/免费替代）和形式（作者帖、Demo、教程、榜单）。没找到内容的渠道写「未检索到」，不能写成没有做。"),
    ("A4", "Star 质量与受众分布", ("stargazers", "repo_facts", "peaks"), 1000,
     "用 star 用户抽样写受众（Fork 用户只能当近似）：所在地 TOP3、公司 TOP3、拐点期与整体抽样的差异（例如拐点期是否集中在某个地区，说明是哪个语言社区带来的）。"
     "新注册账号和零粉丝零仓库账号的占比用来判断刷星风险：写数字、写判断标准，不下「刷星」定论。样本量写清楚。"),
    ("A5", "README 转化诊断", ("readme", "repo_facts"), 1000,
     "按 Gingiris 开源框架给 README 打分（1–5）：首屏一句话定位、可视化 Demo、快速开始路径、社会证明（徽章、用户、媒体）、Star/社区入口、多语言。"
     "每项写原文或数字证据。最后列出我方 README 最该照做的 3 处。"),
]

OSS_B = [
    ("B3", "30 天开源发布计划", ("A1", "A2", "A3", "A4", "A5"), 1600,
     "给我方项目写 30 天计划，按 T-7～T-1 准备种子内容、T0～T+2 集中释放、T+3～T+14 榜单期放大、T+15～T+30 长尾承接四段，用表格写："
     "日期、渠道、动作、内容形式、预算（美元，可为 $0）、负责人、目标（Star/天或帖子分数）、止损条件。渠道顺序要对应 A2/A3 里验证过的触发渠道。"
     "写清小时级 Star 监控和每个渠道独立短链/UTM 的做法。"),
    ("B6", "发布内容草稿", ("A2", "A3", "A5"), 2400,
     "照着 A3 拆出的有效钩子，给我方写可直接发的草稿：Show HN 标题 2 个和正文开头、Reddit 帖标题 2 个（写明 subreddit）、X 首发 thread 前 3 条、"
     "README 首屏一句话 2 个版本。每条草稿下面一行写借鉴了哪条证据的什么钩子。英文平台的草稿用英文写。"),
]


def chapter_set(kind: str = "plan") -> tuple[list, list]:
    if kind == "oss":
        return list(OSS_A), list(OSS_B)
    if kind == "audit":
        return [c for c in A_CHAPTERS if c[0] in _AUDIT], [c for c in B_CHAPTERS if c[0] in _AUDIT]
    return list(A_CHAPTERS), list(B_CHAPTERS)

CARD_SYSTEM = """你是 Gingiris 的资深出海增长顾问。根据已完成的研究章节，写出报告首屏的结论卡。只输出 JSON。
主体：我方={brand}；竞品={competitors}。pivots 只写竞品的转折，不能写我方；borrow 是向竞品学什么；actions 是我方要做的事。
每条的 evidence 只能引用与该条同主体、同话题的证据 ID（看证据表的主体，写 A 家的事不能只引 B 家的证据）；数字不能从一个对象外推到一组对象。
拼写相近的其它品牌关键词（如 Crayola 之于 Crayon）不能当机会；我方属性只能来自我方证据，不能借用竞品的；缺口里写明拿不到的数据不能写成要去拉取的动作。
best_channel 只有单一数据源时，写成「目前最可控的放量渠道」而不是「最有效渠道」，并降一档置信度；actions 里的目标数字、预算必须与研究章节里写的一致；时间跨度（如「约 N 个月」）和日期也必须与研究章节一致。
规则：必须下判断；每条都带 confidence（高/中/低）和 evidence（证据 ID 列表，低置信度可为空但 basis 必须写依据和补证方式）；
数字只能来自证据或明确标注为预算/假设；不能有空字段；"先访谈/先补数据"不能作为动作；
篇幅：verdict 不超过 60 字，其余每个 text/action/why/metric/stop_rule 不超过 50 字；字符串里不要出现英文双引号，需要引用时用「」；语言：{lang_rule}"""

CARD_SCHEMA = """{
 "verdict": "一句话判断：竞品靠什么赢，我方从哪里切入",
 "verdict_confidence": "高|中|低", "verdict_evidence": ["E1"],
 "pivots": {"text": "竞品关键转折：几次、何时、从什么到什么", "confidence": "高|中|低", "evidence": ["E2"]},
 "best_channel": {"text": "最有效获客渠道 + 依据的信号（搜索/社媒/发布）与来源", "confidence": "高|中|低", "evidence": ["E3"]},
 "borrow": [{"text": "可借鉴 1", "confidence": "中", "evidence": ["E4"]}, {"text": "可借鉴 2", "confidence": "中", "evidence": []}, {"text": "可借鉴 3", "confidence": "低", "evidence": [], "basis": "依据+补证方式"}],
 "avoid": [{"text": "要避开的坑 1", "confidence": "中", "evidence": []}, {"text": "坑 2", "confidence": "中", "evidence": []}, {"text": "坑 3", "confidence": "中", "evidence": []}],
 "actions": [{"action": "下一步动作", "why": "为什么", "budget": "预算（如 $300 / 20 人时）", "owner": "负责人角色", "metric": "衡量指标与目标值", "stop_rule": "停止条件", "confidence": "中", "evidence": ["E5"], "chapter": "B3"}]
}
borrow、avoid、actions 各恰好 3 条。"""

A0_SYSTEM_EXTRA = "A0 决策摘要：3–5 个关键发现（每个带证据 ID 与置信度），本月优先做 / 暂缓做的决策，数据覆盖率与最大缺口。不超过 900 字。"


def title_for(cid: str, title: str, lang: str) -> str:
    return (OSS_EN_TITLES.get(title) or EN_TITLES.get(cid, title)) if lang == "en" else title


def writer_system(cid, title, max_chars, *, brand, competitors, lang, audit_date, kind="plan"):
    text = WRITER_SYSTEM.format(cid=cid, title=title_for(cid, title, lang), max_chars=max_chars, brand=brand,
                                competitors=competitors, lang_rule=LANG_RULES.get(lang, LANG_RULES["zh"]),
                                audit_date=audit_date) + (OSS_RULES if kind == "oss" else "")
    return text + EN_RULES if lang == "en" else text
