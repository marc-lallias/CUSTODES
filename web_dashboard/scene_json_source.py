"""JsonSceneSource — load real scene + cameras from the JSON files you provided.

One class per file (as requested). Drop-in replacement for DemoSceneSource.
Frustums now use each camera's own azimuth + elevation for correct orientation
(elevation=30° tilts upward, not parallel to ground or forced to scene center).
Supports per-camera "distance" for frustum length (e.g. 7000m).
Ground clipping: far plane corners never go below z=0.
Per-camera distinct colors with linear hue distribution (very different for 3 cams,
similar hues for 100 cams). Colors are passed in data so deck.gl PathLayer uses them.
Voxels / rays left empty for imported data (you can extend later).

Supports:
- scene.json with center/size/coords (gps origin)
- cameras.json as array OR multiple individual camera_*.json uploads
  (each camera can have optional "distance", "azimuth", "elevation", "fov_degrees", etc.)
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
            # derive rough centre from first camera
            p = self.cameras_list[0].get("gps_camera_position") or self.cameras_list[0].get("camera_position", [47.9, 1.9, 100])
            self.origin = [p[0], p[1], p[2]]
        else:
            self.origin = [47.9, 1.9, 100.0]

        # pre-compute camera gps records for convenience (keep full raw for pose/distance/fov)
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
                "raw": c,  # keep original for azimuth/elevation/distance/fov etc.
            })

    # --- vector helpers (static so file has only one public class) -------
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

    @staticmethod
    def _get_camera_color(idx: int, n: int) -> list[int]:
        """Linear hue distribution: very different colors when n small (e.g. 3 cams),
        gradually similar when n large (e.g. 100 cams)."""
        if n <= 0:
            return [255, 100, 100]
        hue = (idx % n) / float(n)
        # Nice cycling colors using phase-shifted sine
        r = int(255 * (0.5 + 0.5 * math.sin(2 * math.pi * hue)))
        g = int(255 * (0.5 + 0.5 * math.sin(2 * math.pi * hue + 2 * math.pi / 3)))
        b = int(255 * (0.5 + 0.5 * math.sin(2 * math.pi * hue + 4 * math.pi / 3)))
        return [max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))]

    # --- coord conversions (local metres east/north/up <-> gps) ----------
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
        if self.scene_dict.get("center"):
            cx, cy, _ = self.scene_dict["center"]  # local x,y (east?, north?)
            return {
                "longitude": self._local_to_gps(cx, cy, 0)[0],
                "latitude": self._local_to_gps(cx, cy, 0)[1],
            }
        if self._cam_records:
            # avg of cameras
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
        """Per-camera oriented frustums (using azimuth/elevation from JSON),
        per-camera distance (or 5000m default), ground clip (z>=0), and unique colors."""
        if not self._cam_records:
            return []
        paths: list[dict[str, Any]] = []
        n = len(self._cam_records)

        for idx, cam in enumerate(self._cam_records):
            raw = cam.get("raw", {})
            distance = float(raw.get("distance", 5000.0))  # per-camera or default 5km
            # Orientation from camera pose (azimuth heading, elevation tilt)
            az = math.radians(float(raw.get("azimuth", 0.0)))
            el = math.radians(float(raw.get("elevation", 0.0)))
            # forward in local ENU (X=east, Y=north, Z=up)
            fx = math.cos(el) * math.sin(az)
            fy = math.cos(el) * math.cos(az)
            fz = math.sin(el)
            forward = self._norm((fx, fy, fz))
            right = self._norm(self._cross(forward, (0.0, 0.0, 1.0)))
            cam_up = self._norm(self._cross(right, forward))

            apex_local = self._gps_to_local(cam["lat"], cam["lon"], cam["alt"])
            far_center_local = self._add(apex_local, self._scale(forward, distance))

            # FOV and aspect from camera JSON (fallback sensible defaults)
            fov = float(raw.get("fov_degrees", 90.0))
            w = float(raw.get("width", 640))
            h = float(raw.get("height", 480))
            aspect = w / max(h, 1.0)
            half_fov = math.radians(fov / 2.0)
            half_w = distance * math.tan(half_fov)
            half_h = half_w / aspect

            corners_local = [
                self._add(far_center_local, self._add(self._scale(right, half_w), self._scale(cam_up, half_h))),
                self._add(far_center_local, self._add(self._scale(right, half_w), self._scale(cam_up, -half_h))),
                self._add(far_center_local, self._add(self._scale(right, -half_w), self._scale(cam_up, -half_h))),
                self._add(far_center_local, self._add(self._scale(right, -half_w), self._scale(cam_up, half_h))),
            ]

            # Clip far corners to ground (z >= 0) so frustum never goes under surface
            def _clip(p: Vec3) -> Vec3:
                return (p[0], p[1], max(p[2], 0.0))

            apex_w = self._local_to_gps(*apex_local)
            corners_w = [self._local_to_gps(*_clip(c)) for c in corners_local]

            cam_color_rgb = self._get_camera_color(idx, n)
            cam_id = cam["id"]

            # Wireframe edges (keep for clarity)
            edge_color = cam_color_rgb + [200]  # almost opaque edges
            for cw in corners_w:
                paths.append({"camera_id": cam_id, "path": [apex_w, cw], "color": edge_color})
            paths.append({"camera_id": cam_id, "path": corners_w + [corners_w[0]], "color": edge_color})

            # Fill the ENTIRE frustum (4 side triangles + far face) with translucent color
            # Low alpha so overlaps blend naturally and you can still see the scene inside
            fill_color = cam_color_rgb + [45]   # ~0.18 opacity - nice translucent

            # 4 triangular side faces
            side_faces = [
                [apex_w, corners_w[0], corners_w[1]],
                [apex_w, corners_w[1], corners_w[2]],
                [apex_w, corners_w[2], corners_w[3]],
                [apex_w, corners_w[3], corners_w[0]],
            ]
            for tri in side_faces:
                paths.append({
                    "camera_id": cam_id,
                    "polygon": tri,
                    "color": fill_color
                })

            # Far rectangular face
            paths.append({
                "camera_id": cam_id,
                "polygon": corners_w,
                "color": fill_color
            })

        return paths

    def voxels(self) -> list[dict[str, Any]]:
        # For imported real data we leave voxels empty (no voxel data in your JSONs).
        # You can add a voxel generator here later if needed.
        return []

    def rays(self) -> list[dict[str, Any]]:
        # Same — empty for now. Rays can be added if you have ray data in future JSONs.
        return []
