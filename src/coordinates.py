"""
coordinates.py
--------------
A small abstraction so the whole library can run in EITHER:

  * "mock" / local mode  -> positions are plain world metres (x, y, z), or
  * "gps" mode           -> positions are geodetic (lat, lon, alt) that get
                            projected into a local ENU frame anchored at the
                            scene origin.

Everything downstream (Camera, Scene, Visualizer) only ever deals with local
world coordinates in metres. The CoordinateSystem is the single place that
knows how to turn whatever the user gave us into that world frame, and back.
"""

from __future__ import annotations
from dataclasses import dataclass
import numpy as np

from src.geometry import geodetic_to_enu, enu_to_geodetic


@dataclass
class CoordinateSystem:
    """
    mode == "mock":  to_world / from_world are identity (input already metres).
    mode == "gps" :  an anchor (lat0, lon0, alt0) defines the local ENU plane;
                     to_world projects geodetic -> ENU metres.
    """
    mode: str = "mock"            # "mock" or "gps"
    origin: tuple | None = None   # (lat0, lon0, alt0) required when mode == "gps"

    def __post_init__(self):
        if self.mode not in ("mock", "gps"):
            raise ValueError(f"mode must be 'mock' or 'gps', got {self.mode!r}")
        if self.mode == "gps" and self.origin is None:
            raise ValueError("gps mode requires origin=(lat0, lon0, alt0)")

    @property
    def is_gps(self) -> bool:
        return self.mode == "gps"

    def to_world(self, position) -> np.ndarray:
        """
        Turn a user-supplied position into local world metres [x, y, z].
        - mock: position is already [x, y, z]
        - gps : position is [lat, lon, alt]
        """
        p = np.asarray(position, dtype=np.float64)
        if self.mode == "mock":
            return p.astype(np.float32)
        lat, lon, alt = p
        return geodetic_to_enu(lat, lon, alt, *self.origin)

    def from_world(self, world):
        """
        Inverse of to_world.
        - mock: returns [x, y, z]
        - gps : returns [lat, lon, alt]
        """
        w = np.asarray(world, dtype=np.float64)
        if self.mode == "mock":
            return w.astype(np.float32)
        return np.array(enu_to_geodetic(w[0], w[1], w[2], *self.origin),
                        dtype=np.float64)

    def label(self) -> str:
        if self.mode == "mock":
            return "local metres (mock)"
        return f"GPS ENU @ origin {self.origin}"
