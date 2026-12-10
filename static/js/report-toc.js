// Splits a rendered long report into a table of contents and collapsible chapters.
(function () {
  const L = {
    en: { toc: 'Contents', open: 'Expand all', close: 'Collapse all', top: 'Back to contents' },
    zh: { toc: '目录', open: '全部展开', close: '全部收起', top: '回到目录' },
  };
  const VERDICT = /^(verdict card|结论卡)$/i;

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function hasBodyBeforeNextH2(h) {
    const n = h.nextElementSibling;
    return !!n && n.tagName !== 'H2';
  }

  function build(root, lang, opts) {
    const S = L[lang] || L.en;
    if (root.querySelectorAll(':scope > h2').length < 4) return false;
    const cardShown = !!(opts && opts.cardShown);
    let opened = false;
    const nodes = Array.from(root.children);
    const chapters = [];
    const out = document.createDocumentFragment();
    const toc = el('nav', 'gp-toc');
    toc.id = 'gp-toc';
    toc.setAttribute('aria-label', S.toc);
    let tocList = null, tocGroup = null, current = null, seenTitle = false;

    const tocLine = (title, id) => {
      if (!tocList) { tocList = el('ol', 'gp-toc-list'); (tocGroup || toc).appendChild(tocList); }
      const li = el('li'), a = el('a', null, title);
      a.href = '#' + id;
      li.appendChild(a); tocList.appendChild(li);
    };
    const startChapter = (h) => {
      const id = 'gp-ch-' + (chapters.length + 1);
      const det = el('details', 'gp-ch');
      det.id = id;
      const dup = cardShown && VERDICT.test(h.textContent.trim());
      if (!opened && !dup) { det.open = true; opened = true; }
      const sum = el('summary');
      const head = el(h.tagName === 'H1' ? 'h2' : h.tagName.toLowerCase());
      head.innerHTML = h.innerHTML;
      sum.appendChild(head); det.appendChild(sum);
      const body = el('div', 'gp-ch-body');
      det.appendChild(body);
      chapters.push(det); out.appendChild(det);
      tocLine(h.textContent.trim(), id);
      return body;
    };

    for (const n of nodes) {
      if (n.tagName === 'H1' && !seenTitle && !chapters.length) { seenTitle = true; out.appendChild(n); continue; }
      if (n.tagName === 'H1' && !hasBodyBeforeNextH2(n)) {
        current = null; tocList = null;
        out.appendChild(n);
        tocGroup = el('div', 'gp-toc-part');
        tocGroup.appendChild(el('p', 'gp-toc-part-title', n.textContent.trim()));
        toc.appendChild(tocGroup);
        continue;
      }
      if (n.tagName === 'H1' || n.tagName === 'H2') {
        if (n.tagName === 'H1') { tocGroup = null; tocList = null; }
        current = startChapter(n);
        continue;
      }
      (current || out).appendChild(n);
    }

    const bar = el('div', 'gp-toc-bar');
    bar.appendChild(el('h2', 'gp-toc-title', S.toc));
    const btns = el('div', 'gp-toc-btns');
    const setAll = (v) => chapters.forEach((c) => { c.open = v; });
    const b1 = el('button', 'gp-toc-btn', S.open), b2 = el('button', 'gp-toc-btn', S.close);
    b1.type = b2.type = 'button';
    b1.addEventListener('click', () => setAll(true));
    b2.addEventListener('click', () => setAll(false));
    btns.append(b1, b2); bar.appendChild(btns);
    toc.prepend(bar);

    chapters.forEach((c) => {
      const back = el('a', 'gp-ch-top', '↑ ' + S.top);
      back.href = '#gp-toc';
      c.querySelector('.gp-ch-body').appendChild(back);
    });
    toc.addEventListener('click', (e) => {
      const a = e.target.closest('a[href^="#gp-ch-"]');
      if (!a) return;
      e.preventDefault();
      const c = document.getElementById(a.getAttribute('href').slice(1));
      if (!c) return;
      c.open = true;
      c.scrollIntoView({ behavior: 'smooth', block: 'start' });
      c.querySelector('summary').focus({ preventScroll: true });
      history.replaceState(null, '', location.pathname + location.search + '#' + c.id);
    });

    const title = out.firstChild && out.firstChild.tagName === 'H1' ? out.firstChild : null;
    root.replaceChildren(out);
    if (title) title.after(toc); else root.prepend(toc);

    const target = location.hash && document.getElementById(location.hash.slice(1));
    const host = target && target.closest && target.closest('details.gp-ch');
    if (host) { host.open = true; host.scrollIntoView({ block: 'start' }); }
    return true;
  }

  let printState = null;
  window.addEventListener('beforeprint', () => {
    const all = Array.from(document.querySelectorAll('details.gp-ch'));
    printState = all.map((c) => c.open);
    all.forEach((c) => { c.open = true; });
  });
  window.addEventListener('afterprint', () => {
    if (!printState) return;
    document.querySelectorAll('details.gp-ch').forEach((c, i) => { c.open = !!printState[i]; });
    printState = null;
  });

  window.AnalookReportToc = { build };
})();
