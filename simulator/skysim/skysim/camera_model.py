"""Ideal pinhole camera, the single source of truth for geometry.

The VTK render camera is configured from these numbers, the truth overlays and
the ground-truth log use the same numbers, and tools/check_accuracy.py checks
that a rendered image agrees with `project()` to a small fraction of a pixel.

Pixel coordinates
-----------------
``project()`` returns continuous (u, v) with (0, 0) at the *top-left corner* of
the top-left pixel, u to the right, v down.  The centre of pixel (i, j) is at
(i + 0.5, j + 0.5).  The principal point is exactly the image centre:
    cx = W / 2,  cy = H / 2               (this "pixel-edge" convention)
    cx = (W - 1) / 2,  cy = (H - 1) / 2   (OpenCV "pixel-centre" convention)
Pixels are square: fx = fy.  No lens distortion.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np


def orientation_from_az_el(basis: np.ndarray, az_deg: float, el_deg: float,
                           roll_deg: float = 0.0):
    """forward / up / right unit vectors in scene ENU.

    basis: rows = camera-local East, North, Up expressed in scene ENU
           (LocalFrame.basis_at(lat, lon) -> accounts for Earth curvature).
    az:    compass bearing, degrees clockwise from North.
    el:    degrees above the camera's local horizon.
    roll:  rotation about the optical axis, positive = camera turned clockwise
           as seen from behind it (the horizon then tilts counter-clockwise
           in the image).  0 = image rows parallel to the local horizon.
    """
    E, N, U = basis
    az, el, roll = math.radians(az_deg), math.radians(el_deg), math.radians(roll_deg)
    f = math.cos(el) * math.sin(az) * E + math.cos(el) * math.cos(az) * N + math.sin(el) * U
    u = -math.sin(el) * math.sin(az) * E - math.sin(el) * math.cos(az) * N + math.cos(el) * U
    r = np.cross(f, u)
    if roll:
        u, r = u * math.cos(roll) + r * math.sin(roll), r * math.cos(roll) - u * math.sin(roll)
    f /= np.linalg.norm(f)
    u /= np.linalg.norm(u)
    r /= np.linalg.norm(r)
    return f, u, r


def focal_from_fov(width: int, height: int, fov_deg: float, axis: str = "horizontal") -> float:
    half = math.tan(math.radians(fov_deg) / 2.0)
    axis = (axis or "horizontal").lower()
    if axis.startswith("h"):
        return (width / 2.0) / half
    if axis.startswith("v"):
        return (height / 2.0) / half
    if axis.startswith("d"):
        return (math.hypot(width, height) / 2.0) / half
    raise ValueError(f"fov_axis must be horizontal|vertical|diagonal, got {axis!r}")


@dataclass
class PinholeCamera:
    position: np.ndarray          # optical centre, scene ENU metres
    forward: np.ndarray           # unit, optical axis
    up: np.ndarray                # unit, image "up" (towards row 0)
    right: np.ndarray             # unit, image "right" (towards column W)
    width: int
    height: int
    f: float                      # focal length in pixels (fx = fy)
    extra: dict = field(default_factory=dict)

    # ---- intrinsics ---------------------------------------------------- #
    @property
    def cx(self) -> float:
        return self.width / 2.0

    @property
    def cy(self) -> float:
        return self.height / 2.0

    @property
    def hfov_deg(self) -> float:
        return math.degrees(2.0 * math.atan((self.width / 2.0) / self.f))

    @property
    def vfov_deg(self) -> float:
        return math.degrees(2.0 * math.atan((self.height / 2.0) / self.f))

    @property
    def dfov_deg(self) -> float:
        return math.degrees(2.0 * math.atan((math.hypot(self.width, self.height) / 2.0) / self.f))

    def K_opencv(self) -> np.ndarray:
        """Intrinsic matrix in OpenCV's pixel-centre convention."""
        return np.array([[self.f, 0.0, self.cx - 0.5],
                         [0.0, self.f, self.cy - 0.5],
                         [0.0, 0.0, 1.0]])

    def R_world_to_cv(self) -> np.ndarray:
        """Rotation scene-ENU -> OpenCV camera frame (x right, y down, z forward)."""
        return np.stack([self.right, -self.up, self.forward])

    # ---- geometry ------------------------------------------------------ #
    def to_camera(self, pts) -> np.ndarray:
        """Scene points (N,3) -> camera coords (x right, y up, z forward)."""
        d = np.asarray(pts, dtype=np.float64) - self.position
        return np.stack([d @ self.right, d @ self.up, d @ self.forward], axis=-1)

    def project(self, pts):
        """Scene points -> (u, v, depth).  depth <= 0 means behind the camera."""
        c = self.to_camera(pts)
        z = c[..., 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            u = self.cx + self.f * c[..., 0] / z
            v = self.cy - self.f * c[..., 1] / z
        return u, v, z

    def in_image(self, u, v, z, margin: float = 0.0):
        return (z > 0) & (u >= -margin) & (u <= self.width + margin) & \
               (v >= -margin) & (v <= self.height + margin)

    def pixel_ray(self, u, v) -> np.ndarray:
        """Unit direction in scene ENU for continuous pixel (u, v)."""
        x = (np.asarray(u, dtype=np.float64) - self.cx) / self.f
        y = -(np.asarray(v, dtype=np.float64) - self.cy) / self.f
        d = (x[..., None] * self.right + y[..., None] * self.up + self.forward)
        return d / np.linalg.norm(d, axis=-1, keepdims=True)

    def frustum_corners(self, distance: float) -> np.ndarray:
        """4 far corners (TL, TR, BR, BL) at `distance` metres along the optical axis."""
        w2 = (self.width / 2.0) / self.f * distance
        h2 = (self.height / 2.0) / self.f * distance
        c = self.position + self.forward * distance
        return np.array([c - self.right * w2 + self.up * h2,
                         c + self.right * w2 + self.up * h2,
                         c + self.right * w2 - self.up * h2,
                         c - self.right * w2 - self.up * h2])

    def apparent_diameter_px(self, size_m, depth):
        with np.errstate(divide="ignore", invalid="ignore"):
            return self.f * np.asarray(size_m) / np.asarray(depth)
