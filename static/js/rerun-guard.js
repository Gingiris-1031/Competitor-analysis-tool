/* Before a paid re-run: offer the report the user already owns for the same product, competitors and language. */
(function () {
  var zh = document.documentElement.lang.toLowerCase().indexOf('zh') === 0;
  var t = function (en, cn) { return zh ? cn : en; };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  var KIND = { plan: ['Growth plan', '完整增长方案'], audit: ['Growth Audit', '增长诊断'], oss: ['Open-source diagnosis', '开源诊断'] };

  function url(jobId) { return (zh ? '/zh' : '') + '/growth-plan.html?job=' + encodeURIComponent(jobId); }

  // Resolves 'open', 'rerun' or null (dismissed).
  function ask(d) {
    return new Promise(function (resolve) {
      var when = d.created_at ? new Date(d.created_at).toLocaleDateString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'short', day: 'numeric' }) : '';
      var kind = (KIND[d.kind] || KIND.plan)[zh ? 1 : 0];
      var locked = d.status === 'locked';
      var what = locked
        ? t('You already have a free preview of this ' + kind + ' (' + when + '). Unlock it to get the full plan without collecting the data again.',
            '这份' + kind + '你在 ' + when + ' 已经有免费预览。直接解锁就能拿到完整方案，不用重新采集数据。')
        : t('You already have this ' + kind + ' from ' + when + (d.score != null ? ' (quality score ' + d.score + '/100)' : '') + '. Opening it is free.',
            '这份' + kind + '你在 ' + when + ' 已经生成过' + (d.score != null ? '（质量分 ' + d.score + '/100）' : '') + '，打开查看不扣积分。');
      var fresh = t('Running it again collects fresh data and costs ' + (d.required_credits || '') + ' credits.',
                    '重新生成会重新采集数据，扣 ' + (d.required_credits || '') + ' 积分。');
      var box = document.createElement('div');
      box.id = 'rerun-guard';
      box.setAttribute('role', 'dialog');
      box.setAttribute('aria-modal', 'true');
      box.style.cssText = 'position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.45);padding:16px';
      box.innerHTML = '<div style="background:#fff;border:1px solid #000;border-radius:24px;max-width:460px;width:100%;padding:26px 26px 22px;font-size:16px;line-height:1.6;color:#111">' +
        '<h2 style="font:400 26px/1.2 \'Josefin Slab\',\'LXGW WenKai\',Georgia,serif;margin:0 0 10px">' + esc(t('You already have this report', '这份报告你已经有了')) + '</h2>' +
        '<p style="margin:0 0 8px">' + esc(what) + '</p><p style="margin:0 0 18px;color:#555">' + esc(fresh) + '</p>' +
        '<div style="display:flex;flex-wrap:wrap;gap:10px">' +
        '<button type="button" data-act="open" style="border:1px solid #000;border-radius:999px;padding:10px 18px;background:#000;color:#fff;cursor:pointer;font:inherit">' +
        esc(locked ? t('Open and unlock', '打开并解锁') : t('Open it (free)', '打开旧报告（免费）')) + '</button>' +
        '<button type="button" data-act="rerun" style="border:1px solid #000;border-radius:999px;padding:10px 18px;background:#fff;cursor:pointer;font:inherit">' +
        esc(t('Run again', '重新生成')) + '</button>' +
        '<button type="button" data-act="" style="border:0;background:none;padding:10px 6px;cursor:pointer;color:#555;font:inherit;text-decoration:underline">' +
        esc(t('Cancel', '取消')) + '</button></div></div>';
      function done(v) { document.removeEventListener('keydown', onKey); box.remove(); resolve(v); }
      function onKey(e) { if (e.key === 'Escape') done(null); }
      box.addEventListener('click', function (e) {
        var b = e.target.closest('button[data-act]');
        if (b) done(b.dataset.act || null);
        else if (e.target === box) done(null);
      });
      document.addEventListener('keydown', onKey);
      document.body.appendChild(box);
      box.querySelector('button').focus();
      window.analookTrack && window.analookTrack('rerun_prompt_viewed', { kind: d.kind || 'plan', status: d.status || '' });
    });
  }

  // For a start request that answered 409 ALREADY_OWNED: true when handled (opened or dismissed), false to run again.
  async function handle(d) {
    var choice = await ask(d);
    window.analookTrack && window.analookTrack('rerun_prompt_choice', { choice: choice || 'dismissed' });
    if (choice === 'open') { location.href = url(d.job_id); return true; }
    armed = choice === 'rerun';
    return !armed;
  }

  // The next start request carries rerun: true once, after the user chose to run again.
  var armed = false;
  function take() { var v = armed; armed = false; return v; }

  window.AnyRivalRerun = { ask: ask, handle: handle, take: take, url: url };
})();
