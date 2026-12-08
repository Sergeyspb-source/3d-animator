"""The mechanical rig of a robot (any rigged model: a humanoid's landmark rig, a creature template, a drone / turret
template) and its mechanism units - the steps the app's «Механический» mode and «Механизмы» step run.

    mechanize(cfg, rigged, kind=None, joints=None, log=print) -> report    rigid plates + joints + clips + numbers
    units_preview(cfg, cls, seed, params, out_dir) -> {glb, json}         one unit as its own GLB (its clip plays)
    attach(cfg, src, units, out) -> report                                units on a robot's bones, moving in its clips
    paths(rigged) -> {mech, mech_clips, report, clips}                    where a model's mechanical files are

Files beside the rigged model (<stem> = the name without _landmarks_rigged / _rigged):
    <stem>_mech.glb            the rest model: plates one bone each, caps, joint pieces (MechJoints)
    <stem>_mech_anim.glb       (a humanoid) its clips: the same as <stem>_anim.glb, the body swapped
    <stem>_mech_clips.glb      (a creature, a drone, a turret) the same as <stem>_clips.glb, the body swapped
    <stem>_mech.json           what was done: joints (split / band, the piece, why), counts before / after
    <stem>_mech_units.glb      the clips' model with the units put on («В модель»), its .json lists them

Blender runs as the app runs it (cfg["blender_exe"]); a session's test runs the whole thing inside the machine's
heavy lane (run_queued.ps1 -Lane heavy), never nested.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import sf3d_paths as _P  # noqa: E402

ROOT = Path(__file__).resolve().parent


def _t(key, *a):
    try:
        from i18n import t
        return t(key, *a)
    except Exception:  # noqa: BLE001  (outside the app: the key itself)
        return key + (" " + " ".join(map(str, a)) if a else "")
NOFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _blender(cfg):
    return cfg.get("blender_exe") or _P.blender()


def _python(cfg):
    p = cfg.get("python_exe") or _P.get("sf3d_python")
    return p if Path(p).exists() else sys.executable


def _run(cfg, script, job: dict, ok: str, work: Path, timeout=3600):
    work.mkdir(parents=True, exist_ok=True)
    jp = work / (Path(script).stem + ".json")
    jp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    args = ["-b", "--factory-startup", "-P", str(ROOT / script), "--", str(jp)]
    if os.environ.get("SF3D_MECH_DIRECT"):   # (a caller already holding the heavy lane: never nest the two)
        cmd = [_blender(cfg), *args]
    else:   # the machine-wide heavy lane (tool/blender_queue.py), as the app's other Blender steps
        cmd = [_python(cfg), str(ROOT / "blender_queue.py"), "--", *args]
    env = dict(os.environ, BLENDER_EXE=_blender(cfg))
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=NOFLAGS, env=env)
    out = r.stdout + r.stderr
    (work / (Path(script).stem + ".log")).write_text(out, encoding="utf-8")
    line = next((x for x in out.splitlines() if x.startswith(ok)), None)
    if line is None:
        err = [x for x in out.splitlines() if "ERROR" in x or "Error" in x or "Traceback" in x]
        raise RuntimeError(f"{script}: " + (err[-1] if err else out[-600:]))
    rest = line[len(ok):].strip()
    try:
        return json.loads(rest) if rest.startswith("{") else rest
    except ValueError:
        return rest


def stem_of(rigged: Path) -> str:
    n = Path(rigged).stem
    for suf in ("_landmarks_rigged", "_rigged", "_auto"):
        if n.endswith(suf):
            return n[: -len(suf)]
    return n


def paths(rigged) -> dict:
    rigged = Path(rigged)
    d, s = rigged.parent, stem_of(rigged)
    humanoid = rigged.stem.endswith("_landmarks_rigged")
    clips = d / (f"{s}_anim.glb" if humanoid else f"{s}_clips.glb")
    return {"dir": d, "stem": s, "humanoid": humanoid, "clips": clips, "mech": d / f"{s}_mech.glb",
            "mech_clips": d / (f"{s}_mech_anim.glb" if humanoid else f"{s}_mech_clips.glb"),
            "report": d / f"{s}_mech.json", "units": d / f"{s}_mech_units.glb", "markup": d / f"{s}_template.json"}


def kind_of(rigged) -> str:
    """humanoid / quadruped / drone / turret / ... by the skeleton's bone names"""
    import landmarks as LM
    j = LM._glb_json(Path(rigged))
    names = {n.get("name", "") for n in j.get("nodes", [])}
    import mech_templates as MT
    k = MT.body_kind(names)
    if k:
        return k
    if any(n.endswith(("LeftUpLeg", "LeftUpperLeg")) for n in names):
        return "humanoid"
    try:
        import creature_templates as CT
        return CT.body_kind(names) or "other"
    except Exception:  # noqa: BLE001
        return "other"


def measure(cfg, glb, out_json, work, samples=16):
    return _run(cfg, "blender_mech_measure.py", {"glb": str(glb), "out": str(out_json), "samples": samples},
                "MECH_MEASURE_OK", work) and json.loads(Path(out_json).read_text(encoding="utf-8"))


def mechanize(cfg, rigged, kind=None, joints=None, log=print, work=None, make_clips=True, measure_clips=True,
              taper=1.0, band=0.5, seed=1):
    """the whole mechanical rig of one model; log(text) gets each step. Returns the report written to <stem>_mech.json."""
    rigged = Path(rigged)
    p = paths(rigged)
    kind = kind or kind_of(rigged)
    work = Path(work or Path(cfg["work_dir"]) / "mech" / p["stem"])
    work.mkdir(parents=True, exist_ok=True)
    report = {"kind": kind, "rigged": str(rigged)}
    plan = {"kind": kind, "joints": dict(joints or {}), "taper": taper, "band": band}
    if kind in ("drone", "turret") and p["markup"].exists():   # what spins is cut as a cylinder to its rim mark
        import mech_templates as MT
        mk = json.loads(p["markup"].read_text(encoding="utf-8"))
        for b, o in MT.plan_joints(mk).items():
            plan["joints"].setdefault(b, o)
    before = None
    if p["clips"].exists() and measure_clips:
        bj = work / "before.json"
        if bj.exists() and bj.stat().st_mtime > max(p["clips"].stat().st_mtime, rigged.stat().st_mtime):
            log(_t("mech.log_kept"))   # (the clips have not changed since)
            before = json.loads(bj.read_text(encoding="utf-8"))
        else:
            log(_t("mech.log_before", p["clips"].name))
            before = measure(cfg, p["clips"], bj, work)
        plan["ranges"] = before.get("ranges", {})
        report["before"] = {k: before.get(k) for k in ("triangles", "border", "mixed", "stretched_any", "bent_any", "stretched_border",
                                                     "bent_border", "worst")}
        report["before_clips"] = before["clips"]
    log(_t("mech.log_cut"))
    rig = _run(cfg, "blender_mech_rig.py", {"src": str(rigged), "out": str(p["mech"]), "python": _python(cfg),
                                            "work": str(work), "plan": plan, "preview": str(work / "parts"), "seed": seed},
               "MECH_RIG_OK", work)
    report["rig"] = rig
    report["joints"] = json.loads(Path(str(p["mech"]) + ".json").read_text(encoding="utf-8"))["joints"]
    report["previews"] = [str(work / f"parts_{v}.png") for v in ("front", "side", "q") if (work / f"parts_{v}.png").exists()]
    if p["clips"].exists() and make_clips:
        log(_t("mech.log_clips", p["mech_clips"].name))
        shutil.copyfile(p["clips"], p["mech_clips"])
        for side in (".json",):   # (the clips' list: speeds, loops)
            if Path(str(p["clips"]) + side).exists():
                shutil.copyfile(str(p["clips"]) + side, str(p["mech_clips"]) + side)
        sw = _run(cfg, "blender_body_swap.py", {"body": str(p["mech"]), "targets": [str(p["mech_clips"])]}, "SWAP_OK", work)
        report["swap"] = sw
        if measure_clips:
            log(_t("mech.log_after"))
            after = measure(cfg, p["mech_clips"], work / "after.json", work)
            report["after"] = {k: after.get(k) for k in ("triangles", "border", "mixed", "stretched_any", "bent_any", "stretched_border",
                                                       "bent_border", "worst")}
            report["after_clips"] = after["clips"]
    p["report"].write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def units_preview(cfg, cls, seed, params, out_dir, render=False):
    """one unit as its own GLB (+ its description), for the generator's preview and export"""
    out_dir = Path(out_dir)
    glb = out_dir / f"{cls}_{int(seed)}.glb"
    job = {"units": [{"cls": cls, "seed": int(seed), "params": params or {}, "out": str(glb)}]}
    if render:
        job["render"] = {"dir": str(out_dir), "phases": [0.0, 0.33], "size": 420}
    _run(cfg, "blender_mech_units.py", job, "MECH_UNITS_OK", out_dir / "_job")
    return {"glb": str(glb), "info": json.loads(Path(str(glb) + ".json").read_text(encoding="utf-8"))}


def attach(cfg, src, units, out, work=None):
    """units [{cls, seed, params, bone, bone2?, at, offset, size, align, turn}] put on src's skeleton, out a GLB with
    every clip of src carrying the units' motion"""
    work = Path(work or Path(cfg["work_dir"]) / "mech" / "attach")
    rep = _run(cfg, "blender_mech_attach.py", {"src": str(src), "out": str(out), "units": units}, "MECH_ATTACH_OK", work)
    return rep
