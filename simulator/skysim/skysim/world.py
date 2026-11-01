"""PyVista geometry for the simulated world.

The ground is the real curved WGS84 surface at `world.ground_altitude_m`
(not a flat plane): cameras 3-4 km from the origin sit ~1 m below the
origin's tangent plane, and the ground must curve away exactly like the Earth.
"""
from __future__ import annotations

import logging
import math

import numpy as np
import pyvista as pv

from .textures import SKY_EL_MAX, SKY_EL_MIN, hex_rgb

log = logging.getLogger("skysim.world")

SKY_RADIUS = 45000.0     # sky sphere radius around each camera (m)
FAR_CLIP = 60000.0
NEAR_CLIP = 1.0

# projected area of each shape relative to a disk of diameter `size`
AREA_FACTOR = {"sphere": 1.0, "box": 1.9, "drone": 0.22, "plane": 0.2}


# --------------------------------------------------------------------------- #
def make_ground(frame, half: float, height: float, spacing: float = 150.0) -> pv.PolyData:
    n = int(math.ceil(2 * half / spacing)) + 1
    xs = np.linspace(-half, half, n)
    ys = np.linspace(-half, half, n)
    X, Y = np.meshgrid(xs, ys)                      # rows = y (south -> north)
    Z = frame.surface_z(X, Y, height)
    pts = np.stack([X.ravel(), Y.ravel(), Z.ravel()], axis=1)
    faces = _grid_faces(n, n)
    mesh = pv.PolyData(pts, faces)
    uv = np.stack([(X.ravel() + half) / (2 * half), (Y.ravel() + half) / (2 * half)], axis=1)
    mesh.active_texture_coordinates = uv
    return mesh


def _grid_faces(nrows: int, ncols: int) -> np.ndarray:
    r, c = np.meshgrid(np.arange(nrows - 1), np.arange(ncols - 1), indexing="ij")
    a = (r * ncols + c).ravel()
    b = a + 1
    d = a + ncols
    e = d + 1
    tri1 = np.stack([np.full_like(a, 3), a, b, e], axis=1)
    tri2 = np.stack([np.full_like(a, 3), a, e, d], axis=1)
    return np.concatenate([tri1, tri2]).ravel()


def make_sky_dome(center: np.ndarray, basis: np.ndarray, radius: float = SKY_RADIUS,
                  step_deg: float = 1.0) -> pv.PolyData:
    """Sphere around `center`; texture (u, v) = (azimuth / 360, elevation) in the
    LOCAL level frame given by `basis` (rows E, N, U in scene ENU)."""
    az = np.arange(0.0, 360.0 + step_deg / 2, step_deg)
    el = np.arange(-90.0, 90.0 + step_deg / 2, step_deg)
    AZ, EL = np.meshgrid(np.radians(az), np.radians(el))          # rows = elevation
    dl = np.stack([np.cos(EL) * np.sin(AZ), np.cos(EL) * np.cos(AZ), np.sin(EL)], axis=-1)
    d = dl.reshape(-1, 3) @ basis                                   # local -> scene
    pts = center + radius * d
    mesh = pv.PolyData(pts, _grid_faces(len(el), len(az)))
    u = (np.degrees(AZ) / 360.0).ravel()
    v = np.clip((np.degrees(EL).ravel() - SKY_EL_MIN) / (SKY_EL_MAX - SKY_EL_MIN), 0.0, 1.0)
    mesh.active_texture_coordinates = np.stack([u, v], axis=1)
    return mesh


# --------------------------------------------------------------------------- #
def make_object_mesh(shape: str, size: float) -> pv.PolyData:
    """Object in its own frame: x = forward, y = left, z = up; largest extent ~= size."""
    s = float(size)
    if shape == "sphere":
        return pv.Sphere(radius=s / 2, theta_resolution=24, phi_resolution=16)
    if shape == "box":
        return pv.Cube(x_length=s, y_length=s, z_length=s)
    if shape == "plane":
        parts = [
            pv.Cylinder(center=(0, 0, 0), direction=(1, 0, 0), radius=0.05 * s, height=0.85 * s,
                        resolution=16),
            pv.Cone(center=(0.47 * s, 0, 0), direction=(1, 0, 0), height=0.1 * s, radius=0.05 * s,
                    resolution=16),
            pv.Cube(center=(0.05 * s, 0, 0), x_length=0.14 * s, y_length=1.0 * s, z_length=0.015 * s),
            pv.Cube(center=(-0.38 * s, 0, 0), x_length=0.09 * s, y_length=0.36 * s, z_length=0.012 * s),
            pv.Cube(center=(-0.38 * s, 0, 0.07 * s), x_length=0.1 * s, y_length=0.012 * s,
                    z_length=0.14 * s),
        ]
        return pv.merge(parts)
    # drone (quadcopter), default
    a = 0.30 * s
    arm = 2 * math.hypot(a, a)
    parts = [pv.Cube(center=(0, 0, 0), x_length=0.22 * s, y_length=0.22 * s, z_length=0.08 * s)]
    for ang in (45.0, 135.0):
        c = pv.Cube(center=(0, 0, 0), x_length=arm, y_length=0.04 * s, z_length=0.03 * s)
        parts.append(c.rotate_z(ang, inplace=False))
    for sx in (-1, 1):
        for sy in (-1, 1):
            parts.append(pv.Cylinder(center=(sx * a, sy * a, 0.03 * s), direction=(0, 0, 1),
                                     radius=0.075 * s, height=0.015 * s, resolution=20))
    return pv.merge(parts)


def object_matrix(shape: str, pos: np.ndarray, vel: np.ndarray) -> np.ndarray:
    """4x4 transform: object frame -> scene.  Drones/spheres/boxes stay level
    (yaw only); planes pitch with their velocity."""
    v = np.asarray(vel, dtype=float)
    if shape != "plane":
        v = np.array([v[0], v[1], 0.0])
    n = np.linalg.norm(v)
    fwd = v / n if n > 1e-9 else np.array([1.0, 0.0, 0.0])
    z = np.array([0.0, 0.0, 1.0])
    left = np.cross(z, fwd)
    if np.linalg.norm(left) < 1e-9:
        left = np.array([0.0, 1.0, 0.0])
    left /= np.linalg.norm(left)
    up = np.cross(fwd, left)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = fwd, left, up, pos
    return M


# --------------------------------------------------------------------------- #
def _landmark_ring(scene):
    """Distance from the scene centre and altitude for the N/E/S/W shapes,
    chosen so that as many cameras as possible actually see them."""
    c = scene.roi_center
    best, best_score = (0.3 * scene.roi_size, 1500.0), -1
    for frac in (0.14, 0.2, 0.26, 0.32, 0.38):
        for h in (900.0, 1300.0, 1700.0, 2100.0, 2500.0):
            d = frac * scene.roi_size
            pts = np.array([[c[0], c[1] + d, h], [c[0] + d, c[1], h],
                            [c[0], c[1] - d, h], [c[0] - d, c[1], h]])
            seen = np.zeros(4, dtype=int)
            for cam in scene.cameras:
                u, v, z = cam.cam.project(pts)
                seen += cam.cam.in_image(u, v, z, margin=-0.06 * cam.width)
            score = 100 * int((seen > 0).sum()) + int(seen.sum())
            if score > best_score:
                best, best_score = (d, h), score
    return best


def default_landmarks(scene) -> list[dict]:
    c = scene.roi_center
    d, h = _landmark_ring(scene)
    return [
        {"name": "Mast", "type": "mast", "enu": [0.0, 0.0, 0.0], "height_m": 2000.0},
        {"name": "N sphere", "type": "sphere", "enu": [c[0], c[1] + d, h], "size_m": 90.0, "color": "#e63946"},
        {"name": "E cube", "type": "box", "enu": [c[0] + d, c[1], h], "size_m": 80.0, "color": "#ffd60a"},
        {"name": "S cone", "type": "cone", "enu": [c[0], c[1] - d, h], "size_m": 110.0, "color": "#2dc653"},
        {"name": "W diamond", "type": "octahedron", "enu": [c[0] - d, c[1], h], "size_m": 110.0,
         "color": "#3a86ff"},
    ]


def build_landmarks(scene, cfg) -> list[dict]:
    """-> list of {name, mesh, rgb (per-cell colours or None), color, label_pos}."""
    spec = cfg["world"].get("landmarks", "default")
    if spec in (None, "none", False):
        items = []
    elif spec == "default":
        items = default_landmarks(scene)
    elif isinstance(spec, list):
        items = spec
    else:
        log.warning("world.landmarks must be 'default', 'none' or a list")
        items = []
    frame = scene.frame
    ground_h = float(cfg["world"]["ground_altitude_m"])
    out = []
    for it in items:
        try:
            if it.get("gps") is not None:
                g = it["gps"]
                p = frame.geodetic_to_enu(float(g[0]), float(g[1]), float(g[2]) if len(g) > 2 else 0.0)
            else:
                p = np.asarray(it.get("enu", [0, 0, 0]), dtype=float)
            kind = it.get("type", "sphere")
            size = float(it.get("size_m", 80.0))
            color = it.get("color", "#ffffff")
            rgb = None
            if kind == "mast":
                zb = float(frame.surface_z(p[0], p[1], ground_h))
                height = float(it.get("height_m", 1000.0))
                band = float(it.get("band_m", 100.0))
                radius = float(it.get("radius_m", 5.0))
                parts, cols = [], []
                nb = max(1, int(round(height / band)))
                for i in range(nb):
                    cyl = pv.Cylinder(center=(p[0], p[1], zb + (i + 0.5) * band), direction=(0, 0, 1),
                                      radius=radius, height=band, resolution=16)
                    parts.append(cyl)
                    cols.append(np.tile((214, 40, 40) if i % 2 == 0 else (240, 240, 240), (cyl.n_cells, 1)))
                for k in range(1, int(height // 500) + 1):     # rings every 500 m
                    ring = pv.Cylinder(center=(p[0], p[1], zb + k * 500.0), direction=(0, 0, 1),
                                       radius=radius * 5, height=6.0, resolution=32)
                    parts.append(ring)
                    cols.append(np.tile((255, 176, 46), (ring.n_cells, 1)))
                mesh = pv.merge(parts)
                rgb = np.concatenate(cols).astype(np.uint8)
                label = np.array([p[0], p[1], zb + height + 40.0])
            else:
                if kind == "box":
                    mesh = pv.Cube(center=p, x_length=size, y_length=size, z_length=size)
                elif kind == "cone":
                    mesh = pv.Cone(center=p, direction=(0, 0, 1), height=size, radius=size * 0.45,
                                   resolution=32)
                elif kind == "octahedron":
                    mesh = pv.PlatonicSolid("octahedron", radius=size / 2, center=p)
                else:
                    mesh = pv.Sphere(radius=size / 2, center=p, theta_resolution=32, phi_resolution=24)
                label = p + np.array([0, 0, size * 0.8])
            out.append({"name": it.get("name", kind), "mesh": mesh, "rgb": rgb, "color": color,
                        "label_pos": label, "position": p})
        except Exception as exc:  # a bad landmark must not kill the simulator
            log.warning("landmark %r ignored: %s", it, exc)
    return out


def frustum_meshes(cam, distance: float):
    """(translucent side surfaces, edge lines) of a camera's field of view."""
    c = cam.position
    k = cam.frustum_corners(distance)
    pts = np.vstack([c, k])
    faces = np.array([3, 0, 1, 2, 3, 0, 2, 3, 3, 0, 3, 4, 3, 0, 4, 1])
    surf = pv.PolyData(pts, faces)
    lines = np.array([2, 0, 1, 2, 0, 2, 2, 0, 3, 2, 0, 4, 2, 1, 2, 2, 2, 3, 2, 3, 4, 2, 4, 1])
    edges = pv.PolyData(pts, lines=lines)
    return surf, edges


def rgb01(h: str):
    return tuple(v / 255.0 for v in hex_rgb(h))
