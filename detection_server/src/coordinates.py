"""
coordinates.py
--------------
GPS coordinate system. Downstream code (Camera, Scene, Visualizer) only ever
deals with local world coordinates in metres. The CoordinateSystem is the
single place that knows how to turn (lat, lon, alt) into that world frame and
back.
"""

from __future__ import annotations
from dataclasses import dataclass
import numpy as np

from src.geometry import geodetic_to_enu, enu_to_geodetic


@dataclass
class CoordinateSystem:
    """
    A GPS anchor (lat0, lon0, alt0) defines a local ENU tangent plane.
    ``to_world`` projects geodetic -> ENU metres; ``from_world`` inverts.
    """
    origin: tuple  # (lat0, lon0, alt0)

    def to_world(self, position) -> np.ndarray:
        """Convert [lat, lon, alt] -> local world metres [x, y, z]."""
        p = np.asarray(position, dtype=np.float64)
        lat, lon, alt = p
        return geodetic_to_enu(lat, lon, alt, *self.origin)

    def from_world(self, world) -> np.ndarray:
        """Convert local world metres [x, y, z] -> [lat, lon, alt]."""
        w = np.asarray(world, dtype=np.float64)
        return np.array(enu_to_geodetic(w[0], w[1], w[2], *self.origin),
                        dtype=np.float64)

    def label(self) -> str:
        return f"GPS ENU @ origin {self.origin}"
