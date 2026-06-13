"""
camera.py
---------
The Camera class: one camera's pose (position + yaw/pitch/roll) and intrinsics
(horizontal FOV). Positions are stored internally in local WORLD metres; the
Camera is told how to interpret raw input via a CoordinateSystem handed down
from the Scene when it is added.

A Camera knows how to:
  * build its rotation matrix R (world <- camera)
  * report its forward / up / right axes in world space
  * project a world point to pixel coordinates
  * render a synthetic frame of a single bright dot (for scene simulation)
  * serialise to / from the metadata dict format
"""

from __future__ import annotations
from dataclasses import dataclass, field
import math
import numpy as np

from geometry import rotation_matrix_yaw_pitch_roll
from coordinates import CoordinateSystem


@dataclass
class Camera:
    camera_id: int
    position: np.ndarray            # local WORLD metres [x, y, z]
    yaw: float = 0.0                # degrees, around Z (azimuth)
    pitch: float = 0.0              # degrees, around X
    roll: float = 0.0               # degrees, around Y
    fov_degrees: float = 90.0       # HORIZONTAL field of view
    width: int = 640
    height: int = 480
    # the geodetic position is kept around when the camera was created from GPS
    gps_position: np.ndarray | None = None

    # ----------------------------------------------------------------- #
    #  Construction helpers
    # ----------------------------------------------------------------- #
    @classmethod
    def from_raw(cls, camera_id, raw_position, coords: CoordinateSystem,
                 yaw=0.0, pitch=0.0, roll=0.0, fov_degrees=90.0,
                 width=640, height=480) -> "Camera":
        """
        Build a Camera from a raw position interpreted through `coords`.
        raw_position is [x,y,z] (mock) or [lat,lon,alt] (gps).
        """
        world = coords.to_world(raw_position)
        gps = np.asarray(raw_position, dtype=np.float64) if coords.is_gps else None
        return cls(camera_id=camera_id, position=world,
                   yaw=yaw, pitch=pitch, roll=roll, fov_degrees=fov_degrees,
                   width=width, height=height, gps_position=gps)

    @classmethod
    def from_metadata(cls, entry: dict, coords: CoordinateSystem) -> "Camera":
        """Rebuild a Camera from one metadata.json-style entry."""
        raw = entry.get("gps_camera_position", entry.get("camera_position"))
        return cls.from_raw(
            camera_id=entry.get("camera_id", entry.get("camera_index", 0)),
            raw_position=raw,
            coords=coords,
            yaw=entry.get("yaw", 0.0),
            pitch=entry.get("pitch", 0.0),
            roll=entry.get("roll", 0.0),
            fov_degrees=entry.get("fov_degrees", 90.0),
            width=entry.get("width", 640),
            height=entry.get("height", 480),
        )

    def __post_init__(self):
        self.position = np.asarray(self.position, dtype=np.float32)

    # ----------------------------------------------------------------- #
    #  Pose / geometry
    # ----------------------------------------------------------------- #
    @property
    def R(self) -> np.ndarray:
        """Rotation matrix world <- camera (columns are camera axes in world)."""
        return rotation_matrix_yaw_pitch_roll(self.yaw, self.pitch, self.roll)

    @property
    def focal(self) -> float:
        """Focal length in pixels from horizontal FOV and image width."""
        return (self.width * 0.5) / math.tan(math.radians(self.fov_degrees) * 0.5)

    @property
    def forward(self) -> np.ndarray:
        """
        Viewing direction in world space. The synthetic-scene projection model
        treats the camera as looking along its local -Z, so forward = R @ -Z.
        """
        return self.R @ np.array([0.0, 0.0, -1.0], dtype=np.float32)

    @property
    def up(self) -> np.ndarray:
        return self.R @ np.array([0.0, 1.0, 0.0], dtype=np.float32)

    @property
    def right(self) -> np.ndarray:
        return self.R @ np.array([1.0, 0.0, 0.0], dtype=np.float32)

    def look_at_point(self, distance: float = 1.0) -> np.ndarray:
        """A world point `distance` metres along the viewing direction."""
        return self.position + self.forward * distance

    def aim_ground_relative(self) -> dict:
        """
        Describe where the camera points relative to the GROUND and NORTH,
        independent of any cube. World is Z-up, +Y = North, +X = East.

        Returns:
          azimuth_deg  : compass bearing of the aim, 0=North, 90=East,
                         180=South, 270=West (clockwise from north, [0,360))
          elevation_deg: angle above the horizon, +90 = straight up,
                         0 = level, -90 = straight down
          forward      : the unit forward vector (world)
          ground_dir   : forward projected onto the ground plane (unit, or
                         None if aiming exactly straight up/down)
        """
        f = self.forward / np.linalg.norm(self.forward)
        # elevation: angle of f above the XY (ground) plane
        elevation = math.degrees(math.asin(np.clip(f[2], -1.0, 1.0)))
        # azimuth: bearing of the horizontal component, clockwise from +Y(North)
        horiz = np.array([f[0], f[1]], dtype=np.float64)
        n = np.linalg.norm(horiz)
        if n < 1e-9:                       # pointing straight up or down
            azimuth = 0.0
            ground_dir = None
        else:
            azimuth = math.degrees(math.atan2(f[0], f[1])) % 360.0  # atan2(E,N)
            ground_dir = np.array([f[0], f[1], 0.0]) / n
        return {"azimuth_deg": azimuth, "elevation_deg": elevation,
                "forward": f, "ground_dir": ground_dir}

    def project(self, world_point) -> tuple | None:
        """
        Project a world point to (u, v) pixel coords, or None if behind camera
        / outside the image. Mirrors the synthetic-scene projection exactly.
        """
        v_cam = self.R.T @ (np.asarray(world_point, dtype=np.float32) - self.position)
        if v_cam[2] >= -1e-3:                       # behind the camera
            return None
        u = self.focal * v_cam[0] / (-v_cam[2]) + 0.5 * self.width
        v = -self.focal * v_cam[1] / (-v_cam[2]) + 0.5 * self.height
        ui, vi = int(round(u)), int(round(v))
        if 0 <= ui < self.width and 0 <= vi < self.height:
            return ui, vi
        return None

    def render_dot(self, world_point, add_noise: bool = True):
        """
        Render a single frame: black image with a bright dot where world_point
        projects (if visible), plus optional sensor noise. Returns HxWx3 uint8.
        Requires OpenCV; imported lazily so the rest of the lib has no hard dep.
        """
        import cv2
        img = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        px = self.project(world_point)
        if px is not None:
            cv2.circle(img, px, 6, (255, 255, 255), -1)
        if add_noise:
            noise = np.random.randint(0, 3, img.shape, dtype=np.uint8)
            img = cv2.add(img, noise)
        return img

    # ----------------------------------------------------------------- #
    #  Serialisation
    # ----------------------------------------------------------------- #
    def to_dict(self, coords: CoordinateSystem) -> dict:
        """Emit the metadata dict in the requested coordinate representation."""
        pos = (self.gps_position.tolist() if (coords.is_gps and self.gps_position is not None)
               else coords.from_world(self.position).tolist())
        return {
            "camera_id": self.camera_id,
            "gps_camera_position": pos,
            "yaw": self.yaw,
            "pitch": self.pitch,
            "roll": self.roll,
            "fov_degrees": self.fov_degrees,
        }

    def __repr__(self) -> str:
        x, y, z = self.position
        return (f"Camera(id={self.camera_id}, pos=({x:.1f},{y:.1f},{z:.1f}), "
                f"yaw={self.yaw:.1f}, pitch={self.pitch:.1f}, roll={self.roll:.1f}, "
                f"fov={self.fov_degrees:.0f})")
