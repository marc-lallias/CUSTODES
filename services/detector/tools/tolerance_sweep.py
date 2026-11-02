#!/usr/bin/env python3
"""How much error does a voxel size really forgive? Measured, not assumed.

Two cameras look at the same point in the sky. One camera's ray is pushed
sideways by some distance where it passes the point -- which is exactly what a
wrong camera position, a wrong aim, or a frame taken a moment too late does.
Do the two rays still share a voxel? Repeat for thousands of points.

    python tools/tolerance_sweep.py                  # table
    python tools/tolerance_sweep.py --chart docs/tolerance_sweep.png

This is the evidence behind detector/tolerance.py and the README's table.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from detector.backend import NumpyBackend  # noqa: E402
from detector.raycast import clip_to_box, traverse  # noqa: E402

CAMERAS = [np.array(c) for c in ((-700.0, -700.0, 0.0), (700.0, -700.0, 0.0),
                                    (0.0, 800.0, 0.0), (-800.0, 100.0, 0.0))]


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def agreement_rate(voxel: float, error: float, cameras: int = 2, need: int | None = None,
                   trials: int = 2000, seed: int = 0, box: float = 1500.0) -> float:
    """Share of trials in which at least `need` of `cameras` cameras still pass
    through one common voxel, when EVERY camera's ray is off by `error` metres
    (each in its own random direction) where it passes the object."""
    xp = NumpyBackend()
    rng = np.random.default_rng(seed)
    need = need or cameras
    n = math.ceil(box / voxel)
    dims, lo = (n, n, n), (-box / 2.0, -box / 2.0, 0.0)
    hi = tuple(lo[a] + n * voxel for a in range(3))
    points = rng.uniform([-400.0, -400.0, 150.0], [400.0, 400.0, 900.0], size=(trials, 3))
    keys = []
    for camera in CAMERAS[:cameras]:
        straight = _unit(points - camera)
        sideways = _unit(np.cross(straight, rng.normal(size=(trials, 3))))   # square to the line of sight
        dirs = _unit(points + error * sideways - camera)
        t0, t1 = clip_to_box(xp, camera, dirs, lo, hi)
        ok = np.nonzero(t1 > t0)[0]
        ray, voxel_ids = traverse(xp, camera, dirs[ok], t0[ok], t1[ok], lo, voxel, dims)
        keys.append(np.unique(ok[ray].astype(np.int64) * (n * n * n) + voxel_ids))
    key, seen_by = np.unique(np.concatenate(keys), return_counts=True)
    return len(np.unique(key[seen_by >= need] // (n * n * n))) / trials


MODES = [("2 cameras, both must agree", 2, 2), ("3 cameras, all must agree", 3, 3),
         ("4 cameras, 3 must agree (the default)", 4, 3)]
FRACTIONS = [0.0, 0.125, 0.25, 0.375, 0.5, 0.75, 1.0, 1.5, 2.0]
METRES = [0.0, 1.0, 2.5, 5.0, 7.5, 10.0, 15.0, 20.0, 30.0]


def main() -> None:
    p = argparse.ArgumentParser(description="Measure what a voxel size tolerates")
    p.add_argument("--voxels", type=float, nargs="+", default=[5.0, 10.0, 20.0, 40.0])
    p.add_argument("--trials", type=int, default=4000)
    p.add_argument("--chart", default=None, help="write a PNG chart here")
    args = p.parse_args()

    print("share of objects still found when EVERY camera's ray is off by this much")
    print(f"{'error, in voxels':40s}" + "".join(f"{f:>7.3g}" for f in FRACTIONS))
    by_mode = {}
    for label, cameras, need in MODES:
        by_mode[label] = [agreement_rate(10.0, f * 10.0, cameras, need, args.trials) for f in FRACTIONS]
        print(f"{label:40s}" + "".join(f"{r:>7.2f}" for r in by_mode[label]))

    print("\nthe same in metres, for 2 cameras, by voxel size")
    print(f"{'error, in metres':40s}" + "".join(f"{m:>7g}" for m in METRES))
    by_voxel = {}
    for voxel in args.voxels:
        by_voxel[voxel] = [agreement_rate(voxel, m, 2, 2, args.trials) for m in METRES]
        print(f"{f'{voxel:g} m voxels':40s}" + "".join(f"{r:>7.2f}" for r in by_voxel[voxel]))

    if args.chart:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, (left, right) = plt.subplots(1, 2, figsize=(12.5, 4.8))
        for label, rates in by_mode.items():
            left.plot(FRACTIONS, rates, marker="o", label=label)
        left.axvline(0.5, color="grey", linestyle="--", linewidth=1)
        left.text(0.53, 0.30, "half a voxel:\nthe tolerance shown\non the dashboard", color="grey")
        left.set_xlabel("error of every camera's ray at the object  (in voxels)")
        left.set_title("How detection fades as calibration gets worse")
        for voxel, rates in by_voxel.items():
            right.plot(METRES, rates, marker="o", label=f"{voxel:g} m voxels")
        right.set_xlabel("error of every camera's ray at the object  (metres)")
        right.set_title("Larger voxels forgive larger errors (2 cameras)")
        for ax in (left, right):
            ax.set_ylabel("share of objects still found")
            ax.set_ylim(0, 1.03)
            ax.grid(alpha=0.3)
            ax.legend(loc="lower left" if ax is left else "upper right")
        fig.suptitle(f"Measured tolerance: {args.trials} random points per dot, one ray per camera "
                     "(the worst case: a single-pixel object)")
        fig.tight_layout()
        Path(args.chart).parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(args.chart, dpi=110)
        print(f"\nchart written to {args.chart}")


if __name__ == "__main__":
    main()
