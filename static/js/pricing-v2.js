// Swaps the plan cards for credit-based plans once ANALOOK_CREDIT_PRICING=v2 is live.
(function () {
  var zh = (document.documentElement.lang || '').toLowerCase().indexOf('zh') === 0;
  function t(en, cn) { return zh ? cn : en; }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
  function num(n) { return Number(n).toLocaleString('en-US'); }
  var TASKS = [
    ['quick_scan', '60-second verdict card', '60 秒结论卡', 'One-line call, 3 actions, confidence', '一句话判断 + 3 个动作 + 置信度'],
    ['analyze_competitor', 'Competitor deep report', '竞品深度报告', 'Traffic, keywords, pricing, positioning', '流量、关键词、定价、定位'],
    ['run_growth_audit', 'Product Growth Audit', '产品增长诊断', 'Your product vs. the market', '你的产品对比市场'],
    ['diagnose_oss_repo', 'Open-source diagnosis', '开源项目诊断', 'Stars, community, launch plan', '星标、社区、发布计划'],
    ['run_growth_plan', 'Complete growth plan', '完整增长方案', 'Research + execution, budget and owners', '研究 + 执行，含预算和负责人']
  ];
  function head(eyebrow, title, sub, dark) {
    return '<p class="pv2-eyebrow">' + eyebrow + '</p><h2 class="pv2-h2' + (dark ? ' pv2-on-dark' : '') + '">' + title + '</h2>' +
      (sub ? '<p class="pv2-sub">' + sub + '</p>' : '');
  }
  function plan(i, name, tagline, items, price, unit, note, cta, action, featured) {
    var btn = action
      ? '<button onclick="checkout(\'' + action + '\')" class="pv2-btn' + (featured ? ' pv2-btn-dark' : '') + '">' + cta + ' ↗</button>'
      : '<a href="' + (zh ? '/zh/' : '/') + '" class="pv2-btn">' + cta + ' ↗</a>';
    return '<article class="pv2-card' + (featured ? ' pv2-featured' : '') + '">' +
      '<div class="pv2-card-top"><span class="pv2-idx">0' + i + '</span>' + (featured ? '<span class="pv2-tag">' + t('For monthly use', '每月常用选它') + '</span>' : '') + '</div>' +
      '<h3 class="pv2-name">' + name + '</h3><p class="pv2-tagline">' + tagline + '</p>' +
      '<ul class="pv2-list">' + items.map(function (x) { return '<li>' + x + '</li>'; }).join('') + '</ul>' +
      '<div class="pv2-price"><span class="pv2-amount">' + price + '</span><span class="pv2-unit">' + unit + '</span></div>' +
      '<p class="pv2-note">' + note + '</p>' + btn + '</article>';
  }
  function render(cat) {
    var main = document.querySelector('main');
    if (!main) return;
    var pro = cat.subscriptions.pro, team = cat.subscriptions.team, free = cat.free_credits || 30;
    var perUsd = function (p) { return p.credits / p.usd; };
    var base = perUsd(cat.topup_packs[0]);
    var packs = cat.topup_packs.map(function (p, i) {
      var bonus = Math.round((perUsd(p) / base - 1) * 100);
      return '<article class="pv2-card pv2-pack"><div class="pv2-card-top"><span class="pv2-idx">0' + (i + 1) + '</span>' +
        (bonus > 0 ? '<span class="pv2-tag pv2-tag-blue">+' + bonus + '% ' + t('bonus', '赠送') + '</span>' : '') + '</div>' +
        '<div class="pv2-price"><span class="pv2-amount">$' + p.usd + '</span></div>' +
        '<p class="pv2-note">' + num(p.credits) + ' credits</p>' +
        '<button onclick="checkout(\'topup_' + p.usd + '\')" class="pv2-btn pv2-btn-dark">' + t('Buy credits', '购买积分') + ' ↗</button></article>';
    }).join('');
    var topupBlock =
      '<div class="pv2-topup" id="topup">' +
      head(t('Pay as you go', '按需充值'), t('Buy credits, no subscription', '直接买积分，不用订阅'),
        t('Credits never expire and stack with any plan.', '积分永不过期，可以和订阅叠加使用。'), false) +
      '<div class="pv2-grid4">' + packs + '</div>' +
      (cat.one_off && cat.one_off.audit_once && cat.one_off.plan_unlock
        ? '<p class="pv2-sub">' + t('Just one report? A Growth Audit is $' + cat.one_off.audit_once.usd + ' on its own, and a full growth plan unlocks from its free preview for $' + cat.one_off.plan_unlock.usd + '.',
            '只要一份报告？增长诊断单买 $' + cat.one_off.audit_once.usd + '；完整增长方案看完免费预览后，$' + cat.one_off.plan_unlock.usd + ' 单独解锁。') + '</p>'
        : '') +
      '</div>';
    var hero =
      '<section class="pv2-band pv2-green"><div class="pv2-wrap">' +
      '<p class="pv2-eyebrow">' + t('Pricing', '定价') + '</p>' +
      '<h1 class="pv2-h1">' + t('Pay for verdicts you can act on', '为能直接执行的判断付费') + '</h1>' +
      '<p class="pv2-sub">' + t('Buy credits when you need them: from $15, no subscription, and they never expire. The web app and the cloud MCP/API share one balance, and failed jobs are refunded.',
        '需要时再买积分：$15 起，不用订阅，永不过期。网页和云端 MCP/API 共用一个余额，任务失败自动退回。') + '</p>' +
      '<div class="pv2-stats">' +
      '<div><span class="pv2-big">30s</span><b>' + t('First verdict', '首个结论') + '</b><small>' + t('free verdict card', '免费结论卡') + '</small></div>' +
      '<div><span class="pv2-big">1</span><b>' + t('Balance', '个余额') + '</b><small>' + t('web + MCP/API', '网页 + MCP/API') + '</small></div>' +
      '<div><span class="pv2-big">0</span><b>' + t('Paid failures', '失败扣费') + '</b><small>' + t('auto refund', '自动退款') + '</small></div>' +
      '</div>' + topupBlock + '</div></section>';
    var plans =
      '<section class="pv2-band" id="plans"><div class="pv2-wrap">' +
      head(t('Subscriptions', '订阅'), t('Use it every month? Subscribe and save', '每月都用？订阅更划算'),
        t('Cancel anytime from your account page. Your plan stays active until the end of the period you paid for, then stops renewing.',
          '随时在账户页取消，已付费的本期照常用到期末，之后不再续费。'), false) +
      '<div class="pv2-grid3">' +
      plan(1, 'Free', t('Try it on your own product', '先拿自己的产品试一下'),
        [free + ' ' + t('credits at sign-up', '积分注册即送'), t('Two 60-second verdict cards', '可看 2 张 60 秒结论卡'), t('Source, date and confidence on every claim', '每条结论带来源、日期和置信度')],
        '$0', '', t('No card required', '无需绑卡'), t('Start free', '免费开始'), null, false) +
      plan(2, 'Pro', t('For founders and growth leads', '适合创始人和增长负责人'),
        [num(pro.credits_per_month) + ' ' + t('credits every month', '积分 / 月'), t('Web and MCP/API share one balance', '网页和 MCP/API 共用余额'), t('Unused credits roll over while subscribed', '订阅期间未用完自动结转'), t('Failed jobs refunded automatically', '任务失败自动退回')],
        '$' + pro.usd_per_month, t('/month', '/月'), t('About one complete growth plan plus scans', '约 1 份完整增长方案 + 若干次扫描'), t('Subscribe', '订阅 Pro'), 'pro', true) +
      plan(3, 'Team', t('For agencies and VC teams', '适合代理机构和投资团队'),
        [num(team.credits_per_month) + ' ' + t('credits every month', '积分 / 月'), (team.seats || 5) + ' ' + t('seats, one shared balance', '个席位，共用余额'), t('MCP keys with monthly budgets', 'MCP 密钥可设月预算'), t('Priority support', '优先支持')],
        '$' + team.usd_per_month, t('/month', '/月'), t('Best value per credit', '单个 credit 最划算'), t('Subscribe', '订阅 Team'), 'team', false) +
      '</div></div></section>';
    var tasks = TASKS.filter(function (r) { return cat.tasks[r[0]]; }).map(function (r) {
      var c = cat.tasks[r[0]].credits;
      return '<div class="pv2-task"><span class="pv2-big pv2-accent">' + esc(c) + '</span><b>' + t(r[1], r[2]) + '</b><small>' + t(r[3], r[4]) + '</small>' +
        '<em>≈ $' + String(+(c / base).toFixed(1)) + '</em></div>';
    }).join('');
    var costs =
      '<section class="pv2-band pv2-black"><div class="pv2-wrap">' +
      head(t('Credits per job', '每项任务消耗'), t('What each job costs', '每份报告多少积分'),
        t('Prices are per job, with one competitor included. Traffic-source data costs 25 credits per extra domain.', '按单次任务计价，含 1 个竞品；额外域名的流量来源数据每个 25 积分。'), true) +
      '<div class="pv2-tasks">' + tasks + '</div></div></section>';
    var credit = function (k) { return cat.tasks[k] ? cat.tasks[k].credits : null; };
    var oneOff = cat.one_off || {};
    var Y = '✓', N = '—';
    var rows = [
      [t('Credits', '积分'), free + ' ' + t('once', '（一次性）'), num(pro.credits_per_month) + t(' / month', ' / 月'), num(team.credits_per_month) + t(' / month', ' / 月')],
      [t('60-second verdict card', '60 秒结论卡') + (credit('quick_scan') ? ' · ' + credit('quick_scan') : ''), Y, Y, Y],
      [t('Product Growth Audit', '产品增长诊断') + (credit('run_growth_audit') ? ' · ' + credit('run_growth_audit') : ''),
        oneOff.audit_once ? t('$' + oneOff.audit_once.usd + ' on its own', '单买 $' + oneOff.audit_once.usd) : N, Y, Y],
      [t('Complete growth plan', '完整增长方案') + (credit('run_growth_plan') ? ' · ' + credit('run_growth_plan') : ''),
        oneOff.plan_unlock ? t('Free preview, $' + oneOff.plan_unlock.usd + ' to unlock', '免费预览，$' + oneOff.plan_unlock.usd + ' 解锁') : t('Free preview', '免费预览'), Y, Y],
      [t('Open-source diagnosis', '开源项目诊断') + (credit('diagnose_oss_repo') ? ' · ' + credit('diagnose_oss_repo') : ''), t('After a top-up', '充值后可用'), Y, Y],
      [t('Growth Autopilot', '增长自动巡检'), N, t('3 products, weekly', '3 个产品，每周'), t('30 products, up to daily', '30 个产品，可每天')],
      [t('Web and MCP/API share one balance', '网页和 MCP/API 共用余额'), Y, Y, Y],
      [t('Unused credits roll over', '未用完的积分结转'), N, Y, Y],
      [t('Seats', '席位'), '1', '1', String(team.seats || 5)],
      [t('Failed jobs refunded', '失败自动退回'), Y, Y, Y],
      [t('Priority support', '优先支持'), N, N, Y]
    ];
    var compare =
      '<section class="pv2-band" id="compare"><div class="pv2-wrap">' +
      head(t('Compare plans', '套餐对比'), t('What each plan includes', '每个套餐包含什么'),
        t('Numbers after a job are its credits.', '任务后面的数字是它消耗的积分。'), false) +
      '<div class="pv2-table-wrap"><table class="pv2-table"><thead><tr><th></th><th>Free</th><th>Pro · $' + pro.usd_per_month + '</th><th>Team · $' + team.usd_per_month + '</th></tr></thead><tbody>' +
      rows.map(function (r) { return '<tr>' + r.map(function (c, i) { return i ? '<td>' + esc(c) + '</td>' : '<th scope="row">' + esc(c) + '</th>'; }).join('') + '</tr>'; }).join('') +
      '</tbody></table></div></div></section>';
    var faq = [
      [t('Do I need a subscription?', '一定要订阅吗？'), t('No. Top up from $15 and spend credits only on the reports you run. If you use AnyRival every month, a subscription costs less per credit.', '不用。$15 起充值，跑哪份报告扣哪份的积分。每月都用的话，订阅的单个积分更便宜。')],
      [t('What is a credit?', '1 个 credit 是多少？'), t('One credit is worth $0.10 at list price. Bigger packs and subscriptions give you more credits per dollar.', '按标价 1 credit = $0.10，大额充值包和订阅更划算。')],
      [t('What if a report fails?', '报告失败怎么办？'), t('Credits are reserved when a job starts. Failed jobs, and growth plans that miss our quality bar, are refunded automatically.', '任务开始时预留积分，任务失败或增长方案没过质量线都会自动退回。')],
      [t('Can I use it from Claude or Cursor?', '能在 Claude、Cursor 里用吗？'), t('Yes. The cloud MCP server spends the same balance as the web app, and each key can have a monthly budget.', '可以。云端 MCP 和网页扣同一个余额，每个密钥都能设每月预算。')],
      [t('Do credits expire?', '积分会过期吗？'), t('Subscription credits roll over while you stay subscribed. Top-up packs never expire.', '订阅期间没用完的积分自动结转，充值包永不过期。')],
      [t('Can I cancel a subscription?', '订阅可以随时取消吗？'), t('Yes, anytime from your account page. Your plan and monthly credits stay active until the end of the period you paid for, then it stops renewing. The current period is not refunded, and credits already in your balance never expire.', '可以，随时在账户页取消。已付费的本期套餐和积分照常用到期末，之后不再续费。本期费用不退，余额里已有的积分永不过期。')]
    ].map(function (q) { return '<details class="pv2-faq"><summary>' + q[0] + '</summary><p>' + q[1] + '</p></details>'; }).join('');
    var faqSec = '<section class="pv2-band"><div class="pv2-wrap pv2-narrow">' + head('FAQ', t('Questions before you pay', '付款前常见问题'), '', false) + faq + '</div></section>';
    main.className = 'pv2';
    main.innerHTML = hero + plans + compare + costs + faqSec;
  }
  fetch('/api/credits/catalog').then(function (r) { return r.ok ? r.json() : null; }).then(function (cat) {
    if (cat && cat.pricing_version === 'v2' && cat.subscriptions && cat.topup_packs) render(cat);
  }).catch(function () {});
})();
