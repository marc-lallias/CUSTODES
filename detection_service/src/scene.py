"""
scene.py
--------
The Scene class. A Scene is a CUBE volume of the world (the voxel region we
care about), defined by a center and a size in metres, anchored at a GPS
origin. Cameras are "popped" into the scene; the scene owns the
CoordinateSystem so every camera shares one consistent world frame.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import os
import json
import math
import numpy as np

from src.coordinates import CoordinateSystem
from src.camera import Camera


@dataclass
class Scene:
    coords: CoordinateSystem
    center: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))
    size: float = 4000.0  # cube edge length (metres)
    cameras: list = field(default_factory=list)

    # ----------------------------------------------------------------- #
    # Construction
    # ----------------------------------------------------------------- #
    def __post_init__(self):
        self.center = np.asarray(self.center, dtype=np.float32)

    @classmethod
    def from_gps_origin(cls, lat0, lon0, alt0, size=4000.0,
                        center_offset=(0.0, 0.0, 0.0)) -> "Scene":
        """
        Create a GPS-anchored scene. The ENU origin is (lat0, lon0, alt0);
        the cube center sits at ``center_offset`` metres from that origin.
        """
        coords = CoordinateSystem(origin=(lat0, lon0, alt0))
        return cls(coords=coords,
                   center=np.asarray(center_offset, np.float32),
                   size=size)

    # ----------------------------------------------------------------- #
    # Cube geometry
    # ----------------------------------------------------------------- #
    @property
    def half(self) -> float:
        return self.size * 0.5

    @property
    def bounds(self) -> tuple:
        """(min_corner, max_corner) of the cube in world metres."""
        return self.center - self.half, self.center + self.half

    @property
    def corners(self) -> np.ndarray:
        """The 8 cube corners as an (8, 3) array."""
        lo, hi = self.bounds
        return np.array([[x, y, z]
                         for x in (lo[0], hi[0])
                         for y in (lo[1], hi[1])
                         for z in (lo[2], hi[2])], dtype=np.float32)

    def contains(self, world_point) -> bool:
        lo, hi = self.bounds
        p = np.asarray(world_point, dtype=np.float32)
        return bool(np.all(p >= lo) and np.all(p <= hi))

    # ----------------------------------------------------------------- #
    # Ray / aiming geometry
    # ----------------------------------------------------------------- #
    def ray_cube_intersection(self, origin, direction):
        """
        Intersect a ray (origin + t*direction, t>=0) with the cube using the
        slab method. Returns (t_enter, t_exit) world-distance pair, or None if
        the ray misses the cube. t_enter may be negative if origin is inside.
        """
        o = np.asarray(origin, dtype=np.float64)
        d = np.asarray(direction, dtype=np.float64)
        d = d / np.linalg.norm(d)
        lo, hi = self.bounds
        t_near, t_far = -np.inf, np.inf
        for i in range(3):
            if abs(d[i]) < 1e-12:  # ray parallel to slab
                if o[i] < lo[i] or o[i] > hi[i]:
                    return None  # outside the slab -> miss
            else:
                t1 = (lo[i] - o[i]) / d[i]
                t2 = (hi[i] - o[i]) / d[i]
                if t1 > t2:
                    t1, t2 = t2, t1
                t_near = max(t_near, t1)
                t_far = min(t_far, t2)
        if t_near > t_far:
            return None
        if t_far < 0:  # cube entirely behind ray
            return None
        return float(t_near), float(t_far)

    def camera_boresight_hit(self, camera):
        """
        Cast the camera's center ray (boresight, along its forward axis) and
        find where it enters / exits the cube. Returns a dict with keys:
        origin, direction, enters, entry, exit, aim_point.
        """
        o = camera.position
        d = camera.forward
        hit = self.ray_cube_intersection(o, d)
        if hit is None:
            far = o + d * (self.size * 0.6)
            return {"origin": o, "direction": d, "enters": False,
                    "entry": None, "exit": None, "aim_point": far}
        t_enter, t_exit = hit
        entry = o + d * max(t_enter, 0.0)
        exit_ = o + d * t_exit
        return {"origin": o, "direction": d, "enters": True,
                "entry": entry, "exit": exit_, "aim_point": entry}

    def camera_aim_through_cube(self, camera, samples=2):
        """
        Return points along the camera boresight *inside* the cube: at least
        entry and exit, or ``samples`` evenly spaced points between them.
        Empty list if the ray misses the cube.
        """
        info = self.camera_boresight_hit(camera)
        if not info["enters"]:
            return []
        a, b = info["entry"], info["exit"]
        ts = np.linspace(0, 1, max(2, samples))[:, None]
        return list(np.asarray(a) * (1 - ts) + np.asarray(b) * ts)

    def pixel_to_sky_gps(self, camera, u, v, altitude_m):
        """
        Where pixel (u, v) of ``camera`` looks, on a sky shell at a real-world
        ALTITUDE (metres above sea level, i.e. GPS alt). Returns (lat, lon, alt)
        or None if the ray misses.
        """
        world_z = altitude_m - self.coords.origin[2]
        hit = camera.pixel_to_altitude(u, v, world_z)
        if hit is None:
            return None
        return self.coords.from_world(hit)

    def camera_footprint(self, camera, altitude_m, nu=2, nv=2):
        """
        The patch of a sky-shell (at ``altitude_m``) covered by the camera's
        whole sensor. Returns a world-point grid of shape (nv, nu, 3) sampling
        the image corners/edges. Points that miss the shell are NaN.
        """
        world_z = altitude_m - self.coords.origin[2]
        us = np.linspace(0, camera.width - 1, nu)
        vs = np.linspace(0, camera.height - 1, nv)
        grid = np.full((nv, nu, 3), np.nan)
        for j, v in enumerate(vs):
            for i, u in enumerate(us):
                hit = camera.pixel_to_altitude(u, v, world_z)
                if hit is not None:
                    grid[j, i] = hit
        return grid

    # ----------------------------------------------------------------- #
    # Camera management
    # ----------------------------------------------------------------- #
    def add_camera(self, raw_position=None, *, camera: Camera = None,
                   yaw=0.0, pitch=0.0, roll=0.0, fov_degrees=90.0,
                   width=640, height=480, distance=None, camera_id=None,
                   azimuth=None, elevation=None) -> Camera:
        """
        Add a camera to the scene. Either pass a ready-made ``camera=``, or a
        raw GPS position [lat, lon, alt] plus pose to build one. Pose can be
        given as engine ``yaw``/``pitch``, OR as real-world ``azimuth``
        (0=N, 90=E, clockwise) / ``elevation`` (above horizon). If azimuth or
        elevation is supplied it overrides yaw/pitch respectively.
        """
        if camera is None:
            if camera_id is None:
                camera_id = len(self.cameras)
            if azimuth is not None:
                yaw = Camera.azimuth_to_yaw(azimuth)
            if elevation is not None:
                pitch = Camera.elevation_to_pitch(elevation)
            camera = Camera.from_raw(camera_id, raw_position, self.coords,
                                     yaw=yaw, pitch=pitch, roll=roll,
                                     fov_degrees=fov_degrees,
                                     width=width, height=height, distance=distance)
        self.cameras.append(camera)
        return camera

    def add_camera_looking_at(self, raw_position, target_world, *,
                              fov_degrees=90.0, width=640, height=480, distance=7000,
                              camera_id=None) -> Camera:
        """Add a camera aimed at a world-space target point."""
        pos = self.coords.to_world(raw_position)
        d = np.asarray(target_world, np.float32) - pos
        d /= np.linalg.norm(d)
        pitch_deg = math.degrees(math.acos(np.clip(-d[2], -1.0, 1.0)))
        yaw_deg = math.degrees(math.atan2(-d[0], d[1]))
        return self.add_camera(raw_position, yaw=yaw_deg, pitch=pitch_deg,
                               roll=0.0, fov_degrees=fov_degrees,
                               width=width, height=height, camera_id=camera_id)

    def ring_of_cameras(self, n, radius, *, z=0.0, target_world=None,
                        fov_degrees=90.0, width=640, height=480) -> list:
        """
        Place n cameras on a ground ring of given radius (local metres relative
        to the cube center in x/y), all aimed at ``target_world`` (defaults to
        the cube center).
        """
        if target_world is None:
            target_world = self.center
        added = []
        for i in range(n):
            theta = 2.0 * math.pi * i / n
            world_pos = self.center + np.array(
                [radius * math.cos(theta), radius * math.sin(theta),
                 z - self.center[2]], dtype=np.float32)
            raw = self.coords.from_world(world_pos)
            added.append(self.add_camera_looking_at(
                raw, target_world, fov_degrees=fov_degrees,
                width=width, height=height, camera_id=i))
        return added

    def get_camera(self, camera_id) -> Camera:
        for c in self.cameras:
            if c.camera_id == camera_id:
                return c
        raise KeyError(f"no camera with id {camera_id}")

    # ----------------------------------------------------------------- #
    # Persistence
    # ----------------------------------------------------------------- #
    def save_scene(self, path: str) -> None:
        """Save the scene metadata (center, size, GPS origin)."""
        data = {
            "center": self.center.tolist(),
            "size": float(self.size),
            "coords": {"origin": list(self.coords.origin)},
        }
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        print(f"[Scene] Saved scene to {path}")

    @classmethod
    def load_scene(cls, path: str) -> "Scene":
        """Load a scene from JSON (creates new Scene with reconstructed coords)."""
        with open(path) as f:
            data = json.load(f)
        center = np.asarray(data["center"], dtype=np.float32)
        size = float(data["size"])
        origin = tuple(data["coords"]["origin"])
        coords = CoordinateSystem(origin=origin)
        return cls(coords=coords, center=center, size=size)

    def save(self, scene_path: str = None, cameras_path: str = None) -> None:
        """Save the scene and/or cameras to separate JSON files."""
        if scene_path:
            self.save_scene(scene_path)
        if cameras_path:
            self.save_cameras(cameras_path)

    def save_cameras(self, path: str) -> None:
        """Save only the cameras."""
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w") as f:
            json.dump([c.to_dict(self.coords) for c in self.cameras], f, indent=2)
        print(f"[Scene] Saved {len(self.cameras)} cameras to {path}")

    @classmethod
    def load_cameras(cls, path: str, scene: "Scene") -> "Scene":
        """Load cameras from a JSON list into an existing scene."""
        with open(path) as f:
            entries = json.load(f)
        seen = set()
        for e in entries:
            key = e.get("camera_id", e.get("camera_index"))
            if key in seen:
                continue
            seen.add(key)
            scene.cameras.append(Camera.from_metadata(e, scene.coords))
        print(f"[Scene] Loaded {len(scene.cameras)} cameras from {path}")
        return scene

    @classmethod
    def load(cls, scene_path: str, cameras_path: str = None) -> "Scene":
        """Load scene, and optionally cameras from a separate file."""
        scene = cls.load_scene(scene_path)
        if cameras_path:
            cls.load_cameras(cameras_path, scene)
        return scene

    def __repr__(self) -> str:
        return (f"Scene(center={self.center.tolist()}, size={self.size}, "
                f"coords={self.coords.label()}, "
                f"cameras={len(self.cameras)})")
