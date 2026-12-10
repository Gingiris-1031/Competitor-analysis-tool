function renderInsights(ai) {
    const container = document.getElementById('section-insights');
    if (!ai || (typeof ai === 'object' && Object.keys(ai).length === 0)) { container.innerHTML = ''; return; }

    let html = `<div class="bg-gray-900 rounded-xl border border-gray-800 p-6">
        <div class="flex items-center justify-between mb-4">
            <h3 class="text-lg font-semibold">AI Business Insights</h3>
            <span class="vis-chip">Wayback + PH + Playbook Cross Analysis</span>
        </div>`;

    // AI Strategic Verdict card (if available)
    const verdict = ai.verdict;
    if (verdict && verdict.killer_move) {
        const repColor = verdict.replicability === 'High' ? 'text-green-400 bg-green-900/30 border-green-700/40'
            : verdict.replicability === 'Low' ? 'text-red-400 bg-red-900/30 border-red-700/40'
            : 'text-yellow-400 bg-yellow-900/30 border-yellow-700/40';
        html += `<div class="bg-gradient-to-r from-blue-900/20 to-purple-900/20 border border-blue-700/30 rounded-xl p-5 mb-6">
            <div class="flex items-start gap-4">

                <div class="flex-1">
                    <div class="text-xs text-gray-500 mb-1">AI Strategic Verdict</div>
                    <div class="text-base font-bold text-white mb-2">${esc(verdict.one_line_verdict)}</div>
                    <div class="flex flex-wrap items-center gap-3 text-xs">
                        <span class="text-blue-300">Killer Move:${esc(verdict.killer_move)}</span>
                        <span class="text-purple-300">${esc(verdict.growth_pattern)}</span>
                        <span class="${repColor} px-2 py-0.5 rounded-full border text-[10px]">Replicability:${esc(verdict.replicability)}</span>
                    </div>
                </div>
            </div>
        </div>`;
    }

    if (ai.success && ai.content) {
        html += `<div class="ai-content">${formatMarkdown(ai.content)}</div>`;
        html += `<div class="text-[10px] text-gray-600 mt-4">Analysis Source: ${esc(ai.source || 'AI')}</div>`;
    } else if (ai.source === 'error') {
        html += `<div class="bg-red-900/10 border border-red-800/30 rounded-lg p-4">
            <div class="text-sm text-red-300 mb-2">${esc(ai.note || 'AI analysis error')}</div>
            <div class="text-xs text-gray-500">Other report sections generated normally. You can ignore this error.</div>
        </div>`;
    } else {
        html += `<div class="bg-yellow-900/10 border border-yellow-800/30 rounded-lg p-4">
            <div class="text-sm text-yellow-300 mb-2">${esc(ai.note || 'LLM API configuration needed')}</div>
        </div>`;
    }

    html += `</div>`;
    container.innerHTML = html;
}

function formatMarkdown(text) {
    let html = '';
    const lines = text.split('\n');
    let inList = false;
    let listType = null; // 'bullet' | 'number' | 'sub'

    function closeList() {
        if (inList) { html += '</div>'; inList = false; listType = null; }
    }

    for (const line of lines) {
        const trimmed = line.trim();
        const indented = line.startsWith('  ') || line.startsWith('\t');

        if (!trimmed) {
            closeList();
            continue;
        }

        if (/^# /.test(trimmed)) {
            closeList();
            html += `<h3 class="ai-title">${formatInline(trimmed.slice(2))}</h3>`;

        // H2 (##) — major section
        } else if (trimmed.startsWith('## ') && !trimmed.startsWith('### ')) {
            closeList();
            const title = trimmed.slice(3);
            html += `<h3 class="text-base font-bold text-white mt-6 mb-2 pb-1.5 border-b border-gray-800">${formatInline(title)}</h3>`;

        // H3 (###) — sub-section
        } else if (trimmed.startsWith('### ')) {
            closeList();
            const title = trimmed.slice(4);
            html += `<h4 class="text-sm font-semibold text-blue-300 mt-5 mb-1.5">${formatInline(title)}</h4>`;

        // H4 (####) — sub-sub-section
        } else if (trimmed.startsWith('#### ')) {
            closeList();
            const title = trimmed.slice(5);
            html += `<h5 class="text-xs font-semibold text-gray-400 uppercase tracking-wide mt-4 mb-1">${esc(title)}</h5>`;

        // Indented bullet (sub-item)
        } else if (indented && (trimmed.startsWith('· ') || trimmed.startsWith('- ') || trimmed.startsWith('* '))) {
            if (!inList || listType !== 'sub') {
                if (inList && listType !== 'sub') { closeList(); }
                if (!inList) { html += '<div class="space-y-1 ml-4">'; inList = true; listType = 'sub'; }
            }
            const content = trimmed.replace(/^[·\-\*]\s+/, '');
            html += `<div class="text-xs text-gray-400 leading-relaxed pl-3 border-l border-gray-700">${formatInline(content)}</div>`;

        // Top-level bullet
        } else if (trimmed.startsWith('- ') || trimmed.startsWith('* ') || trimmed.startsWith('· ')) {
            if (!inList || listType !== 'bullet') { closeList(); html += '<div class="space-y-2">'; inList = true; listType = 'bullet'; }
            const content = trimmed.replace(/^[·\-\*]\s+/, '');
            html += `<div class="text-sm text-gray-300 leading-relaxed pl-3 border-l-2 border-gray-700">${formatInline(content)}</div>`;

        // Numbered list
        } else if (/^\d+\.\s/.test(trimmed)) {
            if (!inList || listType !== 'number') { closeList(); html += '<div class="space-y-2">'; inList = true; listType = 'number'; }
            const num = trimmed.match(/^(\d+)\./)[1];
            const content = trimmed.replace(/^\d+\.\s+/, '');
            html += `<div class="text-sm text-gray-300 leading-relaxed flex gap-2"><span class="text-blue-400 font-mono shrink-0">${num}.</span><span>${formatInline(content)}</span></div>`;

        // Bold label paragraph: **Label**：content or **Label**: content
        } else if (/^\*\*[^*]+\*\*[：:]/.test(trimmed)) {
            closeList();
            const match = trimmed.match(/^\*\*([^*]+)\*\*[：:]\s*(.*)/s);
            if (match) {
                const label = match[1];
                const content = match[2];
                html += `<div class="text-sm leading-relaxed mt-2"><span class="font-semibold text-white">${esc(label)}：</span><span class="text-gray-300">${formatInline(content)}</span></div>`;
            } else {
                html += `<div class="text-sm text-gray-300 leading-relaxed">${formatInline(trimmed)}</div>`;
            }

        // Horizontal rule
        } else if (/^---+$/.test(trimmed)) {
            closeList();
            html += `<hr class="border-gray-800 my-4">`;

        // Regular paragraph
        } else {
            closeList();
            html += `<div class="text-sm text-gray-300 leading-relaxed">${formatInline(trimmed)}</div>`;
        }
    }
    closeList();
    return html;
}

function formatInline(text) {
    text = text.replace(/\[fact:([^\]]+)\]/g, (_, k) => `<span class="vis-ev" title="${esc(k)}">evidence</span>`);
    // Bold
    let result = text.replace(/\*\*(.*?)\*\*/g, '<strong class="text-white">$1</strong>');
    // Links: [text](url)
    result = result.replace(/\[([^\]]+)\]\((https?:\/\/[^\)]+)\)/g, '<a href="$2" target="_blank" class="text-blue-400 hover:underline">$1 ↗</a>');
    // Auto-link URLs
    result = result.replace(/(^|[^"'])(https?:\/\/[^\s<]+)/g, '$1<a href="$2" target="_blank" class="text-blue-400 hover:underline">$2 ↗</a>');
    // Inline code
    result = result.replace(/`([^`]+)`/g, '<code class="bg-gray-800 px-1 rounded text-xs">$1</code>');
    return result;
}
