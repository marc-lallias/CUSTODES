"""
camera.py
---------
The Camera class: one camera's pose (position + yaw/pitch/roll) and intrinsics
(horizontal FOV). Positions are stored internally in local WORLD metres.
"""

from __future__ import annotations
from dataclasses import dataclass
import json
import math
import numpy as np

from src.geometry import rotation_matrix_yaw_pitch_roll
from src.coordinates import CoordinateSystem


@dataclass
class Camera:
    camera_id: int
    position: np.ndarray          # local WORLD metres [x, y, z]
    yaw: float = 0.0              # degrees, around Z
    pitch: float = 0.0            # degrees, around X
    roll: float = 0.0             # degrees, around Y
    fov_degrees: float = 90.0     # HORIZONTAL field of view
    width: int = 640
    height: int = 480
    gps_position: np.ndarray | None = None

    # ----------------------------------------------------------------- #
    # Construction helpers
    # ----------------------------------------------------------------- #

    @classmethod
    def from_raw(cls, camera_id, raw_position, coords: CoordinateSystem,
                 yaw: float = 0.0, pitch: float = 0.0, roll: float = 0.0,
                 fov_degrees: float = 90.0, width: int = 640, height: int = 480) -> "Camera":
        world = coords.to_world(raw_position)
        gps = np.asarray(raw_position, dtype=np.float64) if coords.is_gps else None
        return cls(
            camera_id=camera_id, position=world,
            yaw=yaw, pitch=pitch, roll=roll,
            fov_degrees=fov_degrees, width=width, height=height,
            gps_position=gps
        )

    @classmethod
    def from_metadata(cls, entry: dict, coords: CoordinateSystem) -> "Camera":
        """
        Rebuild a Camera from one metadata.json-style entry.
        Accepts EITHER a compass `azimuth` OR an engine `yaw`.
        Accepts EITHER `elevation` OR `pitch`.
        """
        raw = entry.get("gps_camera_position", entry.get("camera_position"))

        if "azimuth" in entry:
            yaw = cls.azimuth_to_yaw(entry["azimuth"])
        else:
            yaw = entry.get("yaw", 0.0)

        if "elevation" in entry:
            pitch = cls.elevation_to_pitch(entry["elevation"])
        else:
            pitch = entry.get("pitch", 0.0)

        return cls.from_raw(
            camera_id=entry.get("camera_id", entry.get("camera_index", 0)),
            raw_position=raw,
            coords=coords,
            yaw=yaw,
            pitch=pitch,
            roll=entry.get("roll", 0.0),
            fov_degrees=entry.get("fov_degrees", 90.0),
            width=entry.get("width", 640),
            height=entry.get("height", 480),
        )

    @classmethod
    def from_look_at(cls, camera_id, position, look_at, coords: CoordinateSystem,
                     roll: float = 0.0, fov_degrees: float = 90.0,
                     width: int = 640, height: int = 480) -> "Camera":
        """
        Create a camera looking from `position` toward `look_at` point.
        Yaw and pitch are automatically computed (roll defaults to 0).
        """
        world_pos = np.asarray(coords.to_world(position), dtype=float)
        world_target = np.asarray(coords.to_world(look_at), dtype=float)

        direction = world_target - world_pos
        direction = direction / np.linalg.norm(direction)

        # Yaw around Z (0 = North/+Y, positive = East/+X)
        yaw = math.degrees(math.atan2(direction[0], direction[1])) % 360.0

        # Pitch from horizontal in Z-up world (-Z forward camera)
        horizontal_dist = math.sqrt(direction[0]**2 + direction[1]**2)
        pitch = math.degrees(math.atan2(direction[2], horizontal_dist))

        return cls.from_raw(
            camera_id=camera_id,
            raw_position=position,
            coords=coords,
            yaw=yaw,
            pitch=pitch,
            roll=roll,
            fov_degrees=fov_degrees,
            width=width,
            height=height
        )

    # ----------------------------------------------------------------- #
    # Azimuth / Elevation <-> Yaw / Pitch conversions
    # ----------------------------------------------------------------- #

    @staticmethod
    def azimuth_to_yaw(azimuth_deg: float) -> float:
        return (-float(azimuth_deg)) % 360.0

    @staticmethod
    def yaw_to_azimuth(yaw_deg: float) -> float:
        return (-float(yaw_deg)) % 360.0

    # Note: elevation_to_pitch and pitch_to_elevation are defined below as needed
    # by from_metadata. If you want them removed later, we can adjust.

    @staticmethod
    def elevation_to_pitch(elevation_deg: float) -> float:
        """Convert real-world elevation to internal pitch."""
        return float(elevation_deg) + 90.0

    @staticmethod
    def pitch_to_elevation(pitch_deg: float) -> float:
        """Convert internal pitch to real-world elevation."""
        return float(pitch_deg) - 90.0

    @property
    def azimuth(self) -> float:
        return self.yaw_to_azimuth(self.yaw)

    @property
    def elevation(self) -> float:
        return self.pitch_to_elevation(self.pitch)

    def __post_init__(self):
        self.position = np.asarray(self.position, dtype=np.float32)

    # ----------------------------------------------------------------- #
    # Pose / geometry
    # ----------------------------------------------------------------- #

    @property
    def R(self) -> np.ndarray:
        return rotation_matrix_yaw_pitch_roll(self.yaw, self.pitch, self.roll)

    @property
    def focal(self) -> float:
        return (self.width * 0.5) / math.tan(math.radians(self.fov_degrees) * 0.5)

    @property
    def forward(self) -> np.ndarray:
        return self.R @ np.array([0.0, 0.0, -1.0], dtype=np.float32)

    @property
    def up(self) -> np.ndarray:
        return self.R @ np.array([0.0, 1.0, 0.0], dtype=np.float32)

    @property
    def right(self) -> np.ndarray:
        return self.R @ np.array([1.0, 0.0, 0.0], dtype=np.float32)

    def look_at_point(self, distance: float = 1.0) -> np.ndarray:
        return self.position + self.forward * distance

    # ----------------------------------------------------------------- #
    # Pixel <-> world
    # ----------------------------------------------------------------- #

    def pixel_to_ray(self, u, v):
        cx, cy = self.width * 0.5, self.height * 0.5
        d_cam = np.array([(u - cx) / self.focal,
                          -(v - cy) / self.focal,
                          -1.0], dtype=np.float64)
        d_world = self.R @ d_cam
        return np.asarray(self.position, float), d_world / np.linalg.norm(d_world)

    def pixel_to_altitude(self, u, v, world_z):
        o, d = self.pixel_to_ray(u, v)
        if abs(d[2]) < 1e-12:
            return None
        t = (world_z - o[2]) / d[2]
        if t < 0:
            return None
        return o + d * t

    def pixel_cone(self, u, v, length: float = 1000.0):
        apex = np.asarray(self.position, float)
        corners = []
        for du, dv in [(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)]:
            _, d = self.pixel_to_ray(u + du, v + dv)
            corners.append(apex + d * length)
        return apex, np.array(corners)

    def project(self, world_point) -> tuple | None:
        v_cam = self.R.T @ (np.asarray(world_point, dtype=np.float32) - self.position)
        if v_cam[2] >= -1e-3:
            return None
        u = self.focal * v_cam[0] / (-v_cam[2]) + 0.5 * self.width
        v = -self.focal * v_cam[1] / (-v_cam[2]) + 0.5 * self.height
        ui, vi = int(round(u)), int(round(v))
        if 0 <= ui < self.width and 0 <= vi < self.height:
            return ui, vi
        return None

    # ----------------------------------------------------------------- #
    # Serialisation
    # ----------------------------------------------------------------- #

    def to_dict(self, coords: CoordinateSystem) -> dict:
        raw_pos = (self.gps_position.tolist()
                   if (coords.is_gps and self.gps_position is not None)
                   else coords.from_world(self.position).tolist())
        return {
            "camera_id": self.camera_id,
            "camera_position": raw_pos,
            "gps_camera_position": raw_pos,
            "azimuth": self.azimuth,
            "elevation": self.elevation,
            "yaw": self.yaw,
            "pitch": self.pitch,
            "roll": self.roll,
            "fov_degrees": self.fov_degrees,
            "width": self.width,
            "height": self.height,
        }

    def save_to_file(self, path: str, coords: CoordinateSystem) -> None:
        """Save this camera to a JSON file as metadata-compatible dict."""
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(coords), f, indent=2)

    @classmethod
    def load_from_file(cls, path: str, coords: CoordinateSystem) -> "Camera":
        """Load one camera from a JSON file produced by save_to_file."""
        with open(path, "r", encoding="utf-8") as f:
            entry = json.load(f)
        return cls.from_metadata(entry, coords)

    def __repr__(self) -> str:
        x, y, z = self.position
        return (f"Camera(id={self.camera_id}, pos=({x:.1f},{y:.1f},{z:.1f}), "
                f"az={self.azimuth:.1f}, el={self.elevation:.1f}, "
                f"fov={self.fov_degrees:.0f})")