"""
geometry.py
-----------
Pure-math helpers shared across the scene library: rotation matrices and the
GPS <-> local ENU (East-North-Up) coordinate conversions.

World convention: Z-up, right-handed. Rotation order matches the C++
ray_voxel.cpp convention:  R = Rz(yaw) @ Ry(roll) @ Rx(pitch).
"""

from __future__ import annotations
import math
import numpy as np


def rotation_matrix_yaw_pitch_roll(yaw_deg: float,
                                   pitch_deg: float,
                                   roll_deg: float) -> np.ndarray:
    """
    Build R = Rz(yaw) @ Ry(roll) @ Rx(pitch), matching the C++ ray_voxel.cpp
    convention exactly. World is Z-up.

    - yaw   : rotation around Z (world up)  -> azimuth
    - pitch : rotation around X
    - roll  : rotation around Y
    """
    y = math.radians(yaw_deg)
    p = math.radians(pitch_deg)
    r = math.radians(roll_deg)
    cy, sy = math.cos(y), math.sin(y)
    cp, sp = math.cos(p), math.sin(p)
    cr, sr = math.cos(r), math.sin(r)
    Rz = np.array([[cy, -sy, 0.0],
                   [sy,  cy, 0.0],
                   [0.0, 0.0, 1.0]], dtype=np.float32)
    Ry = np.array([[ cr, 0.0, sr],
                   [0.0, 1.0, 0.0],
                   [-sr, 0.0, cr]], dtype=np.float32)
    Rx = np.array([[1.0, 0.0,  0.0],
                   [0.0,  cp, -sp],
                   [0.0,  sp,  cp]], dtype=np.float32)
    return (Rz @ Ry) @ Rx


# --------------------------------------------------------------------------- #
#  GPS  <->  local ENU conversion
# --------------------------------------------------------------------------- #
# We use a simple equirectangular / local-tangent-plane approximation anchored
# at an origin (lat0, lon0, alt0). Good for scenes spanning up to a few km,
# which is the regime cameras-on-a-ground-ring scenes live in.

_EARTH_RADIUS_M = 6_378_137.0  # WGS-84 equatorial radius (metres)


def geodetic_to_enu(lat: float, lon: float, alt: float,
                    lat0: float, lon0: float, alt0: float) -> np.ndarray:
    """
    Convert geodetic (lat, lon in degrees, alt in metres) to local ENU metres
    relative to anchor (lat0, lon0, alt0).

    Returns [east, north, up] as float32 -> maps directly to world [x, y, z].
    """
    dlat = math.radians(lat - lat0)
    dlon = math.radians(lon - lon0)
    mean_lat = math.radians((lat + lat0) * 0.5)
    east = _EARTH_RADIUS_M * dlon * math.cos(mean_lat)
    north = _EARTH_RADIUS_M * dlat
    up = alt - alt0
    return np.array([east, north, up], dtype=np.float32)


def enu_to_geodetic(east: float, north: float, up: float,
                    lat0: float, lon0: float, alt0: float) -> tuple[float, float, float]:
    """Inverse of geodetic_to_enu. Returns (lat, lon, alt) in degrees/metres."""
    lat = lat0 + math.degrees(north / _EARTH_RADIUS_M)
    mean_lat = math.radians((lat + lat0) * 0.5)
    lon = lon0 + math.degrees(east / (_EARTH_RADIUS_M * math.cos(mean_lat)))
    alt = alt0 + up
    return lat, lon, alt
