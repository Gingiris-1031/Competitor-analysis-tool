// i18n: zh pages set window._ANALOOK_LANG='zh' before loading shared JS.
// TAAFT rejected the EN site twice for Chinese strings in dynamic UI (2026-07-07).
var _LANG_ZH = (typeof window !== 'undefined') && (window._ANALOOK_LANG === 'zh' || location.pathname.startsWith('/zh'));
var _t = _t || function (en, zh) { return _LANG_ZH ? zh : en; };
let currentJobId = null;
window.currentJobId = null;
let analysisStartTime = null;
let timerInterval = null;
let currentMode = 'url'; // 'url' | 'text' | 'pdf'

function setCurrentJobId(jobId) {
    currentJobId = jobId || null;
    // Language navigation lives in the page shell, so expose only this small
    // piece of state instead of making the whole app module global.
    window.currentJobId = currentJobId;
}

// ── URL validation ──────────────────────────────────────────────────────────
function normalizeUrl(raw) {
    raw = raw.trim();
    if (!raw) return null;
    if (!/^https?:\/\//i.test(raw)) raw = 'https://' + raw;
    try { new URL(raw); return raw; } catch { return null; }
}

function normalizeGithubRepo(raw) {
    const normalized = normalizeUrl(raw);
    if (!normalized) return null;
    try {
        const url = new URL(normalized);
        const parts = url.pathname.replace(/\.git$/, '').split('/').filter(Boolean);
        if (!/(^|\.)github\.com$/i.test(url.hostname) || parts.length !== 2) return null;
        return `https://github.com/${parts[0]}/${parts[1]}`;
    } catch (_) {
        return null;
    }
}

function isOssAttributionMode() {
    return new URLSearchParams(window.location.search).has('oss_repo');
}

function showError(msg) {
    const el = document.getElementById('error-msg');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('hidden');
}
function clearError() {
    const el = document.getElementById('error-msg');
    if (el) el.classList.add('hidden');
}

// ── Mode switching ───────────────────────────────────────────────────────────
function switchMode(mode) {
    currentMode = mode;
    clearError();
    const modes = ['url', 'text', 'pdf'];
    modes.forEach(m => {
        const tab = document.getElementById(`tab-${m}`);
        const panel = document.getElementById(`panel-${m}`);
        if (tab) {
            tab.classList.toggle('bg-blue-600', m === mode);
            tab.classList.toggle('text-white', m === mode);
            tab.classList.toggle('text-gray-400', m !== mode);
            tab.classList.toggle('bg-gray-800', m !== mode);
        }
        if (panel) panel.classList.toggle('hidden', m !== mode);
    });
}

// ── Example chips ───────────────────────────────────────────────────────────
function fillExample(domain) {
    const input = document.getElementById('url-input');
    if (!input) return;
    input.value = domain;
    _syncUrlPrefix();
    input.focus();
    clearError();
    suggestCompetitors(domain);
}

// Prefill competitors so a user only has to type their own URL.
let _autoCompetitors = '';
let _suggestSeq = 0;
function _competitorHint(text) {
    let hint = document.getElementById('competitor-hint');
    const row = document.getElementById('competitor-row');
    if (!hint && row) {
        hint = document.createElement('p');
        hint.id = 'competitor-hint';
        hint.className = 'text-xs text-[color:var(--ink-muted)] -mt-1 mb-3 text-left pl-5';
        row.insertAdjacentElement('afterend', hint);
    }
    if (hint) hint.textContent = text || '';
}
async function suggestCompetitors(rawUrl) {
    if (isOssAttributionMode()) return;
    const compInput = document.getElementById('competitor-input');
    const url = normalizeUrl(rawUrl || '');
    if (!compInput || !url) return;
    const current = compInput.value.trim();
    if (current && current !== _autoCompetitors) return;
    if (current) compInput.value = '';
    _autoCompetitors = '';
    const seq = ++_suggestSeq;
    _competitorHint(_t('Finding competitors…', '正在找竞品…'));
    try {
        const resp = await fetch('/api/v2/competitor-suggestions?url=' + encodeURIComponent(url));
        const data = await resp.json().catch(() => ({}));
        if (seq !== _suggestSeq) return;
        const list = (data.competitors || []).slice(0, 3);
        if (compInput.value.trim()) { _competitorHint(''); return; }
        if (!list.length) {
            _competitorHint(_t('No obvious competitors found. Add 1–3 websites yourself.', '没找到明显的竞品，请手动填写 1–3 个官网。'));
            return;
        }
        _autoCompetitors = list.join(', ');
        compInput.value = _autoCompetitors;
        _competitorHint(_t('AI-suggested from the homepage and search overlap. Edit freely.', 'AI 根据官网和搜索重合度推荐，可直接修改。'));
    } catch (_) {
        if (seq === _suggestSeq) _competitorHint('');
    }
}

const _PENDING_PLAN_KEY = 'analook_pending_plan';
function _savePendingPlan() {
    if (isOssAttributionMode()) return;
    try {
        localStorage.setItem(_PENDING_PLAN_KEY, JSON.stringify({
            url: document.getElementById('url-input')?.value.trim() || '',
            competitors: document.getElementById('competitor-input')?.value.trim() || '',
            at: Date.now(),
        }));
    } catch (_) {}
}
function _restorePendingPlan() {
    try {
        const p = JSON.parse(localStorage.getItem(_PENDING_PLAN_KEY) || 'null');
        localStorage.removeItem(_PENDING_PLAN_KEY);
        if (!p || Date.now() - p.at > 30 * 60 * 1000) return false;
        const urlInput = document.getElementById('url-input');
        const compInput = document.getElementById('competitor-input');
        if (urlInput && p.url && !urlInput.value.trim()) { urlInput.value = p.url; _syncUrlPrefix(); }
        if (compInput && p.competitors) compInput.value = p.competitors;
        return !!(p.url && p.competitors);
    } catch (_) { return false; }
}

// The visible `https://` prefix is helpful when someone types a domain, but
// confusing when a full URL is pasted: it looked like `https://https://...`.
// Keep the input value untouched (normalization still happens on submit) and
// only hide the decorative prefix for complete URLs.
function _syncUrlPrefix() {
    if (isOssAttributionMode()) return;
    const input = document.getElementById('url-input');
    const prefix = document.getElementById('url-prefix');
    if (!input || !prefix) return;
    prefix.classList.toggle('hidden', /^https?:\/\//i.test(input.value.trim()));
}

// ── History (server-side when logged in, localStorage fallback) ────────────
const HISTORY_KEY = 'analook_history';
const MAX_HISTORY = 5;
// null = 未同步过，使用 localStorage; [] = 已同步且服务端为空，要显示空; [...] = 服务端数据
let _serverHistory = null;
let _historySyncSeq = 0; // 防止旧请求覆盖新请求 / 登出后回写

function saveToHistory(jobId, url, productName) {
    let hist = loadHistoryRaw();
    hist = hist.filter(h => h.jobId !== jobId);
    hist.unshift({ jobId, url, productName: productName || url, ts: Date.now() });
    hist = hist.slice(0, MAX_HISTORY);
    try { localStorage.setItem(HISTORY_KEY, JSON.stringify(hist)); } catch {}
    // 登录用户：乐观更新服务端缓存（按 jobId 去重，避免同 URL 多 job 误删）
    if (_serverHistory !== null) {
        _serverHistory = [
            { jobId, url, productName: productName || url, ts: Date.now() },
            ..._serverHistory.filter(h => h.jobId !== jobId),
        ].slice(0, MAX_HISTORY);
    }
    renderHistory();
}

function loadHistoryRaw() {
    try { return JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]'); } catch { return []; }
}

/**
 * 拉取服务端历史（登录用户）。
 * - 未登录：把 _serverHistory 置 null，回退到 localStorage
 * - 登录且同步成功：_serverHistory 设为数组（可为空数组）
 * - 网络错误：保持 _serverHistory 为 null（fallback localStorage）
 */
async function syncServerHistory() {
    const seq = ++_historySyncSeq;
    const token = window._analookAuth?.getToken?.();
    if (!token) {
        _serverHistory = null;
        renderHistory();
        return;
    }
    try {
        const res = await fetch('/api/v1/reports', { headers: { Authorization: `Bearer ${token}` } });
        // 如果中途有更新的 sync 请求/登出，丢弃这次结果
        if (seq !== _historySyncSeq) return;
        // 二次校验 token（防止 await 期间登出导致写入旧用户数据）
        if (!window._analookAuth?.getToken?.()) {
            _serverHistory = null;
            renderHistory();
            return;
        }
        if (!res.ok) {
            _serverHistory = null;
            renderHistory();
            return;
        }
        const data = await res.json();
        if (seq !== _historySyncSeq) return;
        _serverHistory = (data.reports || []).slice(0, MAX_HISTORY).map(r => {
            const t = r.created_at ? new Date(r.created_at).getTime() : NaN;
            return {
                jobId: r.id,
                url: r.url || '',
                productName: r.product_name || r.url || '',
                ts: Number.isFinite(t) ? t : Date.now(),
            };
        });
        renderHistory();
    } catch (e) {
        if (seq === _historySyncSeq) {
            _serverHistory = null;
            renderHistory();
        }
    }
}

function renderHistory() {
    // _serverHistory !== null 表示已同步成功（可能是空数组），此时不要回退 localStorage
    const hist = (_serverHistory !== null) ? _serverHistory : loadHistoryRaw();
    const section = document.getElementById('history-section');
    const list = document.getElementById('history-list');
    if (!section || !list || hist.length === 0) {
        if (section) section.classList.add('hidden');
        return;
    }
    section.classList.remove('hidden');
    list.innerHTML = hist.map(h => {
        const ago = formatAgo(h.ts);
        return `<div class="history-item flex items-center justify-between cursor-pointer transition-colors" onclick="openHistoryReport('${esc(h.jobId)}')">
            <div>
                <span class="history-title text-sm font-medium">${esc(h.productName)}</span>
                <span class="history-url ml-2 text-xs">${esc(h.url)}</span>
            </div>
            <span class="history-ago text-xs flex-shrink-0 ml-4">${ago}</span>
        </div>`;
    }).join('');
}

function formatAgo(ts) {
    const s = Math.round((Date.now() - ts) / 1000);
    if (s < 60) return _t(`${s}s ago`, `${s}秒前`);
    if (s < 3600) return _t(`${Math.round(s/60)}m ago`, `${Math.round(s/60)}分钟前`);
    if (s < 86400) return _t(`${Math.round(s/3600)}h ago`, `${Math.round(s/3600)}小时前`);
    return _t(`${Math.round(s/86400)}d ago`, `${Math.round(s/86400)}天前`);
}

// ── Analysis start ──────────────────────────────────────────────────────────
async function startGrowthPlan(ownUrl) {
    const compInput = document.getElementById('competitor-input');
    const competitors = (compInput?.value || '').trim();
    if (!competitors) {
        showError(_t('Add 1–3 competitor websites, separated by commas.', '请填写 1–3 个竞品官网，用逗号分隔。'));
        compInput?.focus();
        return;
    }
    const btn = document.getElementById('start-btn');
    btn.disabled = true;
    try {
        const resp = await fetch('/api/v2/growth-plan', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${window._analookAuth?.getToken() || ''}` },
            body: JSON.stringify({
                own_url: ownUrl,
                own_name: document.getElementById('name-input')?.value.trim() || '',
                competitor_urls: competitors,
                lang: _LANG_ZH ? 'zh' : 'en',
            }),
        });
        const data = await resp.json().catch(() => ({}));
        if (resp.status === 401) { window._analookAuth?.showModal(); return; }
        if (resp.status === 402) { showUpgradeModal(); return; }
        if (!resp.ok) { showError(data.error || data.detail || _t(`Server error ${resp.status}`, `服务器错误 ${resp.status}`)); return; }
        window.analookTrack?.('report_generation_started', { surface: 'growth_plan', report_lang: window._ANALOOK_LANG || 'en' });
        window.location.href = (_LANG_ZH ? '/zh/growth-plan.html' : '/growth-plan.html') + '?job=' + encodeURIComponent(data.job_id);
    } finally {
        btn.disabled = false;
    }
}

async function startAnalysis() {
    if (currentMode === 'text') return startTextAnalysis();
    if (currentMode === 'pdf') return startPdfAnalysis();

    clearError();

    // ── Auth 检查：未登录则弹出登录框 ─────────────────────────────────────
    if (window._analookAuth && !window._analookAuth.user) {
        _savePendingPlan();
        window._analookAuth.showModal();
        return;
    }

    const rawUrl = document.getElementById('url-input').value.trim();
    const normalized = isOssAttributionMode() ? normalizeGithubRepo(rawUrl) : normalizeUrl(rawUrl);
    if (!normalized) {
        showError(isOssAttributionMode()
            ? _t('Enter a valid GitHub repository, e.g. github.com/openagents-org/openagents', '请输入有效的 GitHub 仓库，例如 github.com/openagents-org/openagents')
            : _t('Enter a valid competitor URL, e.g. lovable.dev or https://linear.app', '请输入有效的竞品网址，例如 lovable.dev 或 https://linear.app'));
        document.getElementById('url-input').focus();
        return;
    }
    if (!isOssAttributionMode()) return startGrowthPlan(normalized);
    const repoName = isOssAttributionMode() ? normalized.split('/').pop() : null;
    const name = document.getElementById('name-input').value.trim() || repoName || null;
    if (isOssAttributionMode()) {
        window.analookTrack?.('oss_full_report_unlocked', { report_lang: window._ANALOOK_LANG || 'en' });
    }
    window.analookTrack?.('report_generation_started', {
        surface: isOssAttributionMode() ? 'oss_attribution' : 'competitor_report',
        report_lang: window._ANALOOK_LANG || 'en',
    });
    _beginProgress(isOssAttributionMode()
        ? _t('⭐ Reconstructing open-source growth evidence...', '⭐ 正在还原开源项目增长证据...')
        : _t('Analyzing competitor website...', '正在分析竞品官网...'));

    // 附带 Auth token
    const token = window._analookAuth?.getToken();
    const authHeaders = token ? { 'Authorization': `Bearer ${token}` } : {};

    try {
        const resp = await fetch('/api/analyze', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...authHeaders },
            body: JSON.stringify({ url: normalized, product_name: name, lang: window._ANALOOK_LANG || 'en' }),
        });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            // 积分不足 → 友好提示
            if (resp.status === 402) {
                _abortProgress('');
                showUpgradeModal();
                return;
            }
            // 未登录 → 弹出登录框
            if (resp.status === 401) {
                _abortProgress('');
                window._analookAuth?.showModal();
                return;
            }
            throw new Error(err.detail || _t(`Server error ${resp.status}`, `服务器错误 ${resp.status}`));
        }
        const data = await resp.json();
        setCurrentJobId(data.job_id);
        saveToHistory(data.job_id, normalized, name || normalized);
        pollStatus();
    } catch (e) {
        _abortProgress(_t('Failed to start: ', '启动失败：') + e.message);
    }
}

async function startTextAnalysis() {
    clearError();
    const text = (document.getElementById('text-input')?.value || '').trim();
    const name = (document.getElementById('text-name-input')?.value || '').trim() || _t('Product', '产品');
    if (!text || text.length < 30) {
        showError(_t('Please enter a product description of at least 30 characters', '请输入至少 30 个字的产品描述'));
        return;
    }
    _beginProgress(_t('📝 Analyzing product description...', '📝 正在分析产品描述...'));
    try {
        const resp = await fetch('/api/analyze-text', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text, product_name: name }),
        });
        if (!resp.ok) throw new Error(_t(`Server error ${resp.status}`, `服务器错误 ${resp.status}`));
        const data = await resp.json();
        setCurrentJobId(data.job_id);
        saveToHistory(data.job_id, _t(`[text] ${name}`, `[描述] ${name}`), name);
        pollStatus();
    } catch (e) {
        _abortProgress(_t('Failed to start: ', '启动失败：') + e.message);
    }
}

async function startPdfAnalysis() {
    clearError();
    const fileInput = document.getElementById('pdf-input');
    const file = fileInput?.files?.[0];
    if (!file) { showError(_t('Please choose a PDF file', '请选择一个 PDF 文件')); return; }
    if (file.size > 20 * 1024 * 1024) { showError(_t('PDF must be under 20MB', 'PDF 文件不能超过 20MB')); return; }
    const name = (document.getElementById('pdf-name-input')?.value || '').trim() || file.name.replace('.pdf', '');
    _beginProgress(_t('📄 Parsing PDF content...', '📄 正在解析 PDF 内容...'));
    try {
        const form = new FormData();
        form.append('file', file);
        form.append('product_name', name);
        const resp = await fetch('/api/analyze-pdf', { method: 'POST', body: form });
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.error || _t(`Server error ${resp.status}`, `服务器错误 ${resp.status}`));
        }
        const data = await resp.json();
        setCurrentJobId(data.job_id);
        saveToHistory(data.job_id, `[PDF] ${name}`, name);
        pollStatus();
    } catch (e) {
        _abortProgress(_t('Failed to start: ', '启动失败：') + e.message);
    }
}

function _beginProgress(label) {
    const btn = document.getElementById('start-btn');
    btn.disabled = true;
    btn.textContent = _t('Analyzing...', '分析中...');

    document.getElementById('hero-section')?.classList.add('hidden');
    document.getElementById('history-section')?.classList.add('hidden');
    document.getElementById('input-section').classList.add('hidden');
    document.getElementById('progress-section').classList.remove('hidden');
    document.getElementById('report-section').classList.add('hidden');
    document.getElementById('cancel-btn')?.classList.remove('hidden');

    const progLabel = document.getElementById('prog-label');
    if (progLabel) progLabel.textContent = label;

    document.querySelectorAll('.prog-bar-fill').forEach(b => {
        b.style.width = '0%';
        b.className = 'prog-bar-fill h-full bg-blue-500 rounded-full transition-all duration-500';
    });
    document.querySelectorAll('.status-icon').forEach(i => { i.textContent = '⏳'; i.dataset.status = 'pending'; });

    analysisStartTime = Date.now();
    startTimer();
}

function _abortProgress(msg) {
    showError(msg);
    const btn = document.getElementById('start-btn');
    btn.disabled = false;
    btn.innerHTML = _t('🚀 Start Analysis', '🚀 开始调研');
    stopTimer();
    document.getElementById('progress-section').classList.add('hidden');
    document.getElementById('input-section').classList.remove('hidden');
    document.getElementById('hero-section')?.classList.remove('hidden');
    document.getElementById('cancel-btn')?.classList.add('hidden');
    renderHistory();
}

// ── Cancel analysis ──────────────────────────────────────────────────────────
async function cancelAnalysis() {
    if (!currentJobId) return;
    const btn = document.getElementById('cancel-btn');
    if (btn) { btn.disabled = true; btn.textContent = _t('Cancelling...', '取消中...'); }
    try {
        await fetch(`/api/cancel/${currentJobId}`, { method: 'POST' });
    } catch {}
    // Reset UI
    const startBtn = document.getElementById('start-btn');
    if (startBtn) { startBtn.disabled = false; startBtn.innerHTML = _t('🚀 Start Analysis', '🚀 开始调研'); }
    stopTimer();
    document.getElementById('progress-section').classList.add('hidden');
    document.getElementById('input-section').classList.remove('hidden');
    document.getElementById('hero-section')?.classList.remove('hidden');
    if (btn) { btn.classList.add('hidden'); btn.disabled = false; btn.textContent = _t('⏹ Stop', '⏹ 停止分析'); }
    setCurrentJobId(null);
    renderHistory();
}

// ── Timer ───────────────────────────────────────────────────────────────────
function startTimer() {
    if (timerInterval) clearInterval(timerInterval);
    timerInterval = setInterval(() => {
        const elapsed = Math.round((Date.now() - analysisStartTime) / 1000);
        const el = document.getElementById('prog-timer');
        if (el) el.textContent = _t(`Elapsed ${elapsed}s`, `已用时 ${elapsed} 秒`);
    }, 1000);
}

function stopTimer() {
    if (timerInterval) { clearInterval(timerInterval); timerInterval = null; }
    const elapsed = Math.round((Date.now() - analysisStartTime) / 1000);
    const el = document.getElementById('prog-timer');
    if (el) el.textContent = _t(`Done in ${elapsed}s`, `完成，共用时 ${elapsed} 秒`);
}

// ── Poll status ─────────────────────────────────────────────────────────────
async function pollStatus() {
    if (!currentJobId) return;
    try {
        const resp = await fetch(`/api/status/${currentJobId}`);
        const data = await resp.json();
        const statusMap = { pending: [0, '⏳'], running: [50, '🔄'], done: [100, '✅'], error: [100, '❌'] };
        for (const [key, status] of Object.entries(data.progress || {})) {
            const el = document.getElementById(`prog-${key}`);
            if (!el) continue;
            const icon = el.querySelector('.status-icon');
            const bar = el.querySelector('.prog-bar-fill');
            const [, emoji] = statusMap[status] || [0, '⏳'];
            if (icon) { icon.textContent = emoji; icon.dataset.status = statusMap[status] ? status : 'pending'; }
            if (bar) {
                if (status === 'running') {
                    const elapsed = (Date.now() - analysisStartTime) / 1000;
                    const estimated = key === 'report' ? 25 : 20;
                    bar.style.width = Math.min(90, (elapsed / estimated) * 80 + 10) + '%';
                } else if (status === 'done') {
                    bar.style.width = '100%';
                    bar.classList.remove('bg-blue-500');
                    bar.classList.add('bg-green-500');
                } else if (status === 'error') {
                    bar.style.width = '100%';
                    bar.classList.remove('bg-blue-500');
                    bar.classList.add('bg-red-500');
                }
            }
        }
        // Progressive rendering: show completed sections while still running
        if (data.partial_results && data.status !== 'completed') {
            _renderPartialResults(data.partial_results);
        }

        if (data.status === 'completed') {
            stopTimer();
            document.getElementById('cancel-btn')?.classList.add('hidden');
            await loadReport();
        } else if (data.status === 'cancelled') {
            // already handled by cancelAnalysis()
        } else if (data.status === 'error') {
            stopTimer();
            document.getElementById('cancel-btn')?.classList.add('hidden');
            showError(_t('Something went wrong during analysis — refresh and retry', '分析过程中出错，请刷新重试'));
            const btn = document.getElementById('start-btn');
            if (btn) { btn.disabled = false; btn.innerHTML = _t('🚀 Start Analysis', '🚀 开始调研'); }
        } else {
            setTimeout(pollStatus, 1200);
        }
    } catch (e) {
        setTimeout(pollStatus, 2000);
    }
}

// ── Progressive rendering (show sections as they complete) ──────────────────
const _partialRendered = new Set();
function _renderPartialResults(partial) {
    // Show report section alongside progress
    const reportSec = document.getElementById('report-section');
    if (reportSec && reportSec.classList.contains('hidden')) {
        reportSec.classList.remove('hidden');
    }

    window.AnalookReportModules?.renderPartial(partial, _partialRendered);
}

// ── Load & render report ────────────────────────────────────────────────────
async function loadReport() {
    try {
        const resp = await fetch(`/api/report/${currentJobId}`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const report = await resp.json();
        if (report.error) throw new Error(report.error);

        document.getElementById('progress-section').classList.add('hidden');
        document.getElementById('report-section').classList.remove('hidden');
        document.getElementById('input-section').classList.add('hidden');

        // Save to history
        const meta = report.meta || {};
        const urlForHistory = meta.url || document.getElementById('url-input')?.value || '';
        if (urlForHistory && urlForHistory !== '—') saveToHistory(currentJobId, urlForHistory, meta.product_name);

        // Render summary card
        renderSummaryCard(report);
        if (typeof renderResearchMap === 'function') renderResearchMap(report);

        // Module registry owns renderer ordering and isolates section changes.
        if (!window.AnalookReportModules) throw new Error('Report module registry unavailable');
        window.AnalookReportModules.renderFull(report);

        _maybeShowLastCreditBanner();
        _renderPostReportCTA();
        window.analookTrack?.('report_generated', {
            surface: isOssAttributionMode() ? 'oss_attribution' : 'competitor_report',
            report_lang: meta.lang || window._ANALOOK_LANG || 'en',
        });

        if (isOssAttributionMode()) {
            sessionStorage.setItem('analook_oss_value_completed', sessionStorage.getItem('analook_oss_repo') || '1');
            window.analookTrack?.('oss_preview_completed', {
                report_lang: meta.lang || window._ANALOOK_LANG || 'en',
            });
        }

        document.getElementById('hero-section')?.classList.add('hidden');

        const btn = document.getElementById('start-btn');
        if (btn) { btn.disabled = false; btn.innerHTML = _t('🚀 Start Analysis', '🚀 开始调研'); }
    } catch (e) {
        showError(_t('Failed to load report: ', '加载报告失败：') + e.message);
        const btn = document.getElementById('start-btn');
        if (btn) { btn.disabled = false; btn.innerHTML = _t('🚀 Start Analysis', '🚀 开始调研'); }
    }
}

// ── Summary card ────────────────────────────────────────────────────────────
function renderSummaryCard(report) {
    const el = document.getElementById('section-summary-card');
    if (!el) return;
    const s = report.sections || {};
    const traffic = s.traffic_analysis?.domain_rank || {};
    const social = s.social_media?.channels || {};
    const ph = s.producthunt || {};
    const ws = s.website_analysis || {};

    const monthlyTraffic = traffic.organic_traffic || 0;
    const twitterChannel = social.twitter || social.x || {};
    const twitterFollowers = twitterChannel.detected
        && twitterChannel.verification?.status === 'verified'
        && twitterChannel.followers
        ? twitterChannel.followers
        : 0;
    const phScore = ph.found ? ph.votes : null;
    const firstSeen = ws.first_seen || '—';

    const twStr = twitterFollowers ? fmtNum(twitterFollowers) : '—';
    const trafficStr = monthlyTraffic ? fmtNum(monthlyTraffic) + '/mo' : '—';
    const phStr = phScore ? `⬆${fmtNum(phScore)}` : _t('Not launched', '未上线');
    const verifiedSocialCount = Object.values(social).filter(ch =>
        ch?.detected === true && ch?.verification?.status === 'verified').length;
    const verifiedMediaCount = [
        ...(s.pr_news?.hn_posts || []), ...(s.pr_news?.news_articles || []),
        ...(s.pr_news?.press_mentions || []),
    ].filter(item => item?.verification?.status === 'verified').length;
    const seoKeywords = [
        ...(s.traffic_analysis?.top_keywords?.product_keywords || []),
        ...(s.traffic_analysis?.top_keywords?.non_branded_keywords || []),
    ];
    const seoOpportunity = seoKeywords
        .filter(k => Number(k.position || 0) > 10 && Number(k.search_volume || 0) > 0)
        .sort((a, b) => Number(b.search_volume || 0) - Number(a.search_volume || 0))[0];
    const nextActions = [];
    if (!verifiedSocialCount) nextActions.push(_t(
        'Claim official social identity: publish sameAs metadata and footer links, then build one repeatable channel before expanding.',
        '先补官方社媒身份：在官网增加 sameAs 结构化数据与页脚官方链接，再集中经营一个可重复的主渠道。'
    ));
    if (!verifiedMediaCount) nextActions.push(_t(
        'Create one evidence-rich launch story with a measurable result, then pitch two communities where target users already gather.',
        '制作一份带量化结果的发布故事，再投向目标用户已聚集的两个社区，先验证真实讨论而不是追求泛曝光。'
    ));
    if (seoOpportunity) nextActions.push(_t(
        `Move “${seoOpportunity.keyword}” from #${seoOpportunity.position} toward page one with one intent-matched landing page and internal links.`,
        `围绕“${seoOpportunity.keyword}”（当前 #${seoOpportunity.position}）制作一页匹配搜索意图的落地页并补内部链接，优先推进到首页。`
    ));
    if (!nextActions.length) nextActions.push(_t(
        'Choose the strongest verified channel and attach a conversion CTA plus a 14-day measurement window.',
        '选择最强的已验证渠道，补上明确转化 CTA，并用 14 天窗口验证点击到注册的转化。'
    ));

    el.innerHTML = `
    <div class="card-cream p-5 mb-6">
        <div class="flex flex-wrap items-end justify-between gap-2 mb-3">
            <div>
                <div class="text-xs text-[color:var(--accent)] uppercase tracking-wider">${_t("Decision context", "决策背景")}</div>
                <div class="text-sm text-[color:var(--ink-muted)] mt-1">${_t("Observed public signals — estimates are labeled and missing data stays blank.", "公开信号快照——估算值会明确标注，缺失数据保持为空。")}</div>
            </div>
        </div>
        <div class="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div class="card-cream-subtle p-3">
                <div class="text-xs text-[color:var(--ink-muted)] mb-1" data-field-help="organic_search_estimate">${_t("Organic search estimate", "有机搜索流量估算")}</div>
                <div class="text-xl font-bold text-[color:var(--ink)]">${trafficStr}</div>
                <div class="text-xs text-[color:var(--ink-faint)] mt-0.5">${_t("Estimated from keyword rankings", "基于关键词排名估算")}</div>
            </div>
            <div class="card-cream-subtle p-3">
                <div class="text-xs text-[color:var(--ink-muted)] mb-1" data-field-help="twitter_followers">${_t("Twitter followers", "Twitter 粉丝")}</div>
                <div class="text-xl font-bold text-[color:var(--ink)]">${twStr}</div>
            </div>
            <div class="card-cream-subtle p-3">
                <div class="text-xs text-[color:var(--ink-muted)] mb-1" data-field-help="product_hunt_votes">Product Hunt</div>
                <div class="text-xl font-bold text-[color:var(--ink)]">${phStr}</div>
            </div>
            <div class="card-cream-subtle p-3">
                <div class="text-xs text-[color:var(--ink-muted)] mb-1" data-field-help="first_seen">${_t("First seen", "首次出现")}</div>
                <div class="text-xl font-bold text-[color:var(--ink)]">${esc(firstSeen)}</div>
            </div>
        </div>
        <div class="mt-4 pt-4 border-t border-[color:var(--warm-border)]">
            <div class="text-xs font-semibold text-[color:var(--accent)] mb-2">${_t('Recommended next moves', '建议优先执行')}</div>
            <ol class="space-y-2">${nextActions.slice(0, 3).map((action, i) => `<li class="text-sm leading-relaxed text-[color:var(--ink)]"><span class="font-mono text-[color:var(--accent)] mr-2">${i + 1}</span>${esc(action)}</li>`).join('')}</ol>
        </div>
    </div>`;
}

function fmtNum(n) {
    n = Number(n);
    if (isNaN(n)) return '—';
    if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
    return String(n);
}

// ── New analysis ────────────────────────────────────────────────────────────
function newAnalysis() {
    document.getElementById('report-section').classList.add('hidden');
    document.getElementById('input-section').classList.remove('hidden');
    document.getElementById('hero-section')?.classList.remove('hidden');
    document.getElementById('url-input').value = '';
    document.getElementById('name-input').value = '';
    clearError();
    renderHistory();
    window.scrollTo({ top: 0, behavior: 'smooth' });
}

// ── Load shared report ──────────────────────────────────────────────────────
function openHistoryReport(jobId) {
    if (/^(gp|ga|qs)-[0-9a-f]{10}$/.test(jobId)) {
        location.href = (_LANG_ZH ? '/zh' : '') + '/growth-plan.html?job=' + encodeURIComponent(jobId);
        return;
    }
    loadSharedReport(jobId);
}

async function loadSharedReport(jobId) {
    setCurrentJobId(jobId);
    document.getElementById('input-section').classList.add('hidden');
    document.getElementById('hero-section')?.classList.add('hidden');
    document.getElementById('history-section')?.classList.add('hidden');
    document.getElementById('progress-section').classList.add('hidden');
    await loadReport();
}

// ── Export & share ──────────────────────────────────────────────────────────
async function exportMarkdown() {
    if (!currentJobId) return;
    try {
        const resp = await fetch(`/api/export/${currentJobId}`);
        if (!resp.ok) {
            const data = await resp.json().catch(() => ({}));
            showError(data.error || _t('Export failed — report not ready yet', '导出失败，报告尚未生成'));
            return;
        }
        const text = await resp.text();
        const blob = new Blob([text], { type: 'text/markdown; charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `analook_report.md`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
    } catch (e) {
        showError(_t('Export failed: ', '导出失败：') + e.message);
    }
}

async function shareReport() {
    if (!currentJobId) return;
    const btn = document.getElementById('share-btn');
    try {
        const resp = await fetch(`/api/share/${currentJobId}`);
        const data = await resp.json();
        if (data.error) { showError(_t('Share failed: ', '分享失败: ') + data.error); return; }
        const fullUrl = `${window.location.origin}${data.share_url}`;
        if (navigator.clipboard) {
            await navigator.clipboard.writeText(fullUrl);
        } else {
            prompt(_t('Copy share link:', '复制分享链接：'), fullUrl);
        }
        const orig = btn.innerHTML;
        btn.innerHTML = _t('✅ Copied', '✅ 已复制');
        btn.classList.add('bg-green-900', 'border-green-700');
        setTimeout(() => { btn.innerHTML = orig; btn.classList.remove('bg-green-900', 'border-green-700'); }, 3000);
    } catch (e) {
        showError(_t('Share failed: ', '分享失败：') + e.message);
    }
}

// ── Helpers ─────────────────────────────────────────────────────────────────
function esc(s) {
    if (s == null) return '';
    const d = document.createElement('div');
    d.textContent = String(s);
    return d.innerHTML;
}

// ── Init ─────────────────────────────────────────────────────────────────────
window._doCheckout = async function (plan) {
    if (sessionStorage.getItem('analook_entry_source') === 'oss_attribution') {
        window.analookTrack?.(plan === 'single_report' ? 'oss_single_report_checkout_started' : 'oss_pro_checkout_started', { plan });
    }
    window.analookTrack?.('checkout_started', { plan, placement: 'upgrade_modal' });
    const headers = {'Content-Type': 'application/json'};
    const token = window._analookAuth?.getToken?.();
    if (token) headers['Authorization'] = 'Bearer ' + token;
    try {
        hideUpgradeModal();
        const resp = await fetch('/api/checkout', {
            method: 'POST', headers,
            body: JSON.stringify({
                plan,
                success_url: window.location.origin + (_LANG_ZH ? '/zh/workspace.html' : '/workspace.html') + '?payment=success&plan=' + plan,
                cancel_url: window.location.origin + (_LANG_ZH ? '/zh/workspace.html' : '/workspace.html') + '?payment=canceled',
            }),
        });
        const data = await resp.json();
        if (data.url) window.location.href = data.url;
        else alert('Error: ' + (data.error || 'Unknown'));
    } catch(e) { alert('Network error: ' + e.message); }
};

document.addEventListener('DOMContentLoaded', () => {
    const mainUrlInput = document.getElementById('url-input');
    mainUrlInput?.addEventListener('keypress', e => {
        if (e.key === 'Enter') startAnalysis();
    });
    mainUrlInput?.addEventListener('input', _syncUrlPrefix);
    _syncUrlPrefix();
    document.getElementById('text-input')?.addEventListener('keydown', e => {
        if (e.key === 'Enter' && e.ctrlKey) startAnalysis();
    });

    renderHistory();
    // 暴露给 auth.js 调用：首次同步交给 auth.js 的 onAuthStateChange 触发
    window.syncServerHistory = syncServerHistory;

    // Preserve the landing-page source through auth, report generation and
    // checkout. Prefill without spending a credit automatically.
    const entryParams = new URLSearchParams(window.location.search);
    const requestedUrl = entryParams.get('url');
    if (requestedUrl && mainUrlInput) { mainUrlInput.value = requestedUrl.slice(0, 2048); _syncUrlPrefix(); }
    if (!entryParams.get('oss_repo')) {
        if (_restorePendingPlan()) {
            _competitorHint(_t('Your inputs are kept — click Generate plan to start.', '刚才填的内容都保留了，点“生成方案”即可开始。'));
            document.getElementById('start-btn')?.focus();
        } else if (mainUrlInput?.value.trim()) {
            suggestCompetitors(mainUrlInput.value);
        }
        let _suggestTimer = null;
        mainUrlInput?.addEventListener('input', () => {
            clearTimeout(_suggestTimer);
            _suggestTimer = setTimeout(() => suggestCompetitors(mainUrlInput.value), 700);
        });
    }
    const ossRepo = normalizeGithubRepo(entryParams.get('oss_repo') || '');
    if (ossRepo) {
        sessionStorage.setItem('analook_entry_source', 'oss_attribution');
        sessionStorage.setItem('analook_oss_repo', ossRepo);
        const urlInput = document.getElementById('url-input');
        if (urlInput) urlInput.value = ossRepo;
        const heroTitle = document.getElementById('hero-title');
        const heroCopy = document.getElementById('hero-copy');
        const heroNote = document.getElementById('hero-note');
        const ossEntry = document.getElementById('oss-homepage-entry');
        const urlPrefix = document.getElementById('url-prefix');
        const sampleChips = document.getElementById('sample-chips');
        const advancedInput = document.getElementById('advanced-input');
        const startBtn = document.getElementById('start-btn');
        if (heroTitle) heroTitle.innerHTML = _t(
            'Find what drove<br>their <span class="italic">GitHub stars</span>',
            '找到真正推动<br><span class="italic">GitHub Star</span> 的增长来源'
        );
        if (heroCopy) heroCopy.textContent = _t(
            'Analook reconstructs growth stages, channels and influential content with original links, evidence scores and explicit uncertainty.',
            'Analook 自动还原增长阶段、分发渠道与关键传播内容，并提供内容原链、证据评分和明确的不确定性说明。'
        );
        if (heroNote) {
            heroNote.textContent = _t('Open-source Growth Attribution · repository detected', '开源增长归因模式 · 已识别 GitHub 仓库');
            heroNote.classList.add('font-medium');
        }
        if (ossEntry) ossEntry.classList.add('hidden');
        if (urlPrefix) urlPrefix.classList.add('hidden');
        if (sampleChips) sampleChips.classList.add('hidden');
        if (advancedInput) advancedInput.classList.add('hidden');
        document.getElementById('competitor-row')?.classList.add('hidden');
        document.getElementById('plan-note')?.classList.add('hidden');
        if (urlInput) urlInput.placeholder = 'github.com/owner/repository';
        if (startBtn) startBtn.textContent = _t('Analyze OSS growth →', '开始开源增长归因 →');
        window.analookTrack?.('oss_main_product_arrived', {
            report_lang: window._ANALOOK_LANG || 'en',
        });
    }

    const pathMatch = window.location.pathname.match(/^(?:\/zh)?\/report\/([a-f0-9]+)/);
    if (pathMatch) {
        const jobId = pathMatch[1];
        loadSharedReport(jobId).catch(() => {
            // Friendly 404 — common cause is a report from before the
            // Supabase persistence fix (job_ids in old localStorage history
            // point to reports that never made it to the server).
            document.querySelector('main').innerHTML = `
                <div class="max-w-2xl mx-auto py-12 px-6 text-center">
                    <div class="text-5xl mb-4">📭</div>
                    <h2 class="text-xl font-semibold text-white mb-3">This report can't be loaded</h2>
                    <p class="text-gray-400 leading-relaxed mb-6">
                        Job <code class="bg-gray-800 px-2 py-0.5 rounded text-blue-300">${esc(jobId)}</code>
                        wasn't found on the server. It may have expired,
                        or it was generated during a backend issue
                        (April 2026 Supabase mis-config — reports from that
                        window weren't persisted).
                    </p>
                    <a href="/" class="inline-block bg-blue-600 hover:bg-blue-500 text-white font-medium px-5 py-2.5 rounded-lg">
                        ← Run a fresh analysis
                    </a>
                </div>`;
        });
    }
});

// ── Upgrade modal ────────────────────────────────────────────────────────────────────────────
function showUpgradeModal() {
    const modal = document.getElementById('upgrade-modal');
    if (!modal) return;
    modal.classList.remove('hidden');
}

function hideUpgradeModal() {
    const modal = document.getElementById('upgrade-modal');
    if (modal) modal.classList.add('hidden');
}

// Wire up upgrade modal buttons
document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('upgrade-close-btn')?.addEventListener('click', hideUpgradeModal);
    document.getElementById('upgrade-modal')?.addEventListener('click', (e) => {
        if (e.target === e.currentTarget) hideUpgradeModal();
    });

    document.getElementById('upgrade-single-btn')?.addEventListener('click', () => window._doCheckout('topup_30'));
    document.getElementById('upgrade-pro-btn')?.addEventListener('click', () => window._doCheckout('pro'));
});

// ── Last-credit banner ────────────────────────────────────────────────────────────────────
async function _maybeShowLastCreditBanner() {
    const token = window._analookAuth?.getToken?.();
    if (!token) return;
    try {
        const res = await fetch('/api/me', { headers: { 'Authorization': 'Bearer ' + token }});
        if (!res.ok) return;
        const profile = await res.json();
        if (profile.credits_balance === 1 && profile.plan_type === 'free') {
            _showLastCreditBanner();
        }
    } catch(e) {}
}

async function _renderPostReportCTA() {
    const container = document.getElementById('post-report-cta-buttons');
    if (!container) return;

    const token = window._analookAuth?.getToken?.();
    let credits = null;
    let planType = 'free';

    if (token) {
        try {
            const res = await fetch('/api/me', { headers: { 'Authorization': 'Bearer ' + token }});
            if (res.ok) {
                const p = await res.json();
                credits = p.credits_balance;
                planType = p.plan_type;
            }
        } catch(e) {}
    }

    // Has credits left (or Pro) → show "Analyze another" button
    if (credits === null || credits > 0 || planType !== 'free') {
        container.innerHTML = `
            <button onclick="newAnalysis()" class="inline-flex items-center gap-2 bg-[color:var(--ink)] hover:bg-white text-[color:var(--bg)] font-medium text-sm px-6 py-3 rounded-full transition-colors">
                Analyze another competitor &rarr;
            </button>
            ${sessionStorage.getItem('analook_entry_source') === 'oss_attribution' ? `
            <a href="${_LANG_ZH ? '/zh/growth-audit.html' : '/growth-audit.html'}" onclick="window.analookTrack?.('oss_to_growth_audit_clicked', {placement:'post_report'})" class="inline-flex items-center gap-2 bg-[color:var(--cream-elev)] border border-[color:var(--warm-border)] text-[color:var(--ink)] font-medium text-sm px-6 py-3 rounded-full transition-colors">
                ${_t('Build a 30-day growth plan →', '生成 30 天增长计划 →')}
            </a>` : ''}`;
    } else {
        // No credits → show upgrade options
        container.innerHTML = `
            <button onclick="window._doCheckout('topup_30')" class="inline-flex items-center gap-2 bg-blue-600 hover:bg-blue-500 text-white font-semibold text-sm px-6 py-3 rounded-full transition-colors">
                Top up 330 credits &mdash; $30
            </button>
            <button onclick="showUpgradeModal()" class="inline-flex items-center gap-2 bg-[color:var(--cream-elev)] hover:bg-[color:var(--elev)] border border-[color:var(--warm-border)] text-[color:var(--ink)] font-medium text-sm px-6 py-3 rounded-full transition-colors">
                Pro &mdash; $29/mo &middot; 350 credits
            </button>`;
    }
}

function _showLastCreditBanner() {
    const existing = document.getElementById('last-credit-banner');
    if (existing) return;
    const banner = document.createElement('div');
    banner.id = 'last-credit-banner';
    banner.className = 'fixed bottom-0 left-0 right-0 bg-amber-900/95 border-t border-amber-700 px-4 py-3 z-40 flex items-center justify-between gap-3';
    banner.innerHTML = `
        <span class="text-amber-100 text-sm">⚡ <strong>1 free report left</strong> — make it count, or upgrade for more reports.</span>
        <div class="flex gap-2 flex-shrink-0">
            <button onclick="document.getElementById('last-credit-banner').remove()" class="text-amber-400 hover:text-amber-200 text-xs px-2 py-1">Dismiss</button>
            <button onclick="showUpgradeModal()" class="bg-amber-500 hover:bg-amber-400 text-white text-xs font-medium px-3 py-1.5 rounded-lg transition-colors">Upgrade →</button>
        </div>
    `;
    document.body.appendChild(banner);
}
