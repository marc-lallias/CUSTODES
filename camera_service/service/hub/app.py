"""Camera hub entrypoint.

Runs three things in one process:
  * the frame sources (mp4 playback and Raspberry Pi websocket clients)
  * the downstream websocket API, for other containers          (port 8765)
  * the Flask dashboard and REST API, in a worker thread        (port 8080)

The asyncio loop owns the cameras. Flask only reads the latest frame slot, or
schedules coroutines on the loop for registry changes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from hub_ws import HubWebsocketServer
from mapview import MapRenderer
from registry import CameraRegistry
from store import SceneStore
from web import create_app


def env_str(name: str, default: str) -> str:
    return os.environ.get(name, default)


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_float(name: str, default: float | None) -> float | None:
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self) -> None:
        self.cameras_dir = Path(env_str("CAMERAS_DIR", "/data/cameras"))
        self.video_dir = Path(env_str("VIDEO_DIR", str(self.cameras_dir / "source_mp4")))
        self.state_dir = Path(env_str("STATE_DIR", "/data/state"))
        self.http_host = env_str("HTTP_HOST", "0.0.0.0")
        self.http_port = env_int("HTTP_PORT", 8080)
        self.ws_host = env_str("WS_HOST", "0.0.0.0")
        self.ws_port = env_int("WS_PORT", 8765)
        self.ws_public_url = env_str("WS_PUBLIC_URL", "")
        self.jpeg_quality = env_int("JPEG_QUALITY", 80)
        self.max_fps = env_float("MAX_FPS", None)
        self.max_width = env_int("MAX_WIDTH", 1280)
        # Waitress worker threads. Every open MJPEG stream holds one for as
        # long as the viewer watches, so this is not "how many requests at
        # once" but "how many viewers plus requests at once". At the old 16, a
        # dozen open feeds left nothing for the API and the console froze.
        self.http_threads = env_int("HTTP_THREADS", 64)
        self.map_offline = env_bool("MAP_OFFLINE", False)
        self.map_cache_ttl = env_float("MAP_CACHE_TTL", 20.0)
        self.use_pyvista = env_bool("USE_PYVISTA", True)
        self.log_level = env_str("LOG_LEVEL", "INFO").upper()

    def as_dict(self) -> dict:
        return {
            "cameras_dir": str(self.cameras_dir),
            "video_dir": str(self.video_dir),
            "http_port": self.http_port,
            "ws_port": self.ws_port,
            "ws_public_url": self.ws_public_url or f"ws://<host>:{self.ws_port}",
            "map_cache_ttl": self.map_cache_ttl,
            "http_threads": self.http_threads,
        }


def start_xvfb_if_needed() -> None:
    """VTK needs a GL context. OSMesa works headless; otherwise start xvfb."""
    if os.environ.get("PYVISTA_OFF_SCREEN", "true").lower() not in ("1", "true", "yes"):
        return
    try:
        import pyvista as pv

        pv.OFF_SCREEN = True
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            try:
                pv.start_xvfb(wait=0.3)
            except Exception:
                pass  # OSMesa build, no xvfb needed
    except Exception as exc:  # pyvista missing: the 2D fallback still works
        logging.getLogger("app").warning("pyvista unavailable: %s", exc)


async def main() -> None:
    settings = Settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)-10s %(message)s",
    )
    log = logging.getLogger("app")
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    start_xvfb_if_needed()

    loop = asyncio.get_running_loop()

    store = SceneStore(
        settings.state_dir / "scenes.json", settings.cameras_dir, settings.video_dir
    )
    registry = CameraRegistry(
        store,
        jpeg_quality=settings.jpeg_quality,
        max_fps=settings.max_fps,
        max_width=settings.max_width,
    )
    map_renderer = MapRenderer(
        settings.state_dir / "map", offline=settings.map_offline, use_pyvista=settings.use_pyvista
    )
    ws_server = HubWebsocketServer(store, registry, settings.ws_host, settings.ws_port)

    # Restored layout first, then anything new dropped in the descriptor folder.
    store.load()
    imported = store.import_descriptors()
    if imported["added"]:
        log.info("imported descriptors: %s", imported["added"])
    await registry.reconcile()
    store.save()
    await ws_server.start()

    app = create_app(store, registry, loop, map_renderer, ws_server, settings.as_dict())

    def serve_http() -> None:
        try:
            from waitress import serve

            log.info("dashboard on http://%s:%s", settings.http_host, settings.http_port)
            serve(
                app,
                host=settings.http_host,
                port=settings.http_port,
                threads=settings.http_threads,
                channel_timeout=600,
                clear_untrusted_proxy_headers=True,
                _quiet=True,
            )
        except ImportError:
            log.warning("waitress missing, using the Flask dev server")
            app.run(host=settings.http_host, port=settings.http_port, threaded=True, debug=False)

    threading.Thread(target=serve_http, name="http", daemon=True).start()

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    log.info(
        "hub ready: %d scene(s), %d camera(s), websocket API on ws://%s:%d",
        len(store.scenes),
        len(registry.ids()),
        settings.ws_host,
        settings.ws_port,
    )
    await stop.wait()
    log.info("shutting down")
    await ws_server.stop()
    await registry.shutdown()
    store.save(force=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
