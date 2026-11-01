"""Rays through the voxel grid.

Two jobs, both lifted from the C++:

  clip_to_box   where a ray enters and leaves the box
                (ray_aabb_intersection in process_image.cpp, and step 1 of
                cast_ray_into_grid in ray_voxel.cpp)
  traverse      every voxel the ray crosses on the way
                (the DDA walk in ray_voxel.cpp)

The C++ walks ONE ray at a time, one voxel per loop turn. Python cannot afford
that loop, so `traverse` finds the same voxels another way, for all rays at once:

    A ray enters a new voxel each time it crosses one of the grid's planes.
    So list every plane each ray crosses, on each of the three axes. Each
    crossing is one voxel entered. Add the voxel the ray started in. Done.

No stepping and no sorting: the detector only needs to know WHICH voxels a ray
crossed, not in what order. tests/test_raycast.py checks ray by ray that this
returns exactly the voxels the C++ walk visits.

Everything here takes `xp` (see backend.py) so it runs on NumPy or PyTorch.
"""
from __future__ import annotations

import math


def clip_to_box(xp, origin, dirs, lo, hi, near: float = 0.0, far: float = math.inf):
    """Where each ray is inside the box [lo, hi].

    `origin` is one point (all rays of a camera start at the camera), `dirs`
    is (n, 3) unit vectors. Returns (t0, t1) in metres along each ray: the ray
    is inside for t0 < t < t1, and misses the box altogether when t1 <= t0.
    `near` / `far` cut the ray short at both ends (minimum and maximum range).
    """
    count = dirs.shape[0]
    t0 = xp.full(count, near)
    t1 = xp.full(count, far)
    for axis in range(3):
        # plain floats: a NumPy scalar on the left of a torch tensor would
        # quietly turn the result back into NumPy
        start, low, high = float(origin[axis]), float(lo[axis]), float(hi[axis])
        d = dirs[:, axis]
        parallel = xp.abs(d) < 1e-12
        d_safe = xp.where(parallel, 1.0, d)
        ta = (low - start) / d_safe
        tb = (high - start) / d_safe
        enter = xp.minimum(ta, tb)
        leave = xp.maximum(ta, tb)
        # A ray parallel to this pair of faces is between them for ever, or never.
        between = low <= start <= high
        enter = xp.where(parallel, -math.inf if between else math.inf, enter)
        leave = xp.where(parallel, math.inf if between else -math.inf, leave)
        t0 = xp.maximum(t0, enter)
        t1 = xp.minimum(t1, leave)
    return t0, t1


def traverse(xp, origin, dirs, t0, t1, lo, cell: float, dims):
    """Every voxel each ray crosses between t0 and t1.

    Only pass rays that hit the box (t1 > t0). Returns (ray, voxel): two
    integer arrays of the same length, one entry per (ray, voxel) pair. `ray`
    indexes into `dirs`, `voxel` is the flat id from `voxel_id`. A pair can
    show up twice when a ray starts exactly on a plane; callers only ever ask
    "which voxels", so that is harmless.
    """
    # Work in voxel units: the point at distance t is g0 + t * gd, and voxel
    # (i, j, k) is the unit cube [i, i+1) x [j, j+1) x [k, k+1).
    g0 = [(float(origin[a]) - float(lo[a])) / cell for a in range(3)]
    gd = dirs / cell

    def index_at(t, ray, axis):
        """Voxel index along `axis` of the point at distance t on the given rays."""
        g = g0[axis] + t * gd[ray, axis]
        return xp.clip(xp.integers(xp.floor(g)), 0, dims[axis] - 1)

    # 1) the voxel each ray starts in
    every = xp.arange(dirs.shape[0])
    rays = [every]
    cells = [[index_at(t0, every, a)] for a in range(3)]

    # 2) one more voxel for every grid plane the ray crosses
    for a in range(3):
        b, c = (a + 1) % 3, (a + 2) % 3
        ray, plane = _planes_between(xp, g0[a] + t0 * gd[:, a], g0[a] + t1 * gd[:, a])
        step = gd[ray, a]
        t = (plane - g0[a]) / step
        # Crossing plane p on the way up enters voxel p; on the way down, voxel p - 1.
        entered = xp.integers(xp.where(step > 0, plane, plane - 1))
        ok = (entered >= 0) & (entered < dims[a])
        ray, t, entered = ray[ok], t[ok], entered[ok]
        rays.append(ray)
        cells[a].append(entered)
        cells[b].append(index_at(t, ray, b))
        cells[c].append(index_at(t, ray, c))

    i, j, k = (xp.concatenate(cells[a]) for a in range(3))
    return xp.concatenate(rays), voxel_id(i, j, k, dims)


def _planes_between(xp, start, end):
    """The whole numbers strictly between `start` and `end`, for every ray.

    Returns (ray, plane): which ray, and which plane it crosses. Plane p is the
    face between voxel p - 1 and voxel p. Each ray crosses a different number
    of planes, hence the repeat / running-count shuffle to lay them all out in
    one flat array.
    """
    first = xp.floor(xp.minimum(start, end)) + 1
    last = xp.ceil(xp.maximum(start, end)) - 1
    count = xp.integers(xp.clip(last - first + 1, 0, None))
    ray = xp.repeat(xp.arange(count.shape[0]), count)
    run_start = xp.cumsum(count) - count          # where each ray's run begins
    nth = xp.arange(ray.shape[0]) - run_start[ray]  # 0, 1, 2, ... within the run
    return ray, first[ray] + nth


# -- flat voxel ids ----------------------------------------------------------
def voxel_id(i, j, k, dims):
    """(i, j, k) -> one integer, same layout as the C++ (ix*N*N + iy*N + iz)."""
    _, ny, nz = dims
    return (i * ny + j) * nz + k


def voxel_ijk(ids, dims):
    """Inverse of voxel_id."""
    _, ny, nz = dims
    return ids // (ny * nz), (ids // nz) % ny, ids % nz
