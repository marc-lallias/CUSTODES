"""A made-up sky, for tests and demos.

Cameras with known poses, objects on known flight paths, and the picture each
camera would take at any instant. Because the truth is known, a test can ask
"did the detector put the object where it really was?".

The projection here goes world -> pixel with rotation matrices. The service
goes pixel -> world with closed-form basis vectors (detector/camera.py). They
were written separately on purpose: the two only agree if both follow the
hub's pose convention (azimuth clockwise from north, elevation up, no roll).

Also produces the JSON the hub would send for the scene and each camera, in
the shapes documented in INTEGRATION.md.
"""
from __future__ import annotations

import io
import math
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from PIL import Image

_M_PER_DEG_LAT = 111_320.0


@dataclass
class SynthCamera:
    uid: str
    name: str
    enu: tuple[float, float, float]          # where the hub SAYS the camera is
    azimuth_deg: float                       # where the hub SAYS it points
    elevation_deg: float
    fov_degrees: float = 90.0
    width: int = 640
    height: int = 360
    range_m: float = 2000.0
    fps: float = 10.0
    # -- ways a real installation is imperfect ----------------------------
    lag_s: float = 0.0                       # frames reach the hub this late
    phase_s: float = 0.0                     # shutter offset within the frame period
    position_error: tuple[float, float, float] = (0.0, 0.0, 0.0)   # true minus reported, metres
    aim_error_deg: tuple[float, float] = (0.0, 0.0)                # true minus reported (az, el)
    sparkles: int = 0                        # random flickering pixels per frame (noise)
    enabled: bool = True

    def true_position(self) -> np.ndarray:
        return np.asarray(self.enu, dtype=float) + np.asarray(self.position_error, dtype=float)

    def focal_px(self) -> float:
        return (self.width / 2.0) / math.tan(math.radians(self.fov_degrees) / 2.0)


@dataclass
class FlyingObject:
    name: str
    path: Callable[[float], np.ndarray]      # seconds since scene start -> [east, north, up]
    radius_m: float = 4.0
    contrast: float = -90.0                  # grey levels against the sky (negative = darker)


def circle(centre, radius: float, speed: float, start_angle_deg: float = 0.0):
    """Fly a level circle around `centre` at `speed` m/s."""
    cx, cy, cz = centre
    omega = speed / radius

    def path(t: float) -> np.ndarray:
        a = math.radians(start_angle_deg) + omega * t
        return np.array([cx + radius * math.cos(a), cy + radius * math.sin(a), cz])

    return path


def line(start, velocity):
    """Fly straight from `start` with constant `velocity` (m/s)."""
    start, velocity = np.asarray(start, dtype=float), np.asarray(velocity, dtype=float)
    return lambda t: start + velocity * t


def hover(point):
    point = np.asarray(point, dtype=float)
    return lambda t: point


@dataclass
class SynthScene:
    scene_id: str = "scene_synth"
    name: str = "Synthetic sky"
    origin: tuple[float, float, float] = (47.9, 1.9, 100.0)     # lat, lon, alt
    center: tuple[float, float, float] = (0.0, 0.0, 750.0)
    size: float = 1500.0
    cameras: list[SynthCamera] = field(default_factory=list)
    objects: list[FlyingObject] = field(default_factory=list)
    seed: int = 0
    noise_sigma: float = 1.5
    t0: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        rng = np.random.default_rng(self.seed)
        h = max((c.height for c in self.cameras), default=360)
        w = max((c.width for c in self.cameras), default=640)
        self._noise = rng.normal(0.0, self.noise_sigma, size=(16, h, w)).astype(np.float32)
        self._sky: dict[str, np.ndarray] = {}

    # -- geometry (independent of detector/camera.py) ------------------------
    def project(self, cam: SynthCamera, point) -> tuple[float, float, float]:
        """World point -> (u, v, depth) in the camera's image. Uses the camera's
        TRUE pose, errors included."""
        az = math.radians(cam.azimuth_deg + cam.aim_error_deg[0])
        el = math.radians(cam.elevation_deg + cam.aim_error_deg[1])
        v = np.asarray(point, dtype=float) - cam.true_position()
        # undo the azimuth: turn the world so the camera faces north
        rz = np.array([[math.cos(az), -math.sin(az), 0.0],
                       [math.sin(az), math.cos(az), 0.0],
                       [0.0, 0.0, 1.0]])
        # undo the elevation: tip the world so the camera looks level
        rx = np.array([[1.0, 0.0, 0.0],
                       [0.0, math.cos(el), math.sin(el)],
                       [0.0, -math.sin(el), math.cos(el)]])
        right, depth, up = rx @ rz @ v
        if depth <= 1e-6:
            return math.nan, math.nan, float(depth)
        f = cam.focal_px()
        return cam.width / 2.0 + f * right / depth, cam.height / 2.0 - f * up / depth, float(depth)

    def truth(self, t: float) -> dict[str, np.ndarray]:
        """Where every object really is at epoch time t."""
        return {o.name: o.path(t - self.t0) for o in self.objects}

    # -- pictures -----------------------------------------------------------
    def render(self, cam: SynthCamera, t: float, index: int = 0) -> np.ndarray:
        """The grayscale frame `cam` takes at epoch time t."""
        img = self._background(cam) + self._noise[(index * 7 + len(cam.uid)) % 16,
                                                  :cam.height, :cam.width]
        for obj in self.objects:
            u, v, depth = self.project(cam, obj.path(t - self.t0))
            if depth > 1.0:
                _draw_disk(img, u, v, cam.focal_px() * obj.radius_m / depth, obj.contrast)
        if cam.sparkles:
            rng = np.random.default_rng((hash(cam.uid) & 0xFFFF) * 100003 + index)
            for _ in range(cam.sparkles):
                x, y = int(rng.integers(0, cam.width - 2)), int(rng.integers(0, cam.height - 2))
                img[y:y + 2, x:x + 2] += float(rng.choice([-70.0, 70.0]))
        return np.clip(img, 0, 255).astype(np.uint8)

    def jpeg(self, image: np.ndarray, quality: int = 85) -> bytes:
        buf = io.BytesIO()
        Image.fromarray(image, mode="L").save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    def _background(self, cam: SynthCamera) -> np.ndarray:
        """A still sky: brighter towards the horizon, with soft cloud texture."""
        if cam.uid not in self._sky:
            yy, xx = np.mgrid[0:cam.height, 0:cam.width].astype(np.float32)
            sky = 150.0 + 45.0 * yy / cam.height
            sky += 10.0 * np.sin(xx / 53.0 + len(cam.uid)) * np.cos(yy / 37.0)
            sky += 6.0 * np.sin((xx + 2.0 * yy) / 19.0)
            self._sky[cam.uid] = sky
        return self._sky[cam.uid].copy()

    # -- what the hub would say (shapes from INTEGRATION.md) ----------------
    def to_gps(self, enu) -> list[float]:
        from detector.camera import enu_to_gps
        return enu_to_gps(float(enu[0]), float(enu[1]), float(enu[2]), list(self.origin))

    def descriptor(self) -> dict:
        return {"center": list(self.center), "size": self.size,
                "coords": {"mode": "gps", "origin": list(self.origin)}}

    def scene_view(self) -> dict:
        half = self.size / 2.0
        lo = [self.center[0] - half, self.center[1] - half, max(0.0, self.center[2] - half)]
        hi = [self.center[0] + half, self.center[1] + half, self.center[2] + half]
        corners = [(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1]), (lo[0], lo[1])]
        return {
            "scene_id": self.scene_id,
            "name": self.name,
            "colour": "#ffb02e",
            "descriptor": self.descriptor(),
            "center": list(self.center),
            "size": self.size,
            "origin": {"lat": self.origin[0], "lon": self.origin[1], "alt": self.origin[2],
                       "mode": "gps"},
            "bounds": {"lo": lo, "hi": hi},
            "ground_polygon": [[round(g[0], 5), round(g[1], 5)]
                               for g in (self.to_gps((x, y, 0.0)) for x, y in corners)],
            "camera_ids": [c.uid for c in self.cameras],
            "created_at": self.t0,
        }

    def camera_view(self, cam: SynthCamera) -> dict:
        gps = self.to_gps(cam.enu)
        az = math.radians(cam.azimuth_deg)
        reach = cam.range_m * math.cos(math.radians(cam.elevation_deg))
        aim = self.to_gps((cam.enu[0] + reach * math.sin(az), cam.enu[1] + reach * math.cos(az), 0.0))
        half = math.radians(cam.fov_degrees / 2.0)
        cone = [gps[:2]] + [
            self.to_gps((cam.enu[0] + reach * math.sin(az + a), cam.enu[1] + reach * math.cos(az + a), 0.0))[:2]
            for a in np.linspace(-half, half, 9)] + [gps[:2]]
        return {
            "uid": cam.uid,
            "camera_id": cam.name,
            "scene_id": self.scene_id,
            "name": "",
            "kind": "file",
            "url": None,
            "video": f"{cam.name}.mp4",
            "fps": None,
            "quality": None,
            "gps": gps,
            "lat": gps[0], "lon": gps[1], "alt": gps[2],
            "azimuth_deg": cam.azimuth_deg,
            "elevation_deg": cam.elevation_deg,
            "fov_degrees": cam.fov_degrees,
            "width": cam.width * 2, "height": cam.height * 2,   # the hub streams at half size
            "range_m": cam.range_m,
            "enabled": cam.enabled,
            "pose_source": "manual",
            "pose_updated_at": None,
            "enu": [round(v, 2) for v in cam.enu],
            "fov_vertical_deg": round(math.degrees(
                2.0 * math.atan((cam.height / 2.0) / cam.focal_px())), 2),
            "steep": cam.elevation_deg >= 60.0,
            "vertical": cam.elevation_deg >= 89.0,
            "cone": [[round(p[0], 5), round(p[1], 5)] for p in cone],
            "axis": [[round(gps[0], 5), round(gps[1], 5)], [round(aim[0], 5), round(aim[1], 5)]],
            "aim": {"lat": round(aim[0], 5), "lon": round(aim[1], 5)},
            "stream": {"kind": "file", "state": "live", "fps": cam.fps, "paused": False},
        }


def _draw_disk(img: np.ndarray, u: float, v: float, radius: float, contrast: float) -> None:
    """Add a soft-edged disk. Each pixel gets the fraction of it the disk covers
    (4x4 samples), so an object smaller than a pixel is faint, as in a camera."""
    if not (math.isfinite(u) and math.isfinite(v)):
        return
    pad = int(math.ceil(radius)) + 2
    x0, x1 = int(math.floor(u)) - pad, int(math.floor(u)) + pad + 1
    y0, y1 = int(math.floor(v)) - pad, int(math.floor(v)) + pad + 1
    x0c, x1c, y0c, y1c = max(x0, 0), min(x1, img.shape[1]), max(y0, 0), min(y1, img.shape[0])
    if x0c >= x1c or y0c >= y1c:
        return
    sub = (np.arange(4) + 0.5) / 4.0
    xs = (np.arange(x0c, x1c)[:, None] + sub[None, :]).ravel()
    ys = (np.arange(y0c, y1c)[:, None] + sub[None, :]).ravel()
    inside = ((xs[None, :] - u) ** 2 + (ys[:, None] - v) ** 2) <= radius * radius
    cover = inside.reshape(y1c - y0c, 4, x1c - x0c, 4).mean(axis=(1, 3))
    img[y0c:y1c, x0c:x1c] += contrast * cover


def demo_scene(seed: int = 0, cameras: int = 4, sparkles: int = 2, t0: float | None = None) -> SynthScene:
    """The scene the demo and the integration tests use: cameras on the ground
    around a 1.5 km box, two aircraft-sized objects flying inside it."""
    cams = [
        SynthCamera("cam_a1b2c3d4", "south_west", (-700.0, -700.0, 0.0), 45.0, 30.0, sparkles=sparkles),
        SynthCamera("cam_e5f6a7b8", "south_east", (700.0, -700.0, 0.0), 315.0, 30.0, sparkles=sparkles,
                    phase_s=0.033),
        SynthCamera("cam_c9d0e1f2", "north", (0.0, 800.0, 0.0), 180.0, 30.0, sparkles=sparkles,
                    phase_s=0.066),
        SynthCamera("cam_0a1b2c3d", "west", (-800.0, 100.0, 0.0), 90.0, 32.0, sparkles=sparkles,
                    phase_s=0.020),
    ][:cameras]
    objects = [
        FlyingObject("circler", circle((0.0, 0.0, 500.0), radius=250.0, speed=40.0), radius_m=4.0),
        FlyingObject("crosser", line((-300.0, -200.0, 320.0), (30.0, 22.0, 4.0)), radius_m=4.0,
                     contrast=80.0),
    ]
    scene = SynthScene(cameras=cams, objects=objects, seed=seed)
    if t0 is not None:
        scene.t0 = t0
    return scene
