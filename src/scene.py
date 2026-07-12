"""
scene.py
--------
The Scene class. A Scene is a CUBE volume of the world (the voxel region we
care about), defined by a center and a size in metres. Cameras are "popped"
into the scene; the scene owns the CoordinateSystem so every camera shares one
consistent world frame, whether the user feeds GPS or mock coordinates.
The synthetic-scene generator from the original script lives here as
`simulate_moving_dot`, refactored to drive Camera objects.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import os
import sys
import json
import math
import numpy as np
from src.coordinates import CoordinateSystem
from src.camera import Camera


@dataclass
class Scene:
    center: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))
    size: float = 4000.0  # cube edge length (metres)
    coords: CoordinateSystem = field(default_factory=CoordinateSystem)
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
        the cube center sits at center_offset metres from that origin.
        """
        coords = CoordinateSystem(mode="gps", origin=(lat0, lon0, alt0))
        return cls(center=np.asarray(center_offset, np.float32),
                   size=size, coords=coords)

    @classmethod
    def mock(cls, center=(0, 0, 1000), size=4000.0) -> "Scene":
        """Create a plain local-metres scene (no GPS)."""
        return cls(center=np.asarray(center, np.float32), size=size,
                   coords=CoordinateSystem(mode="mock"))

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
        find where it enters / exits the cube.
        Returns a dict:
          {"origin", "direction", "enters", "entry", "exit", "aim_point"}
        where entry/exit are world points (or None if the ray misses), and
        aim_point is the entry point if the cube is hit, else a point a default
        distance along the ray (so you always have *something* to draw).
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
        Return points along the camera boresight *inside* the cube: at least the
        entry and exit, or `samples` evenly spaced points between them. Empty
        list if the ray misses the cube. Handy for drawing the in-volume segment
        or seeding voxel traversal.
        """
        info = self.camera_boresight_hit(camera)
        if not info["enters"]:
            return []
        a, b = info["entry"], info["exit"]
        ts = np.linspace(0, 1, max(2, samples))[:, None]
        return list(np.asarray(a) * (1 - ts) + np.asarray(b) * ts)

    def pixel_to_sky_gps(self, camera, u, v, altitude_m):
        """
        Where pixel (u, v) of `camera` looks, on a sky shell at a real-world
        ALTITUDE (metres above sea level, i.e. GPS alt). Returns (lat, lon, alt)
        in gps mode, or world [x,y,z] in mock mode, or None if the ray misses.
        """
        # convert target altitude to world z (anchor alt = origin[2] in gps)
        world_z = (altitude_m - self.coords.origin[2]) if self.coords.is_gps else altitude_m
        hit = camera.pixel_to_altitude(u, v, world_z)
        if hit is None:
            return None
        return self.coords.from_world(hit)

    def camera_footprint(self, camera, altitude_m, nu=2, nv=2):
        """
        The patch of a sky-shell (at altitude_m) covered by the camera's whole
        sensor. Returns a world-point grid of shape (nv, nu, 3) sampling the
        image corners/edges; nu=nv=2 gives just the 4 image corners. Points that
        miss the shell are NaN.
        """
        world_z = (altitude_m - self.coords.origin[2]) if self.coords.is_gps else altitude_m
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
    # Camera management ("popping" cameras into the scene)
    # ----------------------------------------------------------------- #
    def add_camera(self, raw_position=None, *, camera: Camera = None,
                   yaw=0.0, pitch=0.0, roll=0.0, fov_degrees=90.0,
                   width=640, height=480, camera_id=None,
                   azimuth=None, elevation=None) -> Camera:
        """
        Add a camera to the scene. Either pass a ready-made `camera=`, or a raw
        position (mock [x,y,z] or gps [lat,lon,alt]) plus pose to build one.
        Pose can be given as engine `yaw`/`pitch`, OR as real-world `azimuth`
        (0=N, 90=E, clockwise) / `elevation` (above horizon). If azimuth or
        elevation is supplied it overrides yaw/pitch respectively.
        Returns the Camera that was added.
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
                                     width=width, height=height)
        self.cameras.append(camera)
        return camera

    def add_camera_looking_at(self, raw_position, target_world, *,
                              fov_degrees=90.0, width=640, height=480,
                              camera_id=None) -> Camera:
        """
        Add a camera at raw_position aimed at a world-space target point. Yaw and
        pitch are derived; roll is 0. Uses the same yaw/pitch convention as the
        original synthetic-scene generator.
        """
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
        to the cube center in x/y), all aimed at target_world (defaults to the
        cube center). Returns the list of added cameras.
        """
        if target_world is None:
            target_world = self.center
        added = []
        for i in range(n):
            theta = 2.0 * math.pi * i / n
            world_pos = self.center + np.array(
                [radius * math.cos(theta), radius * math.sin(theta),
                 z - self.center[2]], dtype=np.float32)
            raw = self.coords.from_world(world_pos) if self.coords.is_gps else world_pos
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
    # Synthetic scene generation (refactored from the original function)
    # ----------------------------------------------------------------- #
    def simulate_moving_dot(self, out_dir: str, *,
                            obj_start=None, obj_end=None,
                            n_frames: int = 60, fps: float = 30.0,
                            write_images: bool = True,
                            write_video: bool = True) -> list:
        """
        Drive every camera in the scene to record a bright dot moving in a
        straight line from obj_start to obj_end (world metres). Writes per-frame
        images and/or a video per camera plus metadata.json. Returns the
        metadata list.
        If the scene has no cameras yet, a default ground ring of 4 cameras is
        created automatically. obj_start/obj_end default to a short diagonal
        path near the top of the cube.
        """
        try:
            import cv2
        except ImportError:
            print("ERROR: OpenCV (cv2) is required for simulation.", file=sys.stderr)
            sys.exit(1)
        if not self.cameras:
            top = self.center[2] + self.half * 0.5
            self.ring_of_cameras(4, radius=self.half * 0.75, z=self.center[2] - self.half,
                                 target_world=np.array([self.center[0], self.center[1], top],
                                                       dtype=np.float32))
        if obj_start is None:
            obj_start = self.center + np.array([-300, -200, 100], np.float32)
        if obj_end is None:
            obj_end = self.center + np.array([300, 200, -100], np.float32)
        obj_start = np.asarray(obj_start, np.float32)
        obj_end = np.asarray(obj_end, np.float32)
        os.makedirs(out_dir, exist_ok=True)
        if write_images:
            os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)
        metadata = []
        for cam in self.cameras:
            cam_idx = cam.camera_id
            video_file = f"cam{cam_idx}.mp4"
            writer = None
            if write_video:
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                writer = cv2.VideoWriter(os.path.join(out_dir, video_file),
                                         fourcc, fps, (cam.width, cam.height))
            for f_idx in range(n_frames):
                t = f_idx / max(1, n_frames - 1)
                obj_pos = obj_start * (1.0 - t) + obj_end * t
                img = cam.render_dot(obj_pos, add_noise=True)
                if writer is not None:
                    writer.write(img)
                image_file = ""
                if write_images:
                    image_file = f"images/cam{cam_idx}_{f_idx:05d}.png"
                    cv2.imwrite(os.path.join(out_dir, image_file), img)
                entry = cam.to_dict(self.coords)
                entry.update({
                    "camera_index": cam_idx,
                    "frame_index": f_idx,
                    "timestamp": f_idx / fps,  # shared clock across cameras
                    "image_file": image_file,
                    "video_file": video_file if write_video else "",
                })
                metadata.append(entry)
            if writer is not None:
                writer.release()
            print(f"[Sim] Wrote {os.path.join(out_dir, video_file)}")
            if write_images:
                print(f"[Sim] Wrote {n_frames} images for cam{cam_idx}")
        with open(os.path.join(out_dir, "metadata.json"), "w") as f:
            json.dump(metadata, f, indent=2)
        print(f"[Sim] Wrote {os.path.join(out_dir, 'metadata.json')}")
        print(f"[Sim] Object travelled from {obj_start.tolist()} to {obj_end.tolist()}")
        return metadata

    # ----------------------------------------------------------------- #
    # Persistence (Scene + separate Cameras)
    # ----------------------------------------------------------------- #
    def save_scene(self, path: str) -> None:
        """Save only the scene metadata (center, size, coords). Cameras are saved separately."""
        coords_info = {
            "mode": getattr(self.coords, "mode", "mock"),
            "origin": getattr(self.coords, "origin", None)
        }
        data = {
            "center": self.center.tolist(),
            "size": float(self.size),
            "coords": coords_info
        }
        os.makedirs(os.path.dirname(path), exist_ok=True)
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
        coords_data = data.get("coords", {})
        mode = coords_data.get("mode", "mock")
        origin = coords_data.get("origin")
        if mode == "gps" and origin is not None:
            coords = CoordinateSystem(mode="gps", origin=origin)
        else:
            coords = CoordinateSystem(mode="mock")
        return cls(center=center, size=size, coords=coords)

    def save(self, scene_path: str = None, cameras_path: str = None) -> None:
        """
        Save the scene and/or cameras to separate JSON files.
        - scene_path: path for scene metadata (center, size, coords). If None, skip.
        - cameras_path: path for cameras list. If None, skip.
        This keeps cameras in their own JSON (as requested).
        You choose what to save by passing the paths you want.
        """
        if scene_path:
            self.save_scene(scene_path)
        if cameras_path:
            self.save_cameras(cameras_path)

    def save_cameras(self, path: str) -> None:
        """Save only the cameras (separate JSON, not embedded in scene)."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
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
        """
        Convenience loader: load scene, and optionally cameras from separate file.
        """
        scene = cls.load_scene(scene_path)
        if cameras_path:
            cls.load_cameras(cameras_path, scene)
        return scene

    def __repr__(self) -> str:
        return (f"Scene(center={self.center.tolist()}, size={self.size}, "
                f"coords={self.coords.label() if hasattr(self.coords, 'label') else self.coords}, "
                f"cameras={len(self.cameras)})")
