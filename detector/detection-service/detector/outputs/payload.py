"""A tick as plain JSON-able data, shared by the outputs that want one."""
from __future__ import annotations

from dataclasses import asdict


def tick_record(result, voxels: bool = False) -> dict:
    out = {
        "scene_id": result.scene_id,
        "ts": round(result.ts, 4),
        "cameras": list(result.cameras),
        "detections": [asdict(d) for d in result.detections],
        "voxels": int(len(result.voxels)),
        "rays": {uid: {"cast": r.cast, "lone": r.lone, "note": r.note}
                 for uid, r in result.rays.items()},
        "latency_ms": round(result.latency_s * 1e3, 1),
        "spread_ms": round(result.spread_s * 1e3, 1),
        "timing_ms": {k: round(v, 2) for k, v in result.timing_ms.items()},
        "saturated": result.saturated,
    }
    if voxels:
        out["voxel_hits"] = {f"{i},{j},{k}": int(h)
                             for (i, j, k), h in zip(result.voxels.tolist(), result.hits.tolist())}
    return out
