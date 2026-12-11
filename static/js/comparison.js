/**
 * Multi-competitor comparison page.
 *
 * Accepts 2–4 URLs or AnyRival report IDs and stacks them side by side.
 *
 * Raw URLs start a v2 quick scan each (POST /api/v2/quick-scan, quick_scan
 * credits, auth required) and poll /api/v2/report/{job_id}: every column shows
 * 3 sourced findings with confidence. Older report IDs still load their saved
 * report from /api/v1/report/{id} and fill the radar and metrics tables.
 */

const MAX_COLS = 4;
const MIN_COLS = 2;

// ── helpers ────────────────────────────────────────────────────────────────
const esc = s => (s ?? '').toString().replace(/[&<>"]/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;' }[c]));

function normalizeUrl(raw) {
    raw = (raw || '').trim();
    if (!raw) return null;
    // Accept bare domains
    if (!/^https?:\/\//i.test(raw)) raw = 'https://' + raw;
    try { new URL(raw); return raw; } catch { return null; }
}

function looksLikeJobId(s) {
    return /^[a-f0-9]{6,64}$/i.test((s || '').trim());
}

function looksLikeV2Id(s) {
    return /^(qs|ga|gp)-[a-f0-9]{10}$/i.test((s || '').trim());
}

const _ZH = location.pathname.startsWith('/zh');
const _authHeaders = () => {
    const token = window._analookAuth?.getToken?.();
    return token ? { Authorization: `Bearer ${token}` } : {};
};

function fmt(val, opts = {}) {
    if (val === null || val === undefined || val === '') return '—';
    if (typeof val === 'number') {
        if (opts.money) return '$' + val.toLocaleString();
        return val.toLocaleString();
    }
    if (typeof val === 'object') {
        // Unwrap nested dicts (same defensive pattern as render-traffic.js)
        const n = val.backlinks ?? val.total ?? val.count ?? val.value;
        if (typeof n === 'number') return opts.money ? '$' + n.toLocaleString() : n.toLocaleString();
        return '—';
    }
    return String(val);
}

function showErr(msg) {
    const el = document.getElementById('compare-err');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('hidden');
}
function clearErr() {
    const el = document.getElementById('compare-err');
    if (el) el.classList.add('hidden');
}

// ── input rows ─────────────────────────────────────────────────────────────
function addInputRow(prefill = '') {
    const container = document.getElementById('input-rows');
    if (!container) return;
    if (container.children.length >= MAX_COLS) return;
    const idx = container.children.length;
    const row = document.createElement('div');
    row.className = 'flex items-center gap-2';
    row.innerHTML = `
        <span class="text-xs text-gray-500 w-6">${idx + 1}.</span>
        <input type="text" placeholder="linear.app or 8-char job ID"
            class="flex-1 bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-blue-500"
            value="${esc(prefill)}" />
        <button class="remove-row text-xs text-gray-500 hover:text-red-400 px-2 py-1">✕</button>
    `;
    row.querySelector('.remove-row').addEventListener('click', () => {
        if (container.children.length > MIN_COLS) {
            row.remove();
            renumberRows();
        }
    });
    container.appendChild(row);
    renumberRows();
}

function renumberRows() {
    const rows = document.querySelectorAll('#input-rows > div');
    rows.forEach((r, i) => {
        const label = r.querySelector('span');
        if (label) label.textContent = `${i + 1}.`;
    });
}

function readInputs() {
    return [...document.querySelectorAll('#input-rows input')]
        .map(i => i.value.trim())
        .filter(Boolean);
}

// ── compare action ─────────────────────────────────────────────────────────
async function onCompareClick() {
    clearErr();
    const raw = readInputs();
    if (raw.length < MIN_COLS) return showErr(`At least ${MIN_COLS} competitors required`);
    if (raw.length > MAX_COLS) return showErr(`At most ${MAX_COLS} competitors per comparison`);

    // Classify each input: job_id | url
    const items = raw.map(v => {
        if (looksLikeV2Id(v)) return { kind: 'v2', value: v.trim(), label: v.trim() };
        if (looksLikeJobId(v)) return { kind: 'id', value: v, label: v };
        const u = normalizeUrl(v);
        if (!u) return { kind: 'error', value: v, label: v };
        return { kind: 'url', value: u, label: u.replace(/^https?:\/\//, '').replace(/\/$/, '') };
    });

    if (items.some(i => i.kind === 'error')) {
        return showErr('One or more inputs are not a valid URL or job ID');
    }

    // If any URLs present, require auth (analyses deduct credits)
    if (items.some(i => i.kind === 'url' || i.kind === 'v2')) {
        if (window._analookAuth && !window._analookAuth.user) {
            window._analookAuth.showModal();
            return;
        }
    }

    // Hide input panel, show status
    document.getElementById('input-panel').classList.add('hidden');
    const statusPanel = document.getElementById('status-panel');
    statusPanel.classList.remove('hidden');
    const statusList = document.getElementById('status-list');
    statusList.innerHTML = items.map((it, i) =>
        `<div id="st-${i}"><span class="text-gray-500">[${i + 1}]</span> ${esc(it.label)} — <span class="text-gray-400">queued…</span></div>`
    ).join('');

    // Kick off all jobs in parallel
    const reports = await Promise.all(items.map((it, i) => resolveReport(it, i)));

    if (reports.every(r => !r.report && !r.scan)) {
        showErr('All analyses failed. Check your URLs / credits and retry.');
        document.getElementById('input-panel').classList.remove('hidden');
        statusPanel.classList.add('hidden');
        return;
    }

    statusPanel.classList.add('hidden');
    renderCompareTable(reports);
    document.getElementById('result-panel').classList.remove('hidden');
}

/**
 * Set a row's status text. Accepts trusted HTML (allows <a> tags for
 * actionable links like "upgrade plan"). DO NOT pass user input or
 * server-returned strings to `text` — only hardcoded literals.
 */
function setRowStatus(idx, text, color = 'text-gray-400') {
    const el = document.getElementById(`st-${idx}`);
    if (!el) return;
    const span = el.querySelector('span:last-child');
    if (span) {
        span.className = color;
        span.innerHTML = text;
    }
}

/**
 * Resolve one input to a report.
 * Returns { idx, label, report } where report may be null on failure.
 */
async function resolveReport(item, idx) {
    try {
        let jobId = null;
        if (item.kind === 'id') {
            jobId = item.value;
            setRowStatus(idx, 'fetching cached report…');
        } else {
            let scanId = item.value;
            if (item.kind === 'url') {
                setRowStatus(idx, 'starting quick scan…');
                const res = await fetch('/api/v2/quick-scan', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', ..._authHeaders() },
                    body: JSON.stringify({ own_url: item.value, lang: _ZH ? 'zh' : 'en' }),
                });
                if (!res.ok) {
                    let msg;
                    if (res.status === 401) {
                        msg = '⚠️ Session expired — refresh the page and sign in again';
                        if (window._analookAuth?.showModal) window._analookAuth.showModal();
                    } else if (res.status === 402) {
                        msg = '💳 Out of credits — <a href="/pricing.html" class="underline">top up</a>';
                    } else {
                        let body = {};
                        try { body = await res.json(); } catch {}
                        msg = `Failed (${res.status})${body.error ? ': ' + esc(String(body.error).slice(0, 100)) : ''}`;
                    }
                    setRowStatus(idx, msg, 'text-red-400');
                    return { idx, label: item.label, report: null, error: res.status };
                }
                scanId = (await res.json()).job_id;
            }
            const scan = await pollReportV2(scanId, idx);
            return { idx, label: scan?.product?.name || item.label, report: null, scan, jobId: scanId };
        }
        setRowStatus(idx, 'loading report…');
        const r = await fetch(`/api/v1/report/${jobId}`);
        if (!r.ok) {
            setRowStatus(idx, `report ${jobId}: ${r.status}`, 'text-red-400');
            return { idx, label: item.label, report: null };
        }
        const report = await r.json();
        if (report.error) {
            setRowStatus(idx, `error: ${report.error}`, 'text-red-400');
            return { idx, label: item.label, report: null };
        }
        setRowStatus(idx, '✓ ready', 'text-green-400');
        return { idx, label: item.label, report, jobId };
    } catch (e) {
        setRowStatus(idx, `error: ${e.message || e}`, 'text-red-400');
        return { idx, label: item.label, report: null };
    }
}

async function pollReportV2(jobId, idx, maxMs = (/^qs-/i.test(jobId) ? 5 : 40) * 60 * 1000) {
    const start = Date.now();
    while (Date.now() - start < maxMs) {
        try {
            const res = await fetch(`/api/v2/report/${encodeURIComponent(jobId)}`, { headers: _authHeaders() });
            if (res.status === 404) { setRowStatus(idx, 'report not found', 'text-red-400'); return null; }
            if (res.ok) {
                const d = await res.json();
                if (d.status === 'completed' || d.status === 'below_bar') { setRowStatus(idx, '✓ ready', 'text-green-400'); return d; }
                if (d.status === 'failed') { setRowStatus(idx, 'scan failed — credits refunded', 'text-red-400'); return null; }
                setRowStatus(idx, `scanning… ${Math.round((Date.now() - start) / 1000)}s`);
            }
        } catch {}
        await new Promise(r => setTimeout(r, 4000));
    }
    setRowStatus(idx, 'timeout', 'text-red-400');
    return null;
}

// ── render compare ─────────────────────────────────────────────────────────
// 3 sections: AI verdict cards, strategy radar (6 dims), detailed metrics.
function renderCompareTable(reports) {
    const shown = reports.filter(r => r.report || r.scan);
    if (!shown.length) return;
    renderVerdicts(shown);
    const legacy = reports.filter(r => r.report);
    for (const id of ['radar-section', 'metrics-section']) document.getElementById(id)?.classList.toggle('hidden', !legacy.length);
    if (legacy.length) { renderRadar(legacy); renderMetrics(legacy); }
}

// ── 1. AI Verdict cards ─────────────────────────────────────────────────────
function renderVerdicts(valid) {
    const grid = document.getElementById('verdict-grid');
    if (!grid) return;
    // Responsive grid: 2 cols if 2 competitors, else min 1fr columns
    grid.style.gridTemplateColumns = `repeat(${valid.length}, minmax(0, 1fr))`;

    grid.innerHTML = valid.map(r => {
        if (r.scan) return scanCard(r);
        const sections = r.report?.sections || {};
        const ai = sections.ai_insights || {};
        const verdict = ai.verdict || {};
        const oneLiner = verdict.one_line_verdict || '—';
        const killer = verdict.killer_move || '—';
        const pattern = verdict.growth_pattern || '—';
        const repl = verdict.replicability || '';
        const meta = r.report?.meta || {};
        const productName = meta.product_name || r.label || '';
        const url = meta.url || '';

        // Color-code replicability
        const replColor = (repl === '高' || /^high/i.test(repl)) ? 'text-green-400 bg-green-900/30 border-green-700/50'
                       : (repl === '中' || /^med/i.test(repl)) ? 'text-yellow-400 bg-yellow-900/30 border-yellow-700/50'
                       : (repl === '低' || /^low/i.test(repl)) ? 'text-red-400 bg-red-900/30 border-red-700/50'
                       : 'text-gray-400 bg-gray-800 border-gray-700';

        return `<div class="bg-gradient-to-br from-blue-900/20 to-gray-900 border border-gray-800 rounded-xl p-5">
            <div class="flex items-start justify-between mb-3">
                <div class="min-w-0">
                    <div class="text-base font-semibold text-white truncate">${esc(productName)}</div>
                    <div class="text-xs text-gray-500 truncate">${esc(url.replace(/^https?:\/\//, ''))}</div>
                </div>
                ${repl ? `<span class="text-[10px] px-2 py-0.5 rounded-full border ${replColor} font-medium flex-shrink-0">Replicability: ${esc(repl)}</span>` : ''}
            </div>
            <div class="mb-3">
                <div class="text-[10px] text-gray-500 uppercase tracking-wider mb-1">Killer Move</div>
                <div class="text-sm text-white font-medium leading-snug">${esc(killer)}</div>
            </div>
            <div class="mb-3">
                <div class="text-[10px] text-gray-500 uppercase tracking-wider mb-1">Verdict</div>
                <div class="text-sm text-blue-300 leading-snug">${esc(oneLiner)}</div>
            </div>
            <div>
                <div class="text-[10px] text-gray-500 uppercase tracking-wider mb-1">Growth Pattern</div>
                <div class="text-xs text-gray-300">${esc(pattern)}</div>
            </div>
        </div>`;
    }).join('');
}

function scanCard(r) {
    const q = r.scan.quick || {};
    const conf = { low: _ZH ? '低' : 'low', medium: _ZH ? '中' : 'medium', high: _ZH ? '高' : 'high' };
    const viewer = (_ZH ? '/zh/growth-plan.html' : '/growth-plan.html') + '?job=' + encodeURIComponent(r.jobId);
    const card = r.scan.card || {};
    const list = v => (Array.isArray(v) ? v : []);
    const fromCard = () => list(card.borrow).concat(list(card.actions)).slice(0, 3).map(i => ({
        text: i.text || i.action || '', confidence: i.confidence,
        evidence: [].concat(i.evidence || []).map(e => (typeof e === 'object' ? e : { id: String(e) })),
    }));
    const headline = q.headline || card.verdict;
    const points = (list(q.points).length ? q.points : fromCard()).map(p => {
        const src = (p.evidence || []).map(e => `${esc(e.id)} ${esc(e.source || '')} · ${esc(e.date || '')}`).join('; ');
        return `<li class="mb-2"><div class="text-sm text-[color:var(--ink)] leading-snug">${esc(p.text)}</div>
            <div class="text-[10px] text-gray-500">${_ZH ? '置信度' : 'Confidence'}: ${esc(conf[p.confidence] || p.confidence)} · ${src}</div></li>`;
    }).join('');
    return `<div class="card-subtle rounded-xl p-5">
        <div class="text-base font-semibold truncate">${esc(r.scan.product?.name || r.label)}</div>
        <div class="text-xs text-gray-500 truncate mb-3">${esc((r.scan.product?.url || '').replace(/^https?:\/\//, ''))}</div>
        ${headline ? `<div class="text-sm font-medium mb-3">${esc(headline)}</div>` : ''}
        <ol class="list-decimal pl-4">${points}</ol>
        <a class="text-xs underline" href="${viewer}">${_ZH ? '查看证据表 →' : 'Open evidence table →'}</a>
    </div>`;
}

// ── 2. Strategy Radar (6 dimensions side-by-side) ───────────────────────────
function renderRadar(valid) {
    const wrap = document.getElementById('radar-table');
    if (!wrap) return;
    // Each row = one of the 6 dimensions. Each column = competitor.
    // Bar = score / 100 width. Winner per row gets a glow.
    const radars = valid.map(r => r.report?.sections?.strategy_radar || {});
    const dimList = radars.find(rd => rd.dimensions?.length)?.dimensions || [];
    if (!dimList.length) {
        wrap.innerHTML = `<p class="text-xs text-gray-500 text-center py-4">No strategy radar data available</p>`;
        return;
    }

    // Header: avg score per competitor
    let html = `<div class="grid gap-2 mb-4 pb-4 border-b border-gray-800" style="grid-template-columns: 140px repeat(${valid.length}, minmax(0, 1fr))">
        <div></div>
        ${valid.map(r => {
            const radar = r.report?.sections?.strategy_radar || {};
            const avg = radar.avg_score ?? 0;
            const total = radar.total_score ?? 0;
            return `<div class="text-center">
                <div class="text-2xl font-bold text-white">${avg}</div>
                <div class="text-[10px] text-gray-500">${esc(r.label)} · total ${total}/600</div>
            </div>`;
        }).join('')}
    </div>`;

    // Rows: one per dimension
    for (const dim of dimList) {
        const scores = valid.map(r => r.report?.sections?.strategy_radar?.dimensions?.find(d => d.key === dim.key)?.score ?? 0);
        const max = Math.max(...scores);
        html += `<div class="grid gap-2 items-center mb-2.5" style="grid-template-columns: 140px repeat(${valid.length}, minmax(0, 1fr))">
            <div class="text-xs text-gray-400">${dim.emoji} ${esc(dim.label)}</div>
            ${scores.map(s => {
                const isWinner = s === max && scores.filter(x => x === max).length === 1 && s > 0;
                const barColor = isWinner ? 'bg-green-500' : s >= 60 ? 'bg-blue-500' : s >= 30 ? 'bg-yellow-600' : 'bg-gray-700';
                const txtColor = isWinner ? 'text-green-300' : 'text-gray-300';
                return `<div class="flex items-center gap-2">
                    <div class="flex-1 h-5 bg-gray-800 rounded overflow-hidden">
                        <div class="${barColor} h-full transition-all" style="width:${Math.max(s, 2)}%"></div>
                    </div>
                    <div class="text-xs font-mono ${txtColor} w-8 text-right">${s}</div>
                </div>`;
            }).join('')}
        </div>`;
    }

    wrap.innerHTML = html;
}

// ── 3. Detailed metrics table ──────────────────────────────────────────────
function renderMetrics(valid) {
    const thead = document.getElementById('compare-thead');
    const tbody = document.getElementById('compare-tbody');

    thead.innerHTML = `<tr>
        <th class="text-left text-xs text-gray-500 uppercase tracking-wider px-3 py-3 w-48">Metric</th>
        ${valid.map(r => `<th class="col-header text-left px-3 py-3">
            <div class="text-sm font-semibold text-white">${esc(r.label)}</div>
            <div class="text-xs text-gray-500 mt-0.5">${esc(r.jobId || '')}</div>
        </th>`).join('')}
    </tr>`;

    // Group rows into sections for visual structure.
    const groups = [
        { title: 'Traffic & SEO', rows: [
            ['Organic Traffic/mo',  r => r.sections?.traffic_analysis?.seo_metrics?.organic_traffic_estimate
                                       ?? r.sections?.traffic_analysis?.domain_rank?.organic_traffic],
            ['Ranked Keywords',     r => r.sections?.traffic_analysis?.domain_rank?.total_keywords],
            ['Top 10 Keywords',     r => r.sections?.traffic_analysis?.domain_rank?.keywords_top10],
            ['Domain Authority',    r => r.sections?.traffic_analysis?.seo_metrics?.domain_authority],
            ['Backlinks',           r => r.sections?.traffic_analysis?.seo_metrics?.backlinks
                                       ?? r.sections?.traffic_analysis?.backlinks?.backlinks],
            ['Referring Domains',   r => r.sections?.traffic_analysis?.seo_metrics?.referring_domains
                                       ?? r.sections?.traffic_analysis?.backlinks?.referring_domains],
            ['Equiv. Paid Cost',    r => r.sections?.traffic_analysis?.domain_rank?.estimated_paid_cost, { money: true }],
        ]},
        { title: 'Social & Community', rows: [
            ['Twitter Followers',   r => r.sections?.social_media?.channels?.twitter?.followers],
            ['YouTube Subs',        r => r.sections?.social_media?.channels?.youtube?.subscribers],
            ['Reddit Detected',     r => r.sections?.social_media?.channels?.reddit?.detected ? 'Yes' : '—'],
            ['GitHub Stars',        r => r.sections?.github_oss?.stars],
            ['GitHub Contributors', r => r.sections?.github_oss?.contributors_count],
        ]},
        { title: 'Launch & Product', rows: [
            ['Product Hunt Votes',  r => r.sections?.producthunt?.votes],
            ['PH Reviews',          r => r.sections?.producthunt?.reviews_count],
            ['PH Launches',         r => 1 + (r.sections?.producthunt?.other_launches?.length || 0)],
            ['First Seen (Wayback)', r => (r.sections?.website_analysis?.first_seen || '').slice(0, 10) || null],
            ['Pricing Tiers',       r => r.sections?.pricing?.plans?.length],
            ['Total Funding',       r => r.sections?.funding?.total_raised],
        ]},
        { title: 'Content', rows: [
            ['Has Blog',            r => r.sections?.website_analysis?.current?.features?.blog ? 'Yes' : '—'],
            ['Has Docs',            r => r.sections?.website_analysis?.current?.features?.docs ? 'Yes' : '—'],
            ['Has Changelog',       r => r.sections?.website_analysis?.current?.features?.changelog ? 'Yes' : '—'],
            ['Has Case Studies',    r => r.sections?.website_analysis?.current?.features?.case_study ? 'Yes' : '—'],
        ]},
    ];

    let html = '';
    for (const group of groups) {
        html += `<tr class="bg-gray-850/50">
            <td colspan="${valid.length + 1}" class="px-3 py-2 text-[10px] text-gray-500 uppercase tracking-wider font-semibold border-t border-gray-800 bg-gray-900/60">
                ${esc(group.title)}
            </td>
        </tr>`;
        for (const [label, fn, opts] of group.rows) {
            const rawVals = valid.map(r => { try { return fn(r.report); } catch { return null; }});
            const numericVals = rawVals.map(v => typeof v === 'number' ? v : null);
            const maxVal = numericVals.reduce((m, v) => (v !== null && (m === null || v > m)) ? v : m, null);

            html += `<tr class="metric-row">
                <td class="px-3 py-2 text-xs text-gray-400">${esc(label)}</td>
                ${rawVals.map(v => {
                    const display = fmt(v, opts || {});
                    const isWinner = typeof v === 'number' && v === maxVal && maxVal !== null && maxVal > 0
                                  && numericVals.filter(n => n === maxVal).length === 1;
                    const cls = isWinner ? 'winner' : (display === '—' ? 'loser' : 'text-gray-200');
                    return `<td class="px-3 py-2 font-mono text-sm ${cls}">${esc(display)}</td>`;
                }).join('')}
            </tr>`;
        }
    }
    tbody.innerHTML = html;
}

// ── init ───────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    // Parse ?ids=a,b,c or ?urls=a,b,c
    const params = new URLSearchParams(window.location.search);
    const ids = (params.get('ids') || '').split(',').map(s => s.trim()).filter(Boolean);
    const urls = (params.get('urls') || '').split(',').map(s => s.trim()).filter(Boolean);
    const prefill = [...ids, ...urls].slice(0, MAX_COLS);

    if (prefill.length === 0) {
        // default: 2 empty rows
        addInputRow();
        addInputRow();
    } else {
        prefill.forEach(p => addInputRow(p));
        while (document.querySelectorAll('#input-rows > div').length < MIN_COLS) addInputRow();
    }

    document.getElementById('add-row-btn')?.addEventListener('click', () => addInputRow());
    document.getElementById('compare-btn')?.addEventListener('click', onCompareClick);

    // Auto-compare ONLY when every input is a cached job_id (cheap: no credits
    // deducted). For `?urls=` params, keep the prefill but require a manual
    // click — a shared link shouldn't be able to burn someone's credits on
    // page load.
    const allCheap = prefill.length >= MIN_COLS
        && ids.length >= MIN_COLS
        && urls.length === 0;
    if (allCheap) {
        setTimeout(onCompareClick, 100);
    }
});
