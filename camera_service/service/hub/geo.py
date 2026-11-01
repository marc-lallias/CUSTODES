"""Coordinate maths shared across the hub.

Scene and camera geometry lives in model.py; this is only the conversions:
local ENU <-> geodetic, web mercator, and the OSM tile grid.

Local ENU is exact WGS84: geodetic -> earth-centred (ECEF) -> east/north/up
on the plane tangent to the ellipsoid at the scene origin.  It is the same
maths as the camera simulator (skysim), so the two agree to far below a
millimetre.  The flat-earth version this replaces put the cameras of
scene-1 about 5 m off horizontally and 1 m vertically.

Altitudes are metres above the WGS84 ellipsoid.  Mean-sea-level heights
work as well if the origin, cameras and objects all use the same reference:
over a few km the difference is below a centimetre.

Azimuth and elevation belong to the place where they are measured: a
camera's azimuth is from ITS north and its elevation from ITS horizon.  Away
from the origin, those axes are tilted against the scene's (0.03 deg at
4 km), so turn them into scene vectors with az_el_to_enu().
"""
from __future__ import annotations

import math

EARTH_R = 6378137.0  # WGS84 equatorial radius, metres (also the web-mercator sphere)

WGS84_A = EARTH_R                      # semi-major axis
WGS84_F = 1.0 / 298.257223563          # flattening
WGS84_B = WGS84_A * (1.0 - WGS84_F)    # semi-minor axis
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)   # first eccentricity squared

Vec3 = tuple[float, float, float]


# --------------------------------------------------------------------------- #
# geodetic <-> earth-centred, earth-fixed (ECEF)
# --------------------------------------------------------------------------- #
def geodetic_to_ecef(lat: float, lon: float, alt: float = 0.0) -> Vec3:
    p, l = math.radians(lat), math.radians(lon)
    sp, cp = math.sin(p), math.cos(p)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sp * sp)  # prime-vertical radius of curvature
    return ((n + alt) * cp * math.cos(l),
            (n + alt) * cp * math.sin(l),
            (n * (1.0 - WGS84_E2) + alt) * sp)


def ecef_to_geodetic(x: float, y: float, z: float) -> Vec3:
    """(lat, lon, alt).  Converges to well below a micrometre in 3 to 4 iterations."""
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1.0 - WGS84_E2))
    for _ in range(10):
        s, c = math.sin(lat), math.cos(lat)
        n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * s * s)
        alt = p * c + z * s - WGS84_A * math.sqrt(1.0 - WGS84_E2 * s * s)  # stable at any latitude
        nxt = math.atan2(z, p * (1.0 - WGS84_E2 * n / (n + alt)))
        converged = abs(nxt - lat) < 1e-15
        lat = nxt
        if converged:
            break
    s, c = math.sin(lat), math.cos(lat)
    alt = p * c + z * s - WGS84_A * math.sqrt(1.0 - WGS84_E2 * s * s)
    return math.degrees(lat), math.degrees(lon), alt


def _axes(lat: float, lon: float) -> tuple[Vec3, Vec3, Vec3]:
    """East, north and up unit vectors of the local frame at (lat, lon), in ECEF."""
    p, l = math.radians(lat), math.radians(lon)
    sp, cp, sl, cl = math.sin(p), math.cos(p), math.sin(l), math.cos(l)
    return (-sl, cl, 0.0), (-sp * cl, -sp * sl, cp), (cp * cl, cp * sl, sp)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


# --------------------------------------------------------------------------- #
# local ENU <-> geodetic (exact)
# --------------------------------------------------------------------------- #
def geodetic_to_enu(lat0: float, lon0: float, alt0: float,
                    lat: float, lon: float, alt: float) -> Vec3:
    """(east, north, up) in metres of (lat, lon, alt), in the frame of the origin (lat0, lon0, alt0).

    `up` is not simply alt - alt0: the ground drops away from the origin's
    tangent plane (1 m at 3.6 km, 8 m at 10 km).
    """
    o = geodetic_to_ecef(lat0, lon0, alt0)
    q = geodetic_to_ecef(lat, lon, alt)
    d = (q[0] - o[0], q[1] - o[1], q[2] - o[2])
    e, n, u = _axes(lat0, lon0)
    return _dot(e, d), _dot(n, d), _dot(u, d)


def enu_to_geodetic(lat0: float, lon0: float, alt0: float,
                    east: float, north: float, up: float) -> Vec3:
    """(lat, lon, alt) of the point (east, north, up) of the origin's frame."""
    o = geodetic_to_ecef(lat0, lon0, alt0)
    e, n, u = _axes(lat0, lon0)
    return ecef_to_geodetic(*(o[i] + e[i] * east + n[i] * north + u[i] * up for i in range(3)))


def enu_to_latlon(lat0: float, lon0: float, east: float, north: float,
                  alt: float = 0.0, alt0: float = 0.0) -> tuple[float, float]:
    """(lat, lon) of the point `east`, `north` metres from the origin, at altitude `alt`.

    Exact inverse of latlon_to_enu().  For points in the air, pass their
    altitude: verticals are not parallel (1.4 m at 3 km out and 3 km up).
    """
    up = alt - alt0
    lat, lon, h = enu_to_geodetic(lat0, lon0, alt0, east, north, up)
    for _ in range(6):                       # solve for the `up` that has this altitude
        if abs(h - alt) < 1e-9:
            break
        up -= h - alt
        lat, lon, h = enu_to_geodetic(lat0, lon0, alt0, east, north, up)
    return lat, lon


def latlon_to_enu(lat0: float, lon0: float, lat: float, lon: float,
                  alt: float = 0.0, alt0: float = 0.0) -> tuple[float, float]:
    """(east, north) in metres of (lat, lon) from the origin (lat0, lon0).

    Exact.  For the up coordinate as well, use geodetic_to_enu().
    """
    east, north, _ = geodetic_to_enu(lat0, lon0, alt0, lat, lon, alt)
    return east, north


# --------------------------------------------------------------------------- #
# directions: azimuth / elevation measured at a place <-> scene ENU vectors
# --------------------------------------------------------------------------- #
def az_el_to_enu(lat0: float, lon0: float, lat: float, lon: float,
                 azimuth: float, elevation: float) -> Vec3:
    """Unit vector, in the origin's frame, of the direction seen from (lat, lon)
    at `azimuth` (degrees clockwise from north) and `elevation` (degrees above
    the horizon), e.g. a camera's optical axis.

    The camera's own up (its roll reference) is az_el_to_enu(..., 0, 90).
    """
    a, el = math.radians(azimuth), math.radians(elevation)
    loc = (math.cos(el) * math.sin(a), math.cos(el) * math.cos(a), math.sin(el))
    e1, n1, u1 = _axes(lat, lon)
    ecef = tuple(loc[0] * e1[i] + loc[1] * n1[i] + loc[2] * u1[i] for i in range(3))
    e0, n0, u0 = _axes(lat0, lon0)
    return _dot(e0, ecef), _dot(n0, ecef), _dot(u0, ecef)


def enu_to_az_el(lat0: float, lon0: float, lat: float, lon: float,
                 east: float, north: float, up: float) -> tuple[float, float]:
    """(azimuth, elevation) in degrees, as seen from (lat, lon), of a direction
    given in the origin's frame (any length).  Inverse of az_el_to_enu()."""
    e0, n0, u0 = _axes(lat0, lon0)
    ecef = tuple(east * e0[i] + north * n0[i] + up * u0[i] for i in range(3))
    e1, n1, u1 = _axes(lat, lon)
    x, y, z = _dot(e1, ecef), _dot(n1, ecef), _dot(u1, ecef)
    return math.degrees(math.atan2(x, y)) % 360.0, math.degrees(math.atan2(z, math.hypot(x, y)))


# --------------------------------------------------------------------------- #
# distances
# --------------------------------------------------------------------------- #
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance over the ground between two points, metres.

    Now exact on the WGS84 ellipsoid (Vincenty's formula, 0.1 mm).  The name
    is kept so callers don't change; the spherical haversine it replaces was
    off by 0.1 to 0.2 % at this latitude, i.e. 1 to 2 m per km.
    """
    f = WGS84_F
    L = math.radians(lon2 - lon1)
    u1 = math.atan((1.0 - f) * math.tan(math.radians(lat1)))
    u2 = math.atan((1.0 - f) * math.tan(math.radians(lat2)))
    su1, cu1, su2, cu2 = math.sin(u1), math.cos(u1), math.sin(u2), math.cos(u2)
    lam = L
    for _ in range(200):
        sl, cl = math.sin(lam), math.cos(lam)
        ss = math.hypot(cu2 * sl, cu1 * su2 - su1 * cu2 * cl)
        if ss == 0.0:
            return 0.0                                   # same point
        cs = su1 * su2 + cu1 * cu2 * cl
        sig = math.atan2(ss, cs)
        sa = cu1 * cu2 * sl / ss
        c2a = 1.0 - sa * sa
        c2sm = cs - 2.0 * su1 * su2 / c2a if c2a else 0.0  # 0 along the equator
        C = f / 16.0 * c2a * (4.0 + f * (4.0 - 3.0 * c2a))
        prev = lam
        lam = L + (1.0 - C) * f * sa * (sig + C * ss * (c2sm + C * cs * (2.0 * c2sm * c2sm - 1.0)))
        if abs(lam - prev) < 1e-12:
            break
    else:  # nearly antipodal: no convergence, fall back to the mean sphere
        p1, p2 = math.radians(lat1), math.radians(lat2)
        h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(L / 2) ** 2
        return 2.0 * (2.0 * WGS84_A + WGS84_B) / 3.0 * math.asin(min(1.0, math.sqrt(h)))
    u_sq = c2a * (WGS84_A ** 2 - WGS84_B ** 2) / WGS84_B ** 2
    A = 1.0 + u_sq / 16384.0 * (4096.0 + u_sq * (-768.0 + u_sq * (320.0 - 175.0 * u_sq)))
    B = u_sq / 1024.0 * (256.0 + u_sq * (-128.0 + u_sq * (74.0 - 47.0 * u_sq)))
    ds = B * ss * (c2sm + B / 4.0 * (cs * (2.0 * c2sm * c2sm - 1.0)
                                     - B / 6.0 * c2sm * (4.0 * ss * ss - 3.0) * (4.0 * c2sm * c2sm - 3.0)))
    return WGS84_B * A * (sig - ds)


def distance_m(lat1: float, lon1: float, alt1: float, lat2: float, lon2: float, alt2: float) -> float:
    """Straight-line distance between two points, metres (e.g. camera to object)."""
    return math.dist(geodetic_to_ecef(lat1, lon1, alt1), geodetic_to_ecef(lat2, lon2, alt2))


# --------------------------------------------------------------------------- #
# web mercator, used by the OSM tile server and by the PyVista renderer
# (unchanged: EPSG:3857 is defined on the sphere of radius EARTH_R.  Its
# metres are not ground metres: 1 / cos(lat) too large, 1.49x at 47.9 deg)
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
