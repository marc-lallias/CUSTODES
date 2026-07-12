"""
map_manager.py
--------------
Pluggable BASEMAP providers for the scene visualisers.

A "basemap" answers one question only: *where does the ground imagery come
from, and how do I hand it to a rendering backend?* It deliberately knows
nothing about cameras, rays, frustums or voxels -- that lives in the
Visualizer layer (see ``visualize.py``).

Every provider implements the same small contract (``BaseMap``):

    set_offline_mode(offline)   toggle online (download / CDN) vs offline (local file)
    get_map_layer()             return the backend-native basemap object
    add_base_map(target)        attach the basemap to a rendering target

The providers are intentionally *backend specific* (PyVista wants a textured
mesh; PyDeck wants a MapLibre style), but they expose the *same method names*
so switching backends in the demo feels natural and a future provider slots in
the same way.

Providers
---------
    PyVistaMap    raster image (GeoTIFF / PNG) textured onto a ground plane.
                  online  -> stitch XYZ raster tiles covering the scene.
                  offline -> use a pre-downloaded local raster.

    PyDeckMap     Protomaps as the base map.
                  online  -> Protomaps hosted style (or keyless CARTO fallback).
                  offline -> local PMTiles file.

    GeoServerMap  STUB / EXAMPLE showing how a WMTS raster backend drops into the
                  exact same interface with minimal changes (see bottom of file).

Only numpy is required to import this module. The heavy / optional dependencies
(pyvista, pydeck, Pillow, requests) are imported lazily inside the methods that
need them, so you can import + unit-test the geometry without them installed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import math
import os

import numpy as np


# ===================================================================== #
#  Shared base class
# ===================================================================== #
class BaseMap(ABC):
    """
    Common interface shared by every basemap provider.

    Parameters
    ----------
    scene :
        The ``Scene`` the basemap must cover. Used to derive the geographic
        extent (for GPS scenes) so the imagery lines up with the cube footprint.
    offline :
        If True, the provider must use local pre-downloaded files only and
        never touch the network.
    """

    def __init__(self, scene, *, offline: bool = False):
        self.scene = scene
        self.offline = bool(offline)

    # -- mode -------------------------------------------------------------- #
    def set_offline_mode(self, offline: bool = True) -> "BaseMap":
        """Switch between online (download/CDN) and offline (local file) mode."""
        self.offline = bool(offline)
        return self

    @property
    def is_offline(self) -> bool:
        return self.offline

    # -- shared geo helper ------------------------------------------------- #
    def geographic_bounds(self) -> tuple[float, float, float, float]:
        """
        (west, south, east, north) in lon/lat degrees covering the cube's
        ground footprint. Only meaningful for GPS scenes.

        In the equirectangular ENU approximation lon/lat depend only on the
        x (east) / y (north) world axes, so altitude is irrelevant here.
        """
        coords = self.scene.coords
        if not coords.is_gps:
            raise ValueError(
                "geographic_bounds() needs a GPS scene "
                "(Scene.from_gps_origin(...)); this scene is in mock/local mode."
            )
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
            lat, lon, _ = coords.from_world(w)  # gps mode -> [lat, lon, alt]
            lons.append(float(lon))
            lats.append(float(lat))
        return min(lons), min(lats), max(lons), max(lats)

    # -- contract ---------------------------------------------------------- #
    @abstractmethod
    def get_map_layer(self):
        """Return the backend-native basemap object (mesh / style spec / ...)."""

    @abstractmethod
    def add_base_map(self, target):
        """Attach the basemap to a rendering target (plotter / deck config)."""


# ===================================================================== #
#  Slippy-tile maths + raster download (used by PyVistaMap & GeoServerMap)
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
    ``"https://tile.openstreetmap.org/{z}/{x}/{y}.png"``. Any raster XYZ/WMTS
    endpoint works (drop a Protomaps-rendered raster or GeoServer WMTS REST URL
    here). Requires Pillow + requests.
    """
    try:
        import requests
        from PIL import Image
    except ImportError as e:  # pragma: no cover - depends on environment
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

    # crop the mosaic to the exact bbox in mosaic-local pixels
    crop = mosaic.crop((px_left - tx0 * tile_size, px_top - ty0 * tile_size,
                        px_right - tx0 * tile_size, px_bottom - ty0 * tile_size))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    crop.save(out_path)
    return out_path


# ===================================================================== #
#  Shared PyVista helper: build a textured ground plane
# ===================================================================== #
def build_ground_plane(scene, texture_path: str, *, z: float | None = None):
    """
    Build a PyVista ``Plane`` covering the scene cube's ground footprint and
    load ``texture_path`` as its texture. Returns ``(plane_mesh, pv_texture)``.

    The plane is positioned at world-z ``z`` (defaults to the cube floor). The
    raster is assumed to cover (at least) the cube footprint -- use
    ``BaseMap.geographic_bounds()`` to fetch/crop a matching raster.

    Shared by ``PyVistaMap`` and ``GeoServerMap`` so the texture-plane logic
    lives in exactly one place.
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
#  PyVista basemap: raster texture on a ground plane
# ===================================================================== #
class PyVistaMap(BaseMap):
    """
    Basemap for the PyVista backend: a raster image textured onto a ground plane
    sized to cover the scene cube.

    Parameters
    ----------
    raster_path :
        Path to a local raster (GeoTIFF / PNG). REQUIRED in offline mode. In
        online mode it is the output/cache path for the auto-downloaded raster
        (defaults to ``./basemap_cache/basemap.png``).
    url_template :
        XYZ/WMTS raster URL template (``{z}{x}{y}``) used for online download.
        Default is OSM raster. To use Protomaps as the PyVista texture, render
        PMTiles to a raster (or point this at a raster tile service) -- PyVista
        textures are raster, Protomaps tiles are vector, so a raster step is
        required. ``PyDeckMap`` is where Protomaps vector tiles are used directly.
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
        super().__init__(scene, offline=offline)
        self.raster_path = raster_path or os.path.join("basemap_cache", "basemap.png")
        self.url_template = url_template or self.DEFAULT_URL
        self.zoom = int(zoom)
        self.z = z
        self._plane = None
        self._texture = None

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
        except Exception as e:  # friendly failure -> point user at offline mode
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


# ===================================================================== #
#  PyDeck basemap: Protomaps vector tiles
# ===================================================================== #
@dataclass
class PyDeckBasemapSpec:
    """
    Backend-native description of a PyDeck basemap. Consumed by
    ``PyDeckVisualizer`` when it constructs the ``pydeck.Deck`` and exports HTML.
    """
    map_style: object                  # MapLibre style URL, style dict, or pdk constant
    map_provider: str | None           # 'carto' (MapLibre, keyless), 'mapbox', or None
    pmtiles_url: str | None = None      # set for offline PMTiles -> needs protocol injection
    note: str = ""


def protomaps_hosted_style_url(api_key: str, theme: str = "light") -> str:
    """Protomaps hosted MapLibre style URL (online, needs a free API key)."""
    return f"https://api.protomaps.com/styles/v2/{theme}.json?key={api_key}"


def protomaps_style_dict(pmtiles_url: str, theme: str = "light") -> dict:
    """
    Minimal MapLibre style that draws Protomaps basemap layers from a PMTiles
    source (works online with a remote PMTiles URL or offline with a local one).

    The PMTiles source uses the ``pmtiles://`` protocol, which must be registered
    in the page (see ``inject_pmtiles_support``). The ``protomaps-themes-base``
    layer set is loaded from a CDN in the exported HTML.
    """
    return {
        "version": 8,
        "glyphs": "https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf",
        "sprite": "https://protomaps.github.io/basemaps-assets/sprites/v4/light",
        "sources": {
            "protomaps": {
                "type": "vector",
                "url": f"pmtiles://{pmtiles_url}",
                "attribution": "© OpenStreetMap (via Protomaps)",
            }
        },
        # populated client-side by protomaps.layers(...) in the HTML template
        "layers": [{"id": "background", "type": "background",
                    "paint": {"background-color": "#f0efe9"}}],
        "_protomaps_theme": theme,
    }


def inject_pmtiles_support(html: str, theme: str = "light") -> str:
    """
    Inject the PMTiles protocol + Protomaps theme libraries into a pydeck HTML
    export so a ``pmtiles://`` style source renders. Best-effort integration
    point for the offline PMTiles path; kept here so the dependency lives with
    the basemap code, not the visualiser.
    """
    snippet = f"""
<script src="https://unpkg.com/pmtiles@3.0.6/dist/pmtiles.js"></script>
<script src="https://unpkg.com/protomaps-themes-base@4.0.1/dist/protomaps-themes-base.js"></script>
<script>
  (function () {{
    function wire() {{
      if (typeof maplibregl === "undefined" || typeof pmtiles === "undefined") {{
        return setTimeout(wire, 100);
      }}
      const proto = new pmtiles.Protocol();
      maplibregl.addProtocol("pmtiles", proto.tile);
      // Theme layers can be applied once the map style loads:
      // map.on('load', () => protomaps_themes_base.layers('protomaps', '{theme}')
      //   .forEach(l => map.addLayer(l)));
    }}
    wire();
  }})();
</script>
""".strip()
    if "</head>" in html:
        return html.replace("</head>", snippet + "\n</head>", 1)
    return snippet + "\n" + html


class PyDeckMap(BaseMap):
    """
    Basemap for the PyDeck backend using Protomaps as the preferred provider.

    Modes (selected automatically):
        offline=True ............ local PMTiles file (``pmtiles_url`` / ``pmtiles_path``).
        online + api_key ........ Protomaps hosted style (true Protomaps look).
        online + no api_key ..... keyless CARTO positron fallback (still renders).

    Parameters
    ----------
    api_key :
        Protomaps API key for the hosted online style. If omitted while online,
        a keyless CARTO basemap is used so the map always renders.
    theme :
        Protomaps theme name ("light", "dark", "white", ...).
    pmtiles_path / pmtiles_url :
        Local PMTiles file path (offline). ``pmtiles_url`` overrides with an
        explicit URL (e.g. a remote PMTiles or a ``http://localhost:8000/..``
        served file). PMTiles must be reachable by the browser viewing the HTML.
    """

    def __init__(self, scene, *, offline: bool = False,
                 api_key: str | None = None, theme: str = "light",
                 pmtiles_path: str | None = None, pmtiles_url: str | None = None):
        super().__init__(scene, offline=offline)
        self.api_key = api_key
        self.theme = theme
        self.pmtiles_path = pmtiles_path or os.path.join("basemap_cache", "basemap.pmtiles")
        self.pmtiles_url = pmtiles_url
        # PyDeck is inherently geographic; mock scenes have no map to sit on.
        if not scene.coords.is_gps:
            raise ValueError(
                "PyDeckMap requires a GPS scene (Scene.from_gps_origin(...)). "
                "Use the PyVista backend for mock/local-metre scenes."
            )

    def _resolved_pmtiles_url(self) -> str:
        if self.pmtiles_url:
            return self.pmtiles_url
        # local file -> a relative URL the served HTML can reach
        return self.pmtiles_path

    # -- contract ---------------------------------------------------------- #
    def get_map_layer(self) -> PyDeckBasemapSpec:
        """Return a ``PyDeckBasemapSpec`` describing the basemap for the Deck."""
        import pydeck as pdk

        if self.offline:
            url = self._resolved_pmtiles_url()
            if (not url.startswith("http")) and (not os.path.exists(url)):
                raise FileNotFoundError(
                    f"Offline mode: expected a local PMTiles file at '{url}'. "
                    f"Download a region extract (e.g. with the `pmtiles` CLI) "
                    f"and pass pmtiles_path=..., or set pmtiles_url=... ."
                )
            # NOTE: pydeck asserts map_provider == 'mapbox' whenever map_style is
            # a dict. The browser still renders our custom MapLibre style (with the
            # injected pmtiles:// protocol) via maplibre-gl -- no Mapbox token needed.
            return PyDeckBasemapSpec(
                map_style=protomaps_style_dict(url, self.theme),
                map_provider="mapbox",
                pmtiles_url=url,
                note="offline Protomaps PMTiles",
            )

        if self.api_key:
            return PyDeckBasemapSpec(
                map_style=protomaps_hosted_style_url(self.api_key, self.theme),
                map_provider="carto",
                note="online Protomaps hosted style",
            )

        # keyless fallback so the map still renders
        return PyDeckBasemapSpec(
            map_style=pdk.map_styles.LIGHT,
            map_provider="carto",
            note="online keyless CARTO fallback (set api_key=... for Protomaps)",
        )

    def add_base_map(self, deck_kwargs: dict) -> dict:
        """
        Apply the basemap to a dict of ``pydeck.Deck`` keyword arguments.
        ``PyDeckVisualizer`` calls this when assembling the Deck.
        """
        spec = self.get_map_layer()
        deck_kwargs["map_style"] = spec.map_style
        deck_kwargs["map_provider"] = spec.map_provider
        return deck_kwargs


# ===================================================================== #
#  FUTURE BACKEND -- GeoServer WMTS (stub / example)
# ===================================================================== #
class GeoServerMap(BaseMap):
    """
    STUB showing how a GeoServer WMTS raster backend slots into the same
    interface with minimal changes.

    WMTS is a *raster tile* service, so the natural home is the PyVista texture
    path (it reuses ``build_ground_plane`` + ``download_xyz_basemap``). It can
    also feed PyDeck via a deck.gl ``TileLayer``. Nothing else in the codebase
    changes: it is just another ``BaseMap``.

    Parameters
    ----------
    base_url :
        GeoServer WMTS endpoint, e.g.
        ``"https://your.geoserver/geoserver/gwc/service/wmts"``.
    layer :
        Published layer name, e.g. ``"workspace:layer"``.
    tile_matrix_set :
        Gridset / CRS, typically ``"EPSG:3857"`` (Web-Mercator XYZ-compatible).
    image_format / style :
        WMTS ``format`` and ``style`` parameters.
    """

    def __init__(self, scene, *, offline: bool = False,
                 base_url: str = "https://localhost:8080/geoserver/gwc/service/wmts",
                 layer: str = "workspace:layer",
                 tile_matrix_set: str = "EPSG:3857",
                 image_format: str = "image/png",
                 style: str = "",
                 zoom: int = 14,
                 raster_path: str | None = None):
        super().__init__(scene, offline=offline)
        self.base_url = base_url
        self.layer = layer
        self.tile_matrix_set = tile_matrix_set
        self.image_format = image_format
        self.style = style
        self.zoom = int(zoom)
        self.raster_path = raster_path or os.path.join("basemap_cache", "geoserver.png")

    # -- WMTS REST URL template (XYZ-compatible) --------------------------- #
    def tile_url_template(self) -> str:
        """
        RESTful WMTS URL template with ``{z}{x}{y}`` placeholders, compatible
        with both ``download_xyz_basemap`` and a deck.gl ``TileLayer``.

        GeoServer's GWC RESTful WMTS pattern is:
            {base}/{layer}/{style}/{tilematrixset}/{tilematrixset}:{z}/{y}/{x}?format=...
        """
        ext = self.image_format.split("/")[-1]
        style = self.style or "default"
        return (f"{self.base_url}/{self.layer}/{style}/{self.tile_matrix_set}/"
                f"{self.tile_matrix_set}:{{z}}/{{y}}/{{x}}?format={self.image_format}"
                f"&_ext={ext}")

    def fetch_tile(self, z: int, x: int, y: int) -> bytes:
        """Fetch a single WMTS tile's raw bytes (requires requests)."""
        import requests
        url = self.tile_url_template().format(z=z, x=x, y=y)
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        return resp.content

    def download_basemap_raster(self) -> str:
        """Stitch WMTS tiles covering the scene footprint into one raster."""
        if self.offline and os.path.exists(self.raster_path):
            return self.raster_path
        west, south, east, north = self.geographic_bounds()
        return download_xyz_basemap(west, south, east, north, self.zoom,
                                    self.tile_url_template(), self.raster_path)

    # -- integration with the existing backends ---------------------------- #
    def as_pyvista_plane(self):
        """PyVista integration: ``(plane, texture)`` like ``PyVistaMap``."""
        path = self.download_basemap_raster()
        return build_ground_plane(self.scene, path)

    def as_pydeck_tile_layer(self):
        """PyDeck integration: a deck.gl raster ``TileLayer`` for the WMTS source."""
        import pydeck as pdk
        return pdk.Layer(
            "TileLayer",
            data=self.tile_url_template(),
            min_zoom=0, max_zoom=22, tile_size=256,
        )

    # -- contract (defaults to the PyVista/raster pairing) ----------------- #
    def get_map_layer(self):
        return self.as_pyvista_plane()

    def add_base_map(self, plotter, **mesh_kwargs):
        plane, texture = self.as_pyvista_plane()
        return plotter.add_mesh(plane, texture=texture, **mesh_kwargs)


# ===================================================================== #
#  Factory
# ===================================================================== #
def make_basemap(backend: str, scene, *, offline: bool = False, **kwargs) -> BaseMap:
    """
    Create a basemap provider by backend name.

        make_basemap("pyvista", scene, offline=True, raster_path="ground.png")
        make_basemap("pydeck",  scene, api_key="...")
        make_basemap("geoserver", scene, base_url="...", layer="...")
    """
    key = backend.lower()
    if key in ("pyvista", "pv"):
        return PyVistaMap(scene, offline=offline, **kwargs)
    if key in ("pydeck", "deck"):
        return PyDeckMap(scene, offline=offline, **kwargs)
    if key in ("geoserver", "wmts"):
        return GeoServerMap(scene, offline=offline, **kwargs)
    raise ValueError(f"unknown basemap backend {backend!r} "
                     f"(expected 'pyvista', 'pydeck' or 'geoserver')")
