/* Signed-in workspace: skip the marketing hero and show the report form, balance and "My reports" first. */
(function () {
  const ZH = (document.documentElement.lang || '').startsWith('zh');
  const P = ZH ? '/zh' : '';
  const S = ZH
    ? { title: '新建增长方案', credits: '可用积分', topup: '充值', account: '账户与积分', mcp: 'MCP 与 API' }
    : { title: 'New growth plan', credits: 'credits available', topup: 'Top up', account: 'Account', mcp: 'MCP & API' };
  const style = document.createElement('style');
  style.textContent = 'html.ws-in .ws-trust,html.ws-in #hero-title,html.ws-in #hero-copy,html.ws-in #hero-note,' +
    'html.ws-in #oss-homepage-entry,html.ws-in #sample-chips,html.ws-in #how-it-works{display:none!important}' +
    'html.ws-in #hero-section{padding-top:24px}#ws-dash{display:none;max-width:42rem;margin:0 auto 24px;text-align:left}' +
    'html.ws-in #ws-dash{display:block}#ws-dash h1{font-family:"Josefin Slab",Georgia,serif;font-size:40px;line-height:1.1;margin:0 0 10px;color:var(--ink)}' +
    '#ws-dash .ws-row{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;font-size:14px;color:var(--ink-muted)}' +
    '#ws-dash .ws-bal{color:var(--ink);font-weight:600}#ws-dash a{color:var(--ink);text-decoration:underline;text-underline-offset:3px}';
  document.head.appendChild(style);

  let loadedFor = null;
  function dash() {
    let box = document.getElementById('ws-dash');
    if (box) return box;
    const hero = document.getElementById('hero-section');
    if (!hero) return null;
    box = document.createElement('div'); box.id = 'ws-dash';
    box.innerHTML = '<h1></h1><div class="ws-row"><span><span class="ws-bal">—</span> <span class="ws-cr"></span></span>' +
      '<a class="ws-topup"></a><a class="ws-account"></a><a class="ws-mcp"></a></div>';
    box.querySelector('h1').textContent = S.title;
    box.querySelector('.ws-cr').textContent = S.credits;
    [['.ws-topup', S.topup, '/pricing.html'], ['.ws-account', S.account, '/account.html'], ['.ws-mcp', S.mcp, '/docs/mcp.html']]
      .forEach(([sel, text, href]) => { const a = box.querySelector(sel); a.textContent = text; a.href = P + href; });
    hero.prepend(box);
    return box;
  }
  async function balance(user, token) {
    if (loadedFor === user.id) return;
    loadedFor = user.id;
    try {
      const r = await fetch('/api/credits/balance', { headers: { Authorization: 'Bearer ' + token } });
      const j = await r.json();
      if (r.ok) dash().querySelector('.ws-bal').textContent = Number(j.credits_balance || 0).toLocaleString();
    } catch (_) {}
  }
  function apply() {
    const auth = window._analookAuth, user = auth && auth.user, token = auth && auth.getToken && auth.getToken();
    document.documentElement.classList.toggle('ws-in', !!(user && token));
    if (user && token && dash()) balance(user, token);
    if (!user) {
      loadedFor = null;
      const bal = document.querySelector('#ws-dash .ws-bal');
      if (bal) bal.textContent = '—';
    }
  }
  const pill = document.getElementById('credits-display');
  if (pill) new MutationObserver(() => { loadedFor = null; apply(); }).observe(pill, { childList: true, characterData: true, subtree: true });
  const sync = window.syncServerHistory;
  if (typeof sync === 'function') window.syncServerHistory = function () { apply(); return sync.apply(this, arguments); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', apply); else apply();
  setTimeout(apply, 1500);
})();
