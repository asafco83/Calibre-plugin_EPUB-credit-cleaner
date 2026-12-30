/* Keeps an offline copy of the app. Online, the newest version always comes first.
   Books never pass through here: they are read and saved inside the page. */
const CACHE='epub-fixer-v1',FILES=['./','manifest.webmanifest','icon-180.png','icon-192.png','icon-512.png','icon-maskable.png'];
const url=f=>new URL(f,registration.scope).href;

addEventListener('install',e=>{
  skipWaiting();
  e.waitUntil(caches.open(CACHE).then(c=>c.addAll(FILES.map(f=>new Request(url(f),{cache:'no-cache'})))));
});
addEventListener('activate',e=>{
  // Other sites on the same github.io address share this storage, so only touch our own.
  e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k.startsWith('epub-fixer-')&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>clients.claim()));
});
addEventListener('fetch',e=>{
  const u=new URL(e.request.url);u.search=u.hash='';
  if(e.request.method!=='GET')return;
  const key=u.href===url('index.html')?url('./'):u.href;
  if(!FILES.some(f=>url(f)===key))return;
  const fresh=(async()=>{
    const r=await fetch(key,{cache:'no-cache'});
    if(r.ok)await (await caches.open(CACHE)).put(key,r.clone());
    return r;
  })();
  e.waitUntil(fresh.catch(()=>{}));
  e.respondWith((async()=>{
    const saved=await (await caches.open(CACHE)).match(key);
    if(!saved)return fresh;
    // Offline, a server error or a very slow connection: use the saved copy.
    const slow=new Promise(r=>setTimeout(r,4000,saved));
    return Promise.race([fresh.then(r=>r.ok?r:saved,()=>saved),slow]);
  })());
});
