// Account page: balance, plan and credit history for the signed-in user.
(function () {
  var zh = document.documentElement.lang.toLowerCase().indexOf('zh') === 0;
  var t = function (en, cn) { return zh ? cn : en; };
  var P = zh ? '/zh' : '';
  var REASONS = {
    purchase_topup: ['Credit top-up', '充值积分'],
    purchase_single_report: ['Single report purchase', '购买单份报告'],
    subscription_credit_grant: ['Monthly plan credits', '订阅每月积分'],
    promo_credit_grant: ['Redeemed code', '兑换码'],
    signup: ['Welcome credits', '注册赠送'],
    charge_credits: ['Report', '报告'],
    run_growth_plan_preview_debit: ['Growth plan preview', '增长方案预览'],
    refund_credit_charge: ['Refund for a failed job', '任务失败退回'],
    refund_mcp_credit: ['MCP refund', 'MCP 退回'],
    reserve_mcp_key_budget: ['MCP key budget', 'MCP 密钥额度'],
  };
  var SURFACES = { web: ['web', '网页'], mcp: ['MCP', 'MCP'] };
  var $ = function (id) { return document.getElementById(id); };
  var num = function (n) { return Number(n || 0).toLocaleString('en-US'); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };

  function show(state) {
    ['acct-loading', 'acct-signed-out', 'acct-body'].forEach(function (id) { $(id).hidden = id !== state; });
  }

  async function get(path, token) {
    var r = await fetch(path, { headers: { Authorization: 'Bearer ' + token } });
    if (!r.ok) throw new Error(path + ' ' + r.status);
    return r.json();
  }

  function planName(p) {
    var names = { free: ['Free', '免费版'], pro: ['Pro', 'Pro'], team: ['Team', 'Team'] };
    return (names[p] || [p, p])[zh ? 1 : 0];
  }

  function row(u) {
    var d = u.created_at ? new Date(u.created_at) : null;
    var when = d ? d.toLocaleString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
    var label = (REASONS[u.reason] || [u.reason || '—', u.reason || '—'])[zh ? 1 : 0];
    var surface = SURFACES[u.surface] ? ' · ' + SURFACES[u.surface][zh ? 1 : 0] : '';
    var delta = Number(u.delta || 0);
    return '<tr><td>' + esc(when) + '</td><td>' + esc(label) + esc(surface) + '</td><td class="acct-delta ' +
      (delta >= 0 ? 'is-plus' : 'is-minus') + '">' + (delta > 0 ? '+' : '') + num(delta) + '</td></tr>';
  }

  async function load(token) {
    show('acct-loading');
    try {
      var results = await Promise.all([get('/api/me', token), get('/api/credits/usage?limit=50', token).catch(function () { return { usage: [] }; })]);
      var me = results[0], usage = results[1].usage || [];
      var bal = Number(me.credits_balance || 0);
      $('acct-email').textContent = me.email || (window._analookAuth.user || {}).email || '';
      $('acct-balance').textContent = bal >= 100000 ? t('Unlimited', '不限量') : num(bal);
      $('acct-plan').textContent = planName(me.plan_type || 'free');
      var quota = Number(me.credits_monthly_quota || 0);
      $('acct-quota').textContent = quota && me.plan_type !== 'free'
        ? t(num(quota) + ' credits each month', '每月 ' + num(quota) + ' 积分')
        : t('Pay as you go', '按需充值');
      $('acct-upgrade').hidden = me.plan_type === 'pro' || me.plan_type === 'team';
      $('acct-usage').innerHTML = usage.length
        ? usage.map(row).join('')
        : '<tr><td colspan="3" class="acct-empty">' + t('No credit activity yet.', '还没有积分记录。') + '</td></tr>';
      show('acct-body');
    } catch (e) {
      show('acct-signed-out');
    }
  }

  var current = null;
  function tick() {
    var auth = window._analookAuth;
    var token = auth && auth.getToken && auth.getToken();
    if (token && token !== current) { current = token; load(token); }
    else if (!token && auth && current !== '') { current = ''; show('acct-signed-out'); }
  }
  document.addEventListener('DOMContentLoaded', function () {
    $('acct-signin').addEventListener('click', function () { window._analookAuth && window._analookAuth.showModal(); });
    $('acct-signout').addEventListener('click', async function () { await window._analookAuth.logout(); location.href = P + '/'; });
    var redeem = $('acct-redeem');
    if (redeem) redeem.addEventListener('click', function () { var b = document.getElementById('redeem-code-btn'); if (b) b.click(); });
    // auth.js restores the session asynchronously; give it a moment before showing the sign-in prompt.
    setTimeout(function () { tick(); setInterval(tick, 1000); }, 1200);
  });
})();
