"""Frustum overlap analysis — "how many cameras see this bit of space?"

Given the solid frustums of a scene (see ``SceneSource.frustum_volumes``), this
walks a regular 3D grid and counts, for every cell, how many frustums contain
it. The result is one voxel record per covered cell, coloured by that count:

    0 -> nobody sees it        3 -> triple coverage
    1 -> one camera            4 -> quadruple coverage (and above, clamped)
    2 -> two cameras overlap

``PyDeckMap`` turns those records into a ``ColumnLayer``, which is a *real*
extruded box in 3D (unlike PolygonLayer, it does not rely on a 2D
triangulation, so it stays correct for frustums that point steeply up).

Why a grid instead of exact polyhedron intersection?
----------------------------------------------------
Exact intersection of k convex frustums is doable (clip 5k half-spaces), but
the resulting faces are often near-vertical, and deck.gl's PolygonLayer
triangulates polygons in 2D — vertical faces collapse to a line and vanish. A
grid sidesteps that entirely, scales to any camera count, and the resolution is
one knob you control (``OVERLAP_CELL_M``).

It is also fast: rather than testing every cell against every plane, each
(x, y) column is solved *analytically*. A frustum is an intersection of
half-spaces ``n·p >= d``; for a fixed x and y each one collapses to a simple
bound on z, so a whole column of cells costs ~6 comparisons instead of one test
per cell. A four-camera scene resolves in milliseconds.

No third-party dependencies — standard library only.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

Vec3 = tuple[float, float, float]
Plane = tuple[float, float, float, float]  # (nx, ny, nz, d) meaning n·p >= d

# Colour per overlap count, RGBA. Opacity climbs with the count so the
# heavily-observed core reads through the lighter single-coverage haze around
# it. Index 0 is only ever used when min_count == 0.
DEFAULT_PALETTE: list[list[int]] = [
    [70, 80, 100, 18],     # 0 — seen by nobody
    [60, 130, 255, 42],    # 1 — one camera        (blue)
    [60, 220, 160, 80],    # 2 — two overlap       (green)
    [255, 190, 60, 125],   # 3 — three overlap     (amber)
    [255, 70, 120, 175],   # 4 — four or more      (red)
]

_METRES_PER_DEG_LAT = 111_320.0


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


class FrustumOverlap:
    """Counts frustum coverage on a 3D grid and emits coloured voxel records.

    Parameters
    ----------
    volumes
        Records from ``SceneSource.frustum_volumes()``: ``{"camera_id", "apex":
        [lng, lat, alt], "corners": [[lng, lat, alt] x4]}``. Corners must run in
        cyclic order around the far face and must **not** be clipped to the
        ground — clipping is applied here via ``z_min``, which keeps each
        frustum a proper convex solid.
    center
        ``{"longitude", "latitude"}`` — the local tangent-plane origin.
    cell_m
        Voxel edge length in metres. ``0`` (default) picks a size that keeps the
        output under ``max_voxels``.
    min_count
        Lowest coverage count to draw. ``1`` shows every observed cell; ``2``
        shows only genuine overlaps; ``0`` also fills the empty space (noisy,
        and only sensible on a small scene).
    max_count
        Counts at or above this clamp to the top colour ("4+").
    z_min, z_max
        Altitude band, in metres, to analyse. ``z_max=None`` derives it from the
        frustums themselves.
    """

    def __init__(
        self,
        volumes: Iterable[dict[str, Any]],
        center: dict[str, float],
        *,
        cell_m: float = 0.0,
        min_count: int = 1,
        max_count: int = 4,
        max_voxels: int = 90_000,
        z_min: float = 0.0,
        z_max: float | None = None,
        palette: list[list[int]] | None = None,
    ):
        self.lat0 = float(center["latitude"])
        self.lng0 = float(center["longitude"])
        self._m_per_deg_lng = _METRES_PER_DEG_LAT * math.cos(math.radians(self.lat0)) or 1.0

        self.cell_m = float(cell_m)
        self.min_count = max(0, int(min_count))
        self.max_count = max(1, int(max_count))
        self.max_voxels = max(1_000, int(max_voxels))
        self.z_min = float(z_min)
        self.z_max = z_max
        self.palette = palette or DEFAULT_PALETTE

        self._frusta: list[tuple[list[Plane], tuple[float, ...]]] = []
        self._bounds: tuple[float, ...] | None = None
        self._prepare(volumes)

    # -- coordinate conversion (local ENU metres <-> lng/lat/alt) ----------
    def _to_local(self, lng: float, lat: float, alt: float) -> Vec3:
        return (
            (lng - self.lng0) * self._m_per_deg_lng,
            (lat - self.lat0) * _METRES_PER_DEG_LAT,
            alt,
        )

    def _to_lnglat(self, east: float, north: float) -> tuple[float, float]:
        return (
            self.lng0 + east / self._m_per_deg_lng,
            self.lat0 + north / _METRES_PER_DEG_LAT,
        )

    # -- setup -------------------------------------------------------------
    @staticmethod
    def _planes_for(apex: Vec3, corners: list[Vec3]) -> list[Plane]:
        """The five inward half-spaces of a pyramid: 4 sides + the far face."""
        verts = [apex, *corners]
        # The centroid of a convex solid's vertices is strictly inside it, which
        # is all we need to decide which way each normal should face.
        interior = (
            sum(v[0] for v in verts) / len(verts),
            sum(v[1] for v in verts) / len(verts),
            sum(v[2] for v in verts) / len(verts),
        )

        faces = [(apex, corners[i], corners[(i + 1) % 4]) for i in range(4)]
        faces.append((corners[0], corners[1], corners[2]))  # far plane

        planes: list[Plane] = []
        for a, b, c in faces:
            n = _cross(_sub(b, a), _sub(c, a))
            length = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
            if length < 1e-9:
                continue  # degenerate face, skip it
            nx, ny, nz = n[0] / length, n[1] / length, n[2] / length
            d = nx * a[0] + ny * a[1] + nz * a[2]
            if nx * interior[0] + ny * interior[1] + nz * interior[2] < d:
                nx, ny, nz, d = -nx, -ny, -nz, -d  # flip to point inward
            planes.append((nx, ny, nz, d))
        return planes

    def _prepare(self, volumes: Iterable[dict[str, Any]]) -> None:
        lo = [math.inf] * 3
        hi = [-math.inf] * 3

        for vol in volumes:
            apex_w = vol.get("apex")
            corners_w = vol.get("corners") or []
            if not apex_w or len(corners_w) != 4:
                continue
            apex = self._to_local(*apex_w)
            corners = [self._to_local(*c) for c in corners_w]
            planes = self._planes_for(apex, corners)
            if len(planes) < 4:
                continue

            pts = [apex, *corners]
            fmin = [min(p[i] for p in pts) for i in range(3)]
            fmax = [max(p[i] for p in pts) for i in range(3)]
            self._frusta.append((planes, (*fmin, *fmax)))
            for i in range(3):
                lo[i] = min(lo[i], fmin[i])
                hi[i] = max(hi[i], fmax[i])

        if not self._frusta:
            return

        # Clamp the analysed band to the requested altitude window.
        lo[2] = max(lo[2], self.z_min)
        hi[2] = min(hi[2], self.z_max) if self.z_max is not None else hi[2]
        if hi[2] <= lo[2]:
            self._frusta = []
            return
        self._bounds = (*lo, *hi)

    def _auto_cell(self) -> float:
        """A starting cell size that puts the grid roughly at the budget."""
        if self.cell_m > 0:
            return self.cell_m
        assert self._bounds is not None
        minx, miny, minz, maxx, maxy, maxz = self._bounds
        volume = max((maxx - minx) * (maxy - miny) * (maxz - minz), 1.0)
        # Frustums fill maybe a third of their bounding box, so aim the raw grid
        # a little above the voxel budget.
        raw = (volume / (self.max_voxels * 2.5)) ** (1.0 / 3.0)
        # Round up to a readable number (5, 10, 25, 50, 100, 250, ...).
        for nice in (1, 2, 5, 10, 25, 50, 100, 150, 200, 250, 500, 750, 1000, 2000):
            if raw <= nice:
                return float(nice)
        return float(math.ceil(raw / 1000.0) * 1000)

    # -- the actual work ---------------------------------------------------
    def _count(self, cell: float) -> dict[tuple[int, int, int], int]:
        """Coverage count per grid cell, keyed by integer lattice index.

        The lattice is anchored at local (0, 0, 0) so every frustum lands on the
        same cells regardless of its own bounding box.
        """
        assert self._bounds is not None
        z_lo_global = self._bounds[2]
        z_hi_global = self._bounds[5]
        counts: dict[tuple[int, int, int], int] = {}
        floor = math.floor
        ceil = math.ceil

        for planes, (minx, miny, _minz, maxx, maxy, _maxz) in self._frusta:
            for ix in range(floor(minx / cell), floor(maxx / cell) + 1):
                x = (ix + 0.5) * cell
                for iy in range(floor(miny / cell), floor(maxy / cell) + 1):
                    y = (iy + 0.5) * cell

                    # Collapse every half-space to a bound on z for this column.
                    lo, hi = z_lo_global, z_hi_global
                    blocked = False
                    for nx, ny, nz, d in planes:
                        rhs = d - nx * x - ny * y
                        if -1e-12 < nz < 1e-12:
                            if rhs > 1e-9:      # 0 >= rhs is false: column misses
                                blocked = True
                                break
                        elif nz > 0:
                            bound = rhs / nz
                            if bound > lo:
                                lo = bound
                        else:
                            bound = rhs / nz
                            if bound < hi:
                                hi = bound
                    if blocked or lo > hi:
                        continue

                    # Cells whose centre falls inside [lo, hi].
                    iz0 = ceil(lo / cell - 0.5)
                    iz1 = floor(hi / cell - 0.5)
                    for iz in range(iz0, iz1 + 1):
                        key = (ix, iy, iz)
                        counts[key] = counts.get(key, 0) + 1
        return counts

    def voxels(self) -> list[dict[str, Any]]:
        """Voxel records: ``{position: [lng, lat, z_base], elevation, count, color}``.

        ``position``'s third component is the *base* altitude of the box and
        ``elevation`` its height, which is exactly how deck.gl's ColumnLayer
        reads them.
        """
        if not self._frusta or self._bounds is None:
            return []

        cell = self._auto_cell()
        counts = self._count(cell)

        # If the scene is denser than expected, coarsen until it fits. Counting
        # is cheap; shipping a million records over the socket is not.
        attempts = 0
        while attempts < 4 and self._emitted_count(counts) > self.max_voxels:
            cell *= 2.0
            counts = self._count(cell)
            attempts += 1

        self.cell_used = cell
        palette = self.palette
        top = min(self.max_count, len(palette) - 1)
        out: list[dict[str, Any]] = []

        keys: Iterable[tuple[int, int, int]]
        if self.min_count == 0:
            keys = self._all_cells(cell)
        else:
            keys = counts.keys()

        for key in keys:
            count = counts.get(key, 0)
            if count < self.min_count:
                continue
            shade = min(count, top)
            ix, iy, iz = key
            lng, lat = self._to_lnglat((ix + 0.5) * cell, (iy + 0.5) * cell)
            out.append(
                {
                    "position": [round(lng, 7), round(lat, 7), round(iz * cell, 1)],
                    "elevation": cell,
                    "count": count,
                    "color": palette[shade],
                }
            )
        return out

    def _emitted_count(self, counts: dict[tuple[int, int, int], int]) -> int:
        if self.min_count == 0:
            return len(counts)  # the 0-fill is bounded separately by _all_cells
        return sum(1 for c in counts.values() if c >= self.min_count)

    def _all_cells(self, cell: float):
        """Every cell of the global grid — only used when min_count == 0."""
        assert self._bounds is not None
        minx, miny, minz, maxx, maxy, maxz = self._bounds
        floor = math.floor
        for ix in range(floor(minx / cell), floor(maxx / cell) + 1):
            for iy in range(floor(miny / cell), floor(maxy / cell) + 1):
                for iz in range(floor(minz / cell), floor(maxz / cell) + 1):
                    yield (ix, iy, iz)

    def legend(self) -> list[dict[str, Any]]:
        """Palette description for the sidebar legend.

        Only the levels actually drawn, so the legend can't advertise a colour
        that never appears on the map.
        """
        top = min(self.max_count, len(self.palette) - 1)
        return [
            {
                "count": i,
                "label": f"{i}+" if i == top else str(i),
                "color": self.palette[i],
            }
            for i in range(self.min_count, top + 1)
        ]
