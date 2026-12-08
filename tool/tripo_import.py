"""A Tripo Studio model (made by a session through the Tripo MCP server) -> a draft of «Models → Check», finished like
every engine's model: the category's scale and pivot, collision proxy, preview sheet, inventory icon and <name>.json.
The draft then shows in «Models → Check» and opens in «Improve» (with the pictures given by --view).

    D:\\conda\\envs\\sf3d\\python.exe -I tool\\tripo_import.py <model.glb | https URL> --category character --name goblin
        [--view front=front.png --view left=... --view back=... --view right=...]
        [--meta task_id=... --meta model_id=... --meta model_version=v3.1-20260211 --meta credits=15 --meta seconds=95 ...]
        [--height 1.8] [--pivot bottom|center] [--rotate-y 0] [--collision none|convex|simplified]
        [--overwrite] [--no-preview] [--release]

A session's order (Tripo Studio MCP, the user's subscription credits; tested 2026-11-30, docs/Solve problems/
2026-11-30_tripo-mcp-vs-our-engines): tripo_create_image_upload_grant + HTTP PUT of every cut view (the PUT link
lives 15 min) -> tripo_multiview_to_model (hd v3.1-20260211 face_limit 50000 texture+pbr: 30 credits; smart_mesh
Nexus-v2.0-20260801 = P2.0, quad face_limit 10000: 105-120) -> tripo_get_model_task until success ->
tripo_get_model_asset model_url (GLB; a Smart Mesh model's model_url is an FBX: tripo_export_model format=glb +
tripo_get_model_export instead, free on Max) -> this script. Signed download links lived 24 h in the test; download at
once anyway (a URL argument is fetched here, into the work folder's own download/ folder; the link itself is never
written anywhere). Tripo's GLB is packed (EXT_meshopt_compression, quantized attributes): tool/glb_plain.mjs unpacks
it first (node + meshoptimizer from the web page's node_modules). Multi-view models face +X: turned by -90 deg.
A model made without texture has no UVs: it gets one Smart-UV unwrap with a flat picture (blender_draft_unwrap.py,
the same step as Pixal3D's bare shape), so «Improve» paints the views into it (--no-unwrap keeps it bare).

Where things go (export_dir / work_dir from tool/config.json, or SF3D_EXPORT_DIR / SF3D_WORK_DIR - the test bench):
  <work_dir>/tripo/<category>/<name>/  tripo_raw.glb (as delivered), tripo_plain.glb, view_<v>.png (cut pictures for
                                       «Improve»), pp_params.json, preview.png, tripo.json (what Tripo was asked)
  <work_dir>/web_drafts/export/<category>/<name>/<name>.glb + <name>.json + <name>_icon.png   (the draft)
  --release: <export_dir>/<category>/<name>/ instead of the drafts (only on the user's word).
<name>.json: the post-processing's numbers + engine "tripo", origin "tripo", source = the work folder (as Pixal3D and
Hunyuan from several views: «Improve» finds the pictures there, «Remove» the generation's traces), tripo {...}.
Prints «TRIPO_IMPORT_OK {json}» at the end.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import sf3d_tool as T  # noqa: E402

VIEWS = ("front", "left", "back", "right")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_BYTES = 600 * 1024 * 1024


def config() -> dict:
    cfg = dict(T.load_config())
    for key, env in (("export_dir", "SF3D_EXPORT_DIR"), ("work_dir", "SF3D_WORK_DIR")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def download(url: str, folder: Path) -> Path:
    """the signed link -> folder/model.glb or model.fbx by its first bytes (a fresh folder of its own: downloaded
    data is never run). Smart Mesh (P2.0) models' model_url is an FBX: tripo_export_model format=glb gives a GLB."""
    if not url.lower().startswith("https://"):
        raise SystemExit("only https links")
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    out = folder / "model.glb"
    req = urllib.request.Request(url, headers={"User-Agent": "sf3d-tripo-import"})
    with urllib.request.urlopen(req, timeout=180) as r, open(out, "wb") as f:
        n = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            n += len(chunk)
            if n > MAX_BYTES:
                raise SystemExit("the download is larger than 600 MB")
            f.write(chunk)
    with open(out, "rb") as f:
        head = f.read(20)
    if head.startswith(b"Kaydara FBX"):
        out = out.rename(out.with_suffix(".fbx"))
    return out


def fbx_to_glb(src: Path, dst: Path, cfg: dict) -> dict:
    """Tripo's FBX (Smart Mesh model_url) -> GLB with the app's own converter in headless Blender"""
    r = subprocess.run([cfg["blender_exe"], "-b", "--factory-startup", "-P", str(ROOT / "blender_fbx_to_glb.py"), "--",
                        str(src), str(dst)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=600, creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("FBX2GLB_OK")), None)
    if not line or not dst.exists():
        raise SystemExit("FBX -> GLB failed: " + (r.stdout + r.stderr)[-500:])
    return json.loads(line.split(" ", 1)[1])


def glb_json(path: Path) -> dict:
    b = path.read_bytes()
    if b[:4] != b"glTF":
        raise SystemExit(f"not a GLB: {path.name} (an expired link returns an error page - ask Tripo for a new one)")
    n = int.from_bytes(b[12:16], "little")
    return json.loads(b[20:20 + n])


def plain(src: Path, dst: Path) -> dict:
    """packed GLB -> plain GLB (glb_plain.mjs); an unpacked one is copied"""
    j = glb_json(src)
    used = set(j.get("extensionsUsed") or [])
    if not used & {"EXT_meshopt_compression", "KHR_mesh_quantization", "KHR_texture_transform"}:
        shutil.copy2(src, dst)
        return {"packed": False, "extensions": sorted(used)}
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        raise SystemExit("the GLB is packed (meshopt) and node.js is not found to unpack it")
    r = subprocess.run([node, str(ROOT / "glb_plain.mjs"), str(src), str(dst)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("GLB_PLAIN ")), None)
    if r.returncode or not line or not dst.exists():
        raise SystemExit("unpacking failed: " + (r.stdout + r.stderr)[-500:])
    return {"packed": True, "extensions": sorted(used), **json.loads(line[len("GLB_PLAIN "):])}


def mesh_info(path: Path) -> dict:
    """triangles and whether every primitive has UVs (glTF JSON only)"""
    j = glb_json(path)
    prims = [p for m in j.get("meshes", []) for p in m.get("primitives", [])]
    tris = sum(j["accessors"][p["indices"]]["count"] // 3 for p in prims if "indices" in p)
    return {"triangles": tris, "uv": bool(prims) and all("TEXCOORD_0" in p.get("attributes", {}) for p in prims)}


def unwrap(src: Path, dst: Path, faces: int, cfg: dict) -> None:
    """a bare mesh (Tripo without texture) -> Smart-UV unwrap + a flat base-colour / metal-roughness picture, its
    face count kept (blender_draft_unwrap.py: the Pixal3D engine's step 7)"""
    r = subprocess.run([cfg["blender_exe"], "-b", "-noaudio", "-t", "6", "--python-exit-code", "1", "-P",
                        str(ROOT / "blender_draft_unwrap.py"), "--", str(src), str(dst), f"faces={int(faces)}"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                       creationflags=NO_WINDOW)
    if r.returncode or not dst.exists():
        raise SystemExit("unwrap failed: " + (r.stdout + r.stderr)[-500:])


def cut_views(views: dict, work: Path) -> dict:
    """the pictures Tripo was given -> work/view_<v>.png with the background cut, the same way as the Pixal3D engine
    (alpha kept / one flat colour / rembg u2net for the whole set), so «Improve» lays them over the model"""
    import numpy as np
    from PIL import Image
    import pixal3d_engine as P3   # (only its picture helpers: no WSL needed)
    for old in work.glob("view_*.png"):
        old.unlink()
    neural = any(Image.open(views[v]).convert("RGBA").getextrema()[3][0] == 255
                 and P3._flat_cut(Image.open(views[v])) is None for v in VIEWS if views.get(v))
    session, how = None, {}
    for v in VIEWS:
        if not views.get(v):
            continue
        im, session, how[v] = P3._cut(views[v], session, neural)
        im, m = P3._clean_alpha(im)
        if np.any(m):
            im.save(work / f"view_{v}.png")
    return how


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("glb", help="the downloaded GLB, or Tripo's https link (fetched at once)")
    ap.add_argument("--category", required=True, choices=["item", "prop", "building", "character", "vegetation", "armor"])
    ap.add_argument("--name", required=True)
    ap.add_argument("--view", action="append", default=[], help="front=path (also left, back, right)")
    ap.add_argument("--meta", action="append", default=[], help="key=value about the Tripo task (numbers kept as numbers)")
    ap.add_argument("--height", type=float, help="metres (default: the category's preset)")
    ap.add_argument("--pivot", choices=["bottom", "center"])
    ap.add_argument("--rotate-y", type=float, default=-90.0,
                    help="degrees about the vertical; Tripo's multi-view models face +X, the app's face +Z: -90 "
                         "(measured 2026-11-30: side silhouettes .84/.88 at -90, .63/.68 at +90)")
    ap.add_argument("--collision", choices=["none", "convex", "simplified"])
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--no-unwrap", action="store_true", help="leave a model without UVs bare")
    ap.add_argument("--release", action="store_true", help="straight into export_dir (only when the user said so)")
    a = ap.parse_args(argv)

    t0 = time.time()
    cfg = config()
    category = a.category
    preset = cfg["categories"][category]
    stem = T.slug(a.name)
    work = Path(cfg["work_dir"]) / "tripo" / category / stem
    root = Path(cfg["export_dir"]) if a.release else Path(cfg["work_dir"]) / "web_drafts" / "export"
    final = root / category / stem / f"{stem}.glb"
    if final.exists() and not a.overwrite:
        raise SystemExit(f"{final} already exists (--overwrite to replace it)")
    work.mkdir(parents=True, exist_ok=True)

    src = Path(a.glb)
    if a.glb.lower().startswith("https://"):
        src = download(a.glb, work / "download")
    elif not src.exists():
        raise SystemExit(f"no such file: {src}")
    if src.suffix.lower() == ".fbx" or src.read_bytes()[:11] == b"Kaydara FBX":
        shutil.copy2(src, work / "tripo_raw.fbx")
        fbx_to_glb(work / "tripo_raw.fbx", work / "tripo_fbx.glb", cfg)
        src = work / "tripo_fbx.glb"
    raw = work / "tripo_raw.glb"
    if src.resolve() != raw.resolve():
        shutil.copy2(src, raw)
    flat = work / "tripo_plain.glb"
    unpack = plain(raw, flat)
    mi = mesh_info(flat)
    unpack["triangles"] = mi["triangles"]
    if not mi["uv"] and not a.no_unwrap:
        uv = work / "tripo_uv.glb"
        unwrap(flat, uv, mi["triangles"], cfg)
        unpack["unwrapped"] = True
        flat = uv

    views = {}
    for spec in a.view:
        k, _, p = spec.partition("=")
        if k not in VIEWS or not Path(p).exists():
            raise SystemExit(f"bad --view {spec!r} (front|left|back|right = an existing picture)")
        views[k] = str(Path(p).resolve())
    cut = cut_views(views, work) if views else {}

    meta = {}
    for spec in a.meta:
        k, _, v = spec.partition("=")
        try:
            meta[k] = json.loads(v)
        except ValueError:
            meta[k] = v
    meta.pop("url", None)   # (a signed link never goes into a file)
    (work / "tripo.json").write_text(json.dumps({**meta, "views": sorted(views), "unpack": unpack}, indent=1),
                                     encoding="utf-8")

    pp = dict(height=a.height, pivot=a.pivot, metallic=None, roughness=None, width=None, depth=None,
              collision=a.collision, collision_faces=cfg.get("collision_faces", 800), rotate_y=a.rotate_y,
              color_refs=[], color_strength=0.0, saturation=1.0, brightness=1.0, materials=None, category=category)
    veg = category == "vegetation"
    stats = T.postprocess(flat, final, preset, pp["height"], pp["pivot"], None, None,
                          collision="none" if veg else pp["collision"], collision_faces=pp["collision_faces"],
                          rotate_y=pp["rotate_y"], category=category)
    if veg:
        import sf3d_ui as UI   # (heavy import: only for the wind pass of vegetation)
        stats["wind"] = UI.vegetation_pass(final)
    # the same record as the app's engines (sf3d_ui.save_pp): «Release» re-points it, «sf3d-tool post» re-runs it
    (work / "pp_params.json").write_text(json.dumps(dict(name=stem, category=category, src=str(flat), final=str(final),
                                                         pp=pp), indent=2, ensure_ascii=False), encoding="utf-8")
    version = str(meta.get("model_version") or "")
    stats.update(engine="tripo", origin="tripo", shape=f"tripo {meta.get('family', '')} {version}".strip(),
                 source=str(work), category=category, views=sorted(views), cut=cut,
                 seconds=meta.get("seconds"), import_seconds=round(time.time() - t0, 1),
                 tripo={k: v for k, v in meta.items() if k != "seconds"}, packed=unpack.get("packed"))
    (final.parent / f"{stem}.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")

    if not a.no_preview:
        try:
            res = T.render_previews(final, work, final.parent / f"{stem}_icon.png", cfg)
            stats["preview"], stats["icon"] = res["preview"], res["icon"]
        except Exception as e:  # noqa: BLE001
            print(f"preview and icon not made: {e}", file=sys.stderr)
    stats["glb"] = str(final)
    stats["import_seconds"] = round(time.time() - t0, 1)
    print("TRIPO_IMPORT_OK " + json.dumps({k: stats[k] for k in ("glb", "faces", "size_m", "engine", "source",
                                                                  "import_seconds", "packed") if k in stats}))
    return stats


if __name__ == "__main__":
    main()
