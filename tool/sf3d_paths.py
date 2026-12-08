"""Where the toolkit's outside pieces live: one place for every path that is not inside the repository.

Everything big (Python environments, model weights, caches, builds) lives in one folder, «the engines' folder»
(`deps_root`). The installer (install.bat) asks for it and writes it into tool/config.json; any single path can still
be set there by its own key. The order for the engines' folder:
    the environment variable SF3D_DEPS  ->  config «deps_root»  ->  D:/conda when it has envs (the original machine)
    ->  <the repository's drive>:/sf3d-deps          (the same rules: tool/install/common.ps1)
Programs installed separately (Blender, Godot, Git Bash, F3D, Node.js) are taken from the config when it names an
existing file, otherwise found where their installers put them.

Standard library only: the Hunyuan, UniRig and other environments import it too.
"""
from __future__ import annotations

import json
import os
import shutil
import string
from functools import lru_cache
from pathlib import Path

TOOL = Path(__file__).resolve().parent
REPO = TOOL.parent
LEGACY_DEPS = Path("D:/conda")   # the layout the toolkit was first built on


def _read_config() -> dict:
    for p in (TOOL / "config.json", TOOL / "config.example.json"):
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
    return {}


def deps_root(cfg: dict | None = None) -> Path:
    """The engines' folder (environments, weights, caches)."""
    env = os.environ.get("SF3D_DEPS", "").strip()
    if env:
        return Path(env)
    cfg = _read_config() if cfg is None else cfg
    if (cfg.get("deps_root") or "").strip():
        return Path(cfg["deps_root"])
    if (LEGACY_DEPS / "envs").is_dir():
        return LEGACY_DEPS
    return Path(REPO.anchor or "C:/") / "sf3d-deps"


def _drives() -> list[Path]:
    out = []
    for d in string.ascii_uppercase[2:]:   # C: and on
        p = Path(f"{d}:/")
        try:
            if p.exists():
                out.append(p)
        except OSError:
            pass
    return out


def _first(cands) -> str:
    for c in cands:
        try:
            if c and Path(c).is_file():
                return str(Path(c))
        except OSError:
            continue
    return ""


def _newest(pattern_roots: list[tuple[Path, str]]) -> str:
    found = []
    for root, pat in pattern_roots:
        try:
            if root.is_dir():
                found += [p for p in root.glob(pat) if p.is_file()]
        except OSError:
            continue
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(found[0]) if found else ""


def _program_dirs() -> list[Path]:
    return [Path(p) for p in {os.environ.get("ProgramFiles", r"C:\Program Files"),
                              os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                              os.environ.get("ProgramW6432", "")} if p]


@lru_cache(maxsize=None)
def find_blender() -> str:
    roots = [(pf / "Blender Foundation", "Blender*/blender.exe") for pf in _program_dirs()]
    roots += [(d, "Blender*/blender.exe") for d in _drives()]
    roots += [(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Packages", "BlenderFoundation.Blender*/**/blender.exe")]
    return _first([shutil.which("blender")]) or _newest(roots)


@lru_cache(maxsize=None)
def find_godot() -> str:
    pat = "Godot*console*.exe"
    roots = [(d, pat) for d in _drives()] + [(d, f"*/{pat}") for d in _drives()] + [(d, f"Godot*/*/{pat}") for d in _drives()]
    roots += [(pf, f"Godot*/{pat}") for pf in _program_dirs()]
    roots += [(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Packages", f"GodotEngine.GodotEngine*/**/{pat}")]
    return _first([shutil.which("godot_console"), shutil.which("godot")]) or _newest(roots)


@lru_cache(maxsize=None)
def find_git_bash() -> str:
    cands = []
    git = shutil.which("git")
    if git:   # <Git>\cmd\git.exe or <Git>\bin\git.exe or <Git>\mingw64\bin\git.exe
        g = Path(git).resolve()
        cands += [g.parent.parent / "bin" / "bash.exe", g.parent.parent.parent / "bin" / "bash.exe"]
    cands += [pf / "Git" / "bin" / "bash.exe" for pf in _program_dirs()]
    cands += [d / "Git" / "bin" / "bash.exe" for d in _drives()]
    cands += [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Git" / "bin" / "bash.exe"]
    return _first(cands)


@lru_cache(maxsize=None)
def find_f3d() -> str:
    cands = [shutil.which("f3d-console"), shutil.which("f3d")]
    cands += [pf / "F3D" / "bin" / "f3d-console.exe" for pf in _program_dirs()]
    cands += [d / "F3D" / "bin" / "f3d-console.exe" for d in _drives()]
    return _first(cands)


@lru_cache(maxsize=None)
def find_node() -> str:
    cands = [shutil.which("node")]
    cands += [pf / "nodejs" / "node.exe" for pf in _program_dirs()]
    cands += [d / "nodejs" / "node.exe" for d in _drives()]
    return _first(cands)


def _found(cfg: dict, key: str, finder) -> str:
    v = (cfg.get(key) or "").strip()
    if v and Path(v).is_file():
        return v
    return finder() or v


def defaults(cfg: dict) -> dict:
    """Every path key with its value for this machine (config's own values are not looked at, except deps_root)."""
    d = deps_root(cfg)
    hf = Path(cfg.get("hf_home") or d / "hf")
    game = Path("D:/My projects/game-project-godot")
    return {
        "deps_root": str(d),
        "export_dir": str(REPO / "export"), "work_dir": str(REPO / "work"), "input_dir": str(REPO / "input"),
        "hf_home": str(hf),
        "tmp_dir": str(d / "tmp"),
        "hy3dgen_models": str(d / "hy3dgen"),
        "sf3d_python": str(d / "envs" / "sf3d" / "python.exe"),
        "hunyuan_python": str(d / "envs" / "hunyuan" / "python.exe"),
        "hunyuan_src": str(REPO / "hunyuan3d-src"),
        "unirig_env": str(d / "envs" / "unirig"),
        "unirig_src": str(REPO / "unirig-src"),
        "rig_stage": str(d / "rig"),
        "trellis_exe": str(d / "trellis" / "trellis-cli.exe"),
        "trellis_models": str(hf / "trellis2-gguf" / "q8"),
        "trellis_cuda_bin": str(d / "envs" / "hunyuan" / "bin"),
        "facemark_python": str(d / "envs" / "facemark" / "Scripts" / "python.exe"),
        "facemark_model": str(d / "models" / "mediapipe" / "face_landmarker.task"),
        "freemocap_python": str(d / "envs" / "freemocap" / "python.exe"),
        "freemocap_dir": str(d / "freemocap"),
        "app_profile": str(d / "app-profile"),
        "game_dir": str(game) if game.is_dir() else "",
    }


def fill(cfg: dict) -> dict:
    """The config with every path key set: its own value where it has one, this machine's default otherwise."""
    out = dict(cfg)
    for k, v in defaults(cfg).items():
        if not str(out.get(k) or "").strip():
            out[k] = v
    out["blender_exe"] = _found(cfg, "blender_exe", find_blender)
    out["godot_exe"] = _found(cfg, "godot_exe", find_godot)
    out["git_bash"] = _found(cfg, "git_bash", find_git_bash)
    out["f3d_exe"] = _found(cfg, "f3d_exe", find_f3d)
    out["node_exe"] = _found(cfg, "node_exe", find_node)
    return out


@lru_cache(maxsize=1)
def _cached() -> dict:
    return fill(_read_config())


def get(key: str, cfg: dict | None = None) -> str:
    """One path: from the given config (filled), else from tool/config.json (read once per process)."""
    return str((fill(cfg) if cfg is not None else _cached()).get(key) or "")


def blender(cfg: dict | None = None) -> str:
    return get("blender_exe", cfg)


def godot(cfg: dict | None = None) -> str:
    return get("godot_exe", cfg)


def tmp_dir(cfg: dict | None = None) -> Path:
    """The temp folder (made when missing); the system's one when it cannot be made."""
    p = Path(get("tmp_dir", cfg))
    try:
        p.mkdir(parents=True, exist_ok=True)
        return p
    except OSError:
        import tempfile
        return Path(tempfile.gettempdir())


def queue_script(cfg: dict | None = None) -> str:
    """The game project's run_queued.ps1 (the machine-wide lanes), "" when there is no game project here."""
    g = get("game_dir", cfg)
    q = Path(g) / "tools" / "run_queued.ps1" if g else None
    return str(q) if q and q.is_file() else ""


def env_vars(cfg: dict | None = None) -> dict:
    """HF_HOME / TMP / HY3DGEN_MODELS for a child process, so nothing lands on C: by default."""
    t = str(tmp_dir(cfg))
    return {"HF_HOME": get("hf_home", cfg), "TMP": t, "TEMP": t, "HY3DGEN_MODELS": get("hy3dgen_models", cfg)}


if __name__ == "__main__":   # python tool/sf3d_paths.py: what this machine resolves to
    for k, v in sorted(fill(_read_config()).items()):
        if k in defaults({}) or k.endswith(("_exe", "_bash")):
            print(f"{k:18} {v}")
