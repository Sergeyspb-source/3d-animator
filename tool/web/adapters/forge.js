// The app's three.js editors inside the new web UI: the shell's look on (forge.css) and its theme (?theme=light|dark).
(() => {
  const root = document.documentElement;
  root.dataset.sf3d = '1';
  root.dataset.theme = new URLSearchParams(location.search).get('theme') === 'light' ? 'light' : 'dark';
})();

// The page's loads (models, textures) reported to the shell: its «Loading…» veil over this frame stays while any of
// them is in flight (sf3d-loading {n}). A load ends when its body has been read to the end (three's FileLoader reads
// it as a stream), or after a minute at the latest; «none» is said a moment after the last one, once it is drawn.
(() => {
  if (window.parent === window || !window.fetch) return;
  const HEAVY = /\.(glb|gltf|bin|png|jpe?g|webp|ktx2|hdr|exr|fbx)(\?|#|$)|\/file=|\/api\/file\?|^blob:/i;
  let n = 0, timer = 0;
  const inflight = new Map();   // (url → when: what still counts, for a look from the console)
  window.__sf3dLoads = inflight;
  const say = () => { try { parent.postMessage({ type: 'sf3d-loading', n }, location.origin); } catch (e) { /* (no parent page) */ } };
  const add = (d) => {
    n = Math.max(0, n + d);
    clearTimeout(timer);
    if (n > 0) say(); else timer = setTimeout(() => requestAnimationFrame(() => requestAnimationFrame(() => { say(); timer = setTimeout(say, 1000); })), 250);
  };   // («none» said twice: a shell that started listening late still hears it)
  window.addEventListener('load', () => { if (!n) add(0); });
  const f0 = window.fetch;
  window.fetch = function (input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || String(input || '');
    if (!HEAVY.test(url)) return f0.apply(this, arguments);
    add(1);
    const id = url + ' #' + Math.random().toString(36).slice(2, 6);
    inflight.set(id, Date.now());
    let done = false;
    const end = () => { if (!done) { done = true; clearTimeout(guard); inflight.delete(id); add(-1); } };
    const guard = setTimeout(end, 60000);
    return f0.apply(this, arguments).then((r) => {
      if (!r.body || !window.TransformStream || r.status < 200 || r.status > 599) { setTimeout(end, 0); return r; }   // (an opaque one cannot be rebuilt)
      const body = r.body.pipeThrough(new TransformStream({ flush() { end(); } }));
      const r2 = new Response(body, { status: r.status, statusText: r.statusText, headers: r.headers });
      Object.defineProperty(r2, 'url', { value: r.url });
      return r2;
    }, (e) => { end(); throw e; });
  };
})();

// A lamp in every three.js editor (as the 3D viewer of the app has): the light off shows the models in their texture's
// own colours, no shading. Every lit material is swapped for an unlit twin (its map, colour, alpha) only while a frame
// is drawn and put back right after (Scene's onBeforeRender / onAfterRender, which three calls around every frame -
// the renderer's own render is made per instance, out of reach), so the editors' own code never sees a material
// changed. The choice is kept for all editors (localStorage sf3d.unlit).
(() => {
  if (!document.querySelector('script[type="importmap"]')) return;
  let unlit = false;
  try { unlit = localStorage.getItem('sf3d.unlit') === '1'; } catch (e) { /* (no storage: lit) */ }
  const ru = (document.documentElement.lang || 'ru').startsWith('ru');
  const say = (on) => (on ? (ru ? 'Включить свет' : 'Light on') : (ru ? 'Выключить свет: цвета модели как в текстуре, без теней и бликов' : 'Light off: the model in its texture\'s own colours, no shading'));
  import('three').then((THREE) => {
    const SP = THREE.Scene.prototype, before0 = SP.onBeforeRender, after0 = SP.onAfterRender, twins = new WeakMap(), swapped = new WeakMap();
    const lit = (m) => !!m && (m.isMeshStandardMaterial || m.isMeshPhysicalMaterial || m.isMeshLambertMaterial || m.isMeshPhongMaterial || m.isMeshToonMaterial);
    const twin = (m) => {
      let b = twins.get(m);
      if (!b) { b = new THREE.MeshBasicMaterial(); twins.set(m, b); }
      if (!!b.map !== !!m.map || b.vertexColors !== m.vertexColors || b.alphaTest !== m.alphaTest) b.needsUpdate = true;
      b.map = m.map || null; b.alphaMap = m.alphaMap || null; b.color.copy(m.color || new THREE.Color(1, 1, 1));
      b.vertexColors = m.vertexColors; b.transparent = m.transparent; b.opacity = m.opacity; b.alphaTest = m.alphaTest;
      b.side = m.side; b.depthWrite = m.depthWrite; b.depthTest = m.depthTest; b.wireframe = !!m.wireframe; b.visible = m.visible;
      return b;
    };
    const restore = (scene) => { const back = swapped.get(scene); if (back) { for (const [o, m] of back) o.material = m; swapped.delete(scene); } };
    SP.onBeforeRender = function () {
      restore(this);   // (a frame that threw half way)
      if (unlit) {
        const back = [];
        this.traverse((o) => {
          if (!o.isMesh || !o.material) return;
          const m = o.material;
          if (Array.isArray(m) ? m.some(lit) : lit(m)) { back.push([o, m]); o.material = Array.isArray(m) ? m.map((x) => (lit(x) ? twin(x) : x)) : twin(m); }
        });
        if (back.length) swapped.set(this, back);
      }
      return before0.apply(this, arguments);
    };
    SP.onAfterRender = function () { restore(this); return after0.apply(this, arguments); };
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'sf3d-lamp';
    const paint = () => {
      b.classList.toggle('off', unlit); b.title = say(unlit); b.setAttribute('aria-pressed', String(unlit));
      b.innerHTML = unlit
        ? '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3l18 18"/><path d="M16.95 16.95a3.5 3.5 0 0 0-1.45 2.05h-7a3.5 3.5 0 0 0-1.5-3.2A6 6 0 0 1 8.2 6.2"/><path d="M11 3a6 6 0 0 1 6.9 7.9"/><path d="M9 16h6"/></svg>'
        : '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h1m8-9v1m8 8h1M5.6 5.6l.7.7m12.1-.7-.7.7"/><path d="M9 16a5 5 0 1 1 6 0 3.5 3.5 0 0 0-1 3 2 2 0 0 1-4 0 3.5 3.5 0 0 0-1-3"/><path d="M9.7 17h4.6"/></svg>';
    };
    b.addEventListener('click', (e) => {
      e.stopPropagation(); unlit = !unlit; paint();
      try { localStorage.setItem('sf3d.unlit', unlit ? '1' : '0'); } catch (x) { /* (kept for this page only) */ }
      window.dispatchEvent(new Event('resize'));   // (an editor that draws only when something changes: draw now)
    });
    paint();
    document.body.appendChild(b);
  }).catch(() => { /* (no three here) */ });
})();
