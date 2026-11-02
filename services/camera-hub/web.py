"""Flask side: the operator console, the REST API and the browser friendly
MJPEG streams.

Flask runs in its own thread; the cameras live on the asyncio loop. Anything
that starts or stops a source is therefore bounced onto the loop with
run_coroutine_threadsafe. Reading the latest frame does not need the loop: the
sources publish into a thread safe slot.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from flask import Flask, Response, jsonify, redirect, render_template, request

from protocol import epoch_to_iso
from registry import CameraRegistry
from store import SceneStore, StoreError

log = logging.getLogger("web")

BOUNDARY = "frameboundary"


def create_app(
    store: SceneStore,
    registry: CameraRegistry,
    loop: asyncio.AbstractEventLoop,
    map_renderer,
    ws_server,
    settings: dict[str, Any],
) -> Flask:
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config["JSON_SORT_KEYS"] = False
    started = time.time()

    # An MJPEG response never ends, so it holds its worker thread for as long as
    # somebody is watching. Left unbounded, a handful of open feeds (a console,
    # a dashboard, a forgotten tab) took every thread waitress had and the hub
    # stopped answering anything at all — the API, the tiles, the console's own
    # refresh. Streams get most of the pool; the rest is reserved for requests
    # that finish, so the console can always talk to the hub.
    _threads = int(settings.get("http_threads") or 64)
    _stream_slots = threading.BoundedSemaphore(max(2, _threads - max(8, _threads // 4)))
    _stream_count = {"open": 0}
    _stream_lock = threading.Lock()

    def _stream_begin() -> bool:
        if not _stream_slots.acquire(blocking=False):
            return False
        with _stream_lock:
            _stream_count["open"] += 1
        return True

    def _stream_end() -> None:
        with _stream_lock:
            _stream_count["open"] = max(0, _stream_count["open"] - 1)
        _stream_slots.release()

    def run_async(coro, timeout: float = 30.0):
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=timeout)

    def touch() -> None:
        store.save()
        map_renderer.invalidate()

    @app.errorhandler(StoreError)
    def _store_error(exc: StoreError):
        return jsonify({"error": str(exc)}), 400

    @app.after_request
    def _cors(resp: Response) -> Response:
        resp.headers.setdefault("Access-Control-Allow-Origin", "*")
        resp.headers.setdefault("Access-Control-Allow-Headers", "Content-Type")
        resp.headers.setdefault("Access-Control-Allow-Methods", "GET,POST,PUT,PATCH,DELETE,OPTIONS")
        return resp

    # ------------------------------ pages ------------------------------ #
    @app.get("/")
    def dashboard():
        # The browser is told where to get its tiles. When the hub cannot fetch
        # them itself (no OSM_USER_AGENT, offline, blocked) every proxied tile
        # is a request to us that ends in a redirect somewhere else — two round
        # trips per tile, dozens per pan, all through our worker threads. In
        # that state the browser goes straight to the tile server instead.
        tiles = map_renderer.tiles
        return render_template(
            "dashboard.html",
            settings={
                **settings,
                "tile_proxy": tiles.usable_by_server(),
                "tile_url": tiles.upstream_url(0, 0, 0) and tiles.url_template(),
                "tile_attribution": tiles.attribution(),
            },
        )

    # ------------------------------ tiles proxy ----------------------- #
    # The interactive map fetches through here so the browser and the
    # server-side renderer share one on-disk cache: pan the map, and the
    # tiles the renderer needs are already there.
    #
    # If the hub cannot fetch a tile — no OSM_USER_AGENT, blocked, offline,
    # no route — it hands the browser a redirect to the upstream tile instead
    # of a blank square. The browser can very often reach a tile server the
    # server cannot, and an interactive map that works beats one that is
    # technically consistent and empty.
    @app.get("/api/tiles/<int:z>/<int:x>/<int:y>.png")
    def tile_proxy(z: int, x: int, y: int):
        raw = None
        try:
            # Bytes straight off the disk cache: decoding a PNG and re-encoding
            # it for every tile of every pan was pure waste.
            raw = map_renderer.tiles.get_bytes(z, x, y)
        except Exception as exc:  # never let a tile take the page down
            log.debug("tile %s/%s/%s failed: %s", z, x, y, exc)

        if raw is None:
            upstream = map_renderer.tiles.upstream_url(z, x, y)
            if upstream:
                return redirect(upstream, code=302)
            return jsonify({"error": "no tile"}), 404

        resp = Response(raw, mimetype="image/png")
        # The server tracks real freshness; let the browser hold it a while.
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    # ------------------------------ status ----------------------------- #
    @app.get("/api/health")
    def health():
        cameras = registry.camera_list()
        return jsonify(
            {
                "status": "ok",
                "uptime_s": round(time.time() - started, 1),
                "server_time": time.time(),
                "server_time_iso": epoch_to_iso(time.time()),
                "scenes": len(store.scenes),
                "cameras": len(cameras),
                "live": sum(1 for c in cameras if c["stream"].get("state") == "live"),
                "consumers": len(ws_server.clients),
                "websocket_url": settings["ws_public_url"],
                "last_sync_restart": registry.last_sync_restart,
            }
        )

    @app.get("/api/stats")
    def stats():
        return jsonify(
            {
                "server_time": time.time(),
                **registry.snapshot(),
                "consumers": ws_server.describe(),
                "streams_open": _stream_count["open"],
                "http_threads": _threads,
                "map_backend": map_renderer.last_backend,
                "map_error": map_renderer.last_error,
                "tile_error": map_renderer.tiles.last_error,
                "tiles": map_renderer.tile_stats(),
            }
        )

    @app.get("/api/state")
    def state():
        """Scenes and cameras in one call: what the dashboard polls.

        The console reloads this every few seconds, so it is the one endpoint
        that must not fail. The core payload is built first; every extra is
        added independently and a failing one is reported as a warning rather
        than taken as licence to return a 500 and blank the whole page.
        """
        snap = registry.snapshot()
        problems: list[str] = []

        for key, produce in (
            ("videos", store.available_videos),
            ("last_sync_restart", lambda: registry.last_sync_restart),
            ("map_warning", lambda: map_renderer.tiles.last_error),
            ("all_paused", lambda: registry.all_paused),
        ):
            try:
                snap[key] = produce()
            except Exception as exc:
                snap[key] = None
                problems.append(f"{key}: {type(exc).__name__}: {exc}")
                log.warning("/api/state could not produce %s: %s", key, exc)

        if problems:
            snap["degraded"] = problems
        return jsonify(snap)

    # ------------------------------ scenes ----------------------------- #
    @app.get("/api/scenes")
    def list_scenes():
        return jsonify({"scenes": [s.to_view() for s in store.all_scenes()]})

    @app.post("/api/scenes")
    def create_scene():
        scene = store.create_scene(request.get_json(silent=True) or {})
        touch()
        registry.notify("scene_added", scene_id=scene.scene_id)
        return jsonify(scene.to_view()), 201

    @app.get("/api/scenes/<scene_id>")
    def get_scene(scene_id: str):
        scene = store.scene(scene_id)
        return jsonify(
            {
                **scene.to_view(),
                "cameras": [registry.camera_view(scene, c) for c in scene.cameras.values()],
            }
        )

    @app.get("/api/scenes/<scene_id>/descriptor")
    def scene_descriptor(scene_id: str):
        """The scene in the project's own format, ready to hand to the other
        tools."""
        return jsonify(store.scene(scene_id).to_descriptor())

    @app.get("/api/scenes/<scene_id>/export")
    def export_scene(scene_id: str):
        """A full, self-contained copy of the scene: everything in
        ``to_descriptor()`` plus its name, colour and every camera, in the
        same shape this scene has inside scenes.json. Round-trips back into a
        new scene through Scene.from_dict, so this is what "copy the whole
        scene" means — save it, hand it to someone else, or re-import it."""
        return jsonify(store.scene(scene_id).to_dict())

    @app.patch("/api/scenes/<scene_id>")
    @app.put("/api/scenes/<scene_id>")
    def update_scene(scene_id: str):
        scene = store.update_scene(scene_id, request.get_json(silent=True) or {})
        touch()
        registry.notify("scene_updated", scene_id=scene_id)
        return jsonify(scene.to_view())

    @app.delete("/api/scenes/<scene_id>")
    def delete_scene(scene_id: str):
        camera_ids = store.delete_scene(scene_id)
        run_async(registry.reconcile())
        touch()
        registry.notify("scene_removed", scene_id=scene_id, cameras=camera_ids)
        return jsonify({"removed": scene_id, "cameras": camera_ids})

    @app.post("/api/scenes/import")
    def import_descriptors():
        # Pressed by a person, so it re-imports files whose scene was deleted.
        result = store.import_descriptors(force=True)
        run_async(registry.reconcile())
        touch()
        registry.notify("scenes_imported")
        return jsonify(result)

    # ----------------------------- cameras ----------------------------- #
    @app.get("/api/cameras")
    def list_cameras():
        return jsonify({"cameras": registry.camera_list(), "server_time": time.time()})

    @app.post("/api/scenes/<scene_id>/cameras")
    def add_camera(scene_id: str):
        spec = store.add_camera(scene_id, request.get_json(silent=True) or {})
        run_async(registry.reconcile())
        touch()
        registry.notify("camera_added", camera_id=spec.uid, scene_id=scene_id)
        scene = store.scene(scene_id)
        return jsonify(registry.camera_view(scene, spec)), 201

    @app.get("/api/cameras/<camera_id>")
    def get_camera(camera_id: str):
        scene, spec = store.camera(camera_id)
        return jsonify(registry.camera_view(scene, spec))

    @app.patch("/api/cameras/<camera_id>")
    @app.put("/api/cameras/<camera_id>")
    def update_camera(camera_id: str):
        scene, spec, restart = store.update_camera(camera_id, request.get_json(silent=True) or {})
        if restart:
            run_async(registry.restart_camera(camera_id))
        touch()
        registry.notify("camera_updated", camera_id=spec.uid, scene_id=scene.scene_id)
        return jsonify(registry.camera_view(scene, spec))

    @app.post("/api/cameras/<camera_id>/move")
    def move_camera(camera_id: str):
        data = request.get_json(silent=True) or {}
        target = str(data.get("scene_id") or "")
        spec = store.move_camera(camera_id, target)
        touch()
        registry.notify("camera_moved", camera_id=camera_id, scene_id=target)
        return jsonify(registry.camera_view(store.scene(target), spec))

    @app.delete("/api/cameras/<camera_id>")
    def remove_camera(camera_id: str):
        spec = store.remove_camera(camera_id)
        run_async(registry.drop_camera(spec.uid))
        touch()
        registry.notify("camera_removed", camera_id=spec.uid, scene_id=spec.scene_id)
        return jsonify({"removed": spec.uid, "camera_id": spec.camera_id})

    @app.post("/api/cameras/<camera_id>/restart")
    def restart_camera(camera_id: str):
        store.camera(camera_id)
        run_async(registry.restart_camera(camera_id))
        return jsonify({"restarted": camera_id})

    @app.post("/api/cameras/<camera_id>/pause")
    def pause_camera(camera_id: str):
        _, spec = store.camera(camera_id)
        registry.set_paused(spec.uid, True)
        return jsonify({"paused": [spec.uid]})

    @app.post("/api/cameras/<camera_id>/resume")
    def resume_camera(camera_id: str):
        _, spec = store.camera(camera_id)
        registry.set_paused(spec.uid, False)
        return jsonify({"resumed": [spec.uid]})

    @app.post("/api/cameras/pause-all")
    def pause_all():
        """Freeze every source where it stands. Restarts and syncs done while
        paused stay paused, so the feeds hold frame 0 until resumed."""
        changed = registry.set_paused(None, True)
        return jsonify({"paused": changed, "all_paused": registry.all_paused})

    @app.post("/api/cameras/resume-all")
    def resume_all():
        changed = registry.set_paused(None, False)
        return jsonify({"resumed": changed, "all_paused": registry.all_paused})

    @app.post("/api/cameras/sync-restart")
    def sync_restart():
        """Restart every mp4 feed onto one shared timeline."""
        data = request.get_json(silent=True) or {}
        result = run_async(registry.sync_restart(data.get("scene_id")))
        return jsonify(result)

    # ------------------------------ frames ----------------------------- #
    @app.get("/api/cameras/<camera_id>/frame.json")
    def frame_meta(camera_id: str):
        _, spec = store.camera(camera_id)
        source = registry.source(spec.uid)
        frame = source.latest.get() if source else None
        if frame is None:
            return jsonify({"camera_id": camera_id, "frame": None, "server_time": time.time()})
        header = frame.header.to_dict()
        header["iso"] = epoch_to_iso(frame.header.ts)
        header["age_ms"] = round((time.time() - frame.header.ts) * 1000, 1)
        return jsonify({"camera_id": camera_id, "frame": header, "server_time": time.time()})

    @app.get("/api/cameras/<camera_id>/snapshot.jpg")
    def snapshot(camera_id: str):
        _, spec = store.camera(camera_id)
        source = registry.source(spec.uid)
        frame = source.latest.get() if source else None
        if frame is None:
            return jsonify({"error": "no frame yet"}), 503
        resp = Response(frame.payload, mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Frame-Timestamp"] = f"{frame.header.ts:.6f}"
        resp.headers["X-Frame-Timestamp-ISO"] = epoch_to_iso(frame.header.ts)
        resp.headers["X-Frame-Timestamp-Source"] = frame.header.ts_source
        resp.headers["X-Frame-Seq"] = str(frame.header.seq)
        return resp

    @app.get("/api/cameras/<camera_id>/stream.mjpg")
    def mjpeg(camera_id: str):
        _, spec = store.camera(camera_id)  # 400 early if unknown
        uid = spec.uid
        fps = request.args.get("fps", type=float)
        min_period = 1.0 / fps if fps else 0.0

        if not _stream_begin():
            # Refusing here is the kind thing to do: one viewer sees a broken
            # image and a clear reason, instead of everybody seeing a hub that
            # has stopped responding.
            return (
                jsonify({
                    "error": "too many live streams open on this hub",
                    "open": _stream_count["open"],
                    "hint": "close a feed, or raise HTTP_THREADS",
                }),
                503,
            )

        def generate():
            version = -1
            last = 0.0
            idle_deadline = time.time() + 90
            try:
                while True:
                    source = registry.source(uid)
                    if source is None:
                        break  # camera removed or disabled while streaming
                    version, frame = source.latest.wait_next(version, timeout=5.0)
                    if frame is None:
                        if time.time() > idle_deadline:
                            break
                        continue
                    idle_deadline = time.time() + 90
                    now = time.monotonic()
                    if min_period and now - last < min_period:
                        continue
                    last = now
                    head = (
                        f"--{BOUNDARY}\r\n"
                        f"Content-Type: image/jpeg\r\n"
                        f"Content-Length: {len(frame.payload)}\r\n"
                        f"X-Frame-Timestamp: {frame.header.ts:.6f}\r\n"
                        f"X-Frame-Seq: {frame.header.seq}\r\n\r\n"
                    ).encode("ascii")
                    yield head + frame.payload + b"\r\n"
            finally:
                # Whether the viewer closed the tab, the camera vanished or the
                # feed went quiet, the thread goes back to the pool here.
                _stream_end()

        resp = Response(generate(), mimetype=f"multipart/x-mixed-replace; boundary={BOUNDARY}")
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    # ------------------------------- map ------------------------------- #
    @app.get("/api/map/render.png")
    def map_render():
        view = request.args.get("view", "3d")
        width = min(max(request.args.get("w", default=1280, type=int), 320), 2400)
        height = min(max(request.args.get("h", default=860, type=int), 240), 1600)
        thumbs = request.args.get("thumbs", "1") not in ("0", "false", "no")
        scene_id = request.args.get("scene_id")

        scenes = [store.scene(scene_id)] if scene_id else store.all_scenes()
        snapshots = {}
        if thumbs:
            for scene in scenes:
                for spec in scene.cameras.values():
                    source = registry.source(spec.uid)
                    frame = source.latest.get() if source else None
                    if frame is not None:
                        snapshots[spec.uid] = frame.payload
        ttl = 0.0 if request.args.get("fresh") else float(settings.get("map_cache_ttl", 20))
        png = map_renderer.render(scenes, width=width, height=height, view=view, ttl=ttl, snapshots=snapshots)
        resp = Response(png, mimetype="image/png")
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Render-Backend"] = map_renderer.last_backend
        return resp

    @app.get("/api/map/scene.html")
    def map_scene_html():
        """Interactive 3D scene, exported by the project's own Visualizer.

        Built in a subprocess (see mapview.render_html) and noticeably slower
        than the PNG, so it is a deliberate click rather than something polled.
        """
        width = min(max(request.args.get("w", default=1100, type=int), 320), 2400)
        height = min(max(request.args.get("h", default=800, type=int), 240), 1600)
        scene_id = request.args.get("scene_id")
        scenes = [store.scene(scene_id)] if scene_id else store.all_scenes()
        if not scenes:
            return jsonify({"error": "no scenes to render"}), 400
        try:
            html = map_renderer.render_html(scenes, width=width, height=height)
        except Exception as exc:
            return jsonify({"error": str(exc)}), 503
        resp = Response(html, mimetype="text/html")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/map/geojson")
    def map_geojson():
        """Scene footprints, camera positions, view axes and FOV cones."""
        features = []
        for scene in store.all_scenes():
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [[[lon, lat] for lat, lon in scene.ground_polygon()]],
                    },
                    "properties": {"role": "scene", "scene_id": scene.scene_id,
                                   "name": scene.name, "colour": scene.colour, "size_m": scene.size},
                }
            )
            for spec in scene.cameras.values():
                view = scene.camera_view(spec)
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [view["lon"], view["lat"]]},
                        "properties": {"role": "camera", "camera_id": spec.camera_id,
                                       "uid": spec.uid,
                                       "scene_id": scene.scene_id, "colour": scene.colour,
                                       "azimuth_deg": spec.azimuth_deg,
                                       "elevation_deg": spec.elevation_deg,
                                       "fov_degrees": spec.fov_degrees},
                    }
                )
                if view["cone"]:
                    features.append(
                        {
                            "type": "Feature",
                            "geometry": {"type": "Polygon",
                                         "coordinates": [[[lon, lat] for lat, lon in view["cone"]]]},
                            "properties": {"role": "fov", "camera_id": spec.camera_id,
                                           "uid": spec.uid,
                                           "scene_id": scene.scene_id, "colour": scene.colour},
                        }
                    )
        return jsonify({"type": "FeatureCollection", "features": features})

    # ---------------------------- consumers ---------------------------- #
    @app.get("/api/consumers")
    def consumers():
        return jsonify({"consumers": ws_server.describe()})

    return app
