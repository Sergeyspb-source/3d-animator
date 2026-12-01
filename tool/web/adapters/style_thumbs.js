// Looks in the equipment editor. A picture on each style's button (hair, beards, brows: how the style looks before it
// is put on). The pictures are made once on one head (tool/web/style_thumbs/<style>.webp, the server lists them); a button
// whose style has none stays as it was. The editor redraws its style row when the piece changes: watched, and the
// pictures put in again.
(() => {
  let have = null;
  const put = () => {
    const seg = document.getElementById('styleSeg');
    if (!seg || !have) return;
    for (const b of seg.querySelectorAll('button[data-style]')) {
      const k = b.dataset.style;
      if (!have.has(k) || b.querySelector('img.sthumb')) continue;
      const im = document.createElement('img');
      im.className = 'sthumb'; im.alt = ''; im.loading = 'lazy'; im.src = `/style-thumbs/${k}.webp`;
      b.classList.add('has-thumb');
      b.prepend(im);
    }
    seg.classList.toggle('thumbs', !!seg.querySelector('button.has-thumb'));
  };
  fetch('/api/style_thumbs').then((r) => (r.ok ? r.json() : [])).then((list) => { have = new Set(list); put(); }).catch(() => {});
  const watch = () => {
    const seg = document.getElementById('styleSeg');
    if (!seg) { setTimeout(watch, 500); return; }
    new MutationObserver(put).observe(seg, { childList: true });
    put();
  };
  watch();
  // the worn list's hair things marked .hairy (armour_editor.css shows only them in Looks): a row's title is its kind's
  // label, the same as the hair pieces' buttons
  const HAIRY = ['hair', 'beard', 'brows', 'lashes'];
  const mark = () => {
    const worn = document.getElementById('worn'), pieces = document.getElementById('pieces');
    if (!worn || !pieces) return;
    const labels = new Set(HAIRY.map((p) => pieces.querySelector(`button[data-piece="${p}"]`)).filter(Boolean).map((b) => b.textContent.trim()));
    for (const l of worn.children) l.classList.toggle('hairy', labels.has((l.getAttribute('title') || '').trim()));
  };
  const watchWorn = () => {
    const worn = document.getElementById('worn');
    if (!worn) { setTimeout(watchWorn, 500); return; }
    new MutationObserver(mark).observe(worn, { childList: true });
    mark();
  };
  watchWorn();
  const st = document.createElement('style');
  st.textContent = `
#styleSeg.thumbs { display: flex; flex-wrap: wrap; gap: 4px; }
#styleSeg button.has-thumb { display: inline-flex; flex-direction: column; align-items: center; gap: 2px; width: 84px; padding: 4px 3px;
  white-space: normal; line-height: 1.15; font-size: 11px; text-align: center; }
#styleSeg button.has-thumb img.sthumb { width: 76px; height: 76px; object-fit: cover; border-radius: 4px; display: block; pointer-events: none; }`;
  document.head.appendChild(st);
})();
