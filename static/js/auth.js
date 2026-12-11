// i18n: zh pages set window._ANALOOK_LANG='zh' before loading shared JS.
var _LANG_ZH = (typeof window !== 'undefined') && (window._ANALOOK_LANG === 'zh' || location.pathname.startsWith('/zh'));
var _t = _t || function (en, zh) { return _LANG_ZH ? zh : en; };
/**
 * auth.js — AnyRival Supabase Auth 模块
 * 暴露 window._analookAuth 供 app.js 使用
 */

(async function () {
  // GitHub sign-in is not configured on the current Supabase Auth project yet.
  const hideGitHub = document.createElement('style');
  hideGitHub.textContent = '#auth-github-btn{display:none!important}';
  document.head.appendChild(hideGitHub);

  // ── 从后端 meta 标签读取 Supabase 配置（由 index.html 注入）──────────────
  const SUPABASE_URL  = document.querySelector('meta[name="supabase-url"]')?.content  || '';
  const SUPABASE_ANON = document.querySelector('meta[name="supabase-anon"]')?.content || '';

  if (!SUPABASE_URL || !SUPABASE_ANON) {
    console.warn('[auth] Supabase config missing; auth module not started');
    window._analookAuth = { user: null, getToken: () => null, showModal: () => {} };
    return;
  }

  // ── 加载 Supabase JS SDK（CDN）──────────────────────────────────────────
  await _loadScript('https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/dist/umd/supabase.min.js');
  const { createClient } = window.supabase;
  // Sessions were saved under the project-ref key before auth moved to auth.analook.com; keep that key.
  const sb = createClient(SUPABASE_URL, SUPABASE_ANON, { auth: { storageKey: 'sb-miscpkgclgixmqjftscl-auth-token' } });

  // Sign-ins saved on www.analook.com stay in that origin's storage. The first time a signed-out visitor on
  // anyrival.com opens sign-in, bounce once through /auth-handoff.html on the old domain to carry the session over.
  const _HANDOFF_KEY = 'analook_handoff_checked';
  const _HANDOFF_UNTIL = Date.UTC(2027, 11, 12);
  let _handoffNoSession = false;
  const _handoff = /(?:^#|&)analook_handoff=([^&]*)/.exec(location.hash);
  if (_handoff) {
    try { localStorage.setItem(_HANDOFF_KEY, '1'); } catch (_) {}
    history.replaceState(null, '', location.pathname + location.search);
    _handoffNoSession = true;
    if (_handoff[1] !== 'none') {
      try {
        const t = JSON.parse(atob(decodeURIComponent(_handoff[1])));
        const { error } = await sb.auth.setSession({ access_token: t.a, refresh_token: t.r });
        _handoffNoSession = !!error;
      } catch (_) {}
    }
  }

  // ── 状态 ─────────────────────────────────────────────────────────────────
  let _session = null;
  const _AUTH_MIGRATION_NOTICE_VERSION = '2026-12-auth-cutover';
  const _AUTH_RETURN_KEY = 'analook_auth_return';

  // ── 初始化：恢复本地 session ──────────────────────────────────────────────
  const { data: { session } } = await sb.auth.getSession();
  _session = session;
  // 等 DOM ready 后再更新 UI（按钮/头像元素可能还没渲染）
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => _updateUI(session?.user ?? null));
  } else {
    _updateUI(session?.user ?? null);
  }
  _syncPostHogIdentity(session?.user ?? null);
  if (session?.user) _sendFirstTouch();
  if (session?.user) _consumeAuthReturn();
  if (_handoffNoSession && !session?.user) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => _openModal());
    else _openModal();
  }

  // 监听 Auth 状态变化（登录 / 登出 / token 刷新）
  sb.auth.onAuthStateChange((_event, newSession) => {
    _session = newSession;
    _updateUI(newSession?.user ?? null);
    _syncPostHogIdentity(newSession?.user ?? null, _event);
    // 新登录/注册：上报首次触点归因（服务端 write-once，只填 NULL）
    if (newSession?.user) _sendFirstTouch();
    if (newSession?.user && _event === 'SIGNED_IN') _showAccountMigrationNotice(newSession.user);
    if (newSession?.user && _event === 'SIGNED_IN') _consumeAuthReturn();
    // 登录/登出切换后，重新从服务端拉历史
    if (typeof window.syncServerHistory === 'function') {
      window.syncServerHistory();
    }
  });

  // OAuth / magic links can only return to the site root, so remember which report page started sign-in.
  function _rememberAuthReturn() {
    try {
      if (!/^\/(zh\/?)?(index\.html)?$/.test(location.pathname)) {
        localStorage.setItem(_AUTH_RETURN_KEY, JSON.stringify({ path: location.pathname + location.search, at: Date.now() }));
      }
    } catch (_) {}
  }
  function _consumeAuthReturn() {
    try {
      const saved = JSON.parse(localStorage.getItem(_AUTH_RETURN_KEY) || 'null');
      if (!saved) return;
      localStorage.removeItem(_AUTH_RETURN_KEY);
      const path = String(saved.path || '');
      if (Date.now() - (saved.at || 0) > 30 * 60 * 1000) return;
      if (!/^\/(?![\/\\])/.test(path)) return;
      if (path !== location.pathname + location.search) location.replace(path);
    } catch (_) {}
  }

  // ── 首次触点归因上报 ──────────────────────────────────────────────────────
  // localStorage 里由 attribution.js 锁定的首次 utm/referrer/landing，在用户
  // 鉴权后 POST 一次。_ft_sent 标记防止每次 pageview 重复请求；服务端 write-once
  // 保证即使多设备登录也只记录首次注册时的来源。
  async function _sendFirstTouch() {
    try {
      const token = _session?.access_token;
      if (!token) return;
      if (localStorage.getItem('_analook_ft_sent')) return;
      const ft = window._analookAttribution?.getFirstTouch?.();
      if (!ft) { localStorage.setItem('_analook_ft_sent', '1'); return; } // nothing to send
      const res = await fetch('/api/profile/attribution', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
        body: JSON.stringify(ft),
      });
      if (res.ok) localStorage.setItem('_analook_ft_sent', '1');
    } catch (e) {
      // best-effort — never block auth UX
    }
  }

  // ── 公开接口 ──────────────────────────────────────────────────────────────
  window._analookAuth = {
    get user() { return _session?.user ?? null; },

    /** 返回当前 access_token（用于 Authorization: Bearer 头） */
    getToken() { return _session?.access_token ?? null; },

    /** 显示登录弹窗 */
    showModal() { _openModal(); },

    /** 主动登出 */
    async logout() {
      await sb.auth.signOut();
    },

    /** Force-refresh the nav credits pill. Used after a Polar webhook
     *  redirect or after a manual grant — keeps the formatting logic
     *  in one place (here) so callers can't drift back to "⚡ N 积分". */
    refreshCredits() { return _fetchCredits(); },
  };

  // PostHog receives the stable auth UUID, never the email address or access
  // token. This connects anonymous landing-page journeys to activation and
  // payment funnels while keeping personally identifiable account data out of
  // the analytics project.
  function _syncPostHogIdentity(user, event) {
    try {
      if (!window.posthog) return;
      if (!user) {
        if (event === 'SIGNED_OUT') window.posthog.reset();
        return;
      }
      window.posthog.identify(`user:${user.id}`, {
        auth_provider: user.app_metadata?.provider || 'email',
      });
      // Supabase also emits SIGNED_IN when a stored session is restored on tab focus;
      // only a sign-in started in this browser within the last hour counts as a login.
      if (event === 'SIGNED_IN') {
        const started = Number(localStorage.getItem('al_login_started') || 0);
        if (started && Date.now() - started < 3600e3) {
          localStorage.removeItem('al_login_started');
          window.analookTrack?.('login', { method: user.app_metadata?.provider || 'email' });
        }
      }
    } catch (_) {
      // Analytics must never affect authentication.
    }
  }

  // ── UI 更新 ───────────────────────────────────────────────────────────────
  function _updateUI(user) {
    const btn      = document.getElementById('auth-btn');
    const userArea = document.getElementById('auth-user-area');
    const avatar   = document.getElementById('auth-avatar');
    const credit   = document.getElementById('credits-display');
    const emailEl  = document.getElementById('auth-dropdown-email');

    if (!btn) {
      // Pages without the sign-in widget still show the balance next to the header button.
      if (user) _fetchCredits(); else if (credit) credit.classList.add('hidden');
      return;
    }

    if (user) {
      // 已登录：隐藏登录按钮，显示用户区域
      btn.classList.add('hidden');
      if (userArea) userArea.classList.remove('hidden');
      if (avatar) {
        const initials = (user.email || '?')[0].toUpperCase();
        avatar.textContent = initials;
      }
      if (emailEl) emailEl.textContent = user.email;
      // 异步拉取积分
      _fetchCredits();
      _showAccountMigrationNotice(user);
    } else {
      // 未登录：显示登录按钮
      btn.classList.remove('hidden');
      if (userArea) userArea.classList.add('hidden');
      if (credit) credit.classList.add('hidden');
    }
  }

  // One dismissible banner after the move to the new sign-in system; no dialog.
  function _showAccountMigrationNotice(user) {
    if (!user || document.getElementById('account-migration-banner')) return;
    const dismissKey = `analook_migration_banner_dismissed:${user.id}`;
    try { if (localStorage.getItem(dismissKey) === _AUTH_MIGRATION_NOTICE_VERSION) return; } catch (_) {}
    const banner = document.createElement('div');
    banner.id = 'account-migration-banner';
    banner.setAttribute('role', 'status');
    banner.className = 'relative z-[60] border-b border-black bg-[#C0D696] px-4 py-2 text-center text-sm text-black';
    banner.innerHTML = _LANG_ZH
      ? '<span><strong>账户系统已升级</strong>：报告和积分都在。以前用密码或 GitHub 登录的，请用"邮箱登录链接"登录。</span><button type="button" aria-label="关闭提示" class="ml-3 opacity-60 hover:opacity-100">×</button>'
      : '<span><strong>Our sign-in system has been upgraded.</strong> Your reports and credits are safe. If you used a password or GitHub before, sign in with an email link.</span><button type="button" aria-label="Dismiss notice" class="ml-3 opacity-60 hover:opacity-100">×</button>';
    banner.querySelector('button')?.addEventListener('click', () => {
      try { localStorage.setItem(dismissKey, _AUTH_MIGRATION_NOTICE_VERSION); } catch (_) {}
      banner.remove();
    });
    document.body.prepend(banner);
  }

  /**
   * Format credit count for the nav pill. Keeps the pill narrow even for
   * users with a manually-comped 6-figure balance:
   *   42        → "42"
   *   3,800     → "3,800"
   *   42,000    → "42K"
   *   999,880   → "999K"
   *   1,200,000 → "1.2M"
   */
  function _formatCredits(n) {
    n = Number(n) || 0;
    if (n < 1000)        return String(n);
    if (n < 10000)       return n.toLocaleString('en-US'); // 9,999
    if (n < 1_000_000)   return Math.round(n / 1000) + 'K';
    return (n / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M';
  }

  // The credits pill and the avatar menu both lead to the account page.
  function _linkAccount(pill) {
    const href = (_LANG_ZH ? '/zh' : '') + '/account.html';
    if (pill && !pill.dataset.accountLink) {
      pill.dataset.accountLink = '1';
      pill.style.cursor = 'pointer';
      pill.addEventListener('click', () => { location.href = href; });
    }
    const menu = document.getElementById('auth-dropdown');
    if (menu && !document.getElementById('auth-account-link')) {
      const a = document.createElement('a');
      a.id = 'auth-account-link';
      a.href = href;
      a.className = 'block w-full text-left px-4 py-2 text-sm hover:bg-[color:var(--cream-elev)] transition-colors';
      a.textContent = _t('Account & credits', '账户与积分');
      const email = document.getElementById('auth-dropdown-email');
      email ? email.after(a) : menu.prepend(a);
    }
  }

  async function _fetchCredits() {
    const token = _session?.access_token;
    if (!token) return;
    try {
      const res = await fetch('/api/me', {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (!res.ok) return;
      const profile = await res.json();
      let el = document.getElementById('credits-display');
      const actions = document.querySelector('.ac-actions');
      if (!el && actions) {
        el = document.createElement('a');
        el.id = 'credits-display';
        el.className = 'ac-credits';
        el.href = (_LANG_ZH ? '/zh' : '') + '/account.html';
        el.style.cssText = 'border:1px solid #000;border-radius:999px;padding:7px 14px;font-size:14px;color:#000;background:#fff;white-space:nowrap';
        actions.insertBefore(el, actions.querySelector('.ac-cta'));
      }
      if (!el) return;
      el.classList.remove('hidden');
      const bal = Number(profile.credits_balance) || 0;
      const used = Number(profile.credits_used) || 0;
      const quota = Number(profile.credits_monthly_quota) || 0;
      const plan = profile.plan_type || 'free';

      el.textContent = bal >= 100000 ? _t('⚡ Unlimited', '⚡ 不限量') : `⚡ ${_formatCredits(bal)} ${_t('credits', '积分')}`;
      // Tooltip carries the precise number AND the monthly-quota state so
      // a Pro user who's used 113/30 doesn't panic — they can see the
      // balance (real money) is still 999,880.
      const planLabel = plan.charAt(0).toUpperCase() + plan.slice(1);
      el.title = (
        _t(`Balance: ${bal.toLocaleString('en-US')} credits`, `余额：${bal.toLocaleString('en-US')} 积分`) + '\n' +
        _t(`Plan: ${planLabel}`, `套餐：${planLabel}`) + '\n' +
        (quota
          ? _t(`Monthly allotment: ${used}/${quota} used this period`, `本期已用：${used}/${quota}`)
          : _t(`Used so far: ${used}`, `累计已用：${used}`)) + '\n' +
        _t('Click for your account and credit history', '点击查看账户和积分明细')
      );
      _linkAccount(el);
    } catch (e) {
      // Silently ignore — credit display is non-critical; UX shouldn't
      // break if /api/me is slow.
    }
  }

  // ── Modal ─────────────────────────────────────────────────────────────────
  // Sign-in is an emailed one-time code (new emails get an account) or Google; no passwords.
  function _ensureModal() {
    if (document.getElementById('auth-modal')) return;
    const div = document.createElement('div');
    const btn = 'w-full bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white font-medium py-2.5 rounded-lg transition-colors text-sm';
    const field = 'w-full bg-gray-800 border border-gray-700 rounded-lg px-4 py-2.5 text-white placeholder-gray-500 focus:outline-none focus:border-blue-500 text-sm';
    div.innerHTML = `
      <div id="auth-modal" class="hidden fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-4">
        <div class="bg-gray-900 border border-gray-700 rounded-2xl w-full max-w-md p-6 relative shadow-2xl">
          <button id="auth-close-btn" aria-label="${_t('Close', '关闭')}" class="absolute top-4 right-4 text-gray-500 hover:text-gray-300 text-xl leading-none">✕</button>
          <div class="text-center mb-6">
            <span class="text-2xl font-bold text-white" style="font-family:'Josefin Slab','LXGW WenKai',serif">AnyRival</span>
            <p class="text-xs text-gray-500 mt-1">${_t('Sign in or sign up with your email. New accounts get 30 free credits.', '用邮箱登录或注册，新账号送 30 积分')}</p>
          </div>
          <div id="auth-error" class="hidden mb-4 text-sm text-red-400 bg-red-900/20 border border-red-800/40 rounded-lg px-3 py-2"></div>
          <div id="auth-step-email" class="space-y-3">
            <input id="auth-email" type="email" autocomplete="email" placeholder="${_t('Email', '邮箱')}" class="${field}">
            <button id="auth-send-code-btn" class="${btn}">${_t('Email me a sign-in code', '发送验证码')}</button>
          </div>
          <div id="auth-step-code" class="hidden space-y-3">
            <p id="auth-code-hint" class="text-sm text-gray-400"></p>
            <input id="auth-code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="8" placeholder="${_t('6-digit code', '6 位验证码')}" class="${field} text-center tracking-widest">
            <button id="auth-verify-btn" class="${btn}">${_t('Sign in', '登录')}</button>
            <div class="flex justify-between text-xs">
              <button id="auth-change-email-btn" class="text-gray-500 hover:text-gray-300">${_t('Use another email', '换个邮箱')}</button>
              <button id="auth-resend-btn" class="text-gray-500 hover:text-gray-300 disabled:opacity-50">${_t('Resend code', '重新发送')}</button>
            </div>
          </div>
          <div class="flex items-center gap-3 my-4"><div class="flex-1 h-px bg-gray-700"></div><span class="text-xs text-gray-500">${_t('or', '或')}</span><div class="flex-1 h-px bg-gray-700"></div></div>
          <button id="auth-google-btn" class="w-full bg-gray-800 hover:bg-gray-700 border border-gray-700 text-white font-medium py-2.5 rounded-lg transition-colors text-sm flex items-center justify-center gap-2 disabled:opacity-50">
            <svg class="w-4 h-4" viewBox="0 0 24 24"><path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"/><path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"/><path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"/><path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"/></svg>
            ${_t('Continue with Google', '使用 Google 登录')}
          </button>
          <p class="text-center text-xs text-gray-600 mt-4">${_t('By signing in you agree to our', '登录即表示你同意')} <a href="/terms.html" class="text-gray-500 hover:text-gray-300">${_t('Terms of Service', '服务条款')}</a> ${_t('and', '和')} <a href="/privacy.html" class="text-gray-500 hover:text-gray-300">${_t('Privacy Policy', '隐私政策')}</a></p>
        </div>
      </div>`;
    document.body.appendChild(div.firstElementChild);
    const on = (id, ev, fn) => document.getElementById(id)?.addEventListener(ev, fn);
    on('auth-close-btn', 'click', _closeModal);
    on('auth-modal', 'click', e => { if (e.target.id === 'auth-modal') _closeModal(); });
    on('auth-send-code-btn', 'click', _sendCode);
    on('auth-resend-btn', 'click', _sendCode);
    on('auth-email', 'keydown', e => { if (e.key === 'Enter') _sendCode(); });
    on('auth-verify-btn', 'click', _verifyCode);
    on('auth-code', 'keydown', e => { if (e.key === 'Enter') _verifyCode(); });
    on('auth-change-email-btn', 'click', () => { _codeEmail = ''; _clearAuthError(); _showStep('email'); });
    on('auth-google-btn', 'click', _signInWithGoogle);
  }

  let _codeEmail = '';

  function _showStep(step) {
    document.getElementById('auth-step-email')?.classList.toggle('hidden', step !== 'email');
    document.getElementById('auth-step-code')?.classList.toggle('hidden', step !== 'code');
    document.getElementById(step === 'code' ? 'auth-code' : 'auth-email')?.focus();
  }

  async function _sendCode() {
    _clearAuthError();
    const email = (_codeEmail || document.getElementById('auth-email')?.value || '').trim();
    if (!email) return _setAuthError(_t('Please enter your email', '请输入邮箱'));
    _setLoading(true);
    _rememberAuthReturn();
    try { localStorage.setItem('al_login_started', String(Date.now())); } catch (_) {}
    const { error } = await sb.auth.signInWithOtp({
      email,
      options: { shouldCreateUser: true, emailRedirectTo: window.location.origin },
    });
    _setLoading(false);
    if (error) return _setAuthError(_authErrorText(error));
    _codeEmail = email;
    const hint = document.getElementById('auth-code-hint');
    if (hint) hint.textContent = _t(
      `We sent a code to ${email}. It can take a minute; check spam too.`,
      `验证码已发到 ${email}，可能要等一分钟，也看看垃圾邮件。`);
    const code = document.getElementById('auth-code');
    if (code) code.value = '';
    _showStep('code');
  }

  async function _verifyCode() {
    _clearAuthError();
    const token = (document.getElementById('auth-code')?.value || '').replace(/\s/g, '');
    if (!_codeEmail || !token) return _setAuthError(_t('Please enter the code from the email', '请输入邮件里的验证码'));
    _setLoading(true);
    const { error } = await sb.auth.verifyOtp({ email: _codeEmail, token, type: 'email' });
    _setLoading(false);
    if (error) return _setAuthError(_authErrorText(error));
    _codeEmail = '';
    _closeModal();
  }

  async function _signInWithGoogle() {
    _clearAuthError();
    _rememberAuthReturn();
    try { localStorage.setItem('al_login_started', String(Date.now())); } catch (_) {}
    const { error } = await sb.auth.signInWithOAuth({
      provider: 'google',
      options: { redirectTo: window.location.origin },
    });
    if (error) _setAuthError(_authErrorText(error));
  }

  function _tryHandoff() {
    if (_session || !/(^|\.)anyrival\.com$/.test(location.hostname) || Date.now() > _HANDOFF_UNTIL) return false;
    try {
      if (localStorage.getItem(_HANDOFF_KEY)) return false;
      localStorage.setItem(_HANDOFF_KEY, '1');
    } catch (_) { return false; }
    location.assign('https://www.analook.com/auth-handoff.html?next=' + encodeURIComponent(location.pathname + location.search));
    return true;
  }

  function _openModal() {
    if (_tryHandoff()) return;
    _ensureModal();
    const modal = document.getElementById('auth-modal');
    if (modal) {
      modal.classList.remove('hidden');
      _showStep(_codeEmail ? 'code' : 'email');
    }
  }

  function _closeModal() {
    const modal = document.getElementById('auth-modal');
    if (modal) modal.classList.add('hidden');
    _clearAuthError();
  }

  function _authErrorText(error) {
    const code = error?.code || '';
    if (code === 'otp_expired') return _t(
      'That code is wrong or has expired. Check the latest email, or resend the code.',
      '验证码不对或已过期。请看最新一封邮件，或点「重新发送」。');
    if (code === 'over_email_send_rate_limit' || error?.status === 429) return _t(
      'Too many emails just now. Please wait a minute and try again.', '发送太频繁了，请等一分钟再试。');
    if (code === 'email_address_invalid' || code === 'validation_failed') return _t(
      'Please check the email address.', '请检查邮箱地址是否正确。');
    return error?.message || _t('Something went wrong. Please try again.', '出错了，请重试。');
  }

  function _setAuthError(msg) {
    const el = document.getElementById('auth-error');
    if (el) { el.textContent = msg; el.classList.remove('hidden'); }
  }

  function _clearAuthError() {
    const el = document.getElementById('auth-error');
    if (el) { el.textContent = ''; el.classList.add('hidden'); }
  }

  function _setLoading(loading) {
    ['auth-send-code-btn', 'auth-verify-btn', 'auth-resend-btn', 'auth-google-btn'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.disabled = loading;
    });
  }

  // ── 事件绑定（DOM 已 ready 则立即执行，否则等待）────────────────────────
  function _bindEvents() {
    document.getElementById('auth-btn')?.addEventListener('click', () => _openModal());

    // 头像点击：切换下拉菜单
    document.getElementById('auth-avatar')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const dropdown = document.getElementById('auth-dropdown');
      if (dropdown) dropdown.classList.toggle('hidden');
    });

    // 点击页面其他区域关闭下拉
    document.addEventListener('click', () => {
      document.getElementById('auth-dropdown')?.classList.add('hidden');
    });

    // 登出按钮
    document.getElementById('auth-logout-btn')?.addEventListener('click', async () => {
      await sb.auth.signOut();
      document.getElementById('auth-dropdown')?.classList.add('hidden');
    });
  }

  // DOMContentLoaded 可能已经触发（async IIFE 加载 SDK 有延迟），直接判断
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _bindEvents);
  } else {
    _bindEvents();
  }

  if (new URLSearchParams(window.location.search).get('login') === '1' && !_session?.user) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => _openModal(), {once:true});
    else _openModal();
  }

  // ── 动态加载脚本 ──────────────────────────────────────────────────────────
  function _loadScript(src) {
    return new Promise((resolve, reject) => {
      if (document.querySelector(`script[src="${src}"]`)) return resolve();
      const s = document.createElement('script');
      s.src = src; s.onload = resolve; s.onerror = reject;
      document.head.appendChild(s);
    });
  }
})();
