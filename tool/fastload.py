"""Faster network building: no random initialisation that the checkpoint overwrites anyway.

A network is normally built «for training»: every layer is filled with random numbers, then the checkpoint is copied
over them. On the RTX 4060 laptop that random fill was most of Hunyuan3D's shape-model load (38-49 s -> 13 s, the
shape bit for bit the same; work/cold_start/REPORT.md, docs/Solve problems/2026-12-02_cold-start).

    net, info = fastload.build(lambda: Some.from_pretrained(...), "what")

While `make` runs, torch.nn.init.* and Tensor.uniform_ / normal_ / trunc_normal_ do nothing. Afterwards every
parameter and persistent buffer of the result (a Module, or the Modules among an object's attributes, e.g. a
pipeline) must have been written by some load_state_dict call. What no load wrote is initialised the normal way
(its layer's reset_parameters(), as the original build did; Hunyuan's VAE encoder is not in its file and not used
for generation). A weight that is neither loaded nor re-initialisable -> the result is dropped and `make` runs again
the ordinary way: never a network with uninitialised memory. Tied weights (one tensor under two names) count as
written. SF3D_FASTLOAD=0 turns it off.
info: {"fast", "seconds", "unwritten", "layers_reset", "fallback"}.
"""
import contextlib
import gc
import os
import time


@contextlib.contextmanager
def no_init():
    import torch
    init = torch.nn.init
    names = [n for n in dir(init) if n.endswith("_") and not n.startswith("_")]
    saved = {n: getattr(init, n) for n in names}
    T = torch.Tensor
    tsaved = {n: getattr(T, n) for n in ("uniform_", "normal_", "trunc_normal_") if hasattr(T, n)}
    for n in names:
        setattr(init, n, lambda x, *a, **k: x)
    for n in tsaved:
        setattr(T, n, lambda self, *a, **k: self)
    try:
        yield
    finally:
        for n, f in saved.items():
            setattr(init, n, f)
        for n, f in tsaved.items():
            setattr(T, n, f)


@contextlib.contextmanager
def track_loads():
    """(id(module), name) of every parameter / buffer any load_state_dict call wrote while the block runs; strict
    calls stay strict. A weight missing in one load may come with a later one (SF3D: DINOv2's own file first, then
    the whole SF3D file): only what NO load wrote counts."""
    import torch
    M = torch.nn.Module
    real = M.load_state_dict
    written = set()

    def lsd(self, state_dict, strict=True, *a, **k):
        r = real(self, state_dict, False, *a, **k)
        if strict and (r.missing_keys or r.unexpected_keys):
            raise RuntimeError(f"load_state_dict: missing {r.missing_keys[:5]} unexpected {r.unexpected_keys[:5]}")
        miss = set(r.missing_keys)
        for key in state_dict.keys():
            if key in miss:
                continue
            mod, _, name = key.rpartition(".")
            try:
                sub = self.get_submodule(mod) if mod else self
            except AttributeError:
                continue
            written.add((id(sub), name))
        return r
    M.load_state_dict = lsd
    try:
        yield written
    finally:
        M.load_state_dict = real


def _modules_of(out):
    import torch
    if isinstance(out, torch.nn.Module):
        return [out]
    return [v for v in vars(out).values() if isinstance(v, torch.nn.Module)]


def _complete(out, written):
    """re-initialise what no load wrote; returns (unwritten names, layers reset, names that could not be)"""
    walk = []
    for root in _modules_of(out):
        for mname, m in root.named_modules():
            own = [n for n, p in m._parameters.items() if p is not None]
            own += [n for n, b in m._buffers.items() if b is not None and n not in m._non_persistent_buffers_set]
            walk.append((root, mname, m, own))

    def ten(m, n):
        return m._parameters[n] if n in m._parameters else m._buffers[n]
    written_ptrs = {ten(m, n).data_ptr() for _, _, m, own in walk for n in own if (id(m), n) in written}
    unwritten, reset, bad = [], 0, []
    for root, mname, m, own in walk:
        miss = [n for n in own if (id(m), n) not in written and ten(m, n).data_ptr() not in written_ptrs]
        if not miss:
            continue
        full = f"{type(root).__name__}.{mname}" if mname else type(root).__name__
        unwritten += [f"{full}.{n}" for n in miss]
        if hasattr(m, "reset_parameters") and all(n in m._parameters for n in miss):
            m.reset_parameters()
            reset += 1
        else:
            bad += [f"{full}.{n}" for n in miss]
    return unwritten, reset, bad


def build(make, what=""):
    """make(): builds and loads the network (from_pretrained ...). Returns (result, info)."""
    t = time.time()
    if os.environ.get("SF3D_FASTLOAD", "1") == "0":
        return make(), {"fast": False, "seconds": round(time.time() - t, 1)}
    with no_init(), track_loads() as written:
        out = make()
    unwritten, reset, bad = _complete(out, written)
    info = {"fast": True, "seconds": round(time.time() - t, 1), "unwritten": len(unwritten),
            "layers_reset": reset}
    if bad:
        # never keep a network with uninitialised memory: build it again the ordinary way
        print(f"fastload {what}: {len(bad)} weights neither loaded nor re-initialisable ({bad[:3]}); "
              "building the ordinary way", flush=True)
        del out
        gc.collect()
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            pass
        out = make()
        info.update(fast=False, fallback=bad[:5], seconds=round(time.time() - t, 1))
    return out, info
