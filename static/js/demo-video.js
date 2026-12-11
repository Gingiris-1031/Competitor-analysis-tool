// Click-to-load launch video: only the poster loads with the page.
document.querySelectorAll('[data-video]').forEach(function (btn) {
  btn.addEventListener('click', function () {
    var v = document.createElement('video');
    v.controls = true;
    v.playsInline = true;
    v.preload = 'auto';
    v.poster = btn.dataset.poster || '';
    v.width = 1280;
    v.height = 720;
    v.src = btn.dataset.src;
    if (btn.dataset.track) {
      var t = document.createElement('track');
      t.kind = 'captions';
      t.srclang = btn.dataset.trackLang || 'en';
      t.label = btn.dataset.trackLabel || 'English';
      t.src = btn.dataset.track;
      v.appendChild(t);
    }
    btn.replaceWith(v);
    v.play().catch(function () {});
    window.analookTrack && window.analookTrack('demo_play', { page: location.pathname });
  }, { once: true });
});
