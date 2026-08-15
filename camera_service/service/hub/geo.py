"""Coordinate maths shared across the hub.

Scene and camera geometry lives in model.py; this is only the conversions:
local ENU <-> geodetic, web mercator, and the OSM tile grid.

"""
from __future__ import annotations

import math

EARTH_R = 6378137.0  # WGS84 equatorial radius, metres


# --------------------------------------------------------------------------- #
# local ENU <-> geodetic (flat earth approximation, exact enough over a few km)
# --------------------------------------------------------------------------- #
def enu_to_latlon(lat0: float, lon0: float, east: float, north: float) -> tuple[float, float]:
    lat = lat0 + math.degrees(north / EARTH_R)
    lon = lon0 + math.degrees(east / (EARTH_R * math.cos(math.radians(lat0))))
    return lat, lon


def latlon_to_enu(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    north = math.radians(lat - lat0) * EARTH_R
    east = math.radians(lon - lon0) * EARTH_R * math.cos(math.radians(lat0))
    return east, north


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(a))


# --------------------------------------------------------------------------- #
# web mercator, used by the OSM tile server and by the PyVista renderer
# --------------------------------------------------------------------------- #
def latlon_to_mercator(lat: float, lon: float) -> tuple[float, float]:
    x = math.radians(lon) * EARTH_R
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * EARTH_R
    return x, y


def latlon_to_tile(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    n = 2.0**zoom
    xt = (lon + 180.0) / 360.0 * n
    lat_r = math.radians(lat)
    yt = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n
    return xt, yt


def tile_to_latlon(xt: float, yt: float, zoom: int) -> tuple[float, float]:
    n = 2.0**zoom
    lon = xt / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yt / n))))
    return lat, lon
