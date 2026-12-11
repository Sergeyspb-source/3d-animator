"""Hand-placed landmark rigging (Mixamo-like): the user marks chin, groin, shoulders, elbows, wrists, knees and
ankles on the front view in landmark_editor.html; derived joints (spine, neck, clavicles, hips, toes) are
computed there and stay editable. blender_landmark_rig.py builds the armature with standard humanoid names
(Mixamo or Godot, same tables as rigging.py) and skins the model with Blender heat weights.
"""
from __future__ import annotations

import base64
import glob
import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
import wear_files as WF
import i18n
from i18n import t as _t
import sf3d_paths as _P  # noqa: E402

ROOT = Path(__file__).resolve().parent
EDITOR = ROOT / "landmark_editor.html"
TARGET_ID = "sf3d_landmarks_json"   # Gradio textbox the editor writes into

REQUIRED = ["hips", "spine", "spine1", "spine2", "neck", "head", "head_top"] + [
    f"{k}_{s}" for s in "LR" for k in ("shoulder", "arm", "forearm", "hand", "hand_end",
                                       "upleg", "leg", "foot", "toe", "toe_end")]


def bone_names(naming="mixamo"):
    """Editor joint id -> bone name, from the same naming tables as UniRig's rename step."""
    from rigging import NAMINGS
    cfg = NAMINGS[naming]
    p = cfg["prefix"]
    out = {"hips": p + cfg["hips"], "neck": p + cfg["neck"], "head": p + cfg["head"], "jaw": p + "Jaw"}
    for k, jid in enumerate(["spine", "spine1", "spine2"]):
        out[jid] = p + cfg["spine"][k]
    for s, side in (("L", "Left"), ("R", "Right")):
        for jid, role in (("shoulder", "shoulder"), ("arm", "arm"), ("forearm", "forearm"), ("hand", "hand"),
                          ("upleg", "upleg"), ("leg", "leg"), ("foot", "foot"), ("toe", "toe")):
            out[f"{jid}_{s}"] = p + cfg[role].replace("{S}", side)
        out[f"heel_{s}"] = p + f"{side}Heel"   # helper, no weights
        out[f"eye_{s}"] = p + f"{side}Eye"
        for f in ("thumb", "index", "middle", "ring", "pinky"):
            F = f.capitalize()
            if naming == "mixamo":   # LeftHandIndex1..3, plus the Mixamo end bone 4 for reading FBX rigs
                for k in range(1, 5):
                    out[f"{f}{k}_{s}"] = p + f"{side}Hand{F}{k}"
            else:                    # Godot humanoid profile
                parts = ["Metacarpal", "Proximal", "Distal"] if f == "thumb" else ["Proximal", "Intermediate", "Distal"]
                for k, part in enumerate(parts, 1):
                    out[f"{f}{k}_{s}"] = p + f"{side}{F}{part}"
    return out


def source_path(upload, asset, export_dir):
    if upload:
        return Path(upload if isinstance(upload, str) else upload.name)
    if asset:   # "category/name": its source, else (a source loaded once and never kept) its skeleton's model
        cat, nm = asset.split("/", 1)
        d = Path(export_dir) / cat / nm
        return next((d / n for n in (f"{nm}.glb", f"{nm}_landmarks_rigged.glb", f"{nm}_rigged.glb") if (d / n).exists()), d / f"{nm}.glb")
    return None


def clean_glb(src: Path) -> Path:
    """A GLB the editor and Blender can read as a plain mesh. Tripo's own auto-rig ships inverse bind matrices of
    garbage (1e32): three.js and Blender skin the mesh with them and it explodes. The old rig is rebuilt anyway, so
    the skins go (the vertices are stored in the rest pose), and so do stray helper meshes (Tripo leaves a 42-vertex
    unit icosphere at the origin, which would set the model's size). Returns src itself when nothing needs cleaning."""
    import struct
    import tempfile
    if src.suffix.lower() != ".glb":
        return src
    b = src.read_bytes()
    if b[:4] != b"glTF":
        return src
    n = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + n])
    counts = {}
    for mi, m in enumerate(j.get("meshes", [])):
        counts[mi] = sum(j["accessors"][p["attributes"]["POSITION"]]["count"] for p in m["primitives"] if "POSITION" in p["attributes"])
    big = max(counts.values(), default=0)
    stray = [nd for nd in j.get("nodes", []) if "mesh" in nd and counts.get(nd["mesh"], 0) < 200 and big > 5000]
    if not j.get("skins") and not stray:
        return src
    for nd in j.get("nodes", []):
        nd.pop("skin", None)
    for nd in stray:
        nd.pop("mesh")
    j.pop("skins", None)
    j.pop("animations", None)
    for m in j.get("meshes", []):
        for p in m["primitives"]:
            for k in [k for k in p["attributes"] if k.startswith(("JOINTS_", "WEIGHTS_"))]:
                p["attributes"].pop(k)
    js = json.dumps(j, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    rest = b[20 + n:]
    out = Path(tempfile.gettempdir()) / "sf3d_clean" / f"{src.stem}_{int(src.stat().st_mtime)}.glb"
    out.parent.mkdir(parents=True, exist_ok=True)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + rest
    out.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)
    return out


def _glb_json(glb: Path) -> dict:
    """The GLB's JSON chunk (only it is read, not the buffers)."""
    import struct
    with open(glb, "rb") as fh:
        head = fh.read(20)
        n = struct.unpack("<I", head[12:16])[0]
        return json.loads(fh.read(n))


FIST_FINGERS = ("thumb", "index", "middle", "ring", "pinky")


# ---------------------------------------------------------------- any skeleton, not only the landmark one
# A character's skeleton is either built from the markup (<name>_landmarks_rigged.glb, its markup <name>_landmarks.json)
# or made by the auto-rigger (<name>_rigged.glb, its passport <name>_rig.json: the bone names and the mapping). Every
# tool takes either: what the markup gives (the joints the «Броня» mode places a piece between, the remembered fist)
# comes for an auto-rig from its bones and its passport. Only the face (jaw, eyes, the mouth's shape keys) needs the
# face marked: the auto-rigger does not find eyes and lips.
def has_skin(glb) -> bool:
    """True if the GLB is skinned (has a skeleton the mesh follows)."""
    try:
        return Path(glb).suffix.lower() == ".glb" and bool(_glb_json(glb).get("skins"))
    except Exception:  # noqa: BLE001  (not a GLB, a broken one)
        return False


def is_landmark_rig(rigged) -> bool:
    return Path(rigged).name.endswith("_landmarks_rigged.glb")


def is_rig(rigged) -> bool:
    """A model with a skeleton any tool can work on: built from the markup, auto-rigged, or a skinned GLB loaded as is."""
    if not rigged or not Path(rigged).exists():
        return False
    p = Path(rigged)
    return is_landmark_rig(p) or p.name.endswith("_rigged.glb") or has_skin(p)


def rig_meta(rigged: Path) -> Path:
    """The file that holds what the skeleton's tools remember (the fist, the bone names): the markup for a landmark
    rig, the passport <name>_rig.json beside any other."""
    rigged = Path(rigged)
    return rigged.with_name(_stem(rigged) + ("_landmarks.json" if is_landmark_rig(rigged) else "_rig.json"))


def _read_meta(rigged: Path) -> dict:
    try:
        d = json.loads(rig_meta(rigged).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def rig_naming(rigged: Path, j: dict | None = None) -> str:
    """"mixamo" or "godot": the bone names of the skeleton (from its markup / passport, else by its bones)."""
    meta = _read_meta(rigged).get("naming")
    if meta in ("mixamo", "godot"):
        return meta
    names = {nd.get("name") for nd in (j or _glb_json(rigged)).get("nodes", [])}
    return max(("mixamo", "godot"), key=lambda n: sum(b in names for b in bone_names(n).values()))


def _rest_worlds(j: dict) -> list:
    """Each node's world matrix (4x4 numpy) in the GLB's rest."""
    import numpy as np
    nodes = j.get("nodes", [])
    parent = {c: i for i, nd in enumerate(nodes) for c in nd.get("children", [])}
    memo = {}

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

    def world(i):
        if i not in memo:
            memo[i] = (world(parent[i]) if i in parent else np.eye(4)) @ local(nodes[i])
        return memo[i]

    return [world(i) for i in range(len(nodes))]


def rig_joints(rigged: Path) -> dict:
    """The joints the markup would give ({id: [x, y, z]}, the model's space), read off a skeleton's bones at rest. The
    ends no bone stands at are put as the markup puts them (measured on the marked characters): a finger's tip 0.8 of
    its last joint on, the hand's end at the knuckles, the toe's end 0.4 of the foot's length on along the ground, the
    head's top at the top of the model."""
    import numpy as np
    j = _glb_json(rigged)
    names = bone_names(rig_naming(rigged, j))
    worlds = _rest_worlds(j)
    by_name = {nd.get("name"): i for i, nd in enumerate(j.get("nodes", []))}
    P = {k: worlds[by_name[n]][:3, 3] for k, n in names.items() if n in by_name}
    on = lambda a, b, f: P[b] + (P[b] - P[a]) * f  # noqa: E731  (past b, f of a->b)
    for s in "LR":
        for f in FIST_FINGERS:
            if f"{f}3_{s}" in P and f"{f}2_{s}" in P and f"{f}4_{s}" not in P:
                P[f"{f}4_{s}"] = on(f"{f}2_{s}", f"{f}3_{s}", .8)
        if f"hand_end_{s}" not in P and f"hand_{s}" in P:
            if f"middle1_{s}" in P:
                P[f"hand_end_{s}"] = P[f"hand_{s}"] + (P[f"middle1_{s}"] - P[f"hand_{s}"]) * 1.05
            elif f"forearm_{s}" in P:
                P[f"hand_end_{s}"] = on(f"forearm_{s}", f"hand_{s}", .35)
        if f"toe_end_{s}" not in P and f"toe_{s}" in P and f"foot_{s}" in P:   # along the ground, not into it
            d = P[f"toe_{s}"] - P[f"foot_{s}"]
            flat = np.array([d[0], 0.0, d[2]])
            P[f"toe_end_{s}"] = P[f"toe_{s}"] + flat / max(np.linalg.norm(flat), 1e-9) * np.linalg.norm(d) * .4
    if "head_top" not in P and "head" in P:
        top = None
        for i, nd in enumerate(j.get("nodes", [])):   # the model's top: its meshes' boxes (POSITION min/max) in the world
            if "mesh" not in nd:
                continue
            for pr in j["meshes"][nd["mesh"]]["primitives"]:
                acc = j["accessors"][pr["attributes"]["POSITION"]] if "POSITION" in pr["attributes"] else {}
                if "min" in acc and "max" in acc:
                    lo, hi = acc["min"], acc["max"]
                    for c in np.array(np.meshgrid(*zip(lo, hi))).T.reshape(-1, 3):
                        y = float((worlds[i] @ np.append(c, 1))[1])
                        top = y if top is None else max(top, y)
        P["head_top"] = (np.array([P["head"][0], top, P["head"][2]]) if top is not None and top > P["head"][1]
                         else on("neck", "head", 2.8) if "neck" in P else P["head"] + np.array([0, .1, 0]))
    return {k: [round(float(x), 6) for x in v] for k, v in P.items()}


def rig_summary(glb) -> dict:
    """What a built model has, read off its GLB (only the JSON part): {"bones", "keys" (face shape keys), "mouth"
    ("cut" / "plate" / None), "retopo" (the face rebuilt: its «face_mask»), "eyes" (eyeballs put in)}."""
    try:
        j = _glb_json(glb)
    except Exception:  # noqa: BLE001
        return {}
    mats = [m.get("name", "") for m in j.get("materials", [])]
    meshes = [m.get("name", "") for m in j.get("meshes", [])]
    return {"bones": max((len(sk.get("joints", [])) for sk in j.get("skins", [])), default=0),
            "keys": max((len((m.get("extras") or {}).get("targetNames") or []) for m in j.get("meshes", [])), default=0),
            "mouth": "cut" if any(x.startswith("lip_inner") for x in mats) or "MouthCavity" in meshes else "plate" if "Mouth" in meshes else None,
            "retopo": any(x.startswith("face_mask") for x in mats),
            "eyes": any(x in ("Eye_L", "Eye_R") or x.startswith("Eye_L.") for x in meshes)}


def model_height(glb) -> float | None:
    """The model's height (its meshes' boxes in the world, as the markup editor measures it), or None."""
    try:
        j = _glb_json(glb)
    except Exception:  # noqa: BLE001
        return None
    import numpy as np
    worlds, lo, hi = _rest_worlds(j), None, None
    for i, nd in enumerate(j.get("nodes", [])):
        if "mesh" not in nd:
            continue
        for pr in j["meshes"][nd["mesh"]]["primitives"]:
            acc = j["accessors"][pr["attributes"]["POSITION"]] if "POSITION" in pr["attributes"] else {}
            if "min" in acc and "max" in acc:
                for c in np.array(np.meshgrid(*zip(acc["min"], acc["max"]))).T.reshape(-1, 3):
                    y = float((worlds[i] @ np.append(c, 1))[1])
                    lo, hi = (y, y) if lo is None else (min(lo, y), max(hi, y))
    return hi - lo if lo is not None else None


def markup_mismatch(src: Path, marks: dict) -> str | None:
    """Why this markup is not this model's, or None: made in an editor open on another file (its source) and of
    another height (more than 3 %). A build with it put a goblin's eyes at a tall man's mouth."""
    ms = marks.get("source")
    if not ms or Path(ms).resolve() == Path(src).resolve():
        return None
    h, mh = model_height(src), marks.get("height")
    if not h or not mh or abs(h - mh) <= 0.03 * h:
        return None
    return _t("lm.markup_of_another_model", Path(ms).name, Path(src).name, round(mh, 4), round(h, 4))


def rig_state(rigged: Path, export_dir=None) -> dict | None:
    """The editor's state on a built character: the markup for a landmark rig, else one read off the skeleton itself
    (its joints, the fist remembered in its passport), marked "auto" (no clicks to edit, no face)."""
    rigged = Path(rigged)
    if is_landmark_rig(rigged):
        return _read_meta(rigged) or None
    meta = _read_meta(rigged)
    return {"version": 1, "source": rigged.resolve().as_posix(), "auto": True, "yaw": 0, "sym": True, "center_x": 0,
            "naming": rig_naming(rigged), "joints": rig_joints(rigged), "fistPose": meta.get("fistPose") or {}}


def keep_rig_fist(rigged: Path, text) -> bool:
    """«Remember the fist» in the pose check of any skeleton: the fistPose written into its markup / passport (the
    procedural editor, «Броня» and the fitting room take it from there). True if written."""
    rigged = Path(rigged)
    sent = json.loads(text or "{}") or {}
    pose = sent.get("fistPose")
    if pose is None or not is_rig(rigged):
        return False
    if not sent.get("source") or Path(sent["source"]).resolve() != rigged.resolve():   # another model's
        return False
    meta = _read_meta(rigged)
    if is_landmark_rig(rigged) and not meta:
        return False
    if (meta.get("fistPose") or {}) == pose:
        return False
    meta["fistPose"] = pose
    if not is_landmark_rig(rigged):
        meta.setdefault("naming", rig_naming(rigged))
        meta.setdefault("path", str(rigged))
    rig_meta(rigged).write_text(json.dumps(meta, ensure_ascii=False, indent=1 if is_landmark_rig(rigged) else 2), encoding="utf-8")
    return True


def keep_fist(src: Path, export_dir, text) -> bool:
    """The fist remembered in the editor (fistPose, turns from the built rig's rest) written into the built model's
    saved markup, without rebuilding: the procedural editor and the fitting room take it from there. True if written."""
    rigged, saved = output_paths(src, export_dir)
    if not (rigged.exists() and saved.exists()):
        return False
    sent = json.loads(text or "{}") or {}
    pose = sent.get("fistPose")
    if pose is None or not sent.get("source") or Path(sent["source"]).resolve() != Path(src).resolve():   # another model's
        return False
    state = json.loads(saved.read_text(encoding="utf-8"))
    if (state.get("fistPose") or {}) == pose:
        return False
    state["fistPose"] = pose
    saved.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def fist_hand(rigged: Path) -> dict:
    """The fist remembered in the markup («Remember the fist»: fistPose, each finger bone's turn from its rest in its
    own axes, the knuckles' shift in their parent's) put so any rig of the character takes it, whatever its bones'
    axes (Blender's re-export turns them): per bone its turn as the hand's frame sees it and, for a finger's first bone,
    its shift in that frame over the hand's length. The hand's frame: across (little finger -> index), along (wrist ->
    knuckles), palm (the thumb's side); the same in the procedural editor's «Fist» and SF3DEquip.Grip.
    {"index1_L": {"q": [x, y, z, w], "o": [a, b, c]}, ...}; {} when no fist was remembered."""
    import numpy as np
    pose = _read_meta(rigged).get("fistPose") or {}   # the markup, or an auto-rig's passport
    if not pose:
        return {}
    try:
        j = _glb_json(rigged)
    except (OSError, ValueError):
        return {}
    names = bone_names(rig_naming(rigged, j))
    nodes = j.get("nodes", [])
    by_name = {nd.get("name"): i for i, nd in enumerate(nodes)}
    parent = {c: i for i, nd in enumerate(nodes) for c in nd.get("children", [])}

    def quat(q):   # [x, y, z, w] -> 3x3
        x, y, z, w = q
        return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])

    def qmul(a, b):
        ax, ay, az, aw = a
        bx, by, bz, bw = b
        return [aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz]

    def local(i, posed):
        nd = nodes[i]
        if "matrix" in nd:
            return np.array(nd["matrix"], float).reshape(4, 4).T
        q, t = list(nd.get("rotation", [0, 0, 0, 1])), np.array(nd.get("translation", [0, 0, 0]), float)
        sc = np.array(nd.get("scale", [1, 1, 1]), float)
        d = posed.get(i)
        if d:
            q = qmul(q, d[:4])
            if len(d) >= 7:
                t = t + np.array(d[4:7], float)
        m = np.eye(4)
        m[:3, :3] = quat(q) * sc
        m[:3, 3] = t
        return m

    def world(i, posed, memo):
        if i not in memo:
            memo[i] = (world(parent[i], posed, memo) if i in parent else np.eye(4)) @ local(i, posed)
        return memo[i]

    def rot(m):   # the rotation of a (uniformly scaled) matrix
        r = m[:3, :3]
        return r / np.cbrt(np.linalg.det(r))

    def to_q(r):   # 3x3 rotation -> [x, y, z, w]
        w = np.sqrt(max(0.0, 1 + r[0, 0] + r[1, 1] + r[2, 2])) / 2
        x = np.sqrt(max(0.0, 1 + r[0, 0] - r[1, 1] - r[2, 2])) / 2
        y = np.sqrt(max(0.0, 1 - r[0, 0] + r[1, 1] - r[2, 2])) / 2
        z = np.sqrt(max(0.0, 1 - r[0, 0] - r[1, 1] + r[2, 2])) / 2
        x, y, z = np.copysign(x, r[2, 1] - r[1, 2]), np.copysign(y, r[0, 2] - r[2, 0]), np.copysign(z, r[1, 0] - r[0, 1])
        return [float(v) for v in (x, y, z, w)]

    posed = {by_name[names[k]]: v for k, v in pose.items() if names.get(k) in by_name}
    rest_m, pose_m = {}, {}
    out = {}
    for s in "LR":
        ids = {k: by_name.get(names.get(k)) for k in [f"hand_{s}"] + [f"{f}{n}_{s}" for f in FIST_FINGERS for n in (1, 2, 3)]}
        h, i1, p1 = ids[f"hand_{s}"], ids[f"index1_{s}"], ids[f"pinky1_{s}"] if ids[f"pinky1_{s}"] is not None else ids[f"ring1_{s}"]
        if h is None or i1 is None or p1 is None:
            continue
        P = {k: world(i, {}, rest_m)[:3, 3] for k, i in ids.items() if i is not None}
        H, I, Pk = P[f"hand_{s}"], P[f"index1_{s}"], world(p1, {}, rest_m)[:3, 3]
        across = (I - Pk) / np.linalg.norm(I - Pk)
        K = (I + Pk) / 2
        along = (K - H) / np.linalg.norm(K - H)
        palm = np.cross(across, along)
        palm /= np.linalg.norm(palm)
        if f"thumb1_{s}" in P and np.dot(P[f"thumb1_{s}"] - H, palm) < 0:
            palm = -palm
        along = np.cross(palm, across)
        along /= np.linalg.norm(along)
        F = np.stack([across, along, palm], axis=1)   # the hand's frame: its columns
        hl = float(np.linalg.norm(K - H))
        if not any(k.endswith("_" + s) for k in pose):
            continue
        for k, i in ids.items():
            if i is None or k.startswith("hand"):
                continue
            R = rot(world(i, posed, pose_m)) @ rot(world(i, {}, rest_m)).T   # the bone's turn, in the world
            e = {"q": to_q(F.T @ R @ F)}
            if k[-3] == "1":
                e["o"] = [float(v) for v in F.T @ (world(i, posed, pose_m)[:3, 3] - world(i, {}, rest_m)[:3, 3]) / hl]
            out[k] = e
    return out


WEAR_ID = "sf3d_wear_json"      # textbox the editor's armour mode writes into
WEAR_GO = "sf3d_wear_go"        # hidden button the editor clicks


def _stem(rigged: Path) -> str:
    """The character's name from its skeleton's model: <name>_landmarks_rigged.glb or <name>_rigged.glb -> <name>."""
    return re.sub(r"_(landmarks_)?rigged$", "", Path(rigged).stem)


def wear(cfg, text):
    """The editor's armour mode (mode «Броня») asks through a hidden textbox. text: JSON {id, action, rigged, ...}:
    action "wear" (default): put the piece on as placed — {item, glb (base64 of the piece), placements, offset,
    conform, rigidity, deforms, state}; writes <folder>/<item>.glb (wear_files) and saves the fitting. "save": only save
    the fitting (<item>.fit.json with the editor state + the piece as <item>.src.glb, so it opens
    again for corrections). "wardrobe": build and open the Godot fitting room with every piece put on. "repaint": paint
    the reshaped piece anew (_repaint). "hollow": cut a closed end of the piece open (_hollow).
    The answer goes to a status file in work/status/<model> (the editor waits for it): <stem>_wear_<item>.wear.json,
    <stem>_wardrobe.wear.json. Returns the log text."""
    req = json.loads(text)
    rigged = Path(req["rigged"])
    action = req.get("action") or "wear"
    item = re.sub(r"[^\w-]+", "_", req.get("item") or "item").strip("_") or "item"
    status = WF.status(cfg, rigged, "_wardrobe" if action == "wardrobe" else "_wear_" + item)
    own = f"{_stem(rigged)}_wear_"   # (the old layout's names)
    base = re.sub(r"_src$", "", item[len(own):] if item.startswith(own) else item)
    if action in ("wear", "save") and (item.startswith(own) or (base != item and WF.path(rigged, base, ".glb").exists())):
        # a piece of this character's own file (its result or its .src.glb) put on again: a second copy over the
        # first (trousers fitted over their own skirt) - refused
        status.write_text(json.dumps({"id": req.get("id"), "ok": False, "log": _t("lm.wear_own_piece", base)}, ensure_ascii=False), encoding="utf-8")
        return _t("lm.wear_own_piece", base)
    try:
        res = (wardrobe(cfg, rigged) if action == "wardrobe" else _repaint(cfg, req, rigged, item) if action == "repaint"
               else _hollow(cfg, req, rigged, item) if action == "hollow" else _face_edit(req, rigged) if action == "face_edit"
               else _tex_edit(req, rigged) if action == "tex_edit"
               else _mesh_edit(req, rigged) if action == "mesh_edit"
               else _mouth_check(cfg, req) if action == "mouth_check"
               else _wear(cfg, req, rigged, item, action == "wear"))
    except Exception as e:  # noqa: BLE001  (the editor must hear back, or it waits for minutes)
        res = {"ok": False, "log": _t("lm.error", e)}
    status.write_text(json.dumps({"id": req.get("id"), **res}, ensure_ascii=False), encoding="utf-8")
    return res["log"]


CHECK_FACE = {"mouth_c": "mouth_c", "corner_L": "mouth_corner_L", "corner_R": "mouth_corner_R", "mid_L": "mouth_mid_L",
              "mid_R": "mouth_mid_R", "lip_top": "lip_top", "lip_bot": "lip_bot", "limit_top": "mouth_limit_top",
              "open_top": "mouth_open_top", "open_bot": "mouth_open_bot", "teeth_front": "teeth_front"}


def _mouth_check(cfg, req) -> dict:
    """«Проверить рот» (the markup's mouth oval): the mouth cut again, on the last build's model, with the mouth points
    as they are now in the editor ({source, face}); the build's other choices (face retopology, the face parts set)
    from its cut_job.json. The result goes to <build>/mouth_check/check.glb with the triangles some key stretches
    painted red; the character itself does not change. The editor waits for <stem>_wear_mouth_check.wear.json."""
    src, face = Path(req.get("source") or ""), req.get("face") or {}
    if not all(face.get(k) for k in ("mouth_c", "mouth_corner_L", "mouth_corner_R")):
        return {"ok": False, "log": _t("lm.mouth_check_no_mouth")}
    jobs = sorted((Path(cfg["work_dir"]) / "landmark_rig").glob(glob.escape(src.stem) + "_*/cut_job.json"),
                  key=lambda p: p.stat().st_mtime)
    jobs = [j for j in jobs if Path(json.loads(j.read_text(encoding="utf-8")).get("source", "")).exists()]
    if not jobs:
        return {"ok": False, "log": _t("lm.mouth_check_no_build")}
    cj = json.loads(jobs[-1].read_text(encoding="utf-8"))
    out = jobs[-1].parent / "mouth_check"
    out.mkdir(exist_ok=True)
    for k, f in CHECK_FACE.items():
        cj[k] = face.get(f)
    cj["teeth_scale"] = float(face.get("teeth_scale") or 1.0)
    cj.update(out=str(out / "check.glb"), report=str(out / "report.json"), check=True)
    cj.pop("preview", None)
    (out / "job.json").write_text(json.dumps(cj, ensure_ascii=False), encoding="utf-8")
    blender = cfg.get("blender_exe") or _P.blender()
    r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_mouth_cut.py"), "--", str(out / "job.json")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = next((x for x in r.stdout.splitlines() if x.startswith("CUT_OK")), None)
    if not line:
        fail = next((x for x in r.stdout.splitlines() if x.startswith("CUT_FAIL")), (r.stdout + r.stderr)[-600:])
        return {"ok": False, "log": _t("lm.mouth_check_failed") + fail}
    rep = json.loads(line.split(" ", 1)[1])
    st = rep.get("check_stretch") or {}
    worst = ", ".join(f"{k} {n}" for k, n in sorted(st.items(), key=lambda kv: -kv[1])[:5])
    log = (_t("lm.mouth_check_stretched", sum(st.values()), worst) if st else _t("lm.mouth_check_clean"))
    if rep.get("seam_points_moved"):
        log += " " + _t("lm.mouth_check_seam", rep["seam_points_moved"])
    return {"ok": True, "log": log, "glb": (out / "check.glb").resolve().as_posix(), "slit": rep.get("check_slit") or [],
            "stretch": st, "built": jobs[-1].parent.name}


def _mesh_edit(req, rigged: Path) -> dict:
    """The mesh tool («Поза» → «▦ Сетка»): {cut, fill, reset} (face_edits.mesh_save). The editor waits for
    <stem>_wear_mesh_edits.wear.json."""
    import face_edits as FE
    res = FE.mesh_save(rigged, req.get("cut") or {}, req.get("fill") or {}, bool(req.get("reset")))
    m = res.get("mesh") or {}
    return {"ok": True, "log": _t("lm.mesh_edits_saved", m.get("cut", 0), m.get("filled", 0)) + (" " + _t("lm.mesh_edits_missed", m["missed"]) if m.get("missed") else ""),
            "v": int(rigged.stat().st_mtime)}


def _tex_edit(req, rigged: Path) -> dict:
    """The texture brush («Поза» → «🖌 Текстура»): {layers: [{name, png}], reset} laid over the model's images as built
    and kept in <stem>_tex/ (face_edits.paint_save). The editor waits for <stem>_wear_tex_edits.wear.json."""
    import face_edits as FE
    res = FE.paint_save(rigged, req.get("layers") or [], bool(req.get("reset")))
    return {"ok": True, "log": _t("lm.tex_edits_saved", res["painted"], ", ".join(res["layers"]) or "—"),
            "v": int(rigged.stat().st_mtime), "layers": res["layers"]}


def _face_edit(req, rigged: Path) -> dict:
    """The expression brush's edits («Поза» → «Править выражение»): {changes: {key: [groups]}, reset: [keys]} laid on
    the model as built and kept next to it (face_edits.py). The editor waits for <stem>_wear_face_edits.wear.json."""
    import face_edits as FE
    # the face at rest: what was saved goes back from the shown model (it has it), so the editor gets it before the reset
    saved_rest = (FE.load(rigged).get("keys") or {}).get(FE.BASIS, []) if req.get("want") == FE.BASIS else None
    res = FE.save(rigged, req.get("changes") or {}, req.get("reset") or [])
    log = _t("lm.face_edits_saved", res["sent"], len(res["keys"]), ", ".join(res["keys"]) or "—")
    if res["missed"]:
        log += " " + _t("lm.face_edits_missed", res["missed"])
    out = {"ok": True, "log": log, "v": int(rigged.stat().st_mtime), "keys": res["keys"]}
    if saved_rest is not None:   # the rest shape: the offsets that were saved (the editor takes them away)
        out["saved_rest"] = saved_rest
    elif req.get("want"):   # the key as it is now in the model (after a reset: as built), sparse, for the editor to show
        out["built"] = FE.key_data(rigged, req["want"])
    return out


def _save_fit(rigged: Path, item: str, piece: bytes, state) -> dict:
    src = WF.path(rigged, item, ".src.glb", make=True)   # (a piece fitted here: with the armour, unless made elsewhere)
    fit = WF.path(rigged, item, ".fit.json")
    src.write_bytes(piece)
    try:   # a piece made in «Equipment: procedural» and corrected here keeps its parameters (it opens there again)
        made = json.loads(fit.read_text(encoding="utf-8")).get("procedural") if fit.exists() else None
    except (OSError, ValueError):
        made = None
    fit.write_text(json.dumps({"item": item, "src": src.name, "saved": datetime.now().isoformat(timespec="seconds"),
                               **({"procedural": made} if made else {}), "state": state}, ensure_ascii=False, indent=1), encoding="utf-8")
    return _fit_entry(fit)


def _fit_entry(fit: Path) -> dict:
    """{item, fit, src, glb} for the editor's list of saved pieces (glb: the fitted result, None if not put on)."""
    base = fit.name[:-len(".fit.json")]
    glb = fit.with_name(base + ".glb")
    saved = json.loads(fit.read_text(encoding="utf-8"))
    return {"item": saved.get("item") or base, "fit": fit.resolve().as_posix(),
            "src": fit.with_name(base + ".src.glb").resolve().as_posix(), "glb": glb.resolve().as_posix() if glb.exists() else None,
            "under": (saved.get("state") or {}).get("under") or [],   # the pieces it was put on over
            "part": (saved.get("state") or {}).get("part"),
            "t": int(glb.stat().st_mtime) if glb.exists() else 0,   # when it was last put on (of two shoes, the one worn now)
            "procedural": bool(saved.get("procedural"))}   # made in «Equipment: procedural»: opened as made (its own weights)


def export_armor() -> list:
    """the export's armour (Models' category «Броня»: export/armor/<name>/<name>.glb, a kit's parts saved there too):
    the armour mode lists them to put on without looking for the file"""
    import sf3d_tool as T
    root = Path(T.load_config()["export_dir"]) / "armor"
    if not root.is_dir():
        return []
    return [{"item": p.stem, "src": p.resolve().as_posix()} for p in sorted(root.glob("*/*.glb")) if p.stem == p.parent.name]


def saved_fits(rigged: Path) -> list:
    out = []
    for f in WF.fits(rigged):
        try:
            if f.with_name(f.name[:-len(".fit.json")] + ".src.glb").exists():
                out.append(_fit_entry(f))
        except (OSError, ValueError):
            continue
    return out


def _wear(cfg, req, rigged: Path, item: str, put_on: bool) -> dict:
    stem = _stem(rigged)
    piece_bytes = base64.b64decode(req["glb"])   # by the skeleton: the copies as the editor placed them
    entry = _save_fit(rigged, item, base64.b64decode(req["src_glb"]) if req.get("src_glb") else piece_bytes, req.get("state"))
    if not put_on:
        return {"ok": True, "log": _t("lm.saved_wear_fit_json", stem, item), "fit": entry}
    work = Path(cfg["work_dir"]) / "wear" / f"{stem}_{item}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    work.mkdir(parents=True, exist_ok=True)
    piece = work / "piece.glb"
    piece.write_bytes(piece_bytes)
    out = WF.path(rigged, item, ".glb", make=True)
    keep = bool(req.get("keep_weights"))   # a procedural piece corrected by hand: its own skin, weights and mask stay
    hang = any(p.get("hang") for p in req["placements"])   # a thing hung on a belt hides none of the body (as a quiver)
    if hang and WF.path(rigged, item, ".mask.json").exists():
        WF.path(rigged, item, ".mask.json").unlink()
    mask_keep = WF.path(rigged, item, ".mask.json")
    if keep and mask_keep.exists():   # what it hid as made (ears under a helmet...): kept aside, the new one adds to it
        shutil.copy2(mask_keep, work / "mask_made.json")
    job = {"character": str(rigged), "armour": str(piece if keep else clean_glb(piece)), "out": str(out), "item": item,
           "keep_weights": keep, "mask_keep": str(work / "mask_made.json") if keep else None,
           "placements": req["placements"], "offset": float(req.get("offset", 0.0)), "deforms": req.get("deforms", []),
           "conform": float(req.get("conform", 0.5)), "rigidity": float(req.get("rigidity", 0.8)), "wall": req.get("wall"),
           "rings": req.get("rings", []), "under": _under(rigged, item, req.get("under") or []),
           "replace": bool(req.get("replace")),   # («Заменить стопу»: as placed, the foot under it taken away whole)
           "bend": req.get("bend"),   # (a boot bent at the ankle onto the shin: the editor's bootBend)
           "as_is": bool(req.get("as_is")),   # («Надеть как есть»: the shape as shown, no fit by the skin, no push out)
           # («Закрытый шлем»: the ears and the head under it out of the face neither fit it nor show - its bone, eyes, chin)
           "head_hide": req.get("head_hide") or None,
           "report": str(work / "report.json"), "mask": None if hang else str(work / "mask.json")}
    (work / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    blender = cfg.get("blender_exe") or _P.blender()
    r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_wear_fit.py"), "--", str(work / "job.json")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = next((x for x in r.stdout.splitlines() if x.startswith("WEAR_OK")), None)
    if not line:
        return {"ok": False, "fit": entry,
                "log": _t("lm.failed") + next((x for x in r.stdout.splitlines() if x.startswith("WEAR_FAIL")), (r.stdout + r.stderr)[-600:])}
    rep = json.loads(line.split(" ", 1)[1])
    if (work / "mask.json").exists():   # what of the body it hides: SF3DEquip.wear() takes it away while it is on
        shutil.copy2(work / "mask.json", WF.path(rigged, item, ".mask.json"))
    equip = ROOT / "godot" / "sf3d_equip.gd"   # the folder goes into a Godot project as is: SF3DEquip.wear() puts it on
    if equip.exists():
        (rigged.parent / equip.name).write_bytes(equip.read_bytes())
    parts = []
    for k, v in rep.items():
        if not isinstance(v, dict):
            continue
        near = _t("lm.vertices_left_at_the_skin", v['close_to_skin']) if v.get("close_to_skin") else ""
        if v.get("over_cells"):
            near += _t("lm.over_other_pieces_cells", v["over_cells"])
        parts.append(_t("lm.vertices_bones", k, v['vertices'], near, ', '.join(b.split(':')[-1] for b in v['bones'][:4])))
    return {"ok": True, "glb": out.resolve().as_posix(), "fit": _fit_entry(WF.path(rigged, item, ".fit.json")),
            "log": _t("lm.put_on_and_saved", out.name) + "; ".join(parts)}


HY_PY = _P.get("hunyuan_python")     # the same as sf3d_ui.HY_PY / HY_SRC
HY_SRC = _P.get("hunyuan_src")


def _under(rigged: Path, item: str, items) -> list:
    """The fitted results of the pieces this one goes over: only this character's, put on, and not the piece itself."""
    out = []
    for name in items:
        name = re.sub(r"[^\w-]+", "_", str(name)).strip("_")
        glb = WF.path(rigged, name, ".glb")
        if name and name != item and glb.exists():
            out.append(str(glb))
    return out


def _reference(cfg, item: str):
    """The front view a piece was generated from: export/equipment/**/refs_mv/<item>/front.png (the 4-view armour)."""
    base = Path(cfg["export_dir"]) / "equipment"
    for name in (item, re.sub(r"^(mv|gen|sc|kp|cm)_", "", item)):
        found = sorted(base.rglob(f"refs_mv/{glob.escape(name)}/front.png")) if base.exists() else []
        if found:
            return found[0]
    return None


def _repaint(cfg, req, rigged: Path, item: str) -> dict:
    """«Перекрасить по форме»: the piece as reshaped in the editor (openings drawn in, wall, points; its own space) is
    painted anew by Hunyuan3D-Paint from its reference picture, so the texture follows the new shape instead of being
    stretched over it, and the sides the picture does not show are made up by the model. The result becomes the
    fitting's source piece (<item>.src.glb)."""
    stem = _stem(rigged)
    work = Path(cfg["work_dir"]) / "wear" / f"{stem}_{item}_repaint_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    work.mkdir(parents=True, exist_ok=True)
    (work / "shape.glb").write_bytes(base64.b64decode(req["glb"]))
    if req.get("image"):
        ref = work / "reference.png"
        ref.write_bytes(base64.b64decode(req["image"].split(",", 1)[-1]))
    else:
        ref = _reference(cfg, item)
    if ref is None:
        return {"ok": False, "log": _t("lm.no_picture_of_the_piece_choose_it_in")}
    env = dict(__import__("os").environ, **_P.env_vars(cfg), HF_HUB_OFFLINE="1", PYTHONIOENCODING="utf-8")
    out = work / "textured.glb"
    for _ in range(2):   # a native crash while the paint models load now and then goes away on a retry
        r = subprocess.run([HY_PY, str(ROOT / "hy_texture_mv.py"), str(work / "shape.glb"), str(ref), str(out), "--tex", "2048"],
                           cwd=HY_SRC, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        (work / "paint.log").write_text(r.stdout + r.stderr, encoding="utf-8")
        if out.exists():
            break
    if not out.exists():
        return {"ok": False, "log": _t("lm.hunyuan3d_paint_did_not_repaint_the") + (r.stdout + r.stderr)[-400:]}
    from glbfix import set_metallic
    set_metallic(out, 0.3, 0.8)   # the painter leaves no metallic factor: a viewer would show the piece as a dark mirror
    src = WF.path(rigged, item, ".src.glb", make=True)
    src.write_bytes(out.read_bytes())
    return {"ok": True, "src": src.resolve().as_posix(),
            "log": _t("lm.repainted_for_the_new_shape_the", ref.name)}


def _hollow(cfg, req, rigged: Path, item: str) -> dict:
    """«Вскрыть»: a generated piece closed at an end (Hunyuan3D sometimes makes a cuisse like a pot, SF3D caps a
    bracer at both ends) is cut open there by blender_armour_hollow.py, texture and all. req: {glb (base64 of the
    piece as loaded), open: "top" (one end: the one axis points to) | "both", axis: [x, y, z] in the piece's space}.
    The wall is left as it is when the piece has one, else one is made inwards. The result becomes the fitting's source
    piece (<item>.src.glb)."""
    stem = _stem(rigged)
    work = Path(cfg["work_dir"]) / "wear" / f"{stem}_{item}_open_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    work.mkdir(parents=True, exist_ok=True)
    (work / "piece.glb").write_bytes(base64.b64decode(req["glb"]))
    out = work / "open.glb"
    args = [f"open={req.get('open') or 'both'}", "wall=auto"]
    if req.get("axis"):
        args.append("axis=" + ",".join(f"{float(x):.6f}" for x in req["axis"]))
    blender = cfg.get("blender_exe") or _P.blender()
    r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_armour_hollow.py"), "--",
                        str(work / "piece.glb"), str(out), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    (work / "blender.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    line = next((x for x in r.stdout.splitlines() if x.startswith("HOLLOW_OK")), None)
    if not line or not out.exists():
        return {"ok": False, "log": _t("lm.could_not_open_it") + (r.stdout + r.stderr)[-400:]}
    rep = json.loads(line.split(" ", 1)[1])
    src = WF.path(rigged, item, ".src.glb", make=True)
    src.write_bytes(out.read_bytes())
    wall = _t("lm.its_own_wall_kept") if not rep["wall"] else _t("lm.a_wall_added_inwards")
    return {"ok": True, "src": src.resolve().as_posix(),
            "log": _t("lm.opened_faces_removed_the_piece_is", rep['caps_removed'], wall)}


def _slug(text: str) -> str:   # the same as sf3d_tool.slug: how the animation tabs name their outputs
    return re.sub(r"[^a-z0-9_]+", "_", text.lower()).strip("_") or "asset"


def _animated_model(cfg, rigged: Path, work: Path) -> Path:
    """The character with animations for the fitting room: the procedural clips (tab «Анимации») or the retargeted
    Mixamo clips if they were made for this model, else the procedural clips are made now (about 10 s)."""
    import hanim as HA
    export = Path(cfg["export_dir"]) / "character"
    names = {_slug(n) for n in (rigged.stem.replace("_rigged", ""), _stem(rigged))}
    st = _stem(rigged)   # (beside the skeleton's model; before 2026-11-19 a folder of the model's name)
    found = [p for p in (rigged.parent / f"{st}_anim.glb", rigged.parent / f"{st}_fbx.glb") if p.exists()]
    found += [p for n in names for p in (export / n / f"{n}_anim.glb", export / n / f"{n}_fbx.glb") if p.exists()]
    if found:
        return max(found, key=lambda p: p.stat().st_mtime)
    out = work.parent / f"{work.name}_anim.glb"   # outside the Godot project: only its copy is imported
    if not out.exists() or out.stat().st_mtime < rigged.stat().st_mtime:
        HA.animate(cfg.get("blender_exe") or _P.blender(), rigged, out,
                   ["idle_loop", "walk_loop", "run_loop", "attack_slash", "attack_overhead", "cast", "block_loop", "hit",
                    "spear_ready_loop", "spear_thrust", "spear_throw", "bow_shoot"])
    return out


def _layer_hide(cfg, pieces, proj: Path) -> None:
    """under.json beside the fitting room: the lower layers' parts out over the higher ones (blender_layer_hide.py,
    the editor's rule), hidden by SF3DEquip.hide_under while the higher one is shown. Made again when a piece or a
    layer changes."""
    import hashlib
    lay = [(p, WF.layer_value(p)) for p in pieces]
    lay = [(p, v) for p, v in lay if v is not None]
    out = proj / "under.json"
    if len(lay) < 2:
        out.write_text("{}", encoding="utf-8")
        return
    key = hashlib.sha1(json.dumps([[p.name, p.stat().st_mtime, v] for p, v in lay]
                                  + [(ROOT / "blender_layer_hide.py").stat().st_mtime]).encode()).hexdigest()
    if out.exists() and (proj / "under.key").exists() and (proj / "under.key").read_text() == key:
        return
    job = proj / "under_job.json"
    job.write_text(json.dumps({"pieces": [{"item": p.name[:-4], "glb": str(p), "layer": v, "kind": WF.kind_of(p.name[:-4]), "open": WF.open_shoe(p)} for p, v in lay],
                               "out": str(out)}), encoding="utf-8")
    r = subprocess.run([cfg.get("blender_exe") or _P.blender(), "-b", "--factory-startup", "-P",
                        str(ROOT / "blender_layer_hide.py"), "--", str(job)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if "LAYER_HIDE" in r.stdout:
        (proj / "under.key").write_text(key)
    else:   # (the rule is a look: the fitting room opens without it)
        out.write_text("{}", encoding="utf-8")


def has_magic_eyes(glb: Path) -> bool:
    """the model carries magic eyes (MagicEye_* meshes: blender_creature_eyes.py "kind": "magic") - its glTF's text"""
    try:
        with open(glb, "rb") as f:
            f.read(12)
            n = int.from_bytes(f.read(4), "little")
            f.read(4)
            return b'"MagicEye_' in f.read(n)
    except OSError:
        return False


def wardrobe(cfg, rigged: Path, face: str = "", open_window: bool = True) -> dict:
    """A small Godot project (work_dir/wardrobe/<stem>) with the character, every fitted piece put on through
    SF3DEquip (godot/sf3d_equip.gd) and godot/sf3d_wardrobe.gd: clips to play, pieces on/off, an orbiting camera,
    the face lines (lip-sync, face recordings: res://face, said by godot/face_curves_player.gd). Godot imports it
    headless, then opens it (with `face`: that line said from the start)."""
    import shutil
    godot = cfg.get("godot_exe")
    if not godot or not Path(godot).exists():
        raise RuntimeError(_t("lm.godot_not_found_set_godot_exe_in_the"))
    stem = _stem(rigged)
    pieces = WF.pieces(rigged)
    lines = face_clips(rigged)
    if not pieces and not lines and not has_magic_eyes(rigged):   # (nothing on, no face lines, no magic eyes: nothing to try)
        raise RuntimeError(_t("lm.no_piece_is_put_on_yet_fit_a_piece"))
    proj = Path(cfg["work_dir"]) / "wardrobe" / _slug(stem)
    proj.mkdir(parents=True, exist_ok=True)
    model = _animated_model(cfg, rigged, proj)
    files = {"character.glb": model, **{f"wear_{p.name}": p for p in pieces}}
    note = ""
    for old in ("gallery.glb", "gallery.glb.import"):   # (once imported whole; now a block at a time, outside the project)
        (proj / old).unlink(missing_ok=True)
    try:   # the clips fixed in the clip editor (anim_fix: <stem>_<kind>_fix.glb), ready blocks of their own
        import anim_fix
        fixed = anim_fix.blocks(rigged.parent, stem)
    except Exception:  # noqa: BLE001
        fixed = []
    try:   # the animation gallery's blocks (anim_gallery.blocks): sf3d_wardrobe.gd retargets and loads one when picked
        import anim_gallery as AG
        blocks = AG.blocks(cfg, rigged)
        (proj / "gallery.json").write_text(json.dumps({"blocks": fixed + blocks}, ensure_ascii=False, indent=1), encoding="utf-8")
        note = _t("lm.gallery_clips", sum(len(b["clips"]) for b in blocks), len(blocks), sum(b["ready"] for b in blocks))
    except Exception as e:   # (no gallery: the fitting room opens with its own clips)
        (proj / "gallery.json").unlink(missing_ok=True)
        if fixed:
            (proj / "gallery.json").write_text(json.dumps({"blocks": fixed}, ensure_ascii=False, indent=1), encoding="utf-8")
        note = _t("lm.no_gallery_clips", str(e)[-300:])
    for p in pieces:   # what of the body each one hides: SF3DEquip.wear() reads it beside the piece
        if p.with_suffix(".mask.json").exists():
            files[f"wear_{p.name[:-4]}.mask.json"] = p.with_suffix(".mask.json")
        if p.with_suffix(".weld.json").exists():   # (the skin welded to its plate: body_weld.py)
            files[f"wear_{p.name[:-4]}.weld.json"] = p.with_suffix(".weld.json")
    for old in [*proj.glob("wear_*.glb"), *proj.glob("wear_*.mask.json"), *proj.glob("wear_*.weld.json")]:   # a piece taken off since the last time
        if old.name not in files:
            old.unlink()
            Path(str(old) + ".import").unlink(missing_ok=True)
    for name, srcp in files.items():
        dst = proj / name
        if srcp.resolve() != dst.resolve() and (not dst.exists() or dst.stat().st_mtime < srcp.stat().st_mtime or dst.stat().st_size != srcp.stat().st_size):
            shutil.copy2(srcp, dst)
    # the layers set by hand in the editor (a piece's .fit.json): sf3d_wardrobe.gd gives them to wear()
    layers = {p.name[:-4]: WF.layer_of(p.with_suffix(".fit.json")) for p in pieces}
    (proj / "layers.json").write_text(json.dumps({k: v for k, v in layers.items() if v is not None}), encoding="utf-8")
    _layer_hide(cfg, pieces, proj)
    fist = fist_hand(rigged)   # the fist remembered in the markup: SF3DEquip.Grip closes a holding hand so
    if fist:
        (proj / "fist.json").write_text(json.dumps(fist), encoding="utf-8")
    else:
        (proj / "fist.json").unlink(missing_ok=True)
    for gd in ("sf3d_equip.gd", "sf3d_wardrobe.gd", "sf3d_magic_eyes.gd"):   # the texts in the interface language
        (proj / gd).write_text(i18n.fill((ROOT / "godot" / gd).read_text(encoding="utf-8")), encoding="utf-8")
    _face_lines_to(proj, lines)
    (proj / "project.godot").write_text(f"""config_version=5

[application]

config/name="{_t('lm.fitting_room_name', stem)}"
run/main_scene="res://wardrobe.tscn"

[display]

window/size/viewport_width=1280
window/size/viewport_height=800
""", encoding="utf-8")
    names = [n for n in files if n.startswith("wear_") and n.endswith(".glb")]
    ext = "\n".join(f'[ext_resource type="PackedScene" path="res://{n}" id="{i + 3}"]' for i, n in enumerate(names))
    (proj / "wardrobe.tscn").write_text(f"""[gd_scene load_steps={len(names) + 3} format=3]

[ext_resource type="Script" path="res://sf3d_wardrobe.gd" id="1"]
[ext_resource type="PackedScene" path="res://character.glb" id="2"]
{ext}

[node name="Wardrobe" type="Node3D"]
script = ExtResource("1")
character = ExtResource("2")
pieces = Array[PackedScene]([{", ".join(f'ExtResource("{i + 3}")' for i in range(len(names)))}])
""", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run([godot, "--headless", "--path", str(proj), "--import"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600, creationflags=flags)
    if not (proj / ".godot" / "imported").exists():
        raise RuntimeError(_t("lm.godot_did_not_import_the_models") + (r.stdout + r.stderr)[-600:])
    if not open_window:
        return {"ok": True, "project": str(proj), "log": ""}
    gui = Path(godot).with_name(Path(godot).name.replace("_console", ""))   # the window build, without a console
    say = ["--", f"--face={face}"] if face and any(c["name"] == face for c in lines) else []
    subprocess.Popen([str(gui if gui.exists() else godot), "--path", str(proj), *say], cwd=str(proj))
    return {"ok": True, "log": _t("lm.the_fitting_room_is_open_in_godot", len(names), model.name, proj) + note
            + (_t("lm.face_lines_in_fitting_room", len(lines)) if lines else "")}


def _face_lines_to(proj: Path, lines: list) -> None:
    """The face lines (face_clips) into res://face of a fitting room, with face_curves_{clip,player,bones}.gd that say
    them; a line deleted since is taken out."""
    import shutil
    face = proj / "face"
    want = {}
    for c in lines:
        want[Path(c["clip"]).name] = Path(c["clip"])
        want[Path(c["audio"]).name] = Path(c["audio"])
    if want:
        face.mkdir(exist_ok=True)
    for old in (face.iterdir() if face.exists() else []):
        if old.suffix != ".import" and old.name not in want:
            old.unlink()
            Path(str(old) + ".import").unlink(missing_ok=True)
    for name, src in want.items():
        dst = face / name
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
    for gd in ("face_curves_clip.gd", "face_curves_player.gd", "face_curves_bones.gd"):
        (proj / gd).write_bytes((ROOT / "godot" / gd).read_bytes())


def godot_scene(glb: Path) -> Path | None:
    """<stem>.tscn next to the rigged GLB: the model instanced under a Node3D with sf3d_face_rig.gd (blinking on a
    timer, say(line) for the lip-sync clips saved in the same folder). Paths are relative, so the folder can be
    copied anywhere into a Godot project. Rewritten on every build (settings go on an instance of it)."""
    script = ROOT / "godot" / "sf3d_face_rig.gd"
    if not script.exists():
        return None
    stem = re.sub(r"_landmarks_rigged$", "", glb.stem)
    (glb.parent / script.name).write_bytes(script.read_bytes())
    node = re.sub(r"\W+", "_", stem).strip("_") or "Character"
    out = glb.parent / f"{stem}.tscn"
    out.write_text(f"""[gd_scene load_steps=3 format=3]

[ext_resource type="Script" path="{script.name}" id="1"]
[ext_resource type="PackedScene" path="{glb.name}" id="2"]

[node name="{node}" type="Node3D"]
script = ExtResource("1")

[node name="Model" parent="." instance=ExtResource("2")]
""", encoding="utf-8")
    return out


def output_paths(src: Path, export_dir) -> tuple[Path, Path]:
    """(<name>_landmarks_rigged.glb, <name>_landmarks.json): next to an exported model, else export/character/<name>/."""
    export_dir = Path(export_dir).resolve()
    stem = re.sub(r"_(landmarks_)?rigged$", "", src.stem)
    folder = src.parent if export_dir in src.resolve().parents else export_dir / "character" / stem
    return folder / f"{stem}_landmarks_rigged.glb", folder / f"{stem}_landmarks.json"


def parse(text):
    """Validate the editor JSON; returns the dict or raises ValueError with a Russian message."""
    try:
        data = json.loads(text or "")
    except json.JSONDecodeError:
        raise ValueError(_t("lm.the_markup_is_empty_or_damaged_open"))
    joints = data.get("joints") or {}
    missing = [j for j in REQUIRED if j not in joints]
    if missing:
        raise ValueError(_t("lm.the_markup_has_no_joints") + ", ".join(missing))
    for j in REQUIRED:
        v = joints[j]
        if not (isinstance(v, list) and len(v) == 3 and all(isinstance(x, (int, float)) for x in v)):
            raise ValueError(_t("lm.bad_coordinates_of_joint", j))
    return data


def _built_at(rigged: Path) -> float:
    """When the skeleton was built: the model as built (kept by the hand edits beside it), not the last edit's save."""
    noedit = rigged.with_name(rigged.stem + ".noedit.glb")
    return (noedit if noedit.exists() else rigged).stat().st_mtime


def editor_eyes(cfg, kit="") -> tuple[Path, float] | None:
    """(eyes.glb, eye radius) the markup shows the eyeballs with: the face-parts set chosen for the build, else the
    standard one (made once in work_dir/face_parts_default, or taken from a build that made it already)."""
    if kit:
        f = Path(cfg["export_dir"]) / "face_parts" / kit / "eyes.glb"
        if f.exists():
            try:
                return f, float(json.loads((f.parent / "parts.json").read_text(encoding="utf-8")).get("eye_radius", 0.012))
            except (OSError, ValueError):
                return f, 0.012
    work = Path(cfg["work_dir"])
    d = work / "face_parts_default"
    if not (d / "eyes.glb").exists():
        made = sorted(work.glob("landmark_rig/*/face_parts_default/eyes.glb"), key=lambda p: p.stat().st_mtime)
        if made:
            import shutil
            shutil.copytree(made[-1].parent, d, dirs_exist_ok=True)
        else:
            try:
                face_kit_eyes(cfg, "", work)
            except Exception:  # noqa: BLE001 — without it the markup draws wire spheres
                return None
    return ((d / "eyes.glb"), 0.012) if (d / "eyes.glb").exists() else None


def editor_page(src: Path, state: dict | None, rigged: Path | None = None, mode: str | None = None, say: str | None = None,
                wear_ids: tuple[str, str] = (WEAR_ID, WEAR_GO), target: str = TARGET_ID, eyes=None):
    """rigged: built GLB for the pose mode (fetched by the page through Gradio's /file= route, so it must lie in
    an allowed path such as export_dir); mode='pose' opens the page straight in the pose mode, mode='say' only
    looks: the face close with the lip-sync clip say (its name) chosen and played, mode='wear' opens it straight in the
    armour mode («Броня»). wear_ids: the hidden textbox and button its armour mode sends through (each tab its own);
    target: the textbox the page's state goes to (the markup's, by default)."""
    page = i18n.fill(EDITOR.read_text(encoding="utf-8"))
    data = {"state": state, "target": target, "wear_target": wear_ids[0], "wear_go": wear_ids[1], "source": str(src), "mode": mode, "say": say,
            "rigged": Path(rigged).resolve().as_posix() if rigged and Path(rigged).exists() else None,
            "status_dir": WF.status_dir(None, rigged).resolve().as_posix() if rigged and Path(rigged).exists() else None,
            "rigged_v": int(Path(rigged).stat().st_mtime) if rigged and Path(rigged).exists() else 0,
            "names": {"mixamo": bone_names("mixamo"), "godot": bone_names("godot")},
            "clips": face_clips(rigged) if rigged and Path(rigged).exists() else [],
            "emotions": emotion_presets() if rigged and Path(rigged).exists() else [],
            "fits": saved_fits(Path(rigged)) if rigged and Path(rigged).exists() else [],
            "armor": export_armor() if mode == "wear" else [],
            # the build the pose mode shows: when, and what it has (the markup page says it over the pose)
            "build": ({"date": datetime.fromtimestamp(_built_at(Path(rigged))).strftime("%d.%m %H:%M"), **rig_summary(rigged)}
                      if rigged and Path(rigged).exists() else None),
            # eyes: (eyes.glb, radius) of editor_eyes, drawn for the eyeballs of the markup
            "eyes": {"b64": base64.b64encode(Path(eyes[0]).read_bytes()).decode("ascii"), "r": eyes[1]} if eyes else None}
    # </script> inside JSON would end the tag early
    return (page.replace("@@DATA@@", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
                .replace("@@GLB@@", base64.b64encode((src if mode == "view" else clean_glb(src)).read_bytes()).decode("ascii")))


def viewable(src: Path, cfg) -> tuple[Path, dict]:
    """Copy a rigged GLB, or convert a rigged FBX with Blender, into work_dir/rig_view so the browser viewer can
    fetch it through Gradio's /file= route (work_dir is an allowed path). Returns (glb, summary)."""
    out_dir = Path(cfg["work_dir"]) / "rig_view"
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / (re.sub(r"[^\w.-]+", "_", src.stem) + "_" + datetime.now().strftime("%H%M%S") + ".glb")
    if src.suffix.lower() == ".glb":
        dst.write_bytes(src.read_bytes())
        return dst, {}
    blender = cfg.get("blender_exe") or _P.blender()
    r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_fbx_to_glb.py"), "--", str(src), str(dst)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = next((x for x in r.stdout.splitlines() if x.startswith("FBX2GLB_OK")), None)
    if line is None:
        raise RuntimeError(_t("lm.blender_could_not_read_the_fbx") + (r.stdout + r.stderr)[-1500:])
    info = json.loads(line.split(" ", 1)[1])
    if not info["meshes"]:
        raise RuntimeError(_t("lm.the_fbx_holds_only_a_skeleton_and"))
    return dst, info


EMOTION_RU = {"calm": _t("lm.calm"), "dry": _t("lm.dry"), "smirk": _t("lm.smirk"), "firm": _t("lm.firm"), "excited": _t("lm.excited"),
              "awe": _t("lm.awe"), "mesmerized": _t("lm.mesmerized"), "nervous": _t("lm.nervous"), "nervous_laugh": _t("lm.nervous_laugh"),
              "puzzled": _t("lm.puzzled"), "hushed": _t("lm.whispering"), "fear": _t("lm.fear"), "fear_freeze": _t("lm.frozen_with_fear"),
              "terror": _t("lm.terror"), "shout": _t("lm.shout"), "alarm": _t("lm.alarm"), "pain": _t("lm.pain"), "sobbing": _t("lm.sobbing"),
              "hysterical": _t("lm.hysterics"), "breathless": _t("lm.out_of_breath"), "strain": _t("lm.strain"), "weak": _t("lm.weakness"),
              "stunned": _t("lm.stunned")}


def emotion_presets():
    """[{name, label, keys: {ARKit control: value}}] from the vendored lipsync.py, the same offsets the game's lip
    sync adds per emotion (paired names already split into Left/Right); [] when the script cannot be read."""
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("sf3d_lipsync_presets", ROOT / "vendor" / "lipsync" / "lipsync.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return [{"name": k, "label": EMOTION_RU.get(k, k), "keys": mod.expand(v.get("offsets", {}))}
                for k, v in mod.EMOTION_PRESETS.items()]
    except Exception:
        return []


def face_clips(rigged: Path):
    """Lip-sync clips next to a built model: <stem>.face.json with its audio <stem>.(mp3|wav|ogg)."""
    out = []
    for f in sorted(Path(rigged).parent.glob("*.face.json")):
        stem = f.name[:-len(".face.json")]
        audio = next((f.with_name(stem + e) for e in (".mp3", ".wav", ".ogg") if f.with_name(stem + e).exists()), None)
        if audio:
            out.append({"name": stem, "clip": f.resolve().as_posix(), "audio": audio.resolve().as_posix()})
    return out


def initial_state(src: Path, export_dir, textbox: str):
    """Editor start state: unsaved edits for the same model, else the saved landmarks next to the export."""
    try:
        data = json.loads(textbox or "")
        if data.get("source") == str(src) and data.get("joints"):
            return data
    except json.JSONDecodeError:
        pass
    saved = output_paths(src, export_dir)[1]
    if saved.exists():
        try:
            return json.loads(saved.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
    return None


def _dist(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5 if a and b else None


def face_kit(cfg, kit, work):
    """(folder, parts.json) of a face-parts set (export/face_parts/<kit>); a default set is generated when there is none."""
    if kit and (Path(cfg["export_dir"]) / "face_parts" / kit / "eyes.glb").exists():
        d = Path(cfg["export_dir"]) / "face_parts" / kit
    else:
        d = work / "face_parts_default"
        if not (d / "eyes.glb").exists():
            face_kit_eyes(cfg, "", work)
    info = json.loads((d / "parts.json").read_text(encoding="utf-8")) if (d / "parts.json").exists() else {}
    return d, info


def face_kit_eyes(cfg, kit, work):
    """eyes.glb of a face-parts set (export/face_parts/<kit>); a default set is generated when there is none."""
    if kit:
        f = Path(cfg["export_dir"]) / "face_parts" / kit / "eyes.glb"
        if f.exists():
            return f, json.loads((f.parent / "parts.json").read_text(encoding="utf-8")).get("eye_radius", 0.012)
    out = work / "face_parts_default"
    (work / "face_parts_job.json").write_text(json.dumps({"out_dir": str(out), "seed": 1}), encoding="utf-8")
    blender = cfg.get("blender_exe") or _P.blender()
    subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_face_parts.py"), "--",
                    str(work / "face_parts_job.json")], capture_output=True, timeout=600,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out / "eyes.glb", 0.012


def eye_rim(face, s, cx=0.0):
    """The eye's outline [inner corner, top, outer corner, bottom] as it lies around the eye, whatever the markup calls
    each point: clicked in another order (the outer corner marked as the bottom) the eye opening was cut the wrong
    shape and strips of skin stayed over the eyeball. Each point goes to the place its direction from the eye shows
    (toward the nose, up, away from it, down), the best of the 24 ways."""
    import itertools, math
    pts = [face.get(f"{k}_{s}") for k in ("eye_in", "eye_top", "eye_out", "eye_bot")]
    if not all(pts):
        return pts
    c = face.get(f"eye_{s}") or [sum(p[i] for p in pts) / 4 for i in range(3)]
    out = 1.0 if c[0] >= cx else -1.0
    ang = [math.atan2(p[1] - c[1], (p[0] - c[0]) * out) for p in pts]
    want = [math.pi, math.pi / 2, 0.0, -math.pi / 2]   # in, top, out, bottom
    gap = lambda a, b: abs((a - b + math.pi) % (2 * math.pi) - math.pi)
    best = min(itertools.permutations(range(4)), key=lambda o: sum(gap(ang[o[k]], want[k]) for k in range(4)))
    return [pts[i] for i in best]


FACE_JOINTS = ("jaw", "jaw_end", "eye_L", "eye_end_L", "eye_R", "eye_end_R")


def rig_face_state(rigged: Path) -> dict:
    """The editor's state for marking the face on an auto-rig: its joints off the bones, with the face and the face
    joints marked before (kept in its passport <name>_rig.json)."""
    st = rig_state(rigged) or {}
    if not is_landmark_rig(rigged):
        meta = _read_meta(rigged)
        st["joints"] = {**(st.get("joints") or {}), **(meta.get("face_joints") or {})}
        st["face"] = meta.get("face") or {}
        st.pop("auto", None)   # the markup page: the face is marked here
    return st


def build_face_on_rig(rigged: Path, landmarks: dict, cfg, kit="", eyes=True, eye_colour=True, smooth=1):
    """The face on an auto-rig: the face bones (jaw, eyes) added to its skeleton where the face was marked, the jaw's
    skin from the head's, then the face steps of a markup build (mouth cut, brows, eyeballs and lids). The rig as it
    came is kept once as <name>_rigged.noface.glb, so a new build starts from it; the face and the face joints go
    into the passport. Generator of log lines; the last item is {"glb", "work", "images"}."""
    rigged = Path(rigged)
    blender = cfg.get("blender_exe") or _P.blender()
    face = landmarks.get("face") or {}
    joints = landmarks.get("joints") or {}
    if not all(face.get(k) for k in ("mouth_c", "mouth_corner_L", "mouth_corner_R")) or "jaw" not in joints:
        raise RuntimeError(_t("lm.face_on_rig_needs_the_face"))
    stem = _stem(rigged)
    plain = rigged.with_name(stem + "_rigged.noface.glb")
    if not plain.exists():
        shutil.copyfile(rigged, plain)
    work = Path(cfg["work_dir"]) / "landmark_rig" / (stem + "_face_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    work.mkdir(parents=True, exist_ok=True)
    naming = rig_naming(rigged)
    names = bone_names(naming)
    job = {"source": str(plain), "out": str(work / "model.glb"), "joints": {k: joints[k] for k in FACE_JOINTS if k in joints},
           "face": {k: face.get(k) for k in ("mouth_c", "mouth_corner_L", "mouth_corner_R")},
           "names": {k: names[k] for k in ("head", "neck", "jaw", "eye_L", "eye_R") if k in names},
           "report": str(work / "face_bones.json")}
    (work / "face_bones_job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    yield _t("lm.face_on_rig_bones")
    r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_face_bones.py"), "--", str(work / "face_bones_job.json")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = next((x for x in r.stdout.splitlines() if x.startswith("FACEBONES_OK")), None)
    if not line or not (work / "model.glb").exists():
        fail = next((x for x in r.stdout.splitlines() if x.startswith("FACEBONES_FAIL")), (r.stdout + r.stderr)[-600:])
        raise RuntimeError(_t("lm.face_on_rig_bones_failed") + fail)
    rep = json.loads(line.split(" ", 1)[1])
    yield _t("lm.face_on_rig_bones_done", ", ".join(rep.get("bones") or []), rep.get("jaw_vertices", 0))
    model, images = yield from _face_steps(work / "model.glb", work, landmarks, naming, cfg, "cut", eyes, kit, False, smooth,
                                           eye_colour)
    rigged.write_bytes(Path(model).read_bytes())
    try:   # the expressions corrected by hand before: on the new model again
        import face_edits as FE
        fe = FE.reapply(rigged)
        if fe and fe.get("keys"):
            yield _t("lm.face_edits_reapplied", fe["points"], fe["points"] + fe["missed"], ", ".join(fe["keys"]))
    except Exception as e:  # noqa: BLE001
        yield _t("lm.face_edits_reapply_failed", e)
    meta_p = rig_meta(rigged)
    meta = _read_meta(rigged)
    meta["face"] = face
    meta["face_joints"] = {k: joints[k] for k in FACE_JOINTS if k in joints}
    meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    yield _t("lm.face_on_rig_done", rigged.name, plain.name)
    yield {"glb": str(rigged), "work": str(work), "images": [p for p in images if Path(p).exists()]}


def _face_steps(model: Path, work: Path, landmarks: dict, naming, cfg, mouth, eyes, kit, face_topo, smooth, eye_colour):
    """The face on a skinned model (the skeleton built from the markup, or an auto-rig with its face bones added): the
    speech mouth (cut or plate), the eyeballs and lids. Generator of log lines; returns (model, preview images)."""
    blender = cfg.get("blender_exe") or _P.blender()
    face = landmarks.get("face") or {}
    images_extra = []
    mouth = "plate" if mouth is True else (mouth or "none")
    topo_done = False
    has_mouth = all(face.get(k) for k in ("mouth_c", "mouth_corner_L", "mouth_corner_R"))
    if face_topo and mouth == "cut" and has_mouth and not (face.get("eye_L") and face.get("eye_R")):
        yield _t("lm.face_retopology_skipped_the_markup")
    if face_topo and mouth != "cut":
        yield _t("lm.face_retopology_works_only_with_the")
    if mouth == "cut" and has_mouth:
        if "jaw" not in (landmarks.get("joints") or {}):   # no jaw bone: the slit is cut but nothing opens it
            yield _t("lm.mouth_cut_without_jaw")
        yield _t("lm.cutting_the_mouth_along_the_lip_line")
        names = bone_names(naming)
        kd, kinfo = face_kit(cfg, kit, work)
        cj = {"source": str(model), "out": str(work / "model_cut.glb"), "mouth_c": face["mouth_c"],
              "corner_L": face["mouth_corner_L"], "corner_R": face["mouth_corner_R"],
              "mid_L": face.get("mouth_mid_L"), "mid_R": face.get("mouth_mid_R"),
              "lip_top": face.get("lip_top"), "lip_bot": face.get("lip_bot"), "limit_top": face.get("mouth_limit_top"),
              "open_top": face.get("mouth_open_top"), "open_bot": face.get("mouth_open_bot"),
              "face_topo": bool(face_topo and face.get("eye_L") and face.get("eye_R")), "face_top": face.get("face_top"),
              "face_smooth": 1 if int(smooth) > 0 else 0, "face_relax": [0, 8, 16, 30][max(0, min(3, int(smooth)))],
              "eyes_open": bool(eyes and face.get("eye_in_L") and face.get("eye_bot_L")),
              "eye_L": face.get("eye_L"), "eye_R": face.get("eye_R"), "chin": landmarks.get("marks", {}).get("chin"),
              "eye_rim_L": eye_rim(face, "L", landmarks.get("center_x", 0)) if face.get("eye_in_L") else None,
              "eye_rim_R": eye_rim(face, "R", landmarks.get("center_x", 0)) if face.get("eye_in_R") else None,
              # the balls as marked (their joints and radii): face_topo.py lays the eyelids on them
              **{f"eye_ball_{s}": landmarks["joints"].get(f"eye_{s}") for s in "LR"},
              **{f"eye_ball_r_{s}": _dist(landmarks["joints"].get(f"eye_{s}"), landmarks["joints"].get(f"eye_end_{s}")) for s in "LR"},
              "hinge": landmarks["joints"].get("jaw"), "head_bone": names["head"],
              "jaw_bone": names["jaw"] if "jaw" in landmarks["joints"] else "",
              "teeth_glb": str(kd / "teeth.glb"), "tongue_glb": str(kd / "tongue.glb"),
              "kit": {"arch_width": kinfo.get("arch_width", 0.05)}, "report": str(work / "cut_report.json"),
              # the teeth's own place from the markup («Зубы»): the front of the upper incisors, the rows' width
              "teeth_front": face.get("teeth_front"), "teeth_scale": float(face.get("teeth_scale") or 1.0),
              "preview": str(work / "mouth_cut.png")}
        (work / "cut_job.json").write_text(json.dumps(cj, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_mouth_cut.py"), "--",
                            str(work / "cut_job.json")], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = next((x for x in r.stdout.splitlines() if x.startswith("CUT_OK")), None)
        if line:
            model = work / "model_cut.glb"
            topo_done = bool(cj["face_topo"])
            cr = json.loads(line.split(" ", 1)[1])
            images_extra += cr.get("previews", [])
            yield (_t("lm.mouth_cut_lips_turned_in_a_cavity", ', '.join(cr.get('inserted', []))))
            ts = cr.get("through_skin") or {}
            was, left = sum((ts.get("before") or {}).values()), sum((ts.get("after") or {}).values())
            if was:   # the mouth's insides seen through the skin in some pose: taken in (step 6 of the cut)
                yield (_t("lm.mouth_through_skin_fixed", was, len(ts.get("before") or {})) if not left
                       else _t("lm.mouth_through_skin_left", was, left,
                               ", ".join(sorted(ts["after"], key=lambda k: -ts["after"][k])[:4])))   # the worst poses
        else:
            fail = next((x for x in r.stdout.splitlines() if x.startswith("CUT_FAIL")), (r.stdout + r.stderr)[-600:])
            yield _t("lm.the_mouth_cut_failed_the_model_is") + fail
    if mouth == "plate" and has_mouth:
        yield _t("lm.adding_the_speech_mouth_a_plate_with")
        names = bone_names(naming)
        mj = {"source": str(model), "out": str(work / "model_mouth.glb"), "mouth_c": face["mouth_c"],
              "corner_L": face["mouth_corner_L"], "corner_R": face["mouth_corner_R"], "head_bone": names["head"],
              "mid_L": face.get("mouth_mid_L"), "mid_R": face.get("mouth_mid_R"),
              "jaw_bone": names["jaw"] if "jaw" in landmarks["joints"] else "", "report": str(work / "mouth_report.json"),
              "preview": str(work / "mouth.png")}
        (work / "mouth_job.json").write_text(json.dumps(mj, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_mouth_plate.py"), "--",
                            str(work / "mouth_job.json")], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = next((x for x in r.stdout.splitlines() if x.startswith("MOUTH_OK")), None)
        if line:
            model = work / "model_mouth.glb"
            mr = json.loads(line.split(" ", 1)[1])
            images_extra = mr.get("previews", [])
            yield _t("lm.speech_mouth_ready_shape_keys", len(mr['keys']), ', '.join(mr['keys']))
        else:
            fail = next((x for x in r.stdout.splitlines() if x.startswith("MOUTH_FAIL")), (r.stdout + r.stderr)[-600:])
            yield _t("lm.the_speech_mouth_failed_the_model_is") + fail
    rim = {s: eye_rim(face, s, landmarks.get("center_x", 0)) for s in "LR"}
    rim = {s: pts for s, pts in rim.items() if pts and all(pts)}
    if eyes and not rim and face:
        yield (_t("lm.eyeballs_not_inserted_the_face"))
    if eyes and rim:
        yield _t("lm.cutting_out_the_painted_eyes_and")
        names = bone_names(naming)
        eyes_glb, kit_r = face_kit_eyes(cfg, kit, work)
        ej = {"source": str(model), "out": str(work / "model_eyes.glb"), "eyes_glb": str(eyes_glb), "kit_r": kit_r,
              "open_rim": topo_done,   # the face retopology already cut the eye openings
              # the iris colour is read from the painted eyes of the rigged model, before any cut
              "iris_from": str(work / "model.glb") if eye_colour else "",
              "head_bone": names["head"], "sym": bool(landmarks.get("sym", True) and landmarks.get("face_sym", True)),
              "report": str(work / "eyes_report.json"),
              "preview": str(work / "eyes.png"),
              "sides": {s: {"outline": pts, "bone": names[f"eye_{s}"] if f"eye_{s}" in landmarks["joints"] else "",
                            # the eye joint is the ball centre, its end joint the cornea
                            "ball": landmarks["joints"].get(f"eye_{s}"),
                            "ball_r": _dist(landmarks["joints"].get(f"eye_{s}"), landmarks["joints"].get(f"eye_end_{s}"))}
                        for s, pts in rim.items()}}
        (work / "eyes_job.json").write_text(json.dumps(ej, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_eye_insert.py"), "--",
                            str(work / "eyes_job.json")], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = next((x for x in r.stdout.splitlines() if x.startswith("EYES_OK")), None)
        if line:
            model = work / "model_eyes.glb"
            er = json.loads(line.split(" ", 1)[1])
            images_extra += er.get("previews", [])
            yield _t("lm.eyeballs") + ", ".join(_t("lm.radius", s, v['radius']) for s, v in er["eyes"].items()) + "."
        else:
            fail = next((x for x in r.stdout.splitlines() if x.startswith("EYES_FAIL")), (r.stdout + r.stderr)[-600:])
            yield _t("lm.eyeballs_failed_the_model_is_without") + fail
    return model, images_extra


def finger_weights(model: Path, landmarks: dict):
    """The fingers' skin by phalanx (finger_weights.py: each phalanx on its own bone, a narrow band at each joint - not
    the heat weights smoothed over the whole body, which bend a finger like a hose), in the built model itself.
    Generator of log lines; nothing when the markup has no fingers (or its «phal» says weights: false)."""
    if not any(re.match(r"^(thumb|index|middle|ring|pinky)1_[LR]$", k) for k in landmarks.get("joints") or {}):
        return
    if (landmarks.get("phal") or {}).get("weights") is False:
        return
    try:
        import finger_weights as FW
        rep = FW.reweight(model, joints=landmarks.get("joints"))
    except Exception as e:  # noqa: BLE001 - the skeleton is built; the heat weights stay
        yield _t("lm.finger_weights_failed", e)
        return
    if rep:
        yield _t("lm.finger_weights_done", sum(1 for k in rep if k in ("L", "R")), rep.get("vertices", 0))


def build(src: Path, landmarks: dict, naming, cfg, weld=True, mouth=True, eyes=True, kit="", face_topo=False, smooth=1,
          eye_colour=True):
    """Generator of log lines; the last item is a dict with the result paths."""
    blender = cfg.get("blender_exe") or _P.blender()
    final, saved = output_paths(src, cfg["export_dir"])
    work = Path(cfg["work_dir"]) / "landmark_rig" / (src.stem + "_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    work.mkdir(parents=True, exist_ok=True)
    job = {"source": str(clean_glb(src)), "out_dir": str(work), "landmarks": landmarks, "names": bone_names(naming)}
    (work / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    yield _t("lm.blender_building_the_skeleton_and")
    with (work / "blender.log").open("w", encoding="utf-8") as log:
        r = subprocess.run([blender, "-b", "--factory-startup", "-P", str(ROOT / "blender_landmark_rig.py"), "--",
                            str(work / "job.json")], stdout=log, stderr=subprocess.STDOUT, timeout=1200,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = (work / "blender.log").read_text(encoding="utf-8", errors="replace")
    line = next((x for x in text.splitlines() if x.startswith("LANDMARK_RIG_OK")), None)
    if r.returncode != 0 or line is None or not (work / "model.glb").exists():
        raise RuntimeError(_t("lm.blender_did_not_build_the_skeleton") + text[-2500:])
    report = json.loads(line.split(" ", 1)[1])
    fb = report["fallback_vertices"]
    extra = []
    if report.get("heel_bones"):
        extra.append(_t("lm.heel_bones_without_weights_for_foot", report['heel_bones']))
    if report.get("prebend"):
        extra.append(_t("lm.nearly_straight_elbows_knees_are") + ", ".join(report["prebend"]))
    yield (_t("lm.skeleton_bones_vertices", report['bones'] + report.get('heel_bones', 0), report['vertices'])
           + ("; ".join(extra) + ". " if extra else "")
           + (_t("lm.blender_s_automatic_weights_failed", fb)
              if fb else _t("lm.blender_s_automatic_weights_worked")))
    model = work / "model.glb"
    if weld:
        from rigging import weld_seams
        yield _t("lm.stitching_the_seams_between_the")
        st = weld_seams(model, work / "model_seams.glb", blender, eps=0.0005 * max(report.get("height", 1.0), 1e-6))
        if st:
            model = work / "model_seams.glb"
            yield _t("lm.seams_found_their_weights_evened_out", st['clusters'])
        else:
            yield _t("lm.no_seams_between_parts")
    model, images_extra = yield from _face_steps(model, work, landmarks, naming, cfg, mouth, eyes, kit, face_topo, smooth,
                                                 eye_colour)
    yield from finger_weights(model, landmarks)
    final.parent.mkdir(parents=True, exist_ok=True)
    final.write_bytes(model.read_bytes())
    try:   # the expressions corrected by hand before: on the new model again, their points found by place
        import face_edits as FE
        fe = FE.reapply(final)
        if fe:
            if fe["keys"]:
                yield _t("lm.face_edits_reapplied", fe["points"], fe["points"] + fe["missed"], ", ".join(fe["keys"]))
            if (fe.get("bones") or {}).get("bones"):   # («Форма» → «Длина кости»)
                yield _t("ui.rig_edits_reapplied", fe["points"], fe["points"] + fe["missed"], fe["bones"]["bones"])
            if fe.get("painted"):
                yield _t("lm.tex_edits_reapplied", fe["painted"])
            if (fe.get("mesh") or {}).get("cut") or (fe.get("mesh") or {}).get("filled"):
                yield _t("lm.mesh_edits_reapplied", fe["mesh"]["cut"], fe["mesh"]["filled"], fe["mesh"].get("missed", 0))
    except Exception as e:  # noqa: BLE001 — the skeleton is built; the edits stay in their file
        yield _t("lm.face_edits_reapply_failed", e)
    scene = godot_scene(final)
    saved.write_text(json.dumps({**landmarks, "source": str(src), "naming": naming}, ensure_ascii=False, indent=1),
                     encoding="utf-8")
    yield (_t("lm.done_markup_saved_it_opens_in_the", final, saved.name)
           + (_t("lm.scene_for_godot_the_model_blinking", scene.name)
              if scene else ""))
    yield {"glb": str(final), "landmarks": str(saved), "work": str(work),
           "images": [str(work / n) for n in ("rest.png", "pose_front.png", "pose_side.png", "hand_fist.png", "face_jaw.png")
                      if (work / n).exists()] + [p for p in images_extra if Path(p).exists()]}
