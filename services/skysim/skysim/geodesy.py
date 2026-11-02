"""Exact WGS84 geodesy.

Everything in the simulator lives in one local Cartesian frame: East-North-Up
(ENU) metres, tangent to the WGS84 ellipsoid at the scene origin
(``coords.origin`` of the scene file).  x = East, y = North, z = Up.

The conversion is the rigorous one: geodetic -> ECEF -> rotation into the
origin's ENU frame.  It is a rigid transform, so distances and angles in the
simulator are true 3-D distances and angles; there is no flat-earth or
spherical-earth approximation anywhere.

Because the Earth is curved, "up" at a camera 3 km away is not exactly the
scene z axis (about 0.03 deg off).  ``LocalFrame.basis_at`` gives the camera's
own East/North/Up axes expressed in scene ENU so that azimuth / elevation are
applied relative to the camera's *own* horizon, exactly like a real camera
levelled with a bubble level.
"""
from __future__ import annotations

import numpy as np

WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
WGS84_B = WGS84_A * (1.0 - WGS84_F)
WGS84_EP2 = (WGS84_A ** 2 - WGS84_B ** 2) / WGS84_B ** 2


def geodetic_to_ecef(lat_deg, lon_deg, h):
    lat = np.radians(np.asarray(lat_deg, dtype=np.float64))
    lon = np.radians(np.asarray(lon_deg, dtype=np.float64))
    h = np.asarray(h, dtype=np.float64)
    s, c = np.sin(lat), np.cos(lat)
    n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * s * s)
    x = (n + h) * c * np.cos(lon)
    y = (n + h) * c * np.sin(lon)
    z = (n * (1.0 - WGS84_E2) + h) * s
    return np.stack([x, y, z], axis=-1)


def ecef_to_geodetic(xyz):
    """ECEF -> (lat_deg, lon_deg, h).  Bowring start + Newton refinement (sub-mm)."""
    xyz = np.asarray(xyz, dtype=np.float64)
    x, y, z = xyz[..., 0], xyz[..., 1], xyz[..., 2]
    lon = np.arctan2(y, x)
    p = np.hypot(x, y)
    theta = np.arctan2(z * WGS84_A, p * WGS84_B)
    lat = np.arctan2(z + WGS84_EP2 * WGS84_B * np.sin(theta) ** 3,
                     p - WGS84_E2 * WGS84_A * np.cos(theta) ** 3)
    for _ in range(3):
        s = np.sin(lat)
        n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * s * s)
        h = np.where(np.abs(np.cos(lat)) > 1e-9,
                     p / np.maximum(np.cos(lat), 1e-12) - n,
                     np.abs(z) - WGS84_B)
        lat = np.arctan2(z, p * (1.0 - WGS84_E2 * n / (n + h)))
    s = np.sin(lat)
    n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * s * s)
    h = np.where(np.abs(np.cos(lat)) > 1e-9,
                 p / np.maximum(np.cos(lat), 1e-12) - n,
                 np.abs(z) - WGS84_B)
    return np.degrees(lat), np.degrees(lon), h


def enu_rotation(lat_deg, lon_deg) -> np.ndarray:
    """3x3 matrix whose rows are the local East, North, Up unit vectors in ECEF."""
    lat, lon = np.radians(lat_deg), np.radians(lon_deg)
    sl, cl = np.sin(lat), np.cos(lat)
    so, co = np.sin(lon), np.cos(lon)
    return np.array([
        [-so, co, 0.0],
        [-sl * co, -sl * so, cl],
        [cl * co, cl * so, sl],
    ])


class LocalFrame:
    """The scene's ENU frame, tangent to WGS84 at the scene origin."""

    def __init__(self, lat0: float, lon0: float, h0: float = 0.0):
        self.lat0, self.lon0, self.h0 = float(lat0), float(lon0), float(h0)
        self.origin_ecef = geodetic_to_ecef(lat0, lon0, h0)
        self.R = enu_rotation(lat0, lon0)  # ECEF vector -> ENU: R @ v

    # -- points ---------------------------------------------------------- #
    def geodetic_to_enu(self, lat, lon, h):
        ecef = geodetic_to_ecef(lat, lon, h)
        return (ecef - self.origin_ecef) @ self.R.T

    def enu_to_ecef(self, enu):
        return self.origin_ecef + np.asarray(enu, dtype=np.float64) @ self.R

    def enu_to_geodetic(self, enu):
        return ecef_to_geodetic(self.enu_to_ecef(enu))

    def height_of(self, enu):
        """Ellipsoidal height of scene ENU point(s)."""
        return self.enu_to_geodetic(enu)[2]

    # -- directions ------------------------------------------------------ #
    def basis_at(self, lat: float, lon: float) -> np.ndarray:
        """Rows = the local East, North, Up axes at (lat, lon), in scene ENU."""
        return enu_rotation(lat, lon) @ self.R.T

    def surface_z(self, x, y, height: float, iterations: int = 4):
        """z such that scene point (x, y, z) has ellipsoidal height `height`.

        Used to build the curved ground: the Earth drops away from the
        tangent plane by about d^2 / (2R), i.e. ~0.7 m at 3 km, ~11 m at 12 km.
        """
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        z = np.full(np.broadcast(x, y).shape, height - self.h0, dtype=np.float64)
        z -= (x * x + y * y) / (2.0 * 6371000.0)  # good first guess
        for _ in range(iterations):
            pts = np.stack(np.broadcast_arrays(x, y, z), axis=-1)
            z = z - (self.height_of(pts) - height)
        return z


def bearing_elevation_to_vector(az_deg, el_deg) -> np.ndarray:
    """Compass bearing (clockwise from North) + elevation -> local ENU unit vector."""
    az, el = np.radians(az_deg), np.radians(el_deg)
    return np.stack([np.cos(el) * np.sin(az), np.cos(el) * np.cos(az), np.sin(el)], axis=-1)
