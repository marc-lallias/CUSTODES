"""JsonSceneSource — load real scene + cameras from the JSON files you provided.

One class per file (as requested). Drop-in replacement for DemoSceneSource.
Frustums are generated using the camera's actual azimuth + elevation (so elevation=30° now tilts upward correctly).
Default distance = 5 km.
"""

from __future__ import annotations

import math
from typing import Any

from scene_source import SceneSource

Vec3 = tuple[float, float, float]


class JsonSceneSource(SceneSource):
    """SceneSource built from your scene.json + cameras.json (or per-camera files)."""

    def __init__(self, scene_dict: dict | None, cameras_list: list[dict]):
        self.scene_dict = scene_dict or {}
        self.cameras_list = cameras_list or []

        # origin: [lat, lon, alt] from coords or derived from cameras
        if self.scene_dict.get("coords", {}).get("origin"):
            self.origin = self.scene_dict["coords"]["origin"]  # [lat, lon, alt]
        elif self.cameras_list:
            p = self.cameras_list[0].get("gps_camera_position") or self.cameras_list[0].get("camera_position", [47.9, 1.9, 100])
            self.origin = [p[0], p[1], p[2]]
        else:
            self.origin = [47.9, 1.9, 100.0]

        # pre-compute camera gps records
        self._cam_records: list[dict[str, Any]] = []
        for c in self.cameras_list:
            pos = c.get("gps_camera_position") or c.get("camera_position")
            if not pos or len(pos) != 3:
                continue
            lat, lon, alt = pos  # json order = lat, lon, alt
            self._cam_records.append({
                "id": str(c.get("camera_id", len(self._cam_records))),
                "name": f"Camera {c.get('camera_id', '?')}",
                "lat": lat,
                "lon": lon,
                "alt": alt,
                "azimuth": c.get("azimuth", 0.0),
                "elevation": c.get("elevation", 30.0),
                "raw": c,
            })

    # --- vector helpers (static) -------
    @staticmethod
    def _sub(a: Vec3, b: Vec3) -> Vec3:
        return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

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

    # --- coord conversions -------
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

    # --- SceneSource interface -------------------------------------------
    def center(self) -> dict[str, float]:
        if self._cam_records:
            n = len(self._cam_records)
            avg_lat = sum(c["lat"] for c in self._cam_records) / n
            avg_lon = sum(c["lon"] for c in self._cam_records) / n
            return {"longitude": avg_lon, "latitude": avg_lat}
        return {"longitude": self.origin[1], "latitude": self.origin[0]}

    def cameras(self) -> list[dict[str, Any]]:
        return [
            {"id": c["id"], "name": c["name"], "position": [c["lon"], c["lat"], c["alt"]]}
            for c in self._cam_records
        ]

    def frustums(self) -> list[dict[str, Any]]:
        """Fixed: uses camera azimuth + elevation to compute forward vector (tilts upward for elevation=30°). Default 5 km."""
        if not self._cam_records:
            return []
        paths: list[dict[str, Any]] = []
        distance = 5000.0  # 5 km default

        for cam in self._cam_records:
            # Compute forward from azimuth (heading) + elevation (tilt up)
            az = math.radians(cam["azimuth"])
            el = math.radians(cam["elevation"])
            forward = (
                math.cos(el) * math.sin(az),   # east
                math.cos(el) * math.cos(az),   # north
                math.sin(el)                   # up
            )
            forward = self._norm(forward)

            right = self._norm(self._cross(forward, (0.0, 0.0, 1.0)))
            cam_up = self._norm(self._cross(right, forward))

            apex_local = self._gps_to_local(cam["lat"], cam["lon"], cam["alt"])
            far_center = self._add(apex_local, self._scale(forward, distance))

            fov_rad = math.radians(90.0) * 0.5   # use your fov from JSON if you add it
            hw = distance * math.tan(fov_rad)
            hh = hw * 0.75  # approximate aspect

            corners_local = [
                self._add(far_center, self._add(self._scale(right, hw), self._scale(cam_up, hh))),
                self._add(far_center, self._add(self._scale(right, hw), self._scale(cam_up, -hh))),
                self._add(far_center, self._add(self._scale(right, -hw), self._scale(cam_up, -hh))),
                self._add(far_center, self._add(self._scale(right, -hw), self._scale(cam_up, hh))),
            ]

            apex_w = self._local_to_gps(*apex_local)
            corners_w = [self._local_to_gps(*c) for c in corners_local]

            cam_id = cam["id"]
            for cw in corners_w:
                paths.append({"camera_id": cam_id, "path": [apex_w, cw]})
            paths.append({"camera_id": cam_id, "path": corners_w + [corners_w[0]]})

        return paths

    def voxels(self) -> list[dict[str, Any]]:
        return []

    def rays(self) -> list[dict[str, Any]]:
        return []