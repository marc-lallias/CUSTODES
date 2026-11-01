"""A camera, as the hub describes it, turned into rays.

The hub gives each camera a position and a pose (see INTEGRATION.md):

    enu            [east, north, up] metres from the scene origin   (derived from gps)
    azimuth_deg    compass bearing of the optical axis: 0 = north, 90 = east
    elevation_deg  angle of the optical axis above the horizon: 90 = straight up
    fov_degrees    HORIZONTAL field of view
    range_m        how far the camera is trusted to see

That is all the calibration there is: a pinhole with square pixels, the
principal point in the middle of the image and no lens distortion. Same model
as the C++ (`focal_len = (width / 2) / tan(fov / 2)`).

Orientation convention, stated once because the hub does not spell it out:
the camera is aimed along `azimuth`, then tilted up by `elevation`, and is not
rolled. So the image's right edge is always horizontal:

    forward = [sin(az) cos(el),  cos(az) cos(el),  sin(el)]
    right   = [cos(az),         -sin(az),          0      ]
    up      = right x forward

`right` does not depend on the elevation, so a camera pointing straight up
(elevation 90) is not a special case: the top of its image points away from
`azimuth`, exactly where it ends up if you tilt a level camera all the way back.
An optional `roll_deg` (clockwise, seen from behind the camera) is honoured if
the hub ever sends one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# The hub's own `enu` values use this flat-earth constant. It is 0.1-0.2 % off
# at mid latitudes: 4-7 m for a camera 3 km from the scene origin.
_M_PER_DEG_LAT = 111_320.0

# WGS84, the ellipsoid GPS coordinates are defined on.
_WGS84_A = 6378137.0
_WGS84_E2 = (1.0 / 298.257223563) * (2.0 - 1.0 / 298.257223563)


def _earth_centred(lat: float, lon: float, alt: float) -> np.ndarray:
    phi, lam = math.radians(lat), math.radians(lon)
    n = _WGS84_A / math.sqrt(1.0 - _WGS84_E2 * math.sin(phi) ** 2)
    return np.array([(n + alt) * math.cos(phi) * math.cos(lam),
                     (n + alt) * math.cos(phi) * math.sin(lam),
                     (n * (1.0 - _WGS84_E2) + alt) * math.sin(phi)])


def _east_north_up(lat: float, lon: float) -> np.ndarray:
    """Rows: the east, north and up directions at (lat, lon), in Earth-centred axes."""
    phi, lam = math.radians(lat), math.radians(lon)
    return np.array([[-math.sin(lam), math.cos(lam), 0.0],
                     [-math.sin(phi) * math.cos(lam), -math.sin(phi) * math.sin(lam), math.cos(phi)],
                     [math.cos(phi) * math.cos(lam), math.cos(phi) * math.sin(lam), math.sin(phi)]])


def gps_to_enu(lat: float, lon: float, alt: float, origin: list[float]) -> list[float]:
    """[lat, lon, alt] -> metres [east, north, up] from the scene origin. Exact WGS84."""
    offset = _earth_centred(lat, lon, alt) - _earth_centred(*origin)
    return (_east_north_up(origin[0], origin[1]) @ offset).tolist()


def enu_to_gps(east: float, north: float, up: float, origin: list[float]) -> list[float]:
    """Metres from the scene origin -> [lat, lon, alt]. The exact inverse of gps_to_enu."""
    x, y, z = _earth_centred(*origin) + _east_north_up(origin[0], origin[1]).T @ np.array([east, north, up])
    r = math.hypot(x, y)
    lat = math.atan2(z, r * (1.0 - _WGS84_E2))
    alt = 0.0
    for _ in range(6):
        n = _WGS84_A / math.sqrt(1.0 - _WGS84_E2 * math.sin(lat) ** 2)
        alt = r / math.cos(lat) - n
        lat = math.atan2(z, r * (1.0 - _WGS84_E2 * n / (n + alt)))
    return [math.degrees(lat), math.degrees(math.atan2(y, x)), alt]


def local_axes(lat: float, lon: float, origin: list[float]) -> np.ndarray:
    """A camera's OWN east, north and up (rows), expressed in the scene's axes.
    Azimuth and elevation are measured against the camera's own horizon, which
    the Earth's curvature tilts by 0.03 degrees 3.5 km from the origin."""
    return _east_north_up(lat, lon) @ _east_north_up(origin[0], origin[1]).T


def flat_gps_to_enu(lat: float, lon: float, alt: float, origin: list[float]) -> list[float]:
    """The hub's flat-earth conversion (inverse of VoxelGrid.to_lnglat). Only for `geodesy: flat`."""
    lat0, lon0, alt0 = origin
    east = (lon - lon0) * _M_PER_DEG_LAT * math.cos(math.radians(lat0))
    north = (lat - lat0) * _M_PER_DEG_LAT
    return [east, north, alt - alt0]


def scene_origin(scene: dict) -> list[float]:
    """The scene's GPS anchor as [lat, lon, alt], from either shape the hub uses."""
    origin = scene.get("origin")
    if isinstance(origin, dict):
        return [float(origin.get("lat", 0.0)), float(origin.get("lon", 0.0)),
                float(origin.get("alt", 0.0))]
    coords = (scene.get("descriptor") or scene).get("coords") or {}
    return [float(v) for v in (coords.get("origin") or [0.0, 0.0, 0.0])]


@dataclass
class Camera:
    uid: str
    name: str
    scene_id: str
    position: np.ndarray            # [east, north, up] metres
    azimuth_deg: float
    elevation_deg: float
    fov_deg: float                  # horizontal
    range_m: float
    roll_deg: float = 0.0
    axes: np.ndarray | None = None  # the camera's own east/north/up in scene axes (None = the scene's)
    forward: np.ndarray = field(init=False)
    right: np.ndarray = field(init=False)
    up: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        az = math.radians(self.azimuth_deg)
        el = math.radians(self.elevation_deg)
        east, north, zenith = self.axes if self.axes is not None else np.eye(3)
        forward = (math.sin(az) * math.cos(el) * east + math.cos(az) * math.cos(el) * north
                   + math.sin(el) * zenith)
        right = math.cos(az) * east - math.sin(az) * north
        up = np.cross(right, forward)
        if self.roll_deg:
            c, s = math.cos(math.radians(self.roll_deg)), math.sin(math.radians(self.roll_deg))
            right, up = c * right + s * up, -s * right + c * up
        self.position = np.asarray(self.position, dtype=np.float64)
        self.forward, self.right, self.up = forward, right, up

    # -- from the hub ------------------------------------------------------
    @classmethod
    def from_hub(cls, cam: dict, scene: dict, geodesy: str = "wgs84") -> Camera:
        """Build from one entry of the hub's `list` reply and its scene.

        `geodesy: wgs84` (default) places the camera from its GPS position with
        the exact conversion, and measures its azimuth/elevation against its own
        horizon. `flat` takes the hub's `enu` as it is.
        """
        origin = scene_origin(scene)
        gps = cam.get("gps") or [cam.get("lat"), cam.get("lon"), cam.get("alt")]
        has_gps = len(gps) >= 2 and gps[0] is not None and gps[1] is not None
        axes = None
        enu = cam.get("enu")
        if geodesy == "wgs84" and has_gps:
            lat, lon, alt = float(gps[0]), float(gps[1]), float(gps[2] or 0.0) if len(gps) > 2 else 0.0
            enu = gps_to_enu(lat, lon, alt, origin)
            axes = local_axes(lat, lon, origin)
        elif not enu or len(enu) != 3:
            enu = flat_gps_to_enu(float(gps[0] or 0.0), float(gps[1] or 0.0), float(gps[2] or 0.0), origin)
        return cls(
            uid=str(cam.get("uid") or cam.get("camera_id")),
            name=str(cam.get("camera_id") or cam.get("name") or cam.get("uid")),
            scene_id=str(cam.get("scene_id") or scene.get("scene_id") or ""),
            position=np.array([float(v) for v in enu]),
            azimuth_deg=float(cam.get("azimuth_deg", 0.0)),
            elevation_deg=float(cam.get("elevation_deg", 0.0)),
            fov_deg=float(cam.get("fov_degrees", 60.0)),
            range_m=float(cam.get("range_m") or 0.0),
            roll_deg=float(cam.get("roll_deg") or 0.0),
            axes=axes,
        )

    def pose_key(self) -> tuple:
        """Changes whenever anything that moves the rays changes."""
        return (*np.round(self.position, 3), self.azimuth_deg, self.elevation_deg,
                self.roll_deg, self.fov_deg, self.range_m)

    # -- pinhole -----------------------------------------------------------
    def focal_px(self, width: int) -> float:
        return (width / 2.0) / math.tan(math.radians(self.fov_deg) / 2.0)

    def vertical_fov_deg(self, width: int, height: int) -> float:
        return math.degrees(2.0 * math.atan((height / 2.0) / self.focal_px(width)))

    def pixel_rays(self, xp, u, v, width: int, height: int):
        """Unit direction, in scene metres, of the ray through each pixel.

        `u` runs right and `v` runs DOWN, both in pixels of a width x height
        image, and may be fractional (the middle of pixel 0 is 0.5).
        """
        f = self.focal_px(width)
        x = u - width / 2.0           # right of the image centre
        y = height / 2.0 - v          # above the image centre
        r, up, fwd = self.right.tolist(), self.up.tolist(), self.forward.tolist()  # plain floats
        dx = x * r[0] + y * up[0] + f * fwd[0]
        dy = x * r[1] + y * up[1] + f * fwd[1]
        dz = x * r[2] + y * up[2] + f * fwd[2]
        norm = xp.sqrt(dx * dx + dy * dy + dz * dz)
        return xp.stack([dx / norm, dy / norm, dz / norm], axis=1)
