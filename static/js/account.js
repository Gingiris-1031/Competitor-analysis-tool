// Account page: reports, balance, plan and credit history for the signed-in user.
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
    run_growth_plan_preview_refund: ['Refund: preview failed', '退回：预览生成失败'],
  };
  var TASKS = {
    run_growth_plan: ['Growth plan', '完整增长方案'], run_growth_audit: ['Growth Audit', '增长诊断'],
    quick_scan: ['Quick scan', '快速扫描'], diagnose_oss_repo: ['Open-source diagnosis', '开源诊断'],
  };
  var KINDS = { plan: 'run_growth_plan', audit: 'run_growth_audit', scan: 'quick_scan', oss: 'diagnose_oss_repo' };
  var SPECIAL = /^(gp|ga|qs|oa)-[0-9a-f]{10}$/;
  var reportsByCharge = {};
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

  function fmtDate(iso) {
    var d = iso ? new Date(iso) : null;
    return d ? d.toLocaleString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '';
  }

  function reasonLabel(reason) {
    if (REASONS[reason]) return REASONS[reason][zh ? 1 : 0];
    var m = /^(.+?)_(debit|failed_refund|below_bar_refund|restart_refund)$/.exec(reason || '');
    if (m && TASKS[m[1]]) {
      var task = TASKS[m[1]][zh ? 1 : 0];
      return {
        debit: task,
        failed_refund: t('Refund: ' + task + ' failed', '退回：' + task + '生成失败'),
        below_bar_refund: t('Refund: ' + task + ' missed the quality bar', '退回：' + task + '没过质量线'),
        restart_refund: t('Refund: ' + task + ' interrupted', '退回：' + task + '被中断'),
      }[m[2]];
    }
    return reason || '—';
  }

  function reportHref(r) {
    return SPECIAL.test(r.id) ? P + '/growth-plan.html?job=' + encodeURIComponent(r.id) : P + '/report/' + encodeURIComponent(r.id);
  }

  function reportType(r) {
    if (!r.kind) return t('Competitor report', '竞品报告');
    var name = (TASKS[KINDS[r.kind]] || [r.kind, r.kind])[zh ? 1 : 0];
    return r.preview === 'true' || r.preview === true ? t(name + ' preview', name + '预览') : name;
  }

  // Status text plus the next step (unlock, view progress); refunded runs say so.
  function reportStatus(r) {
    var score = r.score != null && r.score !== '' ? Math.round(Number(r.score)) : null;
    var href = esc(reportHref(r));
    if (r.status === 'running') return t('Generating…', '生成中…') + ' <a class="acct-cta" href="' + href + '">' + t('View progress', '查看进度') + '</a>';
    if (r.status === 'failed') return t('Failed · credits refunded', '生成失败 · 积分已退回');
    if (r.v2_status === 'below_bar') return t('Missed our quality bar' + (score != null ? ' (' + score + '/100)' : '') + ' · credits refunded',
                                             '没过质量线' + (score != null ? '（' + score + '/100）' : '') + ' · 积分已退回');
    if (r.v2_status === 'locked') {
      if (r.converted === 'true' || r.converted === true) return t('Unlocked as a full plan', '已解锁为完整方案');
      return t('Free preview', '免费预览') + ' · <a class="acct-cta" href="' + href + '">' + t('Unlock the full plan →', '解锁完整方案 →') + '</a>';
    }
    if (score != null) return t('Delivered · ' + score + '/100', '已交付 · ' + score + '/100');
    return t('Ready', '已完成');
  }

  function reportRow(r) {
    var name = r.product_name || r.url || r.id;
    return '<tr><td><a href="' + esc(reportHref(r)) + '">' + esc(name) + '</a>' + (r.url ? '<span class="acct-url">' + esc(r.url) + '</span>' : '') +
      '</td><td>' + esc(reportType(r)) + '</td><td>' + reportStatus(r) + '</td><td>' + esc(fmtDate(r.created_at)) + '</td></tr>';
  }

  function row(u) {
    var when = fmtDate(u.created_at);
    var label = reasonLabel(u.reason);
    var rep = u.charge_id && reportsByCharge[u.charge_id];
    if (rep) label = '<a href="' + esc(reportHref(rep)) + '">' + esc(label + ' · ' + (rep.product_name || rep.url || rep.id)) + '</a>';
    else label = esc(label);
    var surface = SURFACES[u.surface] ? ' · ' + SURFACES[u.surface][zh ? 1 : 0] : '';
    var delta = Number(u.delta || 0);
    return '<tr><td>' + esc(when) + '</td><td>' + label + esc(surface) + '</td><td class="acct-delta ' +
      (delta >= 0 ? 'is-plus' : 'is-minus') + '">' + (delta > 0 ? '+' : '') + num(delta) + '</td></tr>';
  }

  // What the balance pays for right now, so nobody finds out at the paywall.
  function afford(bal, tasks) {
    if (!tasks || bal >= 100000) return '';
    var order = ['quick_scan', 'diagnose_oss_repo', 'run_growth_audit', 'run_growth_plan'];
    var parts = order.filter(function (k) { return tasks[k] && tasks[k].credits; }).map(function (k) {
      var c = tasks[k].credits, name = TASKS[k][zh ? 1 : 0];
      return bal >= c ? t(name + ' ✓', name + ' ✓') : t(name + ' (' + num(c - bal) + ' more)', name + '（还差 ' + num(c - bal) + '）');
    });
    return parts.length ? t('Your balance covers: ', '当前余额够做：') + parts.join(' · ') : '';
  }

  var reportsToken = null, reportsOffset = 0;
  async function loadReports(token, append) {
    var data = await get('/api/v1/reports?all=1&limit=50&offset=' + reportsOffset, token).catch(function () { return null; });
    var body = $('acct-reports'), more = $('acct-reports-more');
    if (!data) {
      if (!append) body.innerHTML = '<tr><td colspan="4" class="acct-empty">' + t('Could not load your reports. Refresh to try again.', '报告列表加载失败，刷新页面重试。') + '</td></tr>';
      return;
    }
    var rows = data.reports || [];
    rows.forEach(function (r) { if (r.charge_id) reportsByCharge[r.charge_id] = r; });
    var html = rows.map(reportRow).join('');
    if (append) body.insertAdjacentHTML('beforeend', html);
    else body.innerHTML = html || '<tr><td colspan="4" class="acct-empty">' + t('No reports yet. ', '还没有报告。') +
      '<a href="' + P + '/workspace.html">' + t('Get your free verdict →', '免费看结论 →') + '</a></td></tr>';
    reportsOffset += rows.length;
    more.hidden = !data.has_more;
  }

  async function load(token) {
    show('acct-loading');
    try {
      reportsToken = token; reportsOffset = 0; reportsByCharge = {};
      var results = await Promise.all([
        get('/api/me', token),
        get('/api/credits/usage?limit=50', token).catch(function () { return { usage: [] }; }),
        fetch('/api/credits/catalog').then(function (r) { return r.ok ? r.json() : {}; }).catch(function () { return {}; }),
        loadReports(token, false),
      ]);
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
      if (me.plan_type === 'pro' || me.plan_type === 'team') loadSubscription(token);
      $('acct-afford').textContent = afford(bal, results[2].tasks);
      $('acct-usage').innerHTML = usage.length
        ? usage.map(row).join('')
        : '<tr><td colspan="3" class="acct-empty">' + t('No credit activity yet.', '还没有积分记录。') + '</td></tr>';
      show('acct-body');
    } catch (e) {
      show('acct-signed-out');
    }
  }

  function day(ms) {
    return new Date(Number(ms)).toLocaleDateString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'long', day: 'numeric' });
  }

  function showSubscription(sub) {
    var renew = $('acct-renew'), cancel = $('acct-cancel');
    if (!sub) {
      renew.textContent = t('To cancel your subscription, email iris.wei@gingiris.com and we will cancel it the same day.',
        '要取消订阅，请发邮件到 iris.wei@gingiris.com，我们当天处理。');
      renew.hidden = false; cancel.hidden = true; return;
    }
    if (!sub.current_period_end) { renew.hidden = true; cancel.hidden = false; return; }
    var end = day(sub.current_period_end);
    renew.textContent = sub.cancel_at_period_end
      ? t('Cancelled. Your plan stays active until ' + end + ' and will not renew. Credits you already have stay in your balance.',
          '已取消。套餐用到 ' + end + '，之后不再续费；已有的积分留在余额里。')
      : t('Renews on ' + end + '.', '下次续费：' + end + '。');
    renew.hidden = false;
    cancel.hidden = !!sub.cancel_at_period_end;
  }

  async function loadSubscription(token) {
    try { showSubscription((await get('/api/billing/subscription', token)).subscription); } catch (e) { showSubscription(null); }
  }

  async function cancelSubscription() {
    var token = window._analookAuth && window._analookAuth.getToken && window._analookAuth.getToken();
    if (!token) return;
    var ok = confirm(t('Cancel your subscription? You keep your plan and monthly credits until the end of the period you paid for. After that it will not renew. The current period is not refunded, and credits already in your balance never expire.',
      '确定取消订阅？本期已付费的套餐和积分照常用到期末，之后不再续费。本期费用不退，余额里已有的积分永不过期。'));
    if (!ok) return;
    var btn = $('acct-cancel'); btn.disabled = true;
    try {
      var r = await fetch('/api/billing/cancel', { method: 'POST', headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' }, body: JSON.stringify({ reason: 'other_reasons' }) });
      var j = await r.json().catch(function () { return {}; });
      if (!r.ok) throw new Error(j.error);
      showSubscription(j.subscription);
      window.analookTrack && window.analookTrack('subscription_cancel_clicked', { result: 'ok' });
    } catch (e) {
      alert(t('Cancellation did not go through. Email iris.wei@gingiris.com and we will cancel it the same day.', '取消没有成功。请发邮件到 iris.wei@gingiris.com，我们当天处理。'));
    } finally { btn.disabled = false; }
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
    $('acct-cancel').addEventListener('click', cancelSubscription);
    $('acct-reports-more').addEventListener('click', function () { if (reportsToken) loadReports(reportsToken, true); });
    var redeem = $('acct-redeem');
    if (redeem) redeem.addEventListener('click', function () { var b = document.getElementById('redeem-code-btn'); if (b) b.click(); });
    // auth.js restores the session asynchronously; give it a moment before showing the sign-in prompt.
    setTimeout(function () { tick(); setInterval(tick, 1000); }, 1200);
  });
})();
