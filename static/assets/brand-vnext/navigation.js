/* Marketing navigation only: preserve safe campaign parameters, never auth callbacks. */
(function(root){
  function languageDestination(target,current){
    const source=new URL(current,'https://www.anyrival.com');
    const dest=new URL(target,source.origin);
    for(const [key,value] of source.searchParams){
      if(key==='qa'||key==='ref'||key==='source'||/^utm_[a-z_]+$/i.test(key))dest.searchParams.append(key,value);
      if(key==='lang')dest.searchParams.set('lang',dest.pathname.startsWith('/zh/')?'zh':'en');
    }
    dest.hash=source.hash;
    return dest.pathname+dest.search+dest.hash;
  }
  if(typeof module!=='undefined'&&module.exports)module.exports={languageDestination};
  else root.AnalookNavigation={languageDestination};
})(typeof window!=='undefined'?window:globalThis);
