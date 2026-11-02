"""Where the geometry comes from.

``SceneSource`` is the boundary between *your* world (scene.py, camera.py,
geometry.py, coordinates.py) and the dashboard. It answers, in plain
longitude/latitude/altitude terms:

    - where are the cameras?
    - what frustum wireframes should be drawn?
    - what voxels are occupied?
    - what rays exist?

``DemoSceneSource`` is a self-contained implementation that fabricates a
plausible scene so the dashboard runs with no external dependencies.

INTEGRATION POINT
-----------------
To use your real data, write a ``ProjectSceneSource(SceneSource)`` that pulls
from your ``scene.py`` / ``camera.py`` and converts to the same lng/lat/alt
record shapes documented on each method below. Then swap it in app.py:

    from project_scene_source import ProjectSceneSource
    scene = ProjectSceneSource(...)

Nothing else in the dashboard needs to change.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any

Vec3 = tuple[float, float, float]


# --- small 3D vector helpers (kept local; no external deps) ---------------
def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a: Vec3) -> Vec3:
    length = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2) or 1.0
    return (a[0] / length, a[1] / length, a[2] / length)


def camera_color(idx: int, n: int) -> list[int]:
    """A distinct colour per camera, spread evenly around the hue circle.

    Few cameras get wildly different colours; a hundred cameras get a smooth
    gradient. Shared by every SceneSource so a camera's marker, its frustum and
    its row in the sidebar always agree.
    """
    if n <= 0:
        return [255, 100, 100]
    hue = (idx % n) / float(n)
    two_pi = 2 * math.pi
    rgb = [
        int(255 * (0.5 + 0.5 * math.sin(two_pi * hue + phase)))
        for phase in (0.0, two_pi / 3, 4 * math.pi / 3)
    ]
    return [max(0, min(255, c)) for c in rgb]


class SceneSource(ABC):
    """Read-only view of a scene in geographic coordinates."""

    @abstractmethod
    def center(self) -> dict[str, float]:
        """Map centre as ``{"longitude": ..., "latitude": ...}``."""

    @abstractmethod
    def cameras(self) -> list[dict[str, Any]]:
        """One record per camera: ``{"id", "name", "position": [lng, lat, alt]}``.

        The ``id``/``name`` are reused later by the video-preview panel.
        """

    @abstractmethod
    def frustums(self) -> list[dict[str, Any]]:
        """Frustum wireframe segments: ``{"camera_id", "path": [[lng,lat,alt], ...]}``.

        Each record is one polyline; a frustum is several records (its edges).
        """

    @abstractmethod
    def voxels(self) -> list[dict[str, Any]]:
        """Voxel columns: ``{"position": [lng, lat], "elevation": m, "color": [r,g,b,a]}``."""

    @abstractmethod
    def rays(self) -> list[dict[str, Any]]:
        """Rays: ``{"from": [lng,lat,alt], "to": [lng,lat,alt], "color": [r,g,b,a]}``."""

    # -- optional ---------------------------------------------------------
    def scene_areas(self) -> list[dict[str, Any]]:
        """The watched area itself, one record per scene::

            {"scene_id": str,
             "name":     str,
             "polygon":  [[lng, lat], ...],   # closed ring, ground footprint
             "height":   float,               # top of the watched box, metres
             "base":     float,               # its floor, metres
             "color":    [r, g, b]}

        This is what tells a viewer *where the system is looking* before a
        single camera is drawn. Returning ``[]`` (the default) simply means the
        source has no defined area and the layer draws nothing.
        """
        return []

    def frustum_volumes(self) -> list[dict[str, Any]]:
        """Solid frustums, used by the overlap layer (frustum_overlap.py).

        One record per camera::

            {"camera_id": str,
             "apex":    [lng, lat, alt],
             "corners": [[lng, lat, alt] x 4]}   # cyclic order, far face

        Two rules matter:

        * ``corners`` must go **around** the far rectangle (not diagonally),
          otherwise the side planes come out inside-out.
        * Do **not** clip the corners to the ground here. Clamping a corner's
          altitude bends the far face out of plane and the solid stops being
          convex, which breaks the half-space test. ``FrustumOverlap`` applies
          its own ``z_min`` cut, which is the correct way to do it.

        Not abstract: returning ``[]`` (the default) simply means this source
        does not support the overlap layer, and every other layer still works.
        """
        return []


class DemoSceneSource(SceneSource):
    """A fabricated but realistic scene: cameras on a ring looking inward at a
    small voxel grid, with frustums and sample rays. Pure geometry, no I/O.
    """

    def __init__(self, longitude: float = -122.4194, latitude: float = 37.7749):
        self._lng = longitude
        self._lat = latitude
        self._cam_radius_m = 130.0
        self._cam_height_m = 32.0
        self._n_cameras = 4
        self._cameras = self._make_cameras()

    # -- coordinate conversion: local metres (east, north, up) -> [lng, lat, alt]
    def _to_lnglat(self, east_m: float, north_m: float, up_m: float = 0.0) -> list[float]:
        dlat = north_m / 111_320.0
        dlng = east_m / (111_320.0 * math.cos(math.radians(self._lat)))
        return [self._lng + dlng, self._lat + dlat, up_m]

    def center(self) -> dict[str, float]:
        return {"longitude": self._lng, "latitude": self._lat}

    # -- cameras ----------------------------------------------------------
    def _make_cameras(self) -> list[dict[str, Any]]:
        cams = []
        for i in range(self._n_cameras):
            angle = 2 * math.pi * i / self._n_cameras + math.pi / 4
            east = self._cam_radius_m * math.cos(angle)
            north = self._cam_radius_m * math.sin(angle)
            cams.append(
                {
                    "id": f"cam_{i + 1}",
                    "name": f"Camera {i + 1}",
                    "local": (east, north, self._cam_height_m),
                    "position": self._to_lnglat(east, north, self._cam_height_m),
                    "color": camera_color(i, self._n_cameras),
                }
            )
        return cams

    def cameras(self) -> list[dict[str, Any]]:
        return [
            {"id": c["id"], "name": c["name"], "position": c["position"], "color": c["color"]}
            for c in self._cameras
        ]

    # -- frustums ---------------------------------------------------------
    def _geometry(self) -> list[dict[str, Any]]:
        """Apex + far corners per camera, in world coords. One source of truth
        for both the wireframe (``frustums``) and the solid
        (``frustum_volumes``), so the two can never drift apart."""
        look_at: Vec3 = (0.0, 0.0, 6.0)   # near the ground at scene centre
        # The apex sits ~133 m from look_at, so the far plane has to be past
        # that for the frustums to actually cross each other over the voxel
        # grid. At 70 m they stopped half way and the overlap layer had nothing
        # to find — the cameras never saw the thing they were pointed at.
        far = 165.0                        # metres from apex to far plane
        half_w, half_h = 26.0, 18.0        # far-plane half extents (metres)

        out: list[dict[str, Any]] = []
        for cam in self._cameras:
            apex: Vec3 = cam["local"]
            forward = _norm(_sub(look_at, apex))
            right = _norm(_cross(forward, (0.0, 0.0, 1.0)))
            cam_up = _norm(_cross(right, forward))
            far_center = _add(apex, _scale(forward, far))

            corners = [
                _add(far_center, _add(_scale(right, half_w), _scale(cam_up, half_h))),
                _add(far_center, _add(_scale(right, half_w), _scale(cam_up, -half_h))),
                _add(far_center, _add(_scale(right, -half_w), _scale(cam_up, -half_h))),
                _add(far_center, _add(_scale(right, -half_w), _scale(cam_up, half_h))),
            ]
            out.append(
                {
                    "camera_id": cam["id"],
                    "apex": self._to_lnglat(*apex),
                    "corners": [self._to_lnglat(*c) for c in corners],
                    "color": cam["color"],
                }
            )
        return out

    def frustums(self) -> list[dict[str, Any]]:
        paths: list[dict[str, Any]] = []
        for geom in self._geometry():
            apex_w = geom["apex"]
            corners_w = geom["corners"]
            edge_color = geom["color"] + [200]
            # Four edges from apex to each far corner ...
            for corner_w in corners_w:
                paths.append(
                    {"camera_id": geom["camera_id"], "path": [apex_w, corner_w], "color": edge_color}
                )
            # ... plus the far rectangle.
            paths.append(
                {
                    "camera_id": geom["camera_id"],
                    "path": corners_w + [corners_w[0]],
                    "color": edge_color,
                }
            )
        return paths

    def frustum_volumes(self) -> list[dict[str, Any]]:
        return self._geometry()

    # -- voxels -----------------------------------------------------------
    def voxels(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        n = 4
        spacing = 16.0
        base = -(n - 1) / 2 * spacing
        for ix in range(n):
            for iy in range(n):
                east = base + ix * spacing
                north = base + iy * spacing
                height = max(6.0, 12.0 + 10.0 * math.sin(ix * 0.9) * math.cos(iy * 0.9))
                lng, lat, _ = self._to_lnglat(east, north, 0.0)
                t = (height - 6.0) / 24.0  # 0..1, drives a teal gradient
                color = [40 + int(60 * t), 150 + int(80 * t), 180 + int(50 * t), 205]
                out.append(
                    {"position": [lng, lat], "elevation": float(height), "color": color}
                )
        return out

    # -- rays -------------------------------------------------------------
    def rays(self) -> list[dict[str, Any]]:
        sampled_voxels = self.voxels()[::3]  # every third voxel keeps it readable
        out: list[dict[str, Any]] = []
        for cam in self._cameras:
            apex_w = cam["position"]
            for vox in sampled_voxels:
                target = [vox["position"][0], vox["position"][1], vox["elevation"]]
                out.append({"from": apex_w, "to": target, "color": [120, 220, 160, 160]})
        return out
