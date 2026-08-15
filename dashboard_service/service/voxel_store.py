"""Dumb voxel store.

It does almost nothing on purpose. You hand it voxels with values (from the
detection server); it holds them; if a voxel isn't refreshed within
`reset_after` seconds it goes back to 0 (i.e. disappears). It also turns the
current voxels into a deck.gl ColumnLayer so the dashboard can draw them.

No fusion, no probability math, no coordinate cleverness. Value is whatever you
send — the colour just scales with it.
"""

from __future__ import annotations

import time
from typing import Any

from voxel_grid import CELL_M, VoxelGrid


def value_color(value: float, vmin: float = 0.0, vmax: float = 1.0) -> list[int]:
    """Map a value to an RGBA colour: low = blue/faint, high = red/solid."""
    if vmax <= vmin:
        t = 1.0
    else:
        t = (value - vmin) / (vmax - vmin)
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    # blue -> cyan -> yellow -> red, alpha rising with value
    if t < 0.5:
        u = t / 0.5
        r, g, b = int(40 + 0 * u), int(90 + 130 * u), int(200 - 20 * u)
    else:
        u = (t - 0.5) / 0.5
        r, g, b = int(40 + 200 * u), int(220 - 160 * u), int(180 - 120 * u)
    a = int(60 + 165 * t)
    return [r, g, b, a]


class VoxelStore:
    """Holds voxel values; auto-resets stale ones to 0."""

    def __init__(
        self,
        grid: VoxelGrid | None = None,
        reset_after: float = 3.0,
        layer_id: str = "voxels",
    ):
        self.grid = grid or VoxelGrid()
        self.reset_after = float(reset_after)
        self.layer_id = layer_id
        # key "i,j,k" -> (value, last_update_time)
        self._cells: dict[str, tuple[float, float]] = {}

    def set_grid(self, grid: VoxelGrid) -> None:
        """Swap the grid (e.g. when a new scene loads). Keeps values."""
        self.grid = grid

    # -- receiving voxels --------------------------------------------------
    def update(self, voxels: dict[str, float]) -> None:
        """Set voxel values. ``voxels`` maps "i,j,k" -> value.

        A value of 0 (or less) removes the voxel. Anything else (re)sets it and
        refreshes its timer.
        """
        now = time.monotonic()
        for key, value in voxels.items():
            if value is None or value <= 0:
                self._cells.pop(key, None)
            else:
                self._cells[key] = (float(value), now)

    def clear(self) -> None:
        self._cells.clear()

    # -- the auto-reset ----------------------------------------------------
    def _expire(self) -> None:
        """Drop voxels that haven't been refreshed within reset_after seconds."""
        if self.reset_after <= 0:
            return
        now = time.monotonic()
        dead = [k for k, (_, t) in self._cells.items() if now - t > self.reset_after]
        for k in dead:
            del self._cells[k]

    def is_empty(self) -> bool:
        self._expire()
        return not self._cells

    def __len__(self) -> int:
        self._expire()
        return len(self._cells)

    # -- drawing -----------------------------------------------------------
    def to_layer_spec(self) -> dict[str, Any]:
        """Current voxels as a deck.gl ColumnLayer spec.

        Cubes are drawn edge-to-edge (the column radius is sized so a square
        column exactly fills a CELL_M cell), so a filled region reads as solid
        touching cubes — like a Rubik's cube — not scattered pillars.
        """
        self._expire()
        cell = self.grid.cell
        # so the square column touches its neighbours: for a 4-gon column at 45°,
        # the flat-to-flat width equals radius*sqrt(2); we want that == cell.
        radius = cell / 1.41421356

        data = []
        for key, (value, _) in self._cells.items():
            ijk = VoxelGrid.unkey(key)
            lng, lat, base = self.grid.base_lnglat(ijk)
            data.append(
                {
                    "position": [round(lng, 7), round(lat, 7), round(base, 2)],
                    "elevation": cell,          # each cube is exactly one cell tall
                    "value": round(value, 4),
                    "color": value_color(value),
                }
            )
        return {
            "id": self.layer_id,
            "deck_type": "ColumnLayer",
            "data": data,
            "props": {
                "diskResolution": 4,   # square cross-section
                "angle": 45,
                "radius": radius,
                "extruded": True,
                "elevationScale": 1.0,
                "material": False,
                "pickable": True,
            },
        }
