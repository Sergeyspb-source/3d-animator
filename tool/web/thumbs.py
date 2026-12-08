"""Model thumbnails for the web UI's pickers: a PNG of about 256 px per GLB, rendered by F3D once and kept in
<work_dir>/thumbs/ (never next to the model), named by the file's path, size and time - a model changed is rendered
anew. Two renders at a time at most (a list of 30 characters asks for 30); the same model asked for twice waits for
the one render.

F3D (VTK) cannot read glTF sparse accessors, which Blender writes for shape keys (a face rigged by landmarks): such a
model is rendered from a dense copy (thumbs/_dense_<key>.glb, removed after); then the alternatives given (the
character's source model); a model none of that renders is remembered as failed (<key>.fail) and not tried again."""
from __future__ import annotations

import hashlib
import subprocess
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import numpy as np

import sf3d_tool as T
import sf3d_paths as _P  # noqa: E402

F3D = Path(_P.get("f3d_exe") or "f3d-console.exe")   # F3D (optional): thumbnails
SIZE = 256
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="thumb")
_inflight: dict[str, Future] = {}
_lock = threading.Lock()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _dir() -> Path:
    d = Path(T.load_config()["work_dir"]) / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(p: Path) -> str:
    st = p.stat()
    return hashlib.sha1(f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20]


def available() -> bool:
    return F3D.is_file()


def _f3d(glb: Path, png: Path) -> bool:
    png.unlink(missing_ok=True)
    try:
        r = subprocess.run([str(F3D), "--config=thumbnail", f"--output={png}", f"--resolution={SIZE},{SIZE}", str(glb)],
                           capture_output=True, timeout=90, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and png.exists() and png.stat().st_size > 0


def densify(src: Path, dst: Path) -> int:
    """A copy of the GLB with every sparse accessor written out dense (its zeros and its values) -> how many."""
    import rescale_character as RC
    j, binary = RC.read_glb(src)
    binary = bytearray(binary)
    n = 0
    for i, a in enumerate(j.get("accessors", [])):
        if "sparse" not in a or a.get("componentType") != 5126:
            continue
        dense = RC.positions(j, binary, i).astype(np.float32)
        binary += b"\0" * (-len(binary) % 4)
        j.setdefault("bufferViews", []).append({"buffer": 0, "byteOffset": len(binary), "byteLength": dense.nbytes})
        binary += dense.tobytes()
        a["bufferView"] = len(j["bufferViews"]) - 1
        a["byteOffset"] = 0
        del a["sparse"]
        n += 1
    if j.get("buffers"):
        j["buffers"][0]["byteLength"] = len(binary) + (-len(binary) % 4)
    RC.write_glb(dst, j, binary)
    return n


def _render(glb: Path, out: Path, alts: list[Path]) -> Path | None:
    if _f3d(glb, out):
        return out
    dense = out.with_name(f"_dense_{out.stem}.glb")
    try:
        if densify(glb, dense) and _f3d(dense, out):
            return out
    except Exception:  # noqa: BLE001  (a file the reader cannot take: the alternatives)
        pass
    finally:
        dense.unlink(missing_ok=True)
    for a in alts:
        if a.exists() and a.resolve() != glb.resolve() and _f3d(a, out):
            return out
    out.with_suffix(".fail").write_text("", encoding="utf-8")
    return None


def request(glb: Path, alts=()) -> Path | Future | None:
    """The thumbnail of a GLB: its PNG when it is made, None when it cannot be, else the render's Future (the same one
    for every asker) - awaited without holding a thread (asyncio.wrap_future), so a list asking for 30 does not stall
    the server's other answers."""
    glb = Path(glb)
    if not glb.is_file() or not available():
        return None
    k = _key(glb)
    out = _dir() / f"{k}.png"
    if out.exists():
        return out
    if out.with_suffix(".fail").exists():
        return None
    with _lock:
        f = _inflight.get(k)
        if f is None:
            f = _pool.submit(_render, glb, out, [Path(a) for a in alts if a])
            _inflight[k] = f
            f.add_done_callback(lambda _f, k=k: _inflight.pop(k, None))
    return f


def thumb(glb: Path, alts=(), timeout=120) -> Path | None:
    """The same, waited for here (scripts)."""
    r = request(glb, alts)
    if not isinstance(r, Future):
        return r
    try:
        return r.result(timeout=timeout)
    except Exception:  # noqa: BLE001
        return None
