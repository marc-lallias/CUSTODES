"""Scene / Camera / coords, matching the interface the supplied
``visualize.py`` and ``map_manager.py`` expect.

These are stand ins. If the real project is on the path, ``load_scene`` uses
``src.scene.Scene`` and ``src.camera.Camera`` instead and these classes are
never touched — so the hub renders with your own geometry code when it is
available, and still works when it is not.

Descriptor semantics, taken from ``Basemap.geographic_bounds`` and
``Visualizer.plot_cube``:

    center  centre of the SCENE CUBE in world coordinates (metres, ENU)
    size    edge length of that cube
    coords  the geodetic anchor: world (0,0,0) is at ``origin`` = [lat, lon, alt]

Note that the cube is the observed volume, not the camera. A descriptor may
also carry a ``cameras`` list with real poses:

    {"center": [...], "size": 4000.0,
     "coords": {"mode": "gps", "origin": [47.9, 1.9, 100.0]},
     "cameras": [
       {"camera_id": "1", "position": [0, 0, 0], "look_at": [0, 0, 2000],
        "fov_degrees": 60.0, "width": 1280, "height": 720}
     ]}

When no ``cameras`` entry is present a single camera is placed at the world
origin looking at the centre of the cube, which is the arrangement the sample
descriptors describe.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Iterable, Sequence

import numpy as np

log = logging.getLogger("scene_model")

EARTH_R = 6378137.0


def _unit(v: Sequence[float]) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else np.array([0.0, 0.0, 1.0])


class GpsCoords:
    """Local ENU world frame anchored at a geodetic origin.

    World axes are x=East, y=North, z=Up in metres. A flat earth conversion is
    used, which is accurate to well under a metre over the few kilometres a
    scene cube spans.
    """

    mode = "gps"

    def __init__(self, origin: Sequence[float]) -> None:
        origin = list(origin) + [0.0] * (3 - len(origin))
        self.origin = (float(origin[0]), float(origin[1]), float(origin[2]))

    @property
    def lat0(self) -> float:
        return self.origin[0]

    @property
    def lon0(self) -> float:
        return self.origin[1]

    @property
    def alt0(self) -> float:
        return self.origin[2]

    def from_world(self, world: Sequence[float]) -> tuple[float, float, float]:
        """world [east, north, up] -> (lat, lon, alt). Signature and return
        order match what map_manager.Basemap.geographic_bounds unpacks."""
        east, north, up = (float(world[0]), float(world[1]), float(world[2]))
        lat = self.lat0 + math.degrees(north / EARTH_R)
        lon = self.lon0 + math.degrees(east / (EARTH_R * math.cos(math.radians(self.lat0))))
        return lat, lon, self.alt0 + up

    def to_world(self, lat: float, lon: float, alt: float | None = None) -> np.ndarray:
        north = math.radians(lat - self.lat0) * EARTH_R
        east = math.radians(lon - self.lon0) * EARTH_R * math.cos(math.radians(self.lat0))
        up = 0.0 if alt is None else alt - self.alt0
        return np.array([east, north, up], dtype=float)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "origin": list(self.origin)}


class Camera:
    """Pinhole camera with an ENU pose."""

    def __init__(
        self,
        camera_id: str = "0",
        position: Sequence[float] = (0.0, 0.0, 0.0),
        forward: Sequence[float] = (0.0, 0.0, 1.0),
        up_hint: Sequence[float] = (0.0, 0.0, 1.0),
        fov_degrees: float = 60.0,
        width: int = 1280,
        height: int = 720,
        distance: float | None = None,
    ) -> None:
        self.camera_id = camera_id
        self.position = np.asarray(position, dtype=float)
        self.fov_degrees = float(fov_degrees)
        self.width = int(width)
        self.height = int(height)
        self.distance = distance

        self.forward = _unit(forward)
        up_hint = _unit(up_hint)
        if abs(float(np.dot(self.forward, up_hint))) > 0.999:
            # looking straight up or down: any horizontal axis will do for up
            up_hint = np.array([0.0, 1.0, 0.0])
        self.right = _unit(np.cross(self.forward, up_hint))
        self.up = _unit(np.cross(self.right, self.forward))

    @property
    def R(self) -> np.ndarray:
        """Camera to world rotation. Local axes are x=right, y=up, z=backward,
        i.e. the camera looks down its local -Z, which is the convention
        visualize.plot_frustum builds its corner points with."""
        return np.column_stack([self.right, self.up, -self.forward])

    # ----------------------------- optics ------------------------------ #
    def pixel_to_ray(self, u: float, v: float) -> tuple[np.ndarray, np.ndarray]:
        hw = math.tan(math.radians(self.fov_degrees) * 0.5)
        hh = hw * self.height / self.width
        x = (2.0 * u / self.width - 1.0) * hw
        y = (1.0 - 2.0 * v / self.height) * hh
        direction = _unit(self.R @ np.array([x, y, -1.0]))
        return self.position, direction

    def pixel_to_altitude(self, u: float, v: float, world_z: float) -> np.ndarray | None:
        origin, direction = self.pixel_to_ray(u, v)
        if abs(direction[2]) < 1e-9:
            return None
        t = (world_z - origin[2]) / direction[2]
        return origin + direction * t if t > 0 else None

    def pixel_cone(self, u: float, v: float, length: float = 800.0):
        corners = []
        for du, dv in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)):
            _, d = self.pixel_to_ray(u + du, v + dv)
            corners.append(self.position + d * length)
        return self.position, np.asarray(corners)

    def project(self, world_point: Sequence[float]) -> tuple[float, float] | None:
        rel = np.asarray(world_point, dtype=float) - self.position
        cam = self.R.T @ rel
        if cam[2] >= -1e-9:  # behind the camera
            return None
        hw = math.tan(math.radians(self.fov_degrees) * 0.5)
        hh = hw * self.height / self.width
        x = cam[0] / (-cam[2]) / hw
        y = cam[1] / (-cam[2]) / hh
        return (x + 1.0) * 0.5 * self.width, (1.0 - y) * 0.5 * self.height

    # ------------------------------ io --------------------------------- #
    @classmethod
    def from_dict(cls, data: dict[str, Any], *, default_id: str = "0") -> "Camera":
        position = data.get("position", (0.0, 0.0, 0.0))
        if "forward" in data:
            forward = data["forward"]
        elif "look_at" in data:
            forward = np.asarray(data["look_at"], dtype=float) - np.asarray(position, dtype=float)
        else:
            forward = (0.0, 0.0, 1.0)
        return cls(
            camera_id=str(data.get("camera_id", default_id)),
            position=position,
            forward=forward,
            up_hint=data.get("up", (0.0, 0.0, 1.0)),
            fov_degrees=float(data.get("fov_degrees", 60.0)),
            width=int(data.get("width", 1280)),
            height=int(data.get("height", 720)),
            distance=data.get("distance"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "position": self.position.tolist(),
            "forward": self.forward.tolist(),
            "up": self.up.tolist(),
            "fov_degrees": self.fov_degrees,
            "width": self.width,
            "height": self.height,
            "distance": self.distance,
        }


class Scene:
    """An axis aligned cube of observed space, its geodetic anchor, and the
    cameras watching it."""

    def __init__(
        self,
        center: Sequence[float] = (0.0, 0.0, 0.0),
        size: float = 1000.0,
        coords: GpsCoords | None = None,
        cameras: Iterable[Camera] | None = None,
    ) -> None:
        self.center = np.asarray(center, dtype=float)
        self.size = float(size)
        self.coords = coords or GpsCoords((0.0, 0.0, 0.0))
        self.cameras: list[Camera] = list(cameras or [])

    @property
    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        half = self.size / 2.0
        return self.center - half, self.center + half

    def add_camera(self, camera: Camera) -> Camera:
        self.cameras.append(camera)
        return camera

    # --------------------------- ray geometry --------------------------- #
    def ray_box_intersection(self, origin, direction):
        """Slab method. Returns (t_near, t_far) or None."""
        lo, hi = self.bounds
        origin = np.asarray(origin, dtype=float)
        direction = np.asarray(direction, dtype=float)
        t0, t1 = -np.inf, np.inf
        for i in range(3):
            if abs(direction[i]) < 1e-12:
                if origin[i] < lo[i] or origin[i] > hi[i]:
                    return None
                continue
            ta = (lo[i] - origin[i]) / direction[i]
            tb = (hi[i] - origin[i]) / direction[i]
            if ta > tb:
                ta, tb = tb, ta
            t0, t1 = max(t0, ta), min(t1, tb)
            if t0 > t1:
                return None
        return (t0, t1) if t1 > 0 else None

    def camera_boresight_hit(self, camera: Camera) -> dict[str, Any]:
        """Where the camera's centre ray crosses the cube. Same keys
        visualize.plot_aim_in_cube reads."""
        origin, direction = camera.position, camera.forward
        aim_distance = camera.distance or self.size
        hit = self.ray_box_intersection(origin, direction)
        if hit is None:
            return {
                "enters": False,
                "entry": None,
                "exit": None,
                "aim_point": origin + direction * aim_distance,
            }
        t0, t1 = max(hit[0], 0.0), hit[1]
        return {
            "enters": True,
            "entry": origin + direction * t0,
            "exit": origin + direction * t1,
            "aim_point": origin + direction * ((t0 + t1) * 0.5),
            "t_near": t0,
            "t_far": t1,
        }

    def camera_footprint(self, camera: Camera, altitude_m: float, nu: int = 8, nv: int = 8) -> np.ndarray:
        """Grid of ground points where the image corners project onto the
        horizontal plane at ``altitude_m``. NaN where a ray never gets there."""
        grid = np.full((nv, nu, 3), np.nan, dtype=float)
        for j in range(nv):
            for i in range(nu):
                u = camera.width * i / max(nu - 1, 1)
                v = camera.height * j / max(nv - 1, 1)
                point = camera.pixel_to_altitude(u, v, altitude_m)
                if point is not None:
                    grid[j, i] = point
        return grid

    # ------------------------------- io -------------------------------- #
    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "center": self.center.tolist(),
            "size": self.size,
            "coords": self.coords.to_dict(),
        }
        if self.cameras:
            out["cameras"] = [c.to_dict() for c in self.cameras]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Scene":
        """Direct construction. Deliberately does not go through build_scene:
        build_scene may pick this class as the 'project' one and call back in."""
        coords = data.get("coords") or {}
        scene = cls(
            center=np.asarray(data.get("center") or [0.0, 0.0, 0.0], dtype=float),
            size=float(data.get("size") or 0.0),
            coords=GpsCoords(coords.get("origin") or [0.0, 0.0, 0.0]),
        )
        for index, entry in enumerate(data.get("cameras") or []):
            scene.add_camera(Camera.from_dict(entry, default_id=str(index)))
        return scene


# --------------------------------------------------------------------------- #
# construction from a descriptor
# --------------------------------------------------------------------------- #
def default_camera_for(center: np.ndarray, size: float, camera_id: str) -> Camera:
    """No pose in the descriptor: stand at the world origin and look at the
    centre of the cube. This is the arrangement the sample descriptors imply,
    a ground station observing the volume above it."""
    position = np.zeros(3)
    forward = center - position
    if np.linalg.norm(forward) < 1e-9:
        forward = np.array([0.0, 0.0, 1.0])
    return Camera(
        camera_id=camera_id,
        position=position,
        forward=forward,
        fov_degrees=60.0,
        distance=float(np.linalg.norm(forward)) + size * 0.5,
    )


def build_scene(data: dict[str, Any], camera_id: str = "0") -> Scene:
    """Build a Scene from a descriptor, using the real project classes when
    they are importable and these stand ins otherwise."""
    SceneCls, CameraCls, native = _project_classes()

    coords_data = data.get("coords") or {}
    origin = coords_data.get("origin") or [0.0, 0.0, 0.0]
    center = np.asarray(data.get("center") or [0.0, 0.0, 0.0], dtype=float)
    size = float(data.get("size") or 0.0)

    if native:
        scene = _build_native(SceneCls, CameraCls, data, center, size, origin, camera_id)
        if scene is not None:
            return scene

    scene = Scene(center=center, size=size, coords=GpsCoords(origin))
    entries = data.get("cameras")
    if isinstance(entries, list) and entries:
        for index, entry in enumerate(entries):
            scene.add_camera(Camera.from_dict(entry, default_id=f"{camera_id}_{index}"))
    else:
        scene.add_camera(default_camera_for(scene.center, scene.size, camera_id))
    return scene


def _project_classes():
    """(Scene, Camera, is_the_real_project).

    src_shim may have registered these very classes under ``src.scene`` /
    ``src.camera`` so the vendored renderer imports cleanly. A successful
    import therefore proves nothing; identity does. Without this check the
    stand-in is mistaken for the real project and fed back into itself.
    """
    try:
        from src.camera import Camera as ProjectCamera  # type: ignore
        from src.scene import Scene as ProjectScene  # type: ignore
    except Exception:
        return Scene, Camera, False
    if ProjectScene is Scene or ProjectCamera is Camera:
        return Scene, Camera, False
    return ProjectScene, ProjectCamera, True


def _build_native(SceneCls, CameraCls, data, center, size, origin, camera_id):
    """Try the real Scene class. Its constructor signature is not known here,
    so several shapes are attempted and anything unusable is reported rather
    than guessed at silently."""
    for attempt in (
        lambda: SceneCls.from_dict(data),
        lambda: SceneCls.from_json(data),
        lambda: SceneCls(center=center, size=size, coords=data.get("coords")),
        lambda: SceneCls(center=center, size=size),
    ):
        try:
            scene = attempt()
        except Exception:
            continue
        if scene is None:
            continue
        if not (hasattr(scene, "bounds") and hasattr(scene, "coords")):
            continue
        # A constructor that quietly accepted a raw dict for coords produces a
        # Scene the renderer cannot use; reject it here rather than fail later.
        if not hasattr(getattr(scene, "coords", None), "from_world"):
            continue
        if not getattr(scene, "cameras", None):
            try:
                scene.cameras = [default_camera_for(np.asarray(scene.center, float), float(scene.size), camera_id)]
            except Exception:
                pass
        log.info("scene %s built with the project's own Scene class", camera_id)
        return scene
    log.info("project Scene class present but not constructible from the descriptor; using the built in model")
    return None
