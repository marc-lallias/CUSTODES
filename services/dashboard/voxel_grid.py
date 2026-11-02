"""Dead-simple voxel grid.

Fill the scene's box with cubes of side CELL_M. That's it.

The scene is a box: a `center` [x, y, z] and a `size` [sx, sy, sz], both in
metres, in the scene's local frame (x=east, y=north, z=up from an origin). We
chop that box into a regular lattice of CELL_M cubes and address each cube by an
integer triple (i, j, k). No curvature, no fusion, no cleverness.

The one unavoidable bit of math: the map (deck.gl / MapLibre) wants longitude /
latitude, so there's a single linear helper to turn local metres into lng/lat
using the scene origin. It's a flat-earth approximation and that is completely
fine at the scale of one scene.

Cell (i, j, k) covers, in local metres:
    x in [x0 + i*CELL, x0 + (i+1)*CELL)
    y in [y0 + j*CELL, y0 + (j+1)*CELL)
    z in [z0 + k*CELL, z0 + (k+1)*CELL)
where (x0, y0, z0) is the box's min corner. Cells tile the volume with no gaps,
like the little cubes in a Rubik's cube.
"""

from __future__ import annotations

import math

# Cube edge length in metres. The one knob.
CELL_M = 10.0

_M_PER_DEG_LAT = 111_320.0


class VoxelGrid:
    """A box of scene_d chopped into CELL_M cubes."""

    def __init__(self, scene_dict: dict | None = None, cell_m: float = CELL_M):
        scene_dict = scene_dict or {}
        self.cell = float(cell_m)

        # Box centre and size in local metres (defaults give a modest box so the
        # thing still works with no scene loaded). `size` may be a single number
        # (a cube: same extent on every axis) or a list [sx, sy, sz].
        cx, cy, cz = scene_dict.get("center", [0.0, 0.0, 0.0])
        raw_size = scene_dict.get("size", [200.0, 200.0, 100.0])
        if isinstance(raw_size, (int, float)):
            sx = sy = sz = float(raw_size)
        else:
            sx, sy, sz = raw_size
        self.center_local = (float(cx), float(cy), float(cz))
        self.size = (float(sx), float(sy), float(sz))

        # Min corner of the box (where cell (0,0,0) starts).
        self.x0 = cx - sx / 2.0
        self.y0 = cy - sy / 2.0
        z_bottom = cz - sz / 2.0
        z_top = cz + sz / 2.0
        # Never let the box floor drop below ground (local z = 0), so no cube is
        # ever drawn under the surface. If the scene's box starts below ground,
        # we simply begin the cubes at ground level.
        self.z0 = max(z_bottom, 0.0)
        z_height = max(z_top - self.z0, self.cell)

        # Number of cells along each axis (at least 1).
        self.nx = max(1, math.ceil(sx / self.cell))
        self.ny = max(1, math.ceil(sy / self.cell))
        self.nz = max(1, math.ceil(z_height / self.cell))

        # Origin for the local->lng/lat conversion: [lat, lon, alt].
        coords = scene_dict.get("coords") or {}
        origin = coords.get("origin") if isinstance(coords, dict) else None
        self.origin = list(origin) if origin else [0.0, 0.0, 0.0]  # [lat, lon, alt]

    # -- indexing ----------------------------------------------------------
    def index_of_local(self, x: float, y: float, z: float) -> tuple[int, int, int]:
        """Which cube contains this local-metres point. Plain floor division."""
        return (
            int(math.floor((x - self.x0) / self.cell)),
            int(math.floor((y - self.y0) / self.cell)),
            int(math.floor((z - self.z0) / self.cell)),
        )

    def in_bounds(self, ijk: tuple[int, int, int]) -> bool:
        i, j, k = ijk
        return 0 <= i < self.nx and 0 <= j < self.ny and 0 <= k < self.nz

    def cell_count(self) -> int:
        return self.nx * self.ny * self.nz

    # -- cube geometry (for drawing) ---------------------------------------
    def base_local(self, ijk: tuple[int, int, int]) -> tuple[float, float, float]:
        """The (x, y) centre and z FLOOR of cube (i,j,k), in local metres.

        deck.gl's ColumnLayer draws a column from a base altitude upward, so we
        give the centre in x/y and the bottom in z; height is just `cell`.
        """
        i, j, k = ijk
        x = self.x0 + (i + 0.5) * self.cell
        y = self.y0 + (j + 0.5) * self.cell
        z = self.z0 + k * self.cell
        return (x, y, z)

    # -- local metres -> lng/lat (the only geo math, kept trivial) ---------
    def to_lnglat(self, x: float, y: float, z: float = 0.0) -> list[float]:
        """Local metres (east, north, up) -> [lng, lat, alt]. Flat-earth."""
        lat0, lon0, alt0 = self.origin
        lat = lat0 + y / _M_PER_DEG_LAT
        lon = lon0 + x / (_M_PER_DEG_LAT * math.cos(math.radians(lat0)) or 1.0)
        return [lon, lat, alt0 + z]

    def base_lnglat(self, ijk: tuple[int, int, int]) -> list[float]:
        """Cube base as [lng, lat, alt] — ready for a ColumnLayer record."""
        x, y, z = self.base_local(ijk)
        return self.to_lnglat(x, y, z)

    # -- keys for the wire -------------------------------------------------
    @staticmethod
    def key(ijk: tuple[int, int, int]) -> str:
        return f"{ijk[0]},{ijk[1]},{ijk[2]}"

    @staticmethod
    def unkey(s: str) -> tuple[int, int, int]:
        i, j, k = s.split(",")
        return (int(i), int(j), int(k))

    def all_cells(self):
        """Every cube in the box, as (i, j, k)."""
        for i in range(self.nx):
            for j in range(self.ny):
                for k in range(self.nz):
                    yield (i, j, k)
