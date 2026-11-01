"""Which cameras can see a point?

An object can only be found where at least `hit_threshold` cameras have it in
view at once: in front of the lens, inside the picture, and not further away
than the rays go. This is that test. It is used three times:

  * min_agreement    a camera that has a voxel in view and sees nothing there
                     votes against it (detect.py)
  * the log          "at least 2 cameras can see 61% of the watched box"
  * the debug viewer its `coverage` layer draws the overlap

It takes the plain dicts of Detector.info()["cameras"], so the viewer can run
it from a snapshot file with no detector around.
"""
from __future__ import annotations

import math

import numpy as np


def count_cameras(points, cameras, min_range_m: float = 0.0) -> np.ndarray:
    """(n,) how many of `cameras` have each of the (n, 3) points in view."""
    points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    seen = np.zeros(len(points), dtype=np.int64)
    for cam in cameras:
        offset = points - np.asarray(cam["position"], dtype=np.float64)
        depth = offset @ np.asarray(cam["forward"], dtype=np.float64)
        half_w = math.tan(math.radians(cam["fov_deg"]) / 2.0)
        half_h = half_w * float(cam.get("aspect") or 9.0 / 16.0)
        distance = np.linalg.norm(offset, axis=1)
        limit = cam.get("ray_limit_m") or math.inf
        seen += ((depth > 0.0)
                 & (np.abs(offset @ np.asarray(cam["right"], dtype=np.float64)) <= depth * half_w)
                 & (np.abs(offset @ np.asarray(cam["up"], dtype=np.float64)) <= depth * half_h)
                 & (distance >= min_range_m) & (distance <= limit))
    return seen


def box_coverage(lo, hi, cameras, min_range_m: float = 0.0, samples: int = 20000) -> dict:
    """{"1": share, "2": share, ...}: the share of the box (0..1) in view of at least k cameras."""
    points = np.random.default_rng(0).uniform(lo, hi, size=(samples, 3))
    seen = count_cameras(points, cameras, min_range_m)
    return {str(k): round(float((seen >= k).mean()), 4) for k in range(1, len(cameras) + 1)}
