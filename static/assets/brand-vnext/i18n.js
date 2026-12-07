(() => {
  const dictionary = window.ANALOOK_TRANSLATIONS || {};
  const textState = new WeakMap();
  const attrState = new WeakMap();
  const params = new URLSearchParams(location.search);
  let lang = params.has('lang') ? (params.get('lang') === 'en' ? 'en' : 'zh') : (document.documentElement.dataset.defaultLang || 'en');
  let applying = false;
  const translate = text => dictionary[text] ?? text;
  const button = document.getElementById('language-toggle');
  function apply() {
    if (applying) return;
    applying = true;
    observer.disconnect();
    const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      if (['SCRIPT','STYLE','NOSCRIPT'].includes(node.parentElement?.tagName) || node.parentElement === button) continue;
      let state = textState.get(node);
      if (!state || node.nodeValue !== state.rendered) state = { original: node.nodeValue };
      const value = lang === 'en' ? translate(state.original) : state.original;
      if (node.nodeValue !== value) node.nodeValue = value;
      state.rendered = value;
      textState.set(node,state);
    }
    for (const el of document.querySelectorAll('[placeholder],[aria-label],[title],[alt]')) {
      if (el === button) continue;
      const state = attrState.get(el) || {};
      for (const attr of ['placeholder','aria-label','title','alt']) {
        if (!el.hasAttribute(attr)) continue;
        let entry = state[attr];
        if (!entry || el.getAttribute(attr) !== entry.rendered) entry = { original: el.getAttribute(attr) };
        const value = lang === 'en' ? translate(entry.original) : entry.original;
        el.setAttribute(attr,value); entry.rendered=value; state[attr]=entry;
      }
      attrState.set(el,state);
    }
    for(const a of document.querySelectorAll('[data-live-workspace]'))a.href=(lang==='zh'?'/zh/':'/')+'workspace.html';
    for(const a of document.querySelectorAll('[data-live-pricing]'))a.href=(lang==='zh'?'/zh/':'/')+'pricing.html';
    for(const a of document.querySelectorAll('[data-product-tool]'))a.href=(lang==='zh'?'/zh/':'/')+a.dataset.productTool;
    document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
    if(button) button.textContent = lang === 'en' ? '中文' : 'EN';
    if(button) button.setAttribute('aria-label',lang === 'en' ? '切换到中文' : 'Switch to English');
    if(button) button.setAttribute('aria-pressed',String(lang === 'en'));
    // Keep route and scroll position: language is an independent URL parameter.
    observer.observe(document.documentElement,{subtree:true,childList:true,characterData:true});
    applying = false;
  }
  const observer = new MutationObserver(apply);
  button?.addEventListener('click',() => {
    lang = lang === 'zh' ? 'en' : 'zh';
    const url = new URL(location.href);url.searchParams.set('lang',lang);
    history.replaceState(null,'',url.pathname+url.search+url.hash);
    apply();
  });
  window.addEventListener('popstate',() => {lang = new URLSearchParams(location.search).get('lang') === 'en' ? 'en' : 'zh';apply();});
  window.AnalookPreviewI18n={apply,getLanguage:()=>lang};
  apply();
})();
