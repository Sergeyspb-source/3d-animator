"""The knife: a piece cut by hand out of a dressed, generated model (Tripo, Hunyuan3D, TRELLIS.2, Pixal3D: one shell,
the clothes and the body in one surface) and put on our character — instead of Tripo's Smart Segment
(«Equipment → Workshop → Off a dressed model» → «Cut with the knife»; the page: tool/knife_editor.html).

prepare(cfg, model, rig, twin=None)  the dressed model with a skeleton (rigged once by `rig` when it has none: outfit.py's
                          UniRig, cached per file; or, with `twin` - the same character bare, rigged by landmarks -
                          put onto the twin by the head and the bones and skinned to its skeleton: blender_outfit_twin.py),
                          its light copy for the page and its joints (blender_knife.py prep);
cut(cfg, req)             the exact cut and cleaning in Blender (blender_knife.py cut): the segment (skinned to the
                          dressed skeleton), a copy with its wall, its light copy and its open edges for the page;
fit(cfg, req, rigged)     the last cut put on the character (blender_knife_fit.py; a tunic, a vest, a skirt then given
                          the cloth finish, knife_cloth.py: skirt hull and weights, collar with the head, the face kept
                          open, the covered skin hidden), with pictures of its own (not the generated model's whole
                          atlas: own_atlas), as any fitted piece:
                          <item>.glb, .mask.json, .src.glb (the cut with its wall and the dressed skeleton: the
                          «Finished piece» editor places it by its own skeleton) and .fit.json (the knife's settings);
save_ready(cfg, req, rigged)  only .src.glb + .fit.json: the piece opens in «Finished piece (GLB)» to be placed by hand;
qa(cfg, rigged, item, kind)   «Check in motion» (armour_gen_ui.qa: blender_wear_qa.py on the character's clips).

Blender runs directly from the app's task queue, or through the machine-wide heavy lane (tool/blender_queue.py) when
SF3D_BLENDER_QUEUE=1 (a test server started from a session)."""
import json
import os
import re
import struct
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import wear_files as WF
import sf3d_paths as _P  # noqa: E402

ROOT = Path(__file__).resolve().parent
BLENDER = _P.blender()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# kind -> (sided, triangle budget with the wall); the fit's own table (bones, joints, mask) is in blender_knife_fit.py
KINDS = {"bracer": (True, 2400), "rerebrace": (True, 2400), "elbow": (True, 1600), "glove": (True, 3000),
         "pauldron": (True, 3000), "cuisse": (True, 3000), "greave": (True, 2600), "poleyn": (True, 1600),
         "footwear": (True, 3000), "cuirass": (False, 9000), "gorget": (False, 2500), "helmet": (False, 5000),
         "tunic": (False, 9000), "vest": (False, 7000), "trousers": (False, 7000), "skirt": (False, 6000),
         "belt": (False, 3000)}
RIGID_KINDS = {"bracer", "rerebrace", "elbow", "pauldron", "cuisse", "greave", "poleyn", "cuirass", "gorget", "helmet"}


def slug(text) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(text or "").lower()).strip("_") or "model"


def work_of(cfg, model) -> Path:
    return Path(cfg["work_dir"]) / "knife" / slug(Path(model).stem)


def _stamp(p: Path) -> str:
    st = Path(p).stat()
    return f"{st.st_size}:{int(st.st_mtime)}"


def has_skeleton(glb) -> bool:
    """Whether a GLB has a skin (read from its JSON chunk, no Blender)."""
    with open(glb, "rb") as f:
        head = f.read(20)
        if len(head) < 20 or head[:4] != b"glTF":
            return False
        n = struct.unpack("<I", head[12:16])[0]
        js = json.loads(f.read(n).decode("utf-8", "replace"))
    return bool(js.get("skins"))


def figure_size(glb):
    """(height, width, depth) of a GLB as it stands in its scene (glTF: Y up): the meshes' boxes through the nodes'
    transforms, read from its JSON chunk (no Blender). None when it has no meshes."""
    import numpy as np
    with open(glb, "rb") as f:
        head = f.read(20)
        if len(head) < 20 or head[:4] != b"glTF":
            return None
        js = json.loads(f.read(struct.unpack("<I", head[12:16])[0]).decode("utf-8", "replace"))
    acc, nodes, meshes = js.get("accessors", []), js.get("nodes", []), js.get("meshes", [])

    def local(nd):
        if "matrix" in nd:
            return np.array(nd["matrix"], float).reshape(4, 4).T
        x, y, z, w = nd.get("rotation", [0, 0, 0, 1])
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3] = r * np.array(nd.get("scale", [1, 1, 1]), float)
        m[:3, 3] = nd.get("translation", [0, 0, 0])
        return m

    pts = []

    def walk(i, parent, seen):
        if i in seen or i >= len(nodes):
            return
        seen.add(i)
        m = parent @ local(nodes[i])
        if "mesh" in nodes[i] and nodes[i]["mesh"] < len(meshes):
            for pr in meshes[nodes[i]["mesh"]].get("primitives", []):
                a = acc[pr["attributes"]["POSITION"]] if "POSITION" in pr.get("attributes", {}) else {}
                lo, hi = a.get("min"), a.get("max")
                if lo and hi:
                    c = np.array([[x, y, z, 1.0] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                    pts.append((c @ m.T)[:, :3])
        for ch in nodes[i].get("children", []):
            walk(ch, m, seen)

    scenes = js.get("scenes") or [{"nodes": list(range(len(nodes)))}]
    seen = set()
    for i in scenes[min(js.get("scene", 0), len(scenes) - 1)].get("nodes", []):
        walk(i, np.eye(4), seen)
    if not pts:
        return None
    p = np.vstack(pts)
    s = p.max(0) - p.min(0)
    return float(s[1]), float(s[0]), float(s[2])


def not_a_figure(glb):
    """(height, width) when a GLB is not a figure standing at full height - a prop, a pack of skulls, a creature on
    all fours: lower than half its width or depth. Checked before the preparation: UniRig rigs only humanoids and
    the knife takes pieces off a dressed character standing in a T or A pose (arms out: as wide as tall)."""
    try:
        size = figure_size(glb)
    except Exception:  # noqa: BLE001  (a file the checker cannot read: the preparation says what is wrong)
        return None
    if not size:
        return None
    h, w, d = size
    return (round(h, 2), round(max(w, d), 2)) if h < 0.5 * max(w, d) else None


def blender(cfg, script, job_path, timeout=1800):
    """(stdout, stderr) of a Blender script on a job file: in the heavy lane when SF3D_BLENDER_QUEUE=1."""
    args = ["-b", "--factory-startup", "-P", str(ROOT / script), "--", str(job_path)]
    if os.environ.get("SF3D_BLENDER_QUEUE") == "1":
        cmd = [sys.executable, str(ROOT / "blender_queue.py"), "--"] + args
    else:
        cmd = [cfg.get("blender_exe") or BLENDER] + args
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=NO_WINDOW)
    return r.stdout, r.stderr


def _line(out, tag):
    return next((x for x in out.splitlines() if x.startswith(tag + " ")), None)


def twin_landmarks(twin) -> Path | None:
    """a landmark rig's markup beside it (<stem>_landmarks_rigged.glb -> <stem>_landmarks.json)"""
    t = Path(twin)
    lm = t.with_name(t.name.replace("_landmarks_rigged.glb", "_landmarks.json"))
    return lm if lm != t and lm.exists() else None


def prep_stamp(model, twin=None) -> str:
    """what a preparation is made from: the dressed model's file and, on the twin's way, the twin's"""
    return _stamp(model) + (f"|twin:{Path(twin).as_posix()}:{_stamp(twin)}" if twin else "")


def prepare(cfg, model, rig=None, log=print, twin=None) -> dict:
    """The dressed model ready for the page: {model (with a skeleton), preview, joints, info, work}. rig(src, dst)
    makes dst a rigged copy of src (True on success); a model with a skeleton is used as it is. twin: the bare
    character the dressed model was generated from (its landmark rig): the dressed model is put onto it and skinned
    to its skeleton (no UniRig), and the knife's fit measures the twin's skin, not the clothes (no squeeze)."""
    model = Path(model)
    w = work_of(cfg, model)
    w.mkdir(parents=True, exist_ok=True)
    meta = w / "prep.json"
    stamp = prep_stamp(model, twin)
    if meta.exists():
        m = json.loads(meta.read_text(encoding="utf-8"))
        if m.get("stamp") == stamp and Path(m.get("preview", "")).exists() and Path(m.get("rigged", "")).exists():
            return {**m, "joints": json.loads((w / "joints.json").read_text(encoding="utf-8"))}
    rigged = model
    twin_rep = None
    if twin:
        lm = twin_landmarks(twin)
        if lm is None:
            raise ValueError("the twin needs a skeleton by landmarks (its _landmarks.json)")
        rigged = w / "dressed_twin.glb"
        log("twin")
        tj = w / "twin_job.json"
        tj.write_text(json.dumps({"dressed": str(model), "twin": str(twin), "landmarks": str(lm), "out": str(rigged),
                                  "report": str(w / "twin_report.json")}, ensure_ascii=False), encoding="utf-8")
        out, err = blender(cfg, "blender_outfit_twin.py", tj, 900)
        line = _line(out, "TWIN_OK")
        if not line:
            raise RuntimeError(_line(out, "TWIN_FAIL") or (out + err)[-600:])
        twin_rep = json.loads(line.split(" ", 1)[1])
    elif not has_skeleton(model):
        if rig is None:
            raise ValueError("the dressed model has no skeleton")
        rigged = w / "dressed_rigged.glb"
        log("rig")
        if not rig(model, rigged) or not rigged.exists():
            raise RuntimeError("the dressed model could not be rigged")
    job = w / "prep_job.json"
    job.write_text(json.dumps({"mode": "prep", "model": str(rigged), "out_dir": str(w), "faces": 80000}), encoding="utf-8")
    out, err = blender(cfg, "blender_knife.py", job, 900)
    line = _line(out, "KNIFE_OK")
    if not line:
        raise RuntimeError((_line(out, "KNIFE_FAIL") or (out + err)[-600:]))
    info = json.loads(line.split(" ", 1)[1])
    m = {"stamp": stamp, "source": str(model), "rigged": str(rigged), "preview": (w / "preview.glb").as_posix(),
         "info": info, "work": w.as_posix(), "twin": str(twin) if twin else None, "twin_report": twin_rep}
    meta.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**m, "joints": json.loads((w / "joints.json").read_text(encoding="utf-8"))}


def _prep(cfg, model) -> dict:
    meta = work_of(cfg, model) / "prep.json"
    if not meta.exists():
        raise ValueError("prepare the model first")
    return json.loads(meta.read_text(encoding="utf-8"))


def cut(cfg, req) -> dict:
    """req: {model (the dressed model as given), knives, keep, edits, clean, wall}. The segment, its walled copy,
    its light copy, its open edges and the report, in work/knife/<model>/cut/."""
    p = _prep(cfg, req["model"])
    w = Path(p["work"]) / "cut"
    w.mkdir(parents=True, exist_ok=True)
    if not req.get("keep"):
        raise ValueError("no part chosen")
    job = {"mode": "cut", "model": p["rigged"], "knives": req.get("knives") or [], "keep": req["keep"],
           "edits": req.get("edits") or [], "clean": req.get("clean") or {}, "wall": float(req.get("wall") or .0025),
           "out": str(w / "segment.glb"), "wall_out": str(w / "segment_wall.glb"), "preview": str(w / "segment_preview.glb"),
           "edges": str(w / "edges.json"), "report": str(w / "report.json")}
    (w / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    out, err = blender(cfg, "blender_knife.py", w / "job.json", 1800)
    (w / "blender.log").write_text(out + err, encoding="utf-8")
    line = _line(out, "KNIFE_OK")
    if not line:
        fail = _line(out, "KNIFE_FAIL")
        raise RuntimeError(fail.split(" ", 1)[1] if fail else (out + err)[-600:])
    rep = json.loads(line.split(" ", 1)[1])
    return {"ok": True, "segment": (w / "segment.glb").as_posix(), "preview": (w / "segment_preview.glb").as_posix(),
            "edges": json.loads((w / "edges.json").read_text(encoding="utf-8")), "report": rep,
            "stamp": int((w / "segment.glb").stat().st_mtime)}


def shrink_images(glb, max_side=2048, quality=90) -> int:
    """A GLB's PNG pictures with no real transparency re-encoded as JPEG (and at most max_side): a generated model's
    whole atlas rides along with every piece cut out of it, and Tripo's metal/roughness PNG alone was 9 of a piece's
    12 MB (Blender's exporter keeps a packed picture's own bytes). The binary chunk is laid out again. -> bytes saved"""
    import io
    from PIL import Image
    raw = Path(glb).read_bytes()
    magic, ver, _ = struct.unpack_from("<III", raw, 0)
    jl = struct.unpack_from("<I", raw, 12)[0]
    J = json.loads(raw[20:20 + jl].decode("utf-8"))
    o = 20 + jl
    bl = struct.unpack_from("<I", raw, o)[0]
    BIN = raw[o + 8:o + 8 + bl]
    views = [BIN[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]] for v in J.get("bufferViews", [])]
    changed = False
    for img in J.get("images", []):
        if "bufferView" not in img:
            continue
        data = views[img["bufferView"]]
        im = Image.open(io.BytesIO(data))
        big = max(im.size) > max_side
        if img.get("mimeType") != "image/png" and not big:
            continue
        if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
            continue   # (real transparency: kept as it is)
        im = im.convert("RGB")
        if big:
            k = max_side / max(im.size)
            im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality)
        if len(buf.getvalue()) < len(data) or big:
            views[img["bufferView"]] = buf.getvalue()
            img["mimeType"] = "image/jpeg"
            changed = True
    if not changed:
        return 0
    out = bytearray()
    for v, data in zip(J["bufferViews"], views):
        out += b"\0" * ((-len(out)) % 4)
        v["byteOffset"] = len(out)
        v["byteLength"] = len(data)
        out += data
    out += b"\0" * ((-len(out)) % 4)
    J["buffers"][0]["byteLength"] = len(out)
    js = json.dumps(J, separators=(",", ":")).encode("utf-8")
    js += b" " * ((-len(js)) % 4)
    blob = (struct.pack("<III", magic, ver, 12 + 8 + len(js) + 8 + len(out)) + struct.pack("<II", len(js), 0x4E4F534A) + js
            + struct.pack("<II", len(out), 0x004E4942) + bytes(out))
    Path(glb).write_bytes(blob)
    return len(raw) - len(blob)


def own_atlas(glb) -> dict:
    """The piece's own small pictures in place of the generated model's whole atlas (glb_own_atlas: its UV islands
    copied pixel for pixel into a square of their own; a bracer's 2048 maps became 384). Never fails a fit: on any
    trouble the piece keeps the atlas."""
    try:
        import glb_own_atlas as OA
        return OA.own_atlas(glb)
    except Exception as e:   # noqa: BLE001
        return {"error": str(e)[:300]}


def item_name(rigged, kind, name=None) -> str:
    """<kind>_<name> (wear_files' rule: the kind first, so the folder and the layer follow); the same name again is
    the same piece made anew."""
    base = slug(name) if name else ""
    base = base if base.startswith(kind) else f"{kind}_{base or 'cut'}"
    return base


def _knife_state(req, p):
    keys = ("knives", "keep", "edits", "clean", "kind", "side", "mirror", "thick", "gap", "rigid", "budget", "cloth")
    return {"source": p["source"], "rigged_source": p["rigged"], "twin": p.get("twin"), **{k: req.get(k) for k in keys if k in req}}


def _write_fit(rigged, item, kind, req, p, src_glb: Path):
    src = WF.path(rigged, item, ".src.glb", kind=kind, make=True)
    src.write_bytes(src_glb.read_bytes())
    shrink_images(src)
    own_atlas(src)
    fit = WF.path(rigged, item, ".fit.json", kind=kind)
    fit.write_text(json.dumps({"item": item, "src": src.name, "saved": datetime.now().isoformat(timespec="seconds"),
                               "state": None, "knife": _knife_state(req, p)}, ensure_ascii=False, indent=1), encoding="utf-8")
    return src, fit


def fit(cfg, req, rigged) -> dict:
    """req: {model, kind, side, mirror, item, thick, gap, rigid, budget, under, press_in}: the last cut put on."""
    p = _prep(cfg, req["model"])
    w = Path(p["work"]) / "cut"
    seg = w / "segment.glb"
    if not seg.exists():
        raise ValueError("cut first")
    kind = req.get("kind") or "cuirass"
    sided, budget = KINDS.get(kind, (False, 6000))
    item = item_name(rigged, kind, req.get("item"))
    out = WF.path(rigged, item, ".glb", kind=kind, make=True)
    mask = WF.path(rigged, item, ".mask.json", kind=kind)
    under = [str(WF.path(rigged, u, ".glb")) for u in req.get("under") or [] if u != item and WF.path(rigged, u, ".glb").exists()]
    fw = Path(p["work"]) / "fit" / item
    fw.mkdir(parents=True, exist_ok=True)
    job = {"segment": str(seg), "dressed": p.get("twin") or p["rigged"], "character": str(rigged), "kind": kind,
           "side": req.get("side") or "L", "mirror": bool(req.get("mirror", sided)) and sided,
           "thick": float(req.get("thick") or .0025), "gap": float(req.get("gap") or .003),
           "rigid": req.get("rigid"), "budget": int(req.get("budget") or budget), "under": under,
           "press_in": req.get("press_in"), "item": item, "out": str(fw / "piece.glb"), "mask": str(fw / "mask.json"),
           "report": str(fw / "report.json")}
    import knife_cloth as KC
    if kind in KC.SKIRT_KINDS:   # (cloth as the sample has it: pushed off what is under it, a coat's skirt tore into strips)
        job["push"] = bool(req.get("push", False))
    if p.get("twin") and kind in ("glove", "footwear"):   # (the hand, the foot hidden whole: a goblin's straight fingers and big toes came out)
        job.update({"mask_way": "bones", "descend": True})
    (fw / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    o, e = blender(cfg, "blender_knife_fit.py", fw / "job.json", 1800)
    (fw / "blender.log").write_text(o + e, encoding="utf-8")
    line = _line(o, "KFIT_OK")
    if not line:
        fail = _line(o, "KFIT_FAIL")
        raise RuntimeError(fail.split(" ", 1)[1] if fail else (o + e)[-800:])
    rep = json.loads(line.split(" ", 1)[1])
    if kind in KC.SKIRT_KINDS and req.get("cloth", True) and (fw / "mask.json").exists():
        lm = twin_landmarks(rigged)
        rep["cloth"] = KC.finish(fw / "piece.glb", fw / "mask.json", rigged, lm, kind) if lm else "no landmarks: skipped"
    rep["bytes_saved"] = shrink_images(fw / "piece.glb")
    rep["own_atlas"] = own_atlas(fw / "piece.glb")
    out.write_bytes((fw / "piece.glb").read_bytes())
    if (fw / "mask.json").exists():
        mask.write_bytes((fw / "mask.json").read_bytes())
    _write_fit(rigged, item, kind, req, p, w / "segment_wall.glb" if (w / "segment_wall.glb").exists() else seg)
    equip = ROOT / "godot" / "sf3d_equip.gd"   # (the folder goes into a Godot project as is, as landmarks._wear does)
    if equip.exists():
        (Path(rigged).parent / equip.name).write_bytes(equip.read_bytes())
    return {"ok": True, "item": item, "glb": out.resolve().as_posix(), "report": rep}


def save_ready(cfg, req, rigged) -> dict:
    """The cut (with its wall and the dressed skeleton) as a finished piece of the character: .src.glb + .fit.json,
    no fit yet — it opens in «Finished piece (GLB)», placed by its own skeleton, to be put on by hand."""
    p = _prep(cfg, req["model"])
    w = Path(p["work"]) / "cut"
    src = w / "segment_wall.glb" if (w / "segment_wall.glb").exists() else w / "segment.glb"
    if not src.exists():
        raise ValueError("cut first")
    kind = req.get("kind") or "cuirass"
    item = item_name(rigged, kind, req.get("item"))
    s, f = _write_fit(rigged, item, kind, req, p, src)
    return {"ok": True, "item": item, "src": s.resolve().as_posix(), "fit": f.resolve().as_posix()}


def qa(cfg, rigged, item, kind) -> dict:
    import armour_gen_ui as AG
    return AG.qa(cfg, {"rigged": str(rigged), "item": item, "piece": kind})
