#!/usr/bin/env python3
"""Can this scene detect anything at all?  No camera or hub needed.

Reads a scene file (the JSON the hub keeps: cameras by uid, `center`, `size`,
`coords`) and says where every camera looks, how wide one pixel is at the far
end of its rays, and how much of the box enough cameras can see.

    python tools/scene_report.py tests/data/simu-11.json
    python tools/scene_report.py my_scene.json --voxel 20 --frame 1280x720
    python tools/scene_report.py my_scene.json --hub-range     # rays stop at each camera's range_m
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from detector import tolerance  # noqa: E402
from detector.backend import NumpyBackend  # noqa: E402
from detector.config import Config  # noqa: E402
from detector.coverage import count_cameras  # noqa: E402
from detector.detect import Detector  # noqa: E402


def report(scene: dict, voxel: float = 10.0, frame=(640, 360), hits: int = 2, hub_range: bool = False) -> str:
    cameras = list(scene["cameras"].values()) if isinstance(scene.get("cameras"), dict) else scene.get("cameras", [])
    cfg = Config.from_dict({"voxel_size": voxel, "hit_threshold": hits, "rays": {"use_hub_range": hub_range}})
    det = Detector(cfg, NumpyBackend())
    det.configure(scene, cameras)
    width, height = frame
    for uid in det.cameras:                       # as if frames of this size were arriving
        det._frame_size[uid] = (width, height)
    det._info = None
    info = det.info()
    centre = np.array([(a + b) / 2.0 for a, b in zip(det.lo, det.hi)])

    out = [f"scene {info['scene'] or info['scene_id']}: box {det.hi[0] - det.lo[0]:.0f} x {det.hi[1] - det.lo[1]:.0f} x "
           f"{det.hi[2] - det.lo[2]:.0f} m, {det.dims[0]} x {det.dims[1]} x {det.dims[2]} voxels of {voxel:g} m; frames {width}x{height}",
           {"box": "rays run to the far edge of the box", "hub": "rays stop at each camera's range_m from the hub",
            "cap": "rays are capped"}[info["ray_limit"]["mode"]], "",
           f"{'camera':8}{'east':>7}{'north':>7} {'to centre':>10} {'aim vs centre':>14}  {'sees (above centre)':>20}  "
           f"{'1 pixel at centre':>18}  {'at the far end of its rays':>27}"]
    wide = []
    for cam in det.cameras.values():
        horizontal = math.hypot(*(centre[:2] - cam.position[:2]))
        bearing = math.degrees(math.atan2(centre[0] - cam.position[0], centre[1] - cam.position[1])) % 360
        off = (cam.azimuth_deg - bearing + 540) % 360 - 180
        half = math.degrees(math.atan((height / 2.0) / cam.focal_px(width)))
        low = horizontal * math.tan(math.radians(max(cam.elevation_deg - half, 0.0)))
        high = horizontal * math.tan(math.radians(min(cam.elevation_deg + half, 89.0)))
        reach = det.reach(cam)
        per_metre = tolerance.pixel_angle_rad(cam.fov_deg, width)          # how wide a pixel is, per metre of distance
        pixel = reach * per_metre
        middle = float(np.linalg.norm(centre - cam.position)) * per_metre
        if middle > voxel:
            wide.append((cam.name, middle))
        out.append(f"{cam.name[:8]:8}{cam.position[0]:7.0f}{cam.position[1]:7.0f} {np.linalg.norm(centre - cam.position) / 1000:7.1f} km "
                   f"{off:+11.1f} deg  {low:8.0f}-{high:<6.0f} m  {middle:15.1f} m  {pixel:12.0f} m at {reach / 1000:4.1f} km")

    need = str(hits)
    share = info["coverage"].get(need, 0.0)
    out += ["", "share of the watched box in view of at least k cameras:  "
            + "   ".join(f"{k}: {100 * v:.0f}%" for k, v in info["coverage"].items())]
    points = np.random.default_rng(1).uniform(det.clip_lo, det.hi, size=(100000, 3))
    seen = count_cameras(points, info["cameras"], cfg.rays.min_range_m)
    layers = [(z, z + 1000.0) for z in np.arange(0.0, det.hi[2], 1000.0)]
    out.append("  by altitude (>= %d cameras):  " % hits + "   ".join(
        f"{z0:.0f}-{min(z1, det.hi[2]):.0f} m: {100 * float((seen[(points[:, 2] >= z0) & (points[:, 2] < z1)] >= hits).mean()):.0f}%"
        for z0, z1 in layers if ((points[:, 2] >= z0) & (points[:, 2] < z1)).any()))

    out.append("")
    if share < 0.15:
        out.append(f"! only {100 * share:.0f}% of the box is seen by {hits}+ cameras: an object anywhere else can never be detected. "
                   + ("The rays stop at each camera's range_m: leave rays.use_hub_range off." if hub_range else
                      "Aim the cameras at a common volume, widen their field of view, or watch a smaller box (grid.center / grid.size)."))
    if wide:
        names = ", ".join(f"{n} ({p:.0f} m)" for n, p in wide)
        out.append(f"! in the middle of the box one pixel is already wider than a {voxel:g} m voxel for {names}: rays from different "
                   f"cameras can miss each other. Use voxel_size {2 * max(p for _, p in wide):.0f} m or more.")
    out.append(f"  {info['tolerance']['summary']}")
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser(description="Can this scene detect anything at all?")
    p.add_argument("scene", help="scene JSON file")
    p.add_argument("--voxel", type=float, default=10.0)
    p.add_argument("--frame", default="640x360", help="size of the frames the hub sends, e.g. 1280x720")
    p.add_argument("--hits", type=int, default=2, help="hit_threshold")
    p.add_argument("--hub-range", action="store_true", help="stop rays at each camera's range_m")
    args = p.parse_args()
    frame = tuple(int(v) for v in args.frame.lower().split("x"))
    print(report(json.loads(Path(args.scene).read_text()), args.voxel, frame, args.hits, args.hub_range))


if __name__ == "__main__":
    main()
