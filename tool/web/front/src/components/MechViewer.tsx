// A mechanism unit or a mechanical robot in three.js WITH its clips playing (Viewer3D shows a model at rest): the
// clip picked plays looped, a pause button, the glowing materials (mech_glow_*) pulse as Godot's sf3d_mech.gd makes
// them. Uses the same viewer frame and tool bar classes as Viewer3D (styles.css: .viewer, .viewer-tools, .vt).
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Text, Tooltip } from '@mantine/core';
import { IconFocusCentered, IconPlayerPause, IconPlayerPlay } from '@tabler/icons-react';
import { useT } from '../i18n';
import LoadingVeil from './LoadingVeil';

interface Props { url: string | null; clip?: string | null; empty?: string; onClips?: (names: string[]) => void }

export default function MechViewer({ url, clip = null, empty, onClips }: Props) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const ctx = useRef<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.66;   // (0.75 before the room was lit as three means it - Viewer3D's note)
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(renderer), 0.04).texture;
    const cam = new THREE.PerspectiveCamera(35, 1, 0.01, 500);
    const controls = new OrbitControls(cam, renderer.domElement);
    controls.enableDamping = true;
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(2, 4, 3);
    scene.add(sun, new THREE.AmbientLight(0xffffff, 0.25));
    const grid = new THREE.GridHelper(10, 40, 0x9a8462, 0x55606c);
    (grid.material as THREE.Material).transparent = true;
    (grid.material as THREE.Material).opacity = 0.4;
    scene.add(grid);
    const root = new THREE.Group();
    scene.add(root);
    const clock = new THREE.Clock();
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h, false);
      renderer.domElement.style.width = '100%';
      renderer.domElement.style.height = '100%';
      cam.aspect = w / h;
      cam.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();
    let raf = 0, time = 0;
    const tick = () => {
      const dt = clock.getDelta();
      const c = ctx.current;
      if (c?.mixer && !c.paused) c.mixer.update(dt);
      time += dt;
      for (const [m, base, ph] of c?.glows || []) m.emissiveIntensity = base * (1 + 0.35 * Math.sin(2 * Math.PI * 0.7 * time + ph));
      controls.update();
      renderer.render(scene, cam);
      raf = requestAnimationFrame(tick);
    };
    ctx.current = { renderer, scene, cam, controls, grid, root, loader: new GLTFLoader(), mixer: null, clips: [], glows: [], box: new THREE.Box3(), paused: false };
    tick();
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      pmrem.dispose();
      el.removeChild(renderer.domElement);
    };
  }, []);

  const frame = () => {
    const c = ctx.current;
    if (!c) return;
    const box: THREE.Box3 = c.box.isEmpty() ? new THREE.Box3(new THREE.Vector3(-0.3, 0, -0.3), new THREE.Vector3(0.3, 0.6, 0.3)) : c.box;
    const centre = box.getCenter(new THREE.Vector3());
    const r = box.getSize(new THREE.Vector3()).length() / 2 || 1;
    const d = r / Math.sin(THREE.MathUtils.degToRad(c.cam.fov / 2)) * 1.05;
    c.cam.position.copy(centre).add(new THREE.Vector3(-0.55, 0.45, 1).normalize().multiplyScalar(d));
    c.cam.near = d / 100;
    c.cam.far = d * 20;
    c.cam.updateProjectionMatrix();
    c.controls.target.copy(centre);
    c.controls.update();
  };

  const play = (name: string | null) => {
    const c = ctx.current;
    if (!c?.mixer) return;
    c.mixer.stopAllAction();
    const a = (c.clips as THREE.AnimationClip[]).find((x) => x.name === name) || c.clips[0];
    if (a) c.mixer.clipAction(a).setLoop(THREE.LoopRepeat, Infinity).play();
  };

  useEffect(() => {
    const c = ctx.current;
    if (!c) return;
    c.root.clear();
    c.box.makeEmpty();
    c.mixer = null;
    c.glows = [];
    setErr(null);
    onClips?.([]);
    if (!url) { frame(); return; }
    let alive = true;
    setBusy(true);
    c.loader.load(url, (g: any) => {
      if (!alive) return;
      c.root.add(g.scene);
      g.scene.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(g.scene);
      c.box.copy(box);
      c.grid.position.y = box.min.y;
      const size = box.getSize(new THREE.Vector3()).length();
      c.grid.scale.setScalar(Math.max(0.1, size / 4));
      let k = 0;
      g.scene.traverse((o: any) => {
        if (!o.isMesh) return;
        for (const m of Array.isArray(o.material) ? o.material : [o.material]) {
          if (m && (String(m.name).startsWith('mech_glow') || (m.emissive && m.emissive.getHex() > 0 && m.emissiveIntensity > 0))) {
            c.glows.push([m, m.emissiveIntensity || 1, (k++) * 0.9]);
          }
        }
      });
      c.clips = g.animations || [];
      c.mixer = c.clips.length ? new THREE.AnimationMixer(g.scene) : null;
      onClips?.(c.clips.map((a: THREE.AnimationClip) => a.name));
      play(clip);
      frame();
      setBusy(false);
    }, undefined, (e: any) => { if (alive) { setErr(String(e?.message || e)); setBusy(false); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url]);

  useEffect(() => { play(clip); }, [clip]);
  useEffect(() => { if (ctx.current) ctx.current.paused = paused; }, [paused]);

  return (
    <div className="viewer">
      <div className="viewer-canvas" ref={host} />
      <div className="viewer-tools" role="toolbar">
        <Tooltip label={t('web.v_frame')}><button type="button" className="vt icon" onClick={() => frame()} aria-label={t('web.v_frame')}><IconFocusCentered size={16} /></button></Tooltip>
        <Tooltip label={t(paused ? 'mech.play' : 'mech.pause')}>
          <button type="button" className="vt icon" onClick={() => setPaused(!paused)} aria-label={t(paused ? 'mech.play' : 'mech.pause')}>
            {paused ? <IconPlayerPlay size={16} /> : <IconPlayerPause size={16} />}
          </button>
        </Tooltip>
      </div>
      {!url && empty && <Text className="viewer-empty">{empty}</Text>}
      {err && <Text className="viewer-empty" c="rust.4">{t('web.v_failed', err)}</Text>}
      {busy && <LoadingVeil text={t('web.loading_model')} />}
    </div>
  );
}
