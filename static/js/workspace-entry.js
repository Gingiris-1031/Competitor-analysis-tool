/* Workspace entry: product tabs above the form, and a "free verdict" call to action for people who have not used their free preview. */
(function () {
  const ZH = (document.documentElement.lang || '').startsWith('zh');
  const P = ZH ? '/zh' : '';
  const t = (en, zh) => (ZH ? zh : en);
  const OSS = new URLSearchParams(location.search).has('oss_repo');
  const TABS = [
    ['plan', t('Growth plan', '增长方案'), P + '/workspace.html'],
    ['audit', t('Product audit', '产品增长诊断'), P + '/growth-audit.html'],
    ['oss', t('Open-source diagnosis', '开源项目诊断'), P + '/open-source-growth-attribution.html'],
    ['autopilot', t('Weekly Autopilot', '每周自动巡检'), P + '/autopilot.html'],
  ];
  const style = document.createElement('style');
  style.textContent =
    '#ws-tabs{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;max-width:42rem;margin:0 auto 18px}' +
    '#ws-tabs a{border:1px solid #000;border-radius:999px;padding:7px 16px;font-size:14px;color:var(--ink);background:#fff;text-decoration:none;white-space:nowrap}' +
    '#ws-tabs a[aria-current="page"]{background:#000;color:#fff}#ws-tabs a:not([aria-current]):hover{background:#C0D696}' +
    'body.ws-has-tabs #oss-homepage-entry{display:none!important}';
  document.head.appendChild(style);

  function tabs() {
    const form = document.querySelector('#hero-section .url-pill');
    const host = form && form.parentElement;
    if (!host || document.getElementById('ws-tabs')) return;
    const nav = document.createElement('nav');
    nav.id = 'ws-tabs';
    nav.setAttribute('aria-label', t('Choose a report', '选择报告类型'));
    const active = OSS ? 'oss' : 'plan';
    TABS.forEach(([key, label, href]) => {
      const a = document.createElement('a');
      a.textContent = label;
      a.href = href;
      if (key === active) a.setAttribute('aria-current', 'page');
      a.addEventListener('click', (e) => {
        window.posthog?.capture?.('workspace_tab_clicked', { tab: key, lang: ZH ? 'zh' : 'en' });
        if (key === active) e.preventDefault();
      });
      nav.appendChild(a);
    });
    host.before(nav);
    document.body.classList.add('ws-has-tabs');
  }

  const btn = document.getElementById('start-btn');
  const note = document.getElementById('plan-note');
  const DEFAULT = { btn: btn && btn.textContent.trim(), note: note && note.textContent.trim() };
  const FREE = {
    btn: t('See the free verdict →', '免费看结论 →'),
    note: t('Free: you get the verdict card and the A0 decision summary first. Unlock the full plan for $15 only if it helps.',
      '免费：先给你结论卡和 A0 决策摘要，觉得有用再 $15 解锁完整方案。'),
  };
  function cta(mode) {
    if (OSS || !btn || btn.disabled) return;
    const v = mode === 'free' ? FREE : DEFAULT;
    btn.textContent = v.btn;
    if (note) note.textContent = v.note;
    btn.dataset.cta = mode;
  }

  let checkedFor = null;
  async function refresh() {
    const auth = window._analookAuth, user = auth && auth.user, token = auth && auth.getToken && auth.getToken();
    if (!user || !token) { checkedFor = null; cta('free'); return; }
    if (checkedFor === user.id) return;
    checkedFor = user.id;
    try {
      const r = await fetch('/api/credits/balance', { headers: { Authorization: 'Bearer ' + token } });
      const j = await r.json();
      const need = Number(window._analookPlanCredits || 250);
      cta(r.ok && j.free_preview_available && Number(j.credits_balance || 0) < need ? 'free' : 'default');
    } catch (_) { cta('default'); }
  }

  function init() { tabs(); refresh(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
  const pill = document.getElementById('credits-display');
  if (pill) new MutationObserver(() => { checkedFor = null; refresh(); }).observe(pill, { childList: true, characterData: true, subtree: true });
  setTimeout(refresh, 1500);
})();
