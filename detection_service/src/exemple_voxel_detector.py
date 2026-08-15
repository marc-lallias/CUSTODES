"""Detection-server side: stream occupancy-probability voxels as deltas.

Runs wherever detection lives. Your detector produces an **occupancy
probability** per cell; this diffs each frame against the last one sent and
emits only what moved, so the web server can fuse/merge it (see voxel_store).

Two ways in, matching how detectors actually emit:

1. ``update_from_cells({(i,j,k): probability})`` — the primary path. Your grid
   already speaks cell indices; just make sure you binned with
   ``grid.index_of`` so the keys line up with the web server's lattice.

2. ``update_from_measurements([(lat, lon, alt, probability), ...])`` — a
   convenience when you have point measurements with a probability each. Points
   in the same cell are combined by ``point_combine`` (max by default; use a
   callable for anything fancier) before diffing.

Change detection uses an epsilon: a probability that barely moved (< ``eps``)
isn't re-sent, which keeps the stream quiet when the scene is stable.

Wire format (one update), matching VoxelStore.ingest()::

    {
      "layer_id": "voxels",
      "grid_version": 1,          # guard against a stale lattice
      "cell_m": 10.0,
      "changed": {"3,5,0": 0.82, "3,6,0": 0.41},   # key -> probability
      "removed": ["2,5,0"],       # cells that dropped below threshold
      "seq": 137
    }

Indices, not coordinates, go on the wire; the receiver rebuilds geometry from
the shared grid, so the two servers cannot disagree about where a cell is.

Note on fusion location: this file just reports what each frame observed. Whether
successive frames *accumulate* (Bayesian occupancy) or *overwrite* is decided by
the web-server store's ``combine`` policy, so all clients see one coherent grid.
Send whatever your detector believes right now; let the store fuse over time.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from voxel_grid import GRID, VoxelGrid


def _clamp01(p: float) -> float:
    return 0.0 if p < 0.0 else 1.0 if p > 1.0 else p


class VoxelStream:
    """Diffs successive occupancy frames and produces deltas to broadcast.

    Parameters
    ----------
    grid
        The shared lattice — must match the web server's.
    send_threshold
        Cells at or below this probability are considered empty: not sent, and
        if a previously-sent cell falls to/below it, it's reported in
        ``removed``. Keep this equal to the store's ``send_threshold``.
    eps
        Minimum probability change for a cell to be re-sent — *when the server
        overwrites/maxes* (``resend_unchanged=False``). Filters out jitter.
        Ignored when ``resend_unchanged`` is True.
    resend_unchanged
        Whether to re-send a cell whose value didn't change since last frame.
        Set this to match the web-server store's ``combine``:
          * ``True``  (default) for ``"bayes"`` — the server *fuses* frames, so
            a steady observation is still fresh evidence that must be sent every
            frame to accumulate. Skipping it would freeze the cell's estimate.
          * ``False`` for ``"overwrite"`` / ``"max"`` — re-sending an unchanged
            value is redundant, so ``eps`` suppresses it to save bandwidth.
    point_combine
        For ``update_from_measurements``: how to combine multiple point
        probabilities that fall in one cell. ``"max"`` (default) or a callable
        ``(list[float]) -> float``.
    layer_id
        Must match the web-server store's ``layer_id`` ("voxels").
    """

    def __init__(
        self,
        grid: VoxelGrid = GRID,
        *,
        send_threshold: float = 0.1,
        eps: float = 0.02,
        resend_unchanged: bool = True,
        point_combine: str | Callable[[list[float]], float] = "max",
        layer_id: str = "voxels",
    ):
        self.grid = grid
        self.send_threshold = float(send_threshold)
        self.eps = float(eps)
        self.resend_unchanged = bool(resend_unchanged)
        self.point_combine = point_combine
        self.layer_id = layer_id
        self._sent: dict[str, float] = {}   # last frame sent: key -> probability
        self._seq = 0

    # -- inputs ------------------------------------------------------------
    def update_from_cells(
        self, cells: dict[tuple[int, int, int], float]
    ) -> dict[str, Any]:
        """Diff a ``{(i,j,k): probability}`` frame against the last one sent."""
        # Keep only cells above threshold, clamped.
        new: dict[str, float] = {}
        for ijk, p in cells.items():
            p = _clamp01(float(p))
            if p > self.send_threshold:
                new[VoxelGrid.key(ijk)] = p

        changed: dict[str, float] = {}
        for key, p in new.items():
            old = self._sent.get(key)
            if old is None:
                changed[key] = round(p, 4)           # first sight -> always send
            elif self.resend_unchanged:
                # Server is FUSING (Bayes): a repeated observation is fresh
                # evidence, so send it every frame even if the value is steady.
                changed[key] = round(p, 4)
            elif abs(old - p) >= self.eps:
                # Server OVERWRITES/MAXES: only a meaningful change is worth
                # re-sending; steady values are redundant.
                changed[key] = round(p, 4)

        removed = [key for key in self._sent if key not in new]

        # Advance the "last sent" frame.
        for key in new:
            self._sent[key] = new[key]
        for key in removed:
            self._sent.pop(key, None)

        self._seq += 1
        return {
            "layer_id": self.layer_id,
            "grid_version": self.grid.version,
            "cell_m": self.grid.cell_m,
            "changed": changed,
            "removed": removed,
            "seq": self._seq,
        }

    def update_from_measurements(
        self, measurements: Iterable[tuple[float, float, float, float]]
    ) -> dict[str, Any]:
        """Diff a frame of ``(lat, lon, alt, probability)`` measurements.

        Points in the same cell are combined per ``point_combine`` before the
        diff. Handy when the detector emits point occupancy rather than a grid.
        """
        buckets: dict[tuple[int, int, int], list[float]] = {}
        for lat, lon, alt, p in measurements:
            ijk = self.grid.index_of(lat, lon, alt)
            buckets.setdefault(ijk, []).append(_clamp01(float(p)))

        if callable(self.point_combine):
            reducer = self.point_combine
        elif self.point_combine == "max":
            reducer = max
        else:
            raise ValueError(f"unknown point_combine {self.point_combine!r}")

        cells = {ijk: reducer(ps) for ijk, ps in buckets.items()}
        return self.update_from_cells(cells)

    def full_state(self) -> dict[str, Any]:
        """Everything currently occupied — for a client that just connected."""
        return {
            "layer_id": self.layer_id,
            "grid_version": self.grid.version,
            "cell_m": self.grid.cell_m,
            "changed": dict(self._sent),
            "removed": [],
            "seq": self._seq,
        }


# --- Example: push occupancy updates to the web server over Socket.IO -------
#
#     import socketio, time
#     from voxel_detector import VoxelStream
#     from voxel_grid import VoxelGrid
#
#     grid = VoxelGrid(origin=(47.3220, 5.0415, 220.0), cell_m=10.0, version=1)  # MATCH web server
#     sio = socketio.Client(); sio.connect("http://webserver:5000")
#     stream = VoxelStream(grid=grid, send_threshold=0.1)
#
#     while True:
#         # Your detector: cell index -> occupancy probability for this frame.
#         cells = my_detector.occupancy_grid()      # {(i,j,k): 0.0..1.0}
#         delta = stream.update_from_cells(cells)
#         if delta["changed"] or delta["removed"]:
#             sio.emit("voxel_update", delta)
#         time.sleep(0.1)
#
# The web-server store fuses successive frames (Bayesian log-odds by default),
# so send what you believe now and let it accumulate evidence over time.
