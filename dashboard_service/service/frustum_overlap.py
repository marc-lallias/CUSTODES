"""Frustum overlap = which cubes of the grid are seen by 2+ cameras.

Simple and literal: walk the voxel grid, and for each cube test whether its
centre is inside each camera's frustum. Count how many frustums contain it.
Keep the cubes with count >= min_count and colour them by that count. Because we
draw the actual grid cubes (same CELL_M lattice as everything else), the
overlap region comes out as solid touching cubes — the parts of a Rubik's cube
that lie in the shared volume — sitting at the right altitude.

A frustum is a solid pyramid (apex + 4 far corners). "Inside" means the point is
on the inner side of all five faces (4 sides + far plane). Standard convex test.

No analytic column tricks, no separate lattice, no ground clipping hacks — the
cubes are the grid's cubes, so they can't end up under the floor.
"""

from __future__ import annotations

from typing import Any

from voxel_grid import VoxelGrid

Vec3 = tuple[float, float, float]

# Colour per coverage count. Index by count (clamped). 0/1 unused when
# min_count >= 2. Blue-ish low, hot high, alpha climbing so the deep-overlap
# core reads through the lighter shells around it.
PALETTE: list[list[int]] = [
    [70, 80, 100, 40],     # 0 (unused normally)
    [60, 130, 255, 70],    # 1 seen by one camera
    [60, 220, 160, 120],   # 2 two cameras overlap
    [255, 190, 60, 170],   # 3 three
    [255, 70, 120, 210],   # 4+ four or more
]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class FrustumOverlap:
    """Counts, per grid cube, how many frustums contain it."""

    def __init__(
        self,
        volumes: list[dict[str, Any]],
        grid: VoxelGrid,
        *,
        min_count: int = 2,
        max_count: int = 4,
        max_cubes: int = 60_000,
    ):
        self.grid = grid
        self.min_count = max(1, int(min_count))
        self.max_count = max(1, int(max_count))
        self.max_cubes = max(1_000, int(max_cubes))
        self.step = 1  # cube-index stride; raised if the region is too big
        ok = [v for v in volumes if self._ok(v)]
        self._frusta = [self._planes(v) for v in ok]
        # keep each frustum's 5 vertices (apex + 4 corners) in local metres, so
        # we can bound the region to search instead of the whole scene box.
        self._verts = [
            [self._to_local(v["apex"]), *[self._to_local(c) for c in v["corners"]]]
            for v in ok
        ]

    @staticmethod
    def _ok(vol: dict) -> bool:
        return bool(vol.get("apex")) and len(vol.get("corners") or []) == 4

    def _planes(self, vol: dict) -> list[tuple[Vec3, float]]:
        """Five inward faces as (normal, offset): a point p is inside the face
        when dot(normal, p) >= offset. All local metres."""
        apex = self._to_local(vol["apex"])
        corners = [self._to_local(c) for c in vol["corners"]]
        verts = [apex, *corners]
        inside = tuple(sum(v[i] for v in verts) / len(verts) for i in range(3))

        faces = [(apex, corners[i], corners[(i + 1) % 4]) for i in range(4)]
        faces.append((corners[0], corners[1], corners[2]))  # far plane

        planes = []
        for a, b, c in faces:
            n = _cross(_sub(b, a), _sub(c, a))
            if _dot(n, n) < 1e-12:
                continue
            off = _dot(n, a)
            # flip so the interior centroid satisfies dot(n, inside) >= off
            if _dot(n, inside) < off:
                n = (-n[0], -n[1], -n[2])
                off = -off
            planes.append((n, off))
        return planes

    def _to_local(self, lnglat: list[float]) -> Vec3:
        """Frustum corner [lng, lat, alt] -> local metres, inverse of the grid's
        flat-earth mapping so it lines up with the cubes."""
        import math
        lat0, lon0, alt0 = self.grid.origin
        lng, lat, alt = lnglat
        x = (lng - lon0) * (111_320.0 * math.cos(math.radians(lat0)) or 1.0)
        y = (lat - lat0) * 111_320.0
        return (x, y, alt - alt0)

    @staticmethod
    def _inside(p: Vec3, planes: list[tuple[Vec3, float]]) -> bool:
        for n, off in planes:
            if _dot(n, p) < off - 1e-6:
                return False
        return True

    def _index_bounds(self) -> tuple[int, int, int, int, int, int] | None:
        """Cube-index box that encloses all frustum vertices, clamped to the
        grid. Walking only this instead of the whole scene is the difference
        between a few thousand cubes and tens of millions on a large scene."""
        g = self.grid
        lo = [float("inf")] * 3
        hi = [float("-inf")] * 3
        for verts in self._verts:
            for v in verts:
                for a in range(3):
                    lo[a] = min(lo[a], v[a])
                    hi[a] = max(hi[a], v[a])
        if lo[0] == float("inf"):
            return None

        # local metres -> cube index, via the grid's own origin corner
        def idx(x, y, z):
            return (
                int((x - g.x0) // g.cell),
                int((y - g.y0) // g.cell),
                int((z - g.z0) // g.cell),
            )

        i0, j0, k0 = idx(lo[0], lo[1], lo[2])
        i1, j1, k1 = idx(hi[0], hi[1], hi[2])
        # clamp to the grid and pad by one cube so we don't miss edge cells
        i0 = max(0, min(i0, g.nx - 1) - 1); i1 = max(0, min(i1 + 1, g.nx - 1))
        j0 = max(0, min(j0, g.ny - 1) - 1); j1 = max(0, min(j1 + 1, g.ny - 1))
        k0 = max(0, min(k0, g.nz - 1) - 1); k1 = max(0, min(k1 + 1, g.nz - 1))
        return (i0, i1, j0, j1, k0, k1)

    def voxels(self) -> list[dict[str, Any]]:
        """One record per covered cube: position (base), elevation, count, colour.

        Only cubes within the frustums' bounding box are tested — the rest of
        the scene volume is empty space no camera sees. If even that region is
        huge (a km-scale scene at a small cell size), the cube stride is raised
        so the result stays under ``max_cubes``; each drawn cube then represents
        a ``step``-sized block. Raise CELL_M in config for a permanently coarser
        grid on large scenes."""
        if not self._frusta:
            return []

        bounds = self._index_bounds()
        if bounds is None:
            return []
        i0, i1, j0, j1, k0, k1 = bounds

        # How many cubes would we walk? If too many, stride over them.
        span_i = i1 - i0 + 1
        span_j = j1 - j0 + 1
        span_k = k1 - k0 + 1
        total = span_i * span_j * span_k
        step = 1
        while (span_i // step + 1) * (span_j // step + 1) * (span_k // step + 1) > self.max_cubes:
            step += 1
        self.step = step

        cell = self.grid.cell
        block = cell * step               # size of a drawn (possibly merged) cube
        top = min(self.max_count, len(PALETTE) - 1)
        out: list[dict[str, Any]] = []

        for i in range(i0, i1 + 1, step):
            for j in range(j0, j1 + 1, step):
                for k in range(k0, k1 + 1, step):
                    ijk = (i, j, k)
                    cx, cy, base = self.grid.base_local(ijk)
                    # test the centre of the block, not just the first cube
                    centre = (
                        cx + (step - 1) * cell * 0.5,
                        cy + (step - 1) * cell * 0.5,
                        base + block * 0.5,
                    )

                    count = 0
                    for planes in self._frusta:
                        if self._inside(centre, planes):
                            count += 1
                    if count < self.min_count:
                        continue

                    # draw from the block's min corner so blocks tile
                    bx = cx - cell * 0.5 + block * 0.5
                    by = cy - cell * 0.5 + block * 0.5
                    lng, lat, base_alt = self.grid.to_lnglat(bx, by, base)
                    out.append(
                        {
                            "position": [round(lng, 7), round(lat, 7), round(base_alt, 2)],
                            "elevation": block,
                            "count": count,
                            "color": PALETTE[min(count, top)],
                        }
                    )
        return out

    def legend(self) -> list[dict[str, Any]]:
        top = min(self.max_count, len(PALETTE) - 1)
        return [
            {"count": c, "label": f"{c}+" if c == top else str(c), "color": PALETTE[c]}
            for c in range(self.min_count, top + 1)
        ]
