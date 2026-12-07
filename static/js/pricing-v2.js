// Swaps the plan cards for credit-based plans once ANALOOK_CREDIT_PRICING=v2 is live.
(function () {
  var zh = (document.documentElement.lang || '').toLowerCase().indexOf('zh') === 0;
  function t(en, cn) { return zh ? cn : en; }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
  var TASKS = [
    ['quick_scan', 'Quick scan / 30-second verdict card', '快速扫描 / 30 秒结论卡'],
    ['analyze_competitor', 'Competitor deep report', '竞品深度报告'],
    ['run_growth_audit', 'Product Growth Audit', '产品增长诊断'],
    ['diagnose_oss_repo', 'Open-source diagnosis', '开源项目诊断'],
    ['run_growth_plan', 'Complete growth plan (research + execution)', '完整增长方案（研究 + 执行）']
  ];
  function li(text) { return '<li class="flex items-center gap-2"><span class="text-green-400">✓</span> ' + text + '</li>'; }
  function card(name, price, sub, items, cta, plan, featured) {
    return '<div class="bg-gray-900 rounded-2xl ' + (featured ? 'border-2 border-blue-500 relative' : 'border border-[color:var(--border)]') + ' p-6 flex flex-col">' +
      (featured ? '<div class="absolute -top-3 left-1/2 -translate-x-1/2 bg-blue-600 text-white text-xs font-bold px-3 py-1 rounded-full">' + t('Most popular', '最受欢迎') + '</div>' : '') +
      '<div class="mb-6"><h3 class="text-lg font-semibold">' + name + '</h3><div class="mt-2"><span class="text-3xl font-bold">' + price + '</span><span class="text-[color:var(--ink-faint)] text-sm">' + t('/month', '/月') + '</span></div>' +
      '<p class="text-xs text-[color:var(--ink-faint)] mt-2">' + sub + '</p></div>' +
      '<ul class="space-y-2 text-sm text-[color:var(--ink-muted)] flex-1 mb-6">' + items.map(li).join('') + '</ul>' +
      (plan ? '<button onclick="checkout(\'' + plan + '\')" class="block w-full text-center ' + (featured ? 'btn-primary' : 'bg-gray-800 hover:bg-gray-700 text-white') + ' text-sm font-medium py-2.5 rounded-lg transition-colors">' + cta + '</button>'
            : '<a href="' + (zh ? '/zh/' : '/') + '" class="block text-center bg-gray-800 hover:bg-gray-700 text-white text-sm font-medium py-2.5 rounded-lg transition-colors">' + cta + '</a>') +
      '</div>';
  }
  function render(cat) {
    var grid = document.querySelector('main .grid.md\\:grid-cols-3');
    var single = document.querySelector('main > div.max-w-md');
    if (!grid || !single) return;
    var pro = cat.subscriptions.pro, team = cat.subscriptions.team, free = cat.free_credits || 30;
    grid.innerHTML =
      card('Free', '$0', t('Try it on your own product', '先拿自己的产品试一下'),
        [free + ' ' + t('credits at sign-up', '注册即送 credits'), t('Two 30-second verdict cards', '可看 2 张 30 秒结论卡'), t('Every claim with source, date and confidence', '每条结论带来源、日期和置信度')],
        t('Start free', '免费开始'), null, false) +
      card('Pro', '$' + pro.usd_per_month, t('For founders and growth leads', '适合创始人和增长负责人'),
        [pro.credits_per_month + ' ' + t('credits every month', 'credits/月'), t('One balance for web and cloud MCP/API', '网页和云端 MCP/API 共用一个余额'), t('Failed jobs refunded automatically', '任务失败自动退回 credits'), t('Unused credits roll over while subscribed', '订阅期间没用完的 credits 自动结转')],
        t('Subscribe', '订阅 Pro'), 'pro', true) +
      card('Team', '$' + team.usd_per_month, t('For agencies and VC teams', '适合代理机构和投资团队'),
        [team.credits_per_month + ' ' + t('credits every month', 'credits/月'), (team.seats || 5) + ' ' + t('seats, shared balance', '个席位，共用余额'), t('MCP keys with per-key monthly budgets', 'MCP 密钥可设每月预算'), t('Priority support', '优先支持')],
        t('Subscribe', '订阅 Team'), 'team', false);
    var rows = TASKS.filter(function (r) { return cat.tasks[r[0]]; }).map(function (r) {
      return '<tr><td class="py-1.5 text-left">' + t(r[1], r[2]) + '</td><td class="py-1.5 text-right font-semibold">' + esc(cat.tasks[r[0]].credits) + ' credits</td></tr>';
    }).join('');
    var packs = cat.topup_packs.map(function (p) {
      return '<button onclick="checkout(\'topup_' + p.usd + '\')" class="bg-gray-800 hover:bg-gray-700 text-white text-sm font-medium px-4 py-2.5 rounded-lg transition-colors">$' + p.usd + ' · ' + p.credits.toLocaleString() + ' credits</button>';
    }).join('');
    single.className = 'bg-gray-900 rounded-2xl border border-[color:var(--border)] p-6 max-w-2xl mx-auto text-center';
    single.innerHTML = '<h3 class="text-lg font-semibold mb-1">' + t('What each job costs', '每项任务消耗多少 credits') + '</h3>' +
      '<table class="w-full text-sm text-[color:var(--ink-muted)] my-4"><tbody>' + rows + '</tbody></table>' +
      '<p class="text-sm text-[color:var(--ink-muted)] mb-4">' + t('Need more? Top up anytime — packs never expire.', '不够用？随时充值，充值包不过期。') + '</p>' +
      '<div class="flex flex-wrap justify-center gap-3">' + packs + '</div>';
  }
  fetch('/api/credits/catalog').then(function (r) { return r.ok ? r.json() : null; }).then(function (cat) {
    if (cat && cat.pricing_version === 'v2' && cat.subscriptions && cat.topup_packs) render(cat);
  }).catch(function () {});
})();
