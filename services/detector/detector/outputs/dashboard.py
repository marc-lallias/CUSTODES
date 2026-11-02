"""The dashboard.

Speaks exactly what the dashboard's own send_voxels.py speaks: a Socket.IO
client that emits

    voxel_update   {"voxels": {"i,j,k": value, ...}}     value 0..1, blue -> red
    clear_voxels   (nothing)                             on a clean shutdown

The dashboard fades cubes that stop being refreshed, so each tick simply sends
what is "on" now.

Two things to know:

  * THE DASHBOARD HAS ITS OWN GRID. Its cubes are `cell_m` wide (CELL_M in its
    voxel_grid.py, 10 m), whatever `voxel_size` the detector runs at. Keys are
    therefore re-mapped onto the dashboard's lattice: a 20 m detector voxel is
    sent as the 2x2x2 dashboard cubes it covers, a 5 m one lights the 10 m cube
    it sits in. Same sizes, same keys. Set `cell_m` to the dashboard's CELL_M.

  * THE DASHBOARD SHOWS ONE SCENE. `voxel_update` carries no scene id, so this
    output sends one scene only: the one named by `scene`, or else the first
    one it sees.

Adding a channel later (the dashboard growing a new display) is one function
in CHANNELS and one name in the config's `channels` list. Two are ready beyond
the cubes; the dashboard ignores them until it has a handler for the event:

    info        -> detector_info      voxel size, tolerance, grid, cameras (on change)
    detections  -> detection_update   object positions, every tick there are any
"""
from __future__ import annotations

import logging
import math
from dataclasses import asdict

import numpy as np

from ..config import container_hint
from ..detect import TickResult
from ..voxel_grid import CELL_M, VoxelGrid
from .base import OutputSink, register

log = logging.getLogger("detector.output")

DEFAULT_EVENTS = {
    "voxels": "voxel_update",
    "clear": "clear_voxels",
    "info": "detector_info",
    "detections": "detection_update",
}


# -- channels: (sink, result) -> (event name, payload) or None ----------------
def _voxels(sink, result):
    cubes = sink.cubes(result)
    return (sink.events["voxels"], {"voxels": cubes}) if cubes else None


def _info(sink, result):
    """Voxel size and what it tolerates. Only when it changes or after a reconnect."""
    stamp = (result.scene_id, result.grid.get("version"))
    if stamp == sink._info_sent:
        return None
    sink._info_sent = stamp
    return sink.events["info"], {k: v for k, v in result.grid.items() if k != "descriptor"}


def _detections(sink, result):
    if not result.detections and not sink._had_detections:
        return None
    sink._had_detections = bool(result.detections)
    return sink.events["detections"], {
        "scene_id": result.scene_id, "ts": round(result.ts, 3),
        "detections": [asdict(d) for d in result.detections]}


CHANNELS = {"voxels": _voxels, "info": _info, "detections": _detections}


@register("dashboard", "socketio")
class DashboardSink(OutputSink):
    kind = "dashboard"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__(options)
        o = self.options
        self.url = str(o.get("url") or "http://localhost:5000")
        self.cell_m = float(o.get("cell_m") or CELL_M)
        self.scene = o.get("scene")                          # id or name; None = first seen
        self.value = str(o.get("value") or "hits")           # hits | heat
        self.channels = list(o.get("channels") or ["voxels", "info"])
        self.max_voxels = int(o.get("max_voxels") or 4000)
        self.clear_on_exit = bool(o.get("clear_on_exit", True))
        self.events = {**DEFAULT_EVENTS, **(o.get("events") or {})}
        if "max_hz" not in o:
            self.max_hz = 10.0
        for channel in self.channels:
            if channel not in CHANNELS:
                raise ValueError(f"dashboard output: unknown channel {channel!r} "
                                 f"(have: {', '.join(CHANNELS)})")
        if self.value not in ("hits", "heat"):
            raise ValueError("dashboard output: value must be 'hits' or 'heat'")
        self._sio = None
        self._scene_id: str | None = None
        self._other_scenes: set[str] = set()
        self._info_sent = None
        self._had_detections = False
        self._grid_cache: tuple | None = None
        self._hinted = False

    # -- connection --------------------------------------------------------
    async def open(self) -> None:
        import socketio      # python-socketio; only needed when this output is used

        self._sio = socketio.AsyncClient(reconnection=False)   # retries are the base class's job
        extra = {k: self.options[k] for k in ("socketio_path", "transports", "namespaces")
                 if k in self.options}
        try:
            await self._sio.connect(self.url, wait_timeout=5, **extra)
        except Exception:
            hint = None if self._hinted else container_hint(self.url)
            if hint:
                self._hinted = True
                log.warning("output %s: hint: %s", self.name, hint)
            raise
        self._info_sent = None      # a dashboard that restarted has forgotten it

    async def goodbye(self) -> None:
        if self.clear_on_exit and self._sio is not None and self._sio.connected:
            await self._sio.emit(self.events["clear"])
            await self._sio.sleep(0.2)

    async def close(self) -> None:
        sio, self._sio = self._sio, None
        if sio is not None:
            await sio.disconnect()

    # -- one item ----------------------------------------------------------
    async def handle(self, item) -> None:
        if not self._sio.connected:
            raise ConnectionError("dashboard connection lost")
        if not isinstance(item, TickResult) or not self._is_my_scene(item):
            return
        for channel in self.channels:
            message = CHANNELS[channel](self, item)
            if message is not None:
                await self._sio.emit(*message)

    def _is_my_scene(self, result: TickResult) -> bool:
        if self.scene:
            return self.scene in (result.scene_id, result.grid.get("scene"))
        if self._scene_id is None:
            self._scene_id = result.scene_id
            log.info("output %s: showing scene %s", self.name, result.scene_id)
        if result.scene_id != self._scene_id and result.scene_id not in self._other_scenes:
            self._other_scenes.add(result.scene_id)
            log.warning("output %s: the dashboard shows one scene (%s); not sending %s. "
                        "Set `scene:` on this output to choose.", self.name,
                        self._scene_id, result.scene_id)
        return result.scene_id == self._scene_id

    # -- detector voxels -> dashboard cubes --------------------------------
    def cubes(self, result: TickResult) -> dict[str, float]:
        """{"i,j,k": value} on the DASHBOARD's lattice, strongest first, capped."""
        grid = result.grid
        if self.value == "heat":
            ijk, strength = result.heat_voxels, result.heat
            top = float(strength.max()) if len(strength) else 0.0
            values = strength / top if top > 0 else strength
        else:
            # how many of the scene's cameras agree: 2 of 4 -> 0.5, all -> 1.0
            ijk, values = result.voxels, result.hits / max(1, len(grid["cameras"]))
        if len(ijk) == 0:
            return {}

        dash = self._dashboard_grid(grid)
        size, lo = float(grid["voxel_size_m"]), grid["bounds"]["lo"]
        origin, dims = (dash.x0, dash.y0, dash.z0), (dash.nx, dash.ny, dash.nz)
        same_lattice = (abs(size - dash.cell) < 1e-9
                        and all(abs(lo[a] - origin[a]) < 1e-6 for a in range(3)))

        out: dict[str, float] = {}
        cells = ijk.tolist()
        strengths = np.clip(values, 0.0, 1.0).tolist()
        for n in np.argsort(-np.asarray(values), kind="stable").tolist():
            if len(out) >= self.max_voxels:
                break
            index, value = cells[n], round(strengths[n], 3)
            if same_lattice:
                if dash.in_bounds(tuple(index)):
                    out[VoxelGrid.key(index)] = value
                continue
            # the range of dashboard cubes this detector voxel covers, per axis
            spans = []
            for a in range(3):
                first = math.floor((lo[a] + index[a] * size - origin[a]) / dash.cell + 1e-6)
                last = math.ceil((lo[a] + (index[a] + 1) * size - origin[a]) / dash.cell - 1e-6) - 1
                spans.append(range(max(first, 0), min(last, dims[a] - 1) + 1))
            for i in spans[0]:
                for j in spans[1]:
                    for k in spans[2]:
                        key = f"{i},{j},{k}"
                        if value > out.get(key, 0.0):
                            out[key] = value
        return out

    def _dashboard_grid(self, grid: dict) -> VoxelGrid:
        """The grid the dashboard builds: the hub's scene, cut into its own CELL_M."""
        stamp = (grid.get("scene_id"), grid.get("version"))
        if self._grid_cache is None or self._grid_cache[0] != stamp:
            self._grid_cache = (stamp, VoxelGrid(grid.get("descriptor") or {}, cell_m=self.cell_m))
        return self._grid_cache[1]
