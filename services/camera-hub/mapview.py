"""Map pictures of the fleet.

Rendering goes through the supplied ``visualize.Visualizer`` and
``map_manager.Basemap``: one Scene per camera descriptor, the OSM raster
textured onto the ground footprint, the cube drawn, and each camera drawn with
its frustum. That is the same code path the upstream project uses, so what the
dashboard shows matches what the offline tools produce.

Two outputs:
  * ``render()``      a PNG, off screen, for the dashboard and for download
  * ``render_html()`` a standalone interactive scene, via Visualizer.to_html

If VTK cannot get a rendering context, ``render()`` falls back to drawing the
same geometry flat with Pillow rather than returning an error to the browser.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

# visualize.py and map_manager.py are kept exactly as supplied, which means they
# import from the project's `src` package. Installing the shim here, at import
# time, means they work whether or not the real package is on the path — and
# there is nothing to re-patch when they are refreshed from upstream.
import src_shim

src_shim.install()

from geo import latlon_to_tile
from model import Scene as SceneConfig
from scene_model import build_scene

log = logging.getLogger("mapview")

TILE_SIZE = 256

# Presets, so a deployment that cannot satisfy OpenStreetMap's contact
# requirement still gets a basemap in the rendered views. Pick one with
# MAP_TILE_PROVIDER, or give a full template in OSM_TILE_URL.
TILE_PROVIDERS: dict[str, tuple[str, str]] = {
    "osm": ("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            "© OpenStreetMap contributors"),
    "carto-light": ("https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
                    "© OpenStreetMap contributors © CARTO"),
    "carto-dark": ("https://basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png",
                   "© OpenStreetMap contributors © CARTO"),
    "opentopo": ("https://tile.opentopomap.org/{z}/{x}/{y}.png",
                 "© OpenStreetMap contributors, SRTM · © OpenTopoMap"),
    "esri-imagery": (
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "Source: Esri, Maxar, Earthstar Geographics"),
}

_PROVIDER = os.environ.get("MAP_TILE_PROVIDER", "osm").strip().lower()
_preset = TILE_PROVIDERS.get(_PROVIDER, TILE_PROVIDERS["osm"])
# A full template always wins over the preset.
TILE_URL = os.environ.get("OSM_TILE_URL", "").strip() or _preset[0]
# Seconds between tile requests. The policy asks for rate limiting rather than
# a specific number; this is deliberately gentle, and only ever paid once per
# area because the results are cached on disk.
MIN_INTERVAL = float(os.environ.get("MAP_TILE_MIN_INTERVAL", "0.5"))

ATTRIBUTION = os.environ.get("MAP_ATTRIBUTION", "").strip() or (
    _preset[1] if not os.environ.get("OSM_TILE_URL", "").strip() else "© map data providers"
)
# OpenStreetMap's tile usage policy requires a User-Agent that identifies the
# application AND gives a way to contact whoever runs it. A placeholder contact
# is treated as no contact, and the tile servers answer 403. There is no default
# that is correct for someone else's deployment, so this is left empty and the
# service says so loudly rather than getting quietly blocked.
USER_AGENT = os.environ.get("OSM_USER_AGENT", "").strip()
# Any tile server deserves to know who is calling, so the software always
# identifies itself. OSM additionally needs a contact, which only the operator
# can supply, hence the check below.
FALLBACK_UA = "camera-hub/1.0 (+set OSM_USER_AGENT with a contact address)"
DEFAULT_UA_HINT = (
    "Set OSM_USER_AGENT to identify your deployment, e.g. "
    "\"my-camera-hub/1.0 (you@yourdomain.example)\". "
    "OpenStreetMap returns 403 without it. See "
    "https://operations.osmfoundation.org/policies/tiles/"
)

PALETTE = [
    (0.98, 0.62, 0.11),
    (0.24, 0.78, 0.90),
    (0.62, 0.86, 0.29),
    (0.93, 0.35, 0.52),
    (0.68, 0.55, 0.95),
    (0.99, 0.85, 0.30),
]


def colour_for(camera_id: str, index: int) -> tuple[float, float, float]:
    return PALETTE[index % len(PALETTE)]


def hex_for(camera_id: str, index: int) -> str:
    return "#%02x%02x%02x" % tuple(int(c * 255) for c in colour_for(camera_id, index))


def pick_zoom(span_m: float, pixels: int = 1024, max_zoom: int = 18) -> int:
    """Largest zoom whose ground resolution still fits the area in `pixels`."""
    span_m = max(span_m, 50.0)
    for z in range(max_zoom, 0, -1):
        if span_m / (156543.03392 / (1 << z)) <= pixels:
            return z
    return 1


# --------------------------------------------------------------------------- #
# tiles
# --------------------------------------------------------------------------- #
class TileCache:
    """A tile fetcher that obeys the OpenStreetMap tile usage policy.

    The interactive map in the browser is fine because a browser is a browser:
    it identifies itself, honours HTTP caching, and requests tiles as a person
    pans around. A server-side renderer does none of that by default — it asks
    for every tile of a bounding box back to back, through a library, with no
    revalidation — which is precisely the "no rate limiting / no caching"
    behaviour the policy blocks for. See https://osm.wiki/Blocked

    So this does the three things that are actually being asked for:

    1. Identifies itself, with a contact (OSM_USER_AGENT).
    2. Rate limits. One connection at a time, and at least MIN_INTERVAL between
       requests. The first render of an area is slow; every later one is free.
    3. Caches properly, on disk and across restarts. ETag and Last-Modified are
       stored and sent back as If-None-Match / If-Modified-Since, so a revisit
       costs a 304 and no tile data. Cache-Control / Expires are honoured, so a
       tile that is still fresh is not requested at all. Nothing here ever sends
       a no-cache header.
    """

    def __init__(self, cache_dir: Path, *, offline: bool = False, timeout: float = 20.0) -> None:
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.timeout = timeout
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._session = requests.Session()
        self.user_agent = USER_AGENT
        self._session.headers.update({
            "User-Agent": self.user_agent or FALLBACK_UA,
            "Accept": "image/png,image/*;q=0.8,*/*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
        })
        self._lock = threading.Lock()      # one connection at a time
        self._last_request = 0.0           # monotonic, for the interval
        self.min_interval = MIN_INTERVAL
        self.last_error: str | None = None
        self.blocked = False
        self.blocked_until = 0.0
        self.fetched = 0                   # this process: network round trips
        self.revalidated = 0               # 304s: cheap confirmations
        self.from_cache = 0                # served without touching the network
        self._is_osm = "openstreetmap.org" in TILE_URL

        if self._is_osm and not self.user_agent and not self.offline:
            self.last_error = "OSM_USER_AGENT is not set. " + DEFAULT_UA_HINT
            log.warning(self.last_error)

    # ------------------------------ cache io ---------------------------- #
    def _paths(self, z: int, x: int, y: int) -> tuple[Path, Path]:
        return self.cache_dir / f"{z}_{x}_{y}.png", self.cache_dir / f"{z}_{x}_{y}.json"

    def _read_meta(self, meta_path: Path) -> dict:
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _freshness(headers) -> float:
        """When this tile may be used without asking again, as an epoch time."""
        cache_control = (headers.get("Cache-Control") or "").lower()
        if "no-store" in cache_control:
            return 0.0
        for part in cache_control.split(","):
            part = part.strip()
            if part.startswith("max-age="):
                try:
                    return time.time() + max(int(part[len("max-age="):]), 0)
                except ValueError:
                    break
        expires = headers.get("Expires")
        if expires:
            try:
                from email.utils import parsedate_to_datetime

                return parsedate_to_datetime(expires).timestamp()
            except Exception:
                pass
        # No guidance: OSM tiles are stable, a week is conservative and still
        # revalidates rather than blindly re-downloading.
        return time.time() + 7 * 24 * 3600

    def _throttle(self) -> None:
        """Hold the minimum gap between requests. Called under the lock."""
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    # -------------------------------- get ------------------------------- #
    def get(self, z: int, x: int, y: int) -> Image.Image | None:
        n = 1 << z
        if not (0 <= y < n):
            return None
        x %= n
        png_path, meta_path = self._paths(z, x, y)
        meta = self._read_meta(meta_path) if png_path.exists() else {}

        # 1. still fresh: no request at all
        if png_path.exists() and meta.get("fresh_until", 0) > time.time():
            self.from_cache += 1
            try:
                return Image.open(png_path).convert("RGB")
            except OSError:
                png_path.unlink(missing_ok=True)
                meta = {}

        if self.offline:
            if png_path.exists():
                self.from_cache += 1
                try:
                    return Image.open(png_path).convert("RGB")
                except OSError:
                    return None
            return None

        if self.blocked and time.time() < self.blocked_until:
            return self._stale(png_path)
        if self._is_osm and not self.user_agent:
            return self._stale(png_path)  # a request would only earn a 403

        # 2. expired, or absent: ask, revalidating when we can
        headers = {}
        if png_path.exists():
            if meta.get("etag"):
                headers["If-None-Match"] = meta["etag"]
            if meta.get("last_modified"):
                headers["If-Modified-Since"] = meta["last_modified"]

        try:
            with self._lock:
                self._throttle()
                resp = self._session.get(
                    TILE_URL.format(z=z, x=x, y=y), timeout=self.timeout, headers=headers
                )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return self._stale(png_path)

        if resp.status_code == 304:
            # unchanged: keep the bytes we already have, push the expiry out
            self.revalidated += 1
            meta["fresh_until"] = self._freshness(resp.headers)
            self._write_meta(meta_path, meta)
            return self._stale(png_path)

        if resp.status_code in (403, 429):
            retry_after = resp.headers.get("Retry-After")
            pause = 300.0
            if retry_after:
                try:
                    pause = max(float(retry_after), 1.0)
                except ValueError:
                    pass
            self.blocked = True
            self.blocked_until = time.time() + pause
            self.last_error = (
                f"tile server refused the request (HTTP {resp.status_code}); "
                f"backing off {int(pause)}s. "
                + (DEFAULT_UA_HINT if self._is_osm else
                   "Check the provider's usage policy, or set MAP_TILE_PROVIDER / OSM_TILE_URL.")
            )
            log.warning(self.last_error)
            return self._stale(png_path)

        if resp.status_code != 200:
            self.last_error = f"tile {z}/{x}/{y}: HTTP {resp.status_code}"
            return self._stale(png_path)

        try:
            img = Image.open(io.BytesIO(resp.content)).convert("RGB")
        except Exception as exc:
            self.last_error = f"tile {z}/{x}/{y}: not an image ({exc})"
            return None

        self.fetched += 1
        self.blocked = False
        try:
            img.save(png_path)
            self._write_meta(meta_path, {
                "etag": resp.headers.get("ETag"),
                "last_modified": resp.headers.get("Last-Modified"),
                "fresh_until": self._freshness(resp.headers),
            })
        except OSError as exc:
            log.debug("cannot cache tile: %s", exc)
        return img

    def _stale(self, png_path: Path) -> Image.Image | None:
        """A stale tile beats a blank one, and costs the server nothing."""
        if png_path.exists():
            try:
                self.from_cache += 1
                return Image.open(png_path).convert("RGB")
            except OSError:
                return None
        return None

    @staticmethod
    def _write_meta(meta_path: Path, meta: dict) -> None:
        try:
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
        except OSError:
            pass

    def mosaic_for_bbox(
        self, west: float, south: float, east: float, north: float, *, pixels: int = 1024
    ) -> tuple[Image.Image, int, int]:
        """Stitch, then crop exactly to the bbox — the same framing
        map_manager.download_xyz_basemap produces, so the texture lines up with
        the ground plane. Missing tiles leave neutral ground."""
        lat_c = (south + north) / 2
        span_m = max(
            (north - south) * 111320.0,
            (east - west) * 111320.0 * max(math.cos(math.radians(lat_c)), 0.05),
            100.0,
        )
        zoom = pick_zoom(span_m, pixels)

        x0f, y0f = latlon_to_tile(north, west, zoom)
        x1f, y1f = latlon_to_tile(south, east, zoom)
        px_left, px_top = x0f * TILE_SIZE, y0f * TILE_SIZE
        px_right, px_bottom = x1f * TILE_SIZE, y1f * TILE_SIZE

        tx0, tx1 = int(px_left // TILE_SIZE), int((math.ceil(px_right) - 1) // TILE_SIZE)
        ty0, ty1 = int(px_top // TILE_SIZE), int((math.ceil(px_bottom) - 1) // TILE_SIZE)
        tx1 = min(max(tx1, tx0), tx0 + 7)
        ty1 = min(max(ty1, ty0), ty0 + 7)

        cols, rows = tx1 - tx0 + 1, ty1 - ty0 + 1
        mosaic = Image.new("RGB", (cols * TILE_SIZE, rows * TILE_SIZE), (232, 230, 223))
        got = 0
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                tile = self.get(zoom, tx, ty)
                if tile is not None:
                    mosaic.paste(tile, ((tx - tx0) * TILE_SIZE, (ty - ty0) * TILE_SIZE))
                    got += 1

        left, top = int(px_left - tx0 * TILE_SIZE), int(px_top - ty0 * TILE_SIZE)
        right = max(int(px_right - tx0 * TILE_SIZE), left + 1)
        bottom = max(int(px_bottom - ty0 * TILE_SIZE), top + 1)
        crop = mosaic.crop((left, top, min(right, mosaic.width), min(bottom, mosaic.height)))
        return crop, zoom, got

    def get_bytes(self, z: int, x: int, y: int) -> bytes | None:
        """The tile as stored PNG bytes, for handing straight to a browser.

        ``get`` exists for the renderer, which wants an image to paste. Serving
        the browser meant decoding that PNG and encoding another one for every
        tile of every pan; this reads the cache file instead and only falls back
        to the decode path when the file is missing after a fetch.
        """
        n = 1 << z
        if not (0 <= y < n):
            return None
        png_path, meta_path = self._paths(z, x % n, y)
        cached = png_path.exists() and self._read_meta(meta_path).get("fresh_until", 0) > time.time()
        if not cached:
            # not cached, or stale: the normal path fetches and writes the file
            if self.get(z, x, y) is None:
                return None
        try:
            data = png_path.read_bytes()
        except OSError:
            return None
        if cached:
            # counted here too, or the stats would call every browser tile a
            # miss while it was being served from disk in a millisecond
            self.from_cache += 1
        return data

    def usable_by_server(self) -> bool:
        """Can the hub itself fetch tiles right now?

        False means every proxied tile ends in a redirect, so the browser is
        better off going to the tile server directly — see the console's map.
        """
        if self.offline:
            return False
        if self.blocked and time.time() < self.blocked_until:
            return False
        return not (self._is_osm and not self.user_agent)

    def url_template(self) -> str:
        """The upstream tile URL, in Leaflet's {z}/{x}/{y} form."""
        return TILE_URL

    def attribution(self) -> str:
        return ATTRIBUTION

    def upstream_url(self, z: int, x: int, y: int) -> str | None:
        """Where the browser should go when the hub could not fetch it itself."""
        n = 1 << z
        if not (0 <= y < n):
            return None
        try:
            return TILE_URL.format(z=z, x=x % n, y=y)
        except (KeyError, IndexError):
            return None

    def stats(self) -> dict[str, Any]:
        return {
            "downloaded": self.fetched,
            "revalidated_304": self.revalidated,
            "served_from_cache": self.from_cache,
            "min_interval_s": self.min_interval,
            "blocked": self.blocked,
            "last_error": self.last_error,
        }

# --------------------------------------------------------------------------- #
# renderer
# --------------------------------------------------------------------------- #
class MapRenderer:
    def __init__(self, cache_dir: Path, *, offline: bool = False, use_pyvista: bool = True) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.tiles = TileCache(self.cache_dir / "tiles", offline=offline)
        self.offline = offline
        self.use_pyvista = use_pyvista
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, bytes]] = {}
        self.last_backend = "none"
        self.last_error: str | None = None

    # ------------------------------ public --------------------------------- #
    def render(
        self,
        scenes: Sequence[Any],
        *,
        width: int = 1280,
        height: int = 860,
        view: str = "3d",
        ttl: float = 30.0,
        snapshots: dict[str, bytes] | None = None,
    ) -> bytes:
        key = self._cache_key(scenes, width, height, view, bool(snapshots))
        now = time.time()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]

        png = self._render_uncached(scenes, width, height, view, snapshots or {})
        with self._lock:
            self._cache[key] = (now, png)
            if len(self._cache) > 8:
                self._cache.pop(min(self._cache, key=lambda k: self._cache[k][0]), None)
        return png

    def render_html(self, configs: Sequence[Any], *, width: int = 1100, height: int = 800,
                    timeout: float = 90.0) -> str:
        """Interactive standalone scene, via Visualizer.to_html.

        Run in a SUBPROCESS on purpose. PyVista's HTML export goes through
        trame, which starts a server and patches the running asyncio loop; the
        websocket API lives on that loop, so it is not somewhere to let a
        convenience view reach into. See render_scene_html.py.
        """
        import json
        import subprocess
        import tempfile

        scenes = self._scenes_for(configs)
        if not scenes:
            raise RuntimeError("no scenes to render")
        bbox = self._fleet_bbox(scenes)
        raster_path, zoom, _ = self._prepare_raster(bbox, max(width, 768))

        spec = {
            "cameras": [
                {"camera_id": cfg.name or cfg.scene_id, "config": descriptor_of(cfg)}
                for cfg in configs
            ],
            "raster": str(raster_path),
            "zoom": zoom,
        }
        here = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "spec.json"
            out_path = Path(tmp) / "scene.html"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(here / "render_scene_html.py"), str(spec_path), str(out_path),
                 str(width), str(height)],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(here),
            )
            if proc.returncode != 0 or not out_path.exists():
                raise RuntimeError(
                    "interactive export failed. It needs the trame extras: "
                    'pip install "pyvista[jupyter]" nest_asyncio2. '
                    f"Details: {(proc.stderr or '').strip()[-400:]}"
                )
            return out_path.read_text(encoding="utf-8")

    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()

    def tile_stats(self) -> dict:
        return self.tiles.stats()

    # ------------------------------ internal ------------------------------- #
    @staticmethod
    def _cache_key(scenes: Sequence[Any], width: int, height: int, view: str, thumbs: bool) -> str:
        parts = []
        for scene in scenes:
            cams = ";".join(
                f"{c.camera_id}@{c.gps}/{c.azimuth_deg:.1f}/{c.elevation_deg:.1f}/{c.fov_degrees:.1f}"
                for c in sorted(scene.cameras.values(), key=lambda x: x.camera_id)
            )
            parts.append(f"{scene.scene_id}:{scene.origin}:{scene.center}:{scene.size}:{cams}")
        raw = f"{view}|{width}x{height}|{thumbs}|" + "|".join(sorted(parts))
        return hashlib.sha1(raw.encode()).hexdigest()

    def _render_uncached(
        self, scenes: Sequence[Any], width: int, height: int, view: str, snapshots: dict[str, bytes]
    ) -> bytes:
        if self.use_pyvista and view != "flat":
            try:
                png, zoom, tiles_ok = self._render_pyvista(scenes, width, height, view)
                self.last_backend = "pyvista"
                self.last_error = None
                return self._annotate(png, scenes, zoom, tiles_ok, "pyvista", snapshots)
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("pyvista render failed, falling back to 2D: %s", exc)
        png, zoom, tiles_ok = self._render_pillow(scenes, width, height)
        self.last_backend = "pillow"
        return self._annotate(png, scenes, zoom, tiles_ok, "pillow", snapshots)

    # --------------------------- scene assembly ---------------------------- #
    def _scenes_for(self, scenes: Sequence[Any]):
        """Turn each configured scene into a project Scene carrying its own
        cameras, so the render shows real poses rather than one implied camera
        per cube."""
        out = []
        for cfg in scenes:
            descriptor = dict(cfg.to_descriptor())
            descriptor["cameras"] = [
                {
                    "camera_id": spec.camera_id,
                    "position": list(cfg.camera_enu(spec)),
                    "look_at": [
                        a + b for a, b in zip(cfg.camera_enu(spec),
                                              spec.look_at_offset(cfg.camera_range(spec)))
                    ],
                    "fov_degrees": spec.fov_degrees,
                    "width": spec.width,
                    "height": spec.height,
                    "distance": cfg.camera_range(spec),
                }
                for spec in cfg.cameras.values()
            ]
            out.append((cfg, build_scene(descriptor, cfg.scene_id)))
        return out

    def _fleet_bbox(self, scenes, *, pad_ratio: float = 0.3) -> tuple[float, float, float, float]:
        """(west, south, east, north) covering every cube footprint and every
        camera position."""
        lons: list[float] = []
        lats: list[float] = []
        for _, scene in scenes:
            lo, hi = scene.bounds
            z = float(lo[2])
            for x in (float(lo[0]), float(hi[0])):
                for y in (float(lo[1]), float(hi[1])):
                    lat, lon, _ = scene.coords.from_world([x, y, z])
                    lats.append(lat)
                    lons.append(lon)
            for camera in getattr(scene, "cameras", []):
                lat, lon, _ = scene.coords.from_world(np.asarray(camera.position, dtype=float))
                lats.append(lat)
                lons.append(lon)
        if not lats:
            return (2.29, 48.85, 2.31, 48.87)
        dlat = max(max(lats) - min(lats), 0.004) * pad_ratio
        dlon = max(max(lons) - min(lons), 0.004) * pad_ratio
        return (min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat)

    def _prepare_raster(self, bbox: tuple[float, float, float, float], pixels: int) -> tuple[Path, int, int]:
        """Fetch and cache the raster the Basemap textures with."""
        west, south, east, north = bbox
        key = hashlib.sha1(f"{west:.6f},{south:.6f},{east:.6f},{north:.6f},{pixels}".encode()).hexdigest()[:16]
        path = self.cache_dir / "rasters" / f"{key}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = path.with_suffix(".meta")
        if path.exists() and meta.exists():
            try:
                zoom, got = (int(v) for v in meta.read_text().split(","))
                return path, zoom, got
            except ValueError:
                pass
        # A blocked fetch must not be cached as though it were the real map, or
        # the empty basemap sticks around after the problem is fixed. Clearing
        # the flag lets the backoff window decide, rather than the last render.
        if time.time() >= self.tiles.blocked_until:
            self.tiles.blocked = False
        raster, zoom, got = self.tiles.mosaic_for_bbox(west, south, east, north, pixels=pixels)
        raster.save(path)
        if got:
            meta.write_text(f"{zoom},{got}")
        return path, zoom, got

    @staticmethod
    def _frame_offset(scene, fleet_coords) -> np.ndarray:
        """Vector taking a point from ``scene``'s local ENU frame into the
        fleet frame. Each descriptor carries its own geodetic origin, so a
        camera at local (0,0,0) is a different place for each one; drawing them
        in a shared frame without this offset stacks the whole fleet on one
        spot."""
        lat, lon, alt = scene.coords.origin
        offset = fleet_coords.to_world(lat, lon)
        return np.array([float(offset[0]), float(offset[1]), 0.0])

    def _fleet_scene(self, scenes, bbox):
        """One Scene whose cube covers the whole fleet, anchored at the first
        descriptor's geodetic origin. The Basemap sizes its ground plane from
        this, so a single raster serves every camera."""
        import copy

        from scene_model import Scene

        coords = scenes[0][1].coords
        xs: list[float] = []
        ys: list[float] = []
        zs: list[float] = []
        for _, scene in scenes:
            lo, hi = scene.bounds
            offset = self._frame_offset(scene, coords)
            for x in (float(lo[0]), float(hi[0])):
                for y in (float(lo[1]), float(hi[1])):
                    xs.append(x + offset[0])
                    ys.append(y + offset[1])
            zs += [float(lo[2]), float(hi[2])]

        west, south, east, north = bbox
        for lat, lon in ((south, west), (north, east)):
            w = coords.to_world(lat, lon)
            xs.append(float(w[0]))
            ys.append(float(w[1]))

        centre = np.array(
            [(min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, (min(zs) + max(zs)) / 2.0]
        )
        size = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 100.0)
        fleet = Scene(center=centre, size=size, coords=coords)
        for _, scene in scenes:
            offset = self._frame_offset(scene, coords)
            for camera in getattr(scene, "cameras", []):
                placed = copy.copy(camera)
                placed.position = np.asarray(camera.position, dtype=float) + offset
                fleet.add_camera(placed)
        return fleet

    def _build_visualizer(self, configs: Sequence[Any], width: int, height: int, view: str):
        import pyvista as pv

        from map_manager import Basemap
        from visualize import Visualizer

        pv.OFF_SCREEN = True

        scenes = self._scenes_for(configs)
        if not scenes:
            raise RuntimeError("no scenes to render")

        bbox = self._fleet_bbox(scenes)
        raster_path, zoom, tiles_ok = self._prepare_raster(bbox, max(width, 768))
        fleet_scene = self._fleet_scene(scenes, bbox)

        basemap = Basemap(
            fleet_scene,
            offline=True,  # the raster is already on disk, prepared above
            raster_path=str(raster_path),
            zoom=zoom,
            z=float(fleet_scene.bounds[0][2]),
        )

        visualizer = Visualizer(fleet_scene, basemap=basemap, off_screen=True, window_size=(width, height))
        visualizer.plotter.set_background("#0d1117")
        try:
            visualizer.add_basemap(lighting=False)
        except Exception as exc:
            log.warning("basemap layer skipped: %s", exc)

        for index, (cfg, scene) in enumerate(scenes):
            offset = self._frame_offset(scene, fleet_scene.coords)
            colour = getattr(cfg, "colour", None) or hex_for(cfg.scene_id, index)
            self._draw_scene(visualizer, scene, cfg.name or cfg.scene_id, colour, offset)

        return visualizer, (zoom, tiles_ok)

    def _draw_scene(self, visualizer, scene, camera_id: str, colour: str,
                    offset: np.ndarray) -> None:
        """The camera's cube, the camera itself, and its frustum, moved from the
        descriptor's own local frame into the shared fleet frame."""
        import pyvista as pv

        plotter = visualizer.plotter
        lo, hi = (np.asarray(b, dtype=float) + offset for b in scene.bounds)
        box = pv.Box(bounds=(float(lo[0]), float(hi[0]), float(lo[1]), float(hi[1]), float(lo[2]), float(hi[2])))
        plotter.add_mesh(box, color=colour, opacity=0.06, show_edges=False)
        plotter.add_mesh(box.extract_all_edges(), color=colour, line_width=2)

        for camera in getattr(scene, "cameras", []):
            position = np.asarray(camera.position, dtype=float) + offset
            plotter.add_mesh(pv.Sphere(radius=max(scene.size * 0.012, 1.0), center=position), color=colour)
            try:
                import copy as _copy

                placed = _copy.copy(camera)
                placed.position = position
                visualizer.plot_frustum(placed, color=colour, opacity=0.16)
            except Exception as exc:
                log.debug("frustum skipped for %s: %s", camera_id, exc)
            try:
                plotter.add_point_labels(
                    np.array([position + np.array([0.0, 0.0, scene.size * 0.05])]),
                    [camera_id],
                    font_size=13,
                    text_color="#ffffff",
                    shape_color="#161b22",
                    shape_opacity=0.75,
                    point_size=1,
                    always_visible=True,
                )
            except Exception:
                pass

    # ---------------------------- pyvista path ----------------------------- #
    def _render_pyvista(
        self, scenes: Sequence[Any], width: int, height: int, view: str
    ) -> tuple[bytes, int, int]:
        visualizer, (zoom, tiles_ok) = self._build_visualizer(scenes, width, height, view)
        try:
            plotter = visualizer.plotter
            if view == "top":
                plotter.camera_position = "xy"
                plotter.camera.zoom(1.2)
            else:
                visualizer.reset_camera(azimuth=30, elevation=20)
                plotter.camera.zoom(1.1)
            plotter.enable_lightkit()
            img = plotter.screenshot(None, return_img=True)
        finally:
            visualizer.close()
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, format="PNG")
        return buf.getvalue(), zoom, tiles_ok

    # ----------------------------- pillow path ----------------------------- #
    def _render_pillow(self, configs: Sequence[Any], width: int, height: int) -> tuple[bytes, int, int]:
        scenes = self._scenes_for(configs)
        bbox = self._fleet_bbox(scenes)
        west, south, east, north = bbox
        raster_path, zoom, tiles_ok = self._prepare_raster(bbox, max(width, 768))
        base = Image.open(raster_path).convert("RGBA").resize((width, height), Image.LANCZOS)
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        font = _load_font(13)

        def to_px(lat: float, lon: float) -> tuple[float, float]:
            u = (lon - west) / max(east - west, 1e-9)
            v = (north - lat) / max(north - south, 1e-9)
            return u * width, v * height

        for index, cfg in enumerate(configs):
            colour = _hex_to_rgb(getattr(cfg, "colour", None)) or tuple(
                int(c * 255) for c in colour_for(cfg.scene_id, index)
            )

            # the scene cube's footprint: the square that was drawn on the map
            square = [to_px(lat, lon) for lat, lon in cfg.ground_polygon()]
            if len(square) > 2:
                draw.polygon(square, fill=colour + (40,))
                # a thick outline, because a 1px line over aerial imagery
                # disappears at exactly the zoom levels that matter
                draw.line(square + [square[0]], fill=colour + (255,), width=4, joint="curve")
            if cfg.name:
                sx, sy = square[0]
                draw.text((sx + 6, sy + 4), cfg.name, font=font, fill=colour + (255,))

            for spec in cfg.cameras.values():
                cone = [to_px(lat, lon) for lat, lon in cfg.camera_cone(spec)]
                if len(cone) > 2:
                    draw.polygon(cone, fill=colour + (85,))
                    draw.line(cone + [cone[0]], fill=colour + (255,), width=3, joint="curve")
                lat, lon = cfg.camera_latlon(spec)
                x, y = to_px(lat, lon)
                axis = cfg.camera_axis(spec)
                ax, ay = to_px(*axis[-1])
                # The aim line, except straight up where there is none to draw.
                if not spec.is_vertical:
                    draw.line([x, y, ax, ay], fill=colour + (230,), width=3)
                draw.ellipse([x - 8, y - 8, x + 8, y + 8], fill=colour + (255,),
                             outline=(15, 20, 25, 255), width=3)

                label = spec.camera_id
                tw = draw.textlength(label, font=font)
                draw.rectangle([x + 9, y - 9, x + 17 + tw, y + 8], fill=(13, 17, 23, 210))
                draw.text((x + 13, y - 7), label, font=font, fill=(240, 246, 252, 255))

        out = Image.alpha_composite(base, overlay).convert("RGB")
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue(), zoom, tiles_ok

    # ------------------------------ annotation ----------------------------- #
    def _annotate(
        self,
        png: bytes,
        configs: Sequence[Any],
        zoom: int,
        tiles_ok: int,
        backend: str,
        snapshots: dict[str, bytes],
    ) -> bytes:
        img = Image.open(io.BytesIO(png)).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")
        small = _load_font(11)

        n_cams = sum(len(c.cameras) for c in configs)
        lines = [
            f"{len(configs)} scene(s), {n_cams} camera(s)  ·  render {backend}  ·  OSM zoom {zoom}",
            time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        ]
        if tiles_ok == 0:
            if self.offline:
                lines.append("offline: geometry only, no basemap")
            elif self.tiles.last_error:
                lines.append("no basemap — " + self.tiles.last_error.split(". ")[0])
                lines.append("geometry below is still correct")
            else:
                lines.append("no tiles available — geometry only")
        w = max(draw.textlength(t, font=small) for t in lines) + 20
        draw.rectangle([10, 10, 10 + w, 14 + 17 * len(lines)], fill=(13, 17, 23, 200))
        for i, text in enumerate(lines):
            draw.text((20, 15 + 17 * i), text, font=small, fill=(201, 209, 217, 255))

        draw.text(
            (12, img.height - 20),
            ATTRIBUTION,
            font=small,
            fill=(230, 236, 241, 255),
            stroke_width=2,
            stroke_fill=(13, 17, 23, 220),
        )

        if snapshots:
            thumb_w, pad = 168, 10
            x, y = img.width - thumb_w - pad, pad + 60
            pairs = [(cfg, spec) for cfg in configs for spec in cfg.cameras.values()]
            for index, (cfg, spec) in enumerate(pairs):
                data = snapshots.get(spec.uid)
                if not data or y + 110 > img.height:
                    continue
                try:
                    thumb = Image.open(io.BytesIO(data)).convert("RGB")
                except Exception:
                    continue
                thumb.thumbnail((thumb_w, 120))
                colour = _hex_to_rgb(getattr(cfg, "colour", None)) or tuple(
                    int(c * 255) for c in colour_for(spec.camera_id, index)
                )
                draw.rectangle([x - 3, y - 3, x + thumb.width + 3, y + thumb.height + 21], fill=(13, 17, 23, 220))
                img.paste(thumb, (x, y))
                draw.rectangle([x, y, x + thumb.width, y + thumb.height], outline=colour + (255,), width=2)
                draw.text((x + 3, y + thumb.height + 4), spec.camera_id, font=small, fill=colour + (255,))
                y += thumb.height + 30

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


def _load_font(size: int) -> ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _hex_to_rgb(value: str | None) -> tuple[int, int, int] | None:
    if not value:
        return None
    v = value.lstrip("#")
    if len(v) != 6:
        return None
    try:
        return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))
    except ValueError:
        return None


def descriptor_of(cfg) -> dict:
    """Scene descriptor with its cameras attached, for the subprocess exporter."""
    d = dict(cfg.to_descriptor())
    d["cameras"] = [
        {
            "camera_id": spec.camera_id,
            "position": list(cfg.camera_enu(spec)),
            "look_at": [
                a + b for a, b in zip(cfg.camera_enu(spec),
                                      spec.look_at_offset(cfg.camera_range(spec)))
            ],
            "fov_degrees": spec.fov_degrees,
            "width": spec.width,
            "height": spec.height,
            "distance": cfg.camera_range(spec),
        }
        for spec in cfg.cameras.values()
    ]
    return d
