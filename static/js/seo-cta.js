/* SEO page CTAs: every [data-seo-cta] link or form sends seo_cta_click (template, page, placement, variant)
   and lands on the workspace with the URL prefilled. Internal links carry no utm; the template rides in ?surface=. */
(function () {
  var main = document.querySelector('[data-seo-template]');
  var template = main ? main.getAttribute('data-seo-template') : 'other';
  var page = location.pathname.replace(/\.html$/, '').replace(/\/index$/, '/');

  function track(el) {
    try {
      window.analookTrack && window.analookTrack('seo_cta_click', {
        template: template, page: page,
        placement: el.getAttribute('data-placement') || 'inline',
        variant: el.getAttribute('data-variant') || 'v1',
      });
    } catch (e) { /* tracking never blocks navigation */ }
  }

  function go(href) { setTimeout(function () { location.href = href; }, 120); }

  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[data-seo-cta]');
    if (!a) return;
    track(a);
    if (e.metaKey || e.ctrlKey || e.shiftKey || a.target === '_blank') return;
    e.preventDefault();
    go(a.href);
  });

  document.addEventListener('submit', function (e) {
    var f = e.target.closest && e.target.closest('form[data-seo-cta]');
    if (!f) return;
    e.preventDefault();
    var input = f.querySelector('input[name="url"]');
    var url = (input && input.value || '').trim().slice(0, 2048);
    if (!url) { input && input.focus(); return; }
    track(f);
    go(f.getAttribute('action') + '?url=' + encodeURIComponent(url) + '&surface=' + encodeURIComponent(template));
  });
})();
