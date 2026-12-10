// PostHog client-side analytics (pageviews, sessions, clicks).
// The project API key (phc_...) is public by design — it can only *send*
// events, never read data. Never put a personal API key (phx_...) here.
!function(t,e){var o,n,p,r;e.__SV||(window.posthog=e,e._i=[],e.init=function(i,s,a){function g(t,e){var o=e.split(".");2==o.length&&(t=t[o[0]],e=o[1]),t[e]=function(){t.push([e].concat(Array.prototype.slice.call(arguments,0)))}}(p=t.createElement("script")).type="text/javascript",p.crossOrigin="anonymous",p.async=!0,p.src=s.api_host.replace(".i.posthog.com","-assets.i.posthog.com")+"/static/array.js",(r=t.getElementsByTagName("script")[0]).parentNode.insertBefore(p,r);var u=e;for(void 0!==a?u=e[a]=[]:a="posthog",u.people=u.people||[],u.toString=function(t){var e="posthog";return"posthog"!==a&&(e+="."+a),t||(e+=" (stub)"),e},u.people.toString=function(){return u.toString(1)+".people (stub)"},o="init capture register register_once register_for_session unregister unregister_for_session getFeatureFlag getFeatureFlagPayload isFeatureEnabled reloadFeatureFlags updateEarlyAccessFeatureEnrollment getEarlyAccessFeatures on onFeatureFlags onSessionId getSurveys getActiveMatchingSurveys renderSurvey canRenderSurvey identify setPersonProperties group resetGroups setPersonPropertiesForFlags resetPersonPropertiesForFlags setGroupPropertiesForFlags resetGroupPropertiesForFlags reset getProperty getGroupPropertiesForFlags".split(" "),n=0;n<o.length;n++)g(u,o[n]);e._i.push([i,s,a])},e.__SV=1)}(document,window.posthog||[]);
window.analookSafeUrl=function(url){
  try {
    var parsed=new URL(url),kept=new URLSearchParams();
    parsed.searchParams.forEach(function(v,k){if(/^utm_/.test(k))kept.set(k,v)});
    parsed.search=kept.toString();parsed.hash="";
    return parsed.toString();
  } catch (_) { return url; }
};
posthog.init("phc_o4tUJk8DoHpe8ztms2S6WcKwNkBsJtHmfzCWnb4VE6Zg",{
  api_host:"https://us.i.posthog.com",
  // Start with safe, high-signal product analytics.  We deliberately leave
  // click autocapture and session recording off until a reviewed event plan is
  // in place, so report contents, URLs typed into forms, and account data are
  // never collected incidentally.
  autocapture:false,
  disable_session_recording:true,
  mask_all_text:true,
  mask_all_element_attributes:true,
  before_send:function(event){
    // Keep only utm_* on every URL property (including $session_entry_url and
    // person $set/$set_once copies).  Report links carry job IDs, and auth or
    // payment return links may carry short-lived or otherwise sensitive data.
    try {
      var p=event&&event.properties;
      [p,p&&p.$set,p&&p.$set_once,event&&event.$set,event&&event.$set_once].forEach(function(o){
        if(!o)return;
        Object.keys(o).forEach(function(k){
          if(/(url|referrer)$/i.test(k)&&typeof o[k]==="string")o[k]=window.analookSafeUrl(o[k]);
        });
      });
    } catch (_) {}
    return event;
  }
})

// GA4 bridge for product pages. GA4 had previously been present mainly on
// content pages, while the product funnel only reached PostHog. Keep the
// payload deliberately small: no email, URL entered by the user, report data,
// auth token, or payment identifier is sent to either analytics destination.
;(function () {
  var measurementId = 'G-QJDYKDLLVY';
  if (typeof window.gtag !== 'function') {
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () { window.dataLayer.push(arguments); };
    window.gtag('js', new Date());
    window.gtag('config', measurementId, {
      send_page_view: true,
      page_location: window.analookSafeUrl(location.href),
      page_referrer: document.referrer ? window.analookSafeUrl(document.referrer) : ''
    });
    var tag = document.createElement('script');
    tag.async = true;
    tag.src = 'https://www.googletagmanager.com/gtag/js?id=' + measurementId;
    document.head.appendChild(tag);
  }

  var allowed = { plan: 1, report_lang: 1, surface: 1, placement: 1, method: 1, landing_lang: 1 };
  window.analookTrack = function (eventName, properties) {
    var safe = {};
    Object.keys(properties || {}).forEach(function (key) {
      if (allowed[key] && typeof properties[key] !== 'object') safe[key] = properties[key];
    });
    try { window.posthog && window.posthog.capture && window.posthog.capture(eventName, safe); } catch (_) {}
    try { window.gtag && window.gtag('event', eventName, safe); } catch (_) {}
  };
})();
