"""cast_ray_into_grid from ray_voxel.cpp, transcribed line by line.

This is the test oracle: slow, one ray at a time, kept as close to the C++ as
Python allows so that "the fast version matches the original" means something.
It is NOT used by the service.

Only two things differ from the C++, both so it can be compared with a grid
that is a box rather than a cube:
  * the grid is given by its min corner and (nx, ny, nz) instead of a centre
    and a single N;
  * `clamp_start` (off by default) keeps a ray that enters through an upper
    face. The C++ computes int(N.0) = N for those, calls it out of range and
    throws the whole ray away. The service keeps them (see README).
"""
from __future__ import annotations

import math

INF = float("inf")


def safe_div(num: float, den: float) -> float:
    if abs(den) < 1e-12:
        return INF
    return num / den


def cast_ray_into_grid(camera_pos, direction, grid_min, voxel_size, dims, clamp_start=False):
    """Returns the list of (ix, iy, iz) the ray walks through, in order."""
    steps: list[tuple[int, int, int]] = []
    grid_max = [grid_min[a] + dims[a] * voxel_size for a in range(3)]

    t_min = 0.0
    t_max = INF

    # 1) Ray-box intersection
    for i in range(3):
        origin, d, mn, mx = camera_pos[i], direction[i], grid_min[i], grid_max[i]
        if abs(d) < 1e-12:
            if origin < mn or origin > mx:
                return steps
        else:
            t1 = (mn - origin) / d
            t2 = (mx - origin) / d
            t_near, t_far = min(t1, t2), max(t1, t2)
            if t_near > t_min:
                t_min = t_near
            if t_far < t_max:
                t_max = t_far
            if t_min > t_max:
                return steps

    if t_min < 0.0:
        t_min = 0.0

    # 2) Start voxel
    start = [camera_pos[a] + t_min * direction[a] for a in range(3)]
    f = [(start[a] - grid_min[a]) / voxel_size for a in range(3)]
    idx = [int(f[a]) for a in range(3)]
    if clamp_start:
        idx = [min(max(idx[a], 0), dims[a] - 1) for a in range(3)]
    if any(idx[a] < 0 or idx[a] >= dims[a] for a in range(3)):
        return steps

    # 3) Step direction
    step = [1 if direction[a] >= 0.0 else -1 for a in range(3)]
    nxt = [idx[a] + (1 if step[a] > 0 else 0) for a in range(3)]
    next_b = [grid_min[a] + nxt[a] * voxel_size for a in range(3)]
    t_max_axis = [safe_div(next_b[a] - camera_pos[a], direction[a]) for a in range(3)]
    t_delta = [safe_div(voxel_size, abs(direction[a])) for a in range(3)]

    t_current = t_min

    # 4) Walk
    while t_current <= t_max:
        steps.append((idx[0], idx[1], idx[2]))
        if t_max_axis[0] < t_max_axis[1] and t_max_axis[0] < t_max_axis[2]:
            a = 0
        elif t_max_axis[1] < t_max_axis[2]:
            a = 1
        else:
            a = 2
        idx[a] += step[a]
        t_current = t_max_axis[a]
        t_max_axis[a] += t_delta[a]
        if any(idx[b] < 0 or idx[b] >= dims[b] for b in range(3)):
            break

    return steps


def rotation_matrix_yaw_pitch_roll(yaw_deg: float, pitch_deg: float, roll_deg: float):
    """Rz(yaw) * Ry(roll) * Rx(pitch), exactly as the C++ builds it."""
    y, p, r = (math.radians(v) for v in (yaw_deg, pitch_deg, roll_deg))
    cy, sy, cr, sr, cp, sp = math.cos(y), math.sin(y), math.cos(r), math.sin(r), math.cos(p), math.sin(p)
    rz = [[cy, -sy, 0.0], [sy, cy, 0.0], [0.0, 0.0, 1.0]]
    ry = [[cr, 0.0, sr], [0.0, 1.0, 0.0], [-sr, 0.0, cr]]
    rx = [[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]]

    def mul(a, b):
        return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]

    return mul(mul(rz, ry), rx)


def pixel_ray(u: float, v: float, width: int, height: int, fov_degrees: float, rot):
    """The C++ pixel -> world ray: camera looks down -z, x right, y up."""
    focal = (width * 0.5) / math.tan(math.radians(fov_degrees) * 0.5)
    cam = [u - 0.5 * width, -(v - 0.5 * height), -focal]
    n = math.sqrt(sum(c * c for c in cam))
    cam = [c / n for c in cam]
    world = [sum(rot[i][k] * cam[k] for k in range(3)) for i in range(3)]
    n = math.sqrt(sum(c * c for c in world))
    return [c / n for c in world]
