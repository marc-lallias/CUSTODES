"""One tick, saved to disk for the debug viewer.

A snapshot is a single .npz file: the rays every camera cast, the voxels that
passed the threshold, the heat map, and a JSON blob with the grid, the cameras
and the tolerance numbers. It is small on purpose: the voxels each ray crosses
are NOT stored. The viewer recomputes them, with the same raycast.py, only if
that layer is switched on.

Written with a rename at the end, so the viewer never reads half a file.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np


def write_snapshot(path, result) -> None:
    """Save a TickResult that was produced with debug=True."""
    path = Path(path)
    order = list(result.rays)
    cam, dirs, t0, t1, weight, matched = [], [], [], [], [], []
    for n, uid in enumerate(order):
        rays = result.rays[uid]
        if rays.dirs is None or len(rays.dirs) == 0:
            continue
        cam.append(np.full(len(rays.dirs), n, dtype=np.int16))
        dirs.append(rays.dirs)
        t0.append(rays.t0)
        t1.append(rays.t1)
        weight.append(rays.weight)
        matched.append(rays.is_matched)
    meta = {
        "ts": result.ts,
        "scene_id": result.scene_id,
        "cameras": result.cameras,
        "grid": result.grid,
        "ray_cameras": order,
        "rays": {uid: {"cast": r.cast, "matched": r.matched, "note": r.note,
                       "noise": round(r.noise, 2), "threshold": round(r.threshold, 2),
                       "best": round(r.best, 1), "bar": r.bar, "warming": r.warming}
                 for uid, r in result.rays.items()},
        "detections": [asdict(d) for d in result.detections],
        "timing_ms": result.timing_ms,
        "latency_ms": result.latency_s * 1e3,
        "spread_ms": result.spread_s * 1e3,
        "saturated": result.saturated,
    }

    def join(parts, shape, dtype):
        return np.concatenate(parts).astype(dtype) if parts else np.zeros(shape, dtype=dtype)

    arrays = {
        "meta": np.array(json.dumps(meta)),
        "ray_cam": join(cam, (0,), np.int16),
        "ray_dir": join(dirs, (0, 3), np.float32),
        "ray_t0": join(t0, (0,), np.float32),
        "ray_t1": join(t1, (0,), np.float32),
        "ray_weight": join(weight, (0,), np.float32),
        "ray_matched": join(matched, (0,), bool),
        "vox_ijk": result.voxels.astype(np.int32),
        "vox_hits": result.hits.astype(np.int16),
        "vox_value": result.value.astype(np.float32),
        "heat_ijk": result.heat_voxels.astype(np.int32),
        "heat": result.heat.astype(np.float32),
    }
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as handle:
        np.savez(handle, **arrays)
    os.replace(tmp, path)


def read_snapshot(path) -> SimpleNamespace:
    with np.load(Path(path), allow_pickle=False) as data:
        snap = SimpleNamespace(**{key: data[key] for key in data.files if key != "meta"})
        snap.meta = json.loads(str(data["meta"]))
    return snap
