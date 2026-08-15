"""
map_manager.py
--------------
PyVista basemap: a raster image (downloaded from an XYZ tile provider such as
OSM or loaded from disk) textured onto a ground plane covering the scene cube.
"""

from __future__ import annotations
import math
import os

import numpy as np  # noqa: F401  (kept for downstream callers)


# ===================================================================== #
#  Slippy-tile maths + raster download
# ===================================================================== #
def _lonlat_to_global_px(lon: float, lat: float, zoom: int, tile_size: int = 256):
    """Web-Mercator lon/lat -> global pixel coordinates at ``zoom``."""
    siny = math.sin(math.radians(lat))
    siny = min(max(siny, -0.9999), 0.9999)
    map_size = tile_size * (2 ** zoom)
    x = (lon + 180.0) / 360.0 * map_size
    y = (0.5 - math.log((1 + siny) / (1 - siny)) / (4 * math.pi)) * map_size
    return x, y


def download_xyz_basemap(west: float, south: float, east: float, north: float,
                         zoom: int, url_template: str, out_path: str,
                         *, headers: dict | None = None,
                         tile_size: int = 256) -> str:
    """
    Download and stitch XYZ raster tiles covering a lon/lat bounding box into a
    single PNG cropped to that box. Returns ``out_path``.

    ``url_template`` uses ``{z} {x} {y}`` placeholders, e.g.
    ``"https://tile.openstreetmap.org/{z}/{x}/{y}.png"``. Requires Pillow +
    requests.
    """
    try:
        import requests
        from PIL import Image
    except ImportError as e:
        raise ImportError("download_xyz_basemap needs Pillow + requests") from e

    # global-pixel bbox (note: north has the smaller y in screen space)
    x0, y0 = _lonlat_to_global_px(west, north, zoom, tile_size)
    x1, y1 = _lonlat_to_global_px(east, south, zoom, tile_size)
    px_left, px_right = int(math.floor(x0)), int(math.ceil(x1))
    px_top, px_bottom = int(math.floor(y0)), int(math.ceil(y1))

    tx0, tx1 = px_left // tile_size, (px_right - 1) // tile_size
    ty0, ty1 = px_top // tile_size, (px_bottom - 1) // tile_size

    mosaic = Image.new("RGB", ((tx1 - tx0 + 1) * tile_size,
                               (ty1 - ty0 + 1) * tile_size))
    hdr = headers or {"User-Agent": "scene-map-manager/1.0"}
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            url = url_template.format(z=zoom, x=tx, y=ty)
            resp = requests.get(url, headers=hdr, timeout=30)
            resp.raise_for_status()
            from io import BytesIO
            tile = Image.open(BytesIO(resp.content)).convert("RGB")
            mosaic.paste(tile, ((tx - tx0) * tile_size, (ty - ty0) * tile_size))

    crop = mosaic.crop((px_left - tx0 * tile_size, px_top - ty0 * tile_size,
                        px_right - tx0 * tile_size, px_bottom - ty0 * tile_size))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    crop.save(out_path)
    return out_path


# ===================================================================== #
#  Textured ground plane
# ===================================================================== #
def build_ground_plane(scene, texture_path: str, *, z: float | None = None):
    """
    Build a PyVista ``Plane`` covering the scene cube's ground footprint and
    load ``texture_path`` as its texture. Returns ``(plane_mesh, pv_texture)``.

    The plane is positioned at world-z ``z`` (defaults to the cube floor).
    """
    import pyvista as pv

    lo, hi = scene.bounds
    if z is None:
        z = float(lo[2])
    cx, cy = float((lo[0] + hi[0]) * 0.5), float((lo[1] + hi[1]) * 0.5)
    i_size, j_size = float(hi[0] - lo[0]), float(hi[1] - lo[1])

    plane = pv.Plane(center=(cx, cy, z), direction=(0, 0, 1),
                     i_size=i_size, j_size=j_size, i_resolution=1, j_resolution=1)
    texture = pv.read_texture(texture_path)
    return plane, texture


# ===================================================================== #
#  The Basemap
# ===================================================================== #
class Basemap:
    """
    PyVista basemap: a raster image textured onto a ground plane sized to
    cover the scene cube.

    Parameters
    ----------
    scene :
        The ``Scene`` the basemap must cover. Used to derive the geographic
        extent so the imagery lines up with the cube footprint.
    offline :
        If True, use only the pre-downloaded local raster; never touch the
        network.
    raster_path :
        Path to a local raster (GeoTIFF / PNG). REQUIRED in offline mode. In
        online mode it is the output/cache path for the auto-downloaded
        raster (defaults to ``./basemap_cache/basemap.png``).
    url_template :
        XYZ raster URL template (``{z}{x}{y}``) used for online download.
        Default is OSM.
    zoom :
        XYZ zoom level for the online download.
    z :
        World-z to place the ground plane at (default: cube floor).
    """

    DEFAULT_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"

    def __init__(self, scene, *, offline: bool = False,
                 raster_path: str | None = None,
                 url_template: str | None = None,
                 zoom: int = 14, z: float | None = None):
        self.scene = scene
        self.offline = bool(offline)
        self.raster_path = raster_path or os.path.join("basemap_cache", "basemap.png")
        self.url_template = url_template or self.DEFAULT_URL
        self.zoom = int(zoom)
        self.z = z
        self._plane = None
        self._texture = None

    # -- mode -------------------------------------------------------------- #
    def set_offline_mode(self, offline: bool = True) -> "Basemap":
        """Switch between online (download) and offline (local file) mode."""
        self.offline = bool(offline)
        return self

    @property
    def is_offline(self) -> bool:
        return self.offline

    # -- geographic bounds ------------------------------------------------- #
    def geographic_bounds(self) -> tuple[float, float, float, float]:
        """
        (west, south, east, north) in lon/lat degrees covering the cube's
        ground footprint.
        """
        coords = self.scene.coords
        lo, hi = self.scene.bounds
        z = float(lo[2])
        footprint = [
            [lo[0], lo[1], z],
            [hi[0], lo[1], z],
            [hi[0], hi[1], z],
            [lo[0], hi[1], z],
        ]
        lons, lats = [], []
        for w in footprint:
            lat, lon, _ = coords.from_world(w)
            lons.append(float(lon))
            lats.append(float(lat))
        return min(lons), min(lats), max(lons), max(lats)

    # -- raster acquisition ------------------------------------------------ #
    def ensure_raster(self) -> str:
        """
        Make sure a usable raster exists on disk and return its path.

        offline -> the local raster MUST already exist.
        online  -> download + cache it if missing.
        """
        if os.path.exists(self.raster_path):
            return self.raster_path
        if self.offline:
            raise FileNotFoundError(
                f"Offline mode: expected a pre-downloaded raster at "
                f"'{self.raster_path}'. Provide raster_path=... or run once "
                f"online to populate the cache."
            )
        west, south, east, north = self.geographic_bounds()
        try:
            return download_xyz_basemap(west, south, east, north, self.zoom,
                                        self.url_template, self.raster_path)
        except Exception as e:
            raise RuntimeError(
                f"Online basemap download failed ({e}). Supply a local raster "
                f"via raster_path=... and set offline=True."
            ) from e

    # -- contract ---------------------------------------------------------- #
    def get_map_layer(self):
        """Return ``(plane_mesh, texture)`` ready for ``plotter.add_mesh``."""
        if self._plane is None:
            path = self.ensure_raster()
            self._plane, self._texture = build_ground_plane(self.scene, path, z=self.z)
        return self._plane, self._texture

    def add_base_map(self, plotter, **mesh_kwargs):
        """Add the textured ground plane to a PyVista ``Plotter``."""
        plane, texture = self.get_map_layer()
        return plotter.add_mesh(plane, texture=texture, **mesh_kwargs)
