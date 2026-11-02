"""JsonSceneSource — load a real scene + cameras from your JSON files.

Drop-in replacement for DemoSceneSource. Frustums use each camera's own azimuth
and elevation for orientation (elevation=30° tilts upward, it does not lie flat
or get forced to point at the scene centre), honour a per-camera ``distance``
for frustum length (e.g. 7000 m), and each camera gets a distinct colour that
its marker, its frustum and its sidebar row all share.

Supports:
- scene.json with center/size/coords (gps origin)
- cameras.json as an array OR multiple individual camera_*.json uploads
  (each camera may carry "distance", "azimuth", "elevation", "fov_degrees",
  "width", "height")

Geometry lives in one place
---------------------------
``_geometry()`` computes apex + far corners once. ``frustums()`` renders that as
a wireframe (clamped to the ground so it doesn't sink under the surface) and
``frustum_volumes()`` hands the *unclamped* solid to the overlap analysis. They
cannot drift apart, and the overlap code gets the mathematically correct convex
pyramid it needs — see the note on ground clipping in ``frustums()``.

Voxels / rays stay empty for imported data; add generators here if your JSONs
ever carry them.
"""

from __future__ import annotations

import math
from typing import Any

from scene_source import SceneSource, camera_color

Vec3 = tuple[float, float, float]


class JsonSceneSource(SceneSource):
    """SceneSource built from your scene.json + cameras.json (or per-camera files)."""

    DEFAULT_DISTANCE_M = 5000.0

    def __init__(self, scene_dict: dict | None, cameras_list: list[dict]):
        self.scene_dict = scene_dict or {}
        self.cameras_list = cameras_list or []

        # origin: [lat, lon, alt] from coords, or derived from the cameras.
        coords = self.scene_dict.get("coords") or {}
        origin = coords.get("origin") if isinstance(coords, dict) else None
        if origin:
            self.origin = list(origin)  # [lat, lon, alt]
        elif self.cameras_list:
            first = self.cameras_list[0]
            p = first.get("gps_camera_position") or first.get("camera_position") or [47.9, 1.9, 100]
            self.origin = [p[0], p[1], p[2]]
        else:
            self.origin = [47.9, 1.9, 100.0]

        # Per-camera records; keep the raw dict for pose/distance/fov.
        self._cam_records: list[dict[str, Any]] = []
        for c in self.cameras_list:
            pos = c.get("gps_camera_position") or c.get("camera_position")
            if not pos or len(pos) != 3:
                continue
            lat, lon, alt = pos  # json order = lat, lon, alt
            self._cam_records.append(
                {
                    "id": str(c.get("camera_id", len(self._cam_records))),
                    "name": f"Camera {c.get('camera_id', '?')}",
                    "lat": lat,
                    "lon": lon,
                    "alt": alt,
                    "raw": c,
                }
            )

        n = len(self._cam_records)
        for idx, cam in enumerate(self._cam_records):
            cam["color"] = camera_color(idx, n)

        self._geom_cache: list[dict[str, Any]] | None = None

    # --- vector helpers ---------------------------------------------------
    @staticmethod
    def _add(a: Vec3, b: Vec3) -> Vec3:
        return (a[0] + b[0], a[1] + b[1], a[2] + b[2])

    @staticmethod
    def _scale(a: Vec3, s: float) -> Vec3:
        return (a[0] * s, a[1] * s, a[2] * s)

    @staticmethod
    def _cross(a: Vec3, b: Vec3) -> Vec3:
        return (
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        )

    @staticmethod
    def _norm(a: Vec3) -> Vec3:
        length = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2) or 1.0
        return (a[0] / length, a[1] / length, a[2] / length)

    # --- coord conversions (local metres east/north/up <-> gps) ------------
    def _local_to_gps(self, east_m: float, north_m: float, up_m: float = 0.0) -> list[float]:
        lat0, lon0, alt0 = self.origin
        dlat = north_m / 111_320.0
        dlng = east_m / (111_320.0 * math.cos(math.radians(lat0)))
        return [lon0 + dlng, lat0 + dlat, alt0 + up_m]

    def _gps_to_local(self, lat: float, lon: float, alt: float = 0.0) -> Vec3:
        lat0, lon0, alt0 = self.origin
        dn = (lat - lat0) * 111_320.0
        de = (lon - lon0) * (111_320.0 * math.cos(math.radians(lat0)))
        return (de, dn, alt - alt0)

    # --- SceneSource interface --------------------------------------------
    def center(self) -> dict[str, float]:
        if self.scene_dict.get("center"):
            cx, cy, _ = self.scene_dict["center"]  # local x, y
            lng, lat, _ = self._local_to_gps(cx, cy, 0)
            return {"longitude": lng, "latitude": lat}
        if self._cam_records:
            n = len(self._cam_records)
            return {
                "longitude": sum(c["lon"] for c in self._cam_records) / n,
                "latitude": sum(c["lat"] for c in self._cam_records) / n,
            }
        return {"longitude": self.origin[1], "latitude": self.origin[0]}

    def cameras(self) -> list[dict[str, Any]]:
        return [
            {
                "id": c["id"],
                "name": c["name"],
                "position": [c["lon"], c["lat"], c["alt"]],
                "color": c["color"],
            }
            for c in self._cam_records
        ]

    # --- frustum geometry (computed once, used by two renderers) ----------
    def _geometry(self) -> list[dict[str, Any]]:
        """Apex + the four far-plane corners per camera, in world coords.

        Corners come out in cyclic order around the far rectangle, and are NOT
        ground-clipped — ``frustum_volumes`` needs the true convex pyramid.
        """
        if self._geom_cache is not None:
            return self._geom_cache

        out: list[dict[str, Any]] = []
        for cam in self._cam_records:
            raw = cam.get("raw", {})
            distance = float(raw.get("distance", self.DEFAULT_DISTANCE_M))

            # Orientation from the camera pose (azimuth heading, elevation tilt).
            az = math.radians(float(raw.get("azimuth", 0.0)))
            el = math.radians(float(raw.get("elevation", 0.0)))
            # forward in local ENU (X=east, Y=north, Z=up)
            forward = self._norm(
                (math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el))
            )
            # A camera looking straight up or down has no unique "right"; fall
            # back to the azimuth so the frustum keeps a sane roll instead of
            # collapsing on a zero-length cross product.
            if abs(forward[2]) > 0.999_999:
                right = (math.cos(az), -math.sin(az), 0.0)
            else:
                right = self._norm(self._cross(forward, (0.0, 0.0, 1.0)))
            cam_up = self._norm(self._cross(right, forward))

            apex_local = self._gps_to_local(cam["lat"], cam["lon"], cam["alt"])
            far_center = self._add(apex_local, self._scale(forward, distance))

            fov = float(raw.get("fov_degrees", 90.0))
            w = float(raw.get("width", 640))
            h = float(raw.get("height", 480))
            aspect = w / max(h, 1.0)
            half_w = distance * math.tan(math.radians(min(fov, 179.0) / 2.0))
            half_h = half_w / aspect

            corners_local = [
                self._add(far_center, self._add(self._scale(right, half_w), self._scale(cam_up, half_h))),
                self._add(far_center, self._add(self._scale(right, half_w), self._scale(cam_up, -half_h))),
                self._add(far_center, self._add(self._scale(right, -half_w), self._scale(cam_up, -half_h))),
                self._add(far_center, self._add(self._scale(right, -half_w), self._scale(cam_up, half_h))),
            ]

            out.append(
                {
                    "camera_id": cam["id"],
                    "color": cam["color"],
                    "apex_local": apex_local,
                    "corners_local": corners_local,
                    "apex": self._local_to_gps(*apex_local),
                    "corners": [self._local_to_gps(*c) for c in corners_local],
                }
            )

        self._geom_cache = out
        return out

    def frustums(self) -> list[dict[str, Any]]:
        """Per-camera wireframe edges + translucent faces, ground-clamped.

        Note: clamping a corner to z >= 0 bends the far face out of plane, so
        the drawn shape is an approximation once a frustum dips below ground.
        That only affects what you see — the overlap layer works from the
        unclamped solid and cuts it against the ground properly.
        """
        geoms = self._geometry()
        if not geoms:
            return []

        records: list[dict[str, Any]] = []
        for geom in geoms:
            cam_id = geom["camera_id"]
            rgb = geom["color"]

            apex_w = geom["apex"]
            corners_w = [
                self._local_to_gps(c[0], c[1], max(c[2], 0.0)) for c in geom["corners_local"]
            ]

            edge_color = rgb + [200]
            for cw in corners_w:
                records.append({"camera_id": cam_id, "path": [apex_w, cw], "color": edge_color})
            records.append(
                {"camera_id": cam_id, "path": corners_w + [corners_w[0]], "color": edge_color}
            )

            # Translucent hull: 4 side triangles + the far face. Low alpha so
            # overlaps blend and the scene stays readable through them.
            fill_color = rgb + [45]
            for i in range(4):
                records.append(
                    {
                        "camera_id": cam_id,
                        "polygon": [apex_w, corners_w[i], corners_w[(i + 1) % 4]],
                        "color": fill_color,
                    }
                )
            records.append({"camera_id": cam_id, "polygon": corners_w, "color": fill_color})

        return records

    def frustum_volumes(self) -> list[dict[str, Any]]:
        return [
            {
                "camera_id": g["camera_id"],
                "apex": g["apex"],
                "corners": g["corners"],
                "color": g["color"],
            }
            for g in self._geometry()
        ]

    def scene_areas(self) -> list[dict[str, Any]]:
        """The scene's box as a ground footprint — see ``SceneSource``.

        Built from ``center``/``size``, so a scene.json draws the same "this is
        the watched area" outline that a hub scene does.
        """
        if not self.scene_dict:
            return []
        cx, cy, cz = (float(v) for v in self.scene_dict.get("center", [0.0, 0.0, 0.0]))
        raw_size = self.scene_dict.get("size", 400.0)
        sx, sy, sz = (
            (float(raw_size),) * 3
            if isinstance(raw_size, (int, float))
            else tuple(float(v) for v in raw_size)
        )
        corners = [
            (cx - sx / 2, cy - sy / 2),
            (cx + sx / 2, cy - sy / 2),
            (cx + sx / 2, cy + sy / 2),
            (cx - sx / 2, cy + sy / 2),
        ]
        ring = [self._local_to_gps(x, y, 0.0)[:2] for x, y in corners]
        return [
            {
                "scene_id": self.scene_dict.get("scene_id", "scene"),
                "name": self.scene_dict.get("name") or "Scene",
                "polygon": ring + [ring[0]],
                "base": max(cz - sz / 2, 0.0),
                "height": cz + sz / 2,
                "color": [255, 176, 46],
            }
        ]

    def voxels(self) -> list[dict[str, Any]]:
        # No voxel data in the imported JSONs; add a generator here if that
        # changes. The overlap layer is the interesting volumetric view now.
        return []

    def rays(self) -> list[dict[str, Any]]:
        return []
