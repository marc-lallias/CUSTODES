"""Application entry point.

Wires the pieces together and starts the server:

    DemoSceneSource ->(geometry)-> PyDeckMap ->(layers)-> Dashboard
                                                              |
                                              socket_events (real-time)
                                                              |
                                                        Flask + SocketIO

To use your own data, replace ``DemoSceneSource`` with your ``SceneSource``
implementation (see scene_source.py). Nothing else here changes.

Three things can put a scene on the map, and they all end up in
``socket_events.publish_scene``:

  1. ``default_load/`` — scene.json + camera JSONs sitting next to the app,
     loaded at startup.
  2. the camera hub — a live websocket link (hub_client.py) that imports the
     hub's scenes and cameras and re-imports on every change it reports. It
     starts last, so live data wins over the files on disk.
  3. the sidebar — "Import scene" picks one of the hub's scenes, or the files
     drawer loads one by hand (which suspends 2 until a hub scene is picked).
"""

from __future__ import annotations

import json
import os
import time
import urllib.request

from flask import Flask, Response, jsonify, render_template, send_from_directory, stream_with_context
from flask_socketio import SocketIO

from config import Config
from dashboard import Dashboard
from hub_client import HubClient
from hub_source import HubImport, HubSceneSource
from py_deck_map import PyDeckMap
from realtime import SpherePusher
from scene_source import DemoSceneSource
from scene_json_source import JsonSceneSource
from socket_events import publish_scene, register_socket_events
from video_library import VideoLibrary
from voxel_store import VoxelStore


def hub_fingerprint(hub_import: HubImport) -> str:
    """Everything about the hub's state that the map or the sidebar shows.

    Compared as a string so a registry event that changed something we don't
    draw — a frame counter, a byte total — doesn't cost a scene rebuild.
    """
    parts = [hub_import.selected or "*"]
    for scene in hub_import.scenes:
        parts.append(f"s:{scene.get('scene_id')}:{scene.get('name')}:{scene.get('colour')}"
                     f":{scene.get('center')}:{scene.get('size')}")
    for camera in hub_import.cameras:
        stream = camera.get("stream") or {}
        parts.append(
            f"c:{camera.get('uid')}:{camera.get('camera_id')}:{camera.get('scene_id')}"
            f":{camera.get('gps')}:{camera.get('azimuth_deg')}:{camera.get('elevation_deg')}"
            f":{camera.get('fov_degrees')}:{camera.get('range_m')}:{camera.get('enabled')}"
            f":{camera.get('kind')}:{camera.get('video')}:{stream.get('state')}"
        )
    return "|".join(parts)


def create_app() -> tuple[Flask, SocketIO]:
    app = Flask(__name__)
    app.config.from_object(Config)

    # threading async mode keeps dependencies minimal and is plenty for a
    # control dashboard. For many concurrent clients, switch to eventlet/gevent.
    socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

    # Browser-side settings (GeoServer WMS overlay + terrain DEM) handed to the
    # client on connect. app.py owns config; the client just consumes it.
    client_config = {
        "geoserver": {
            "wmsBaseUrl": Config.GEOSERVER_WMS_URL,
            "layers": Config.GEOSERVER_WMS_LAYERS,
        },
        "terrain": {
            "demUrl": Config.TERRAIN_DEM_URL,
        },
        "satellite": {
            "tileUrl": Config.SATELLITE_TILE_URL,
            "attribution": Config.SATELLITE_ATTRIBUTION,
        },
        "voxelIcons": {
            "maxZoom": Config.VOXEL_ICON_ZOOM,
            "maxVoxels": Config.VOXEL_ICON_MAX,
            "clusterM": Config.VOXEL_ICON_CLUSTER_M,
        },
    }

    # The live-detection voxel store is a WEB-SERVER singleton: the detection
    # server pushes cube values into it, and it outlives scene reloads (its grid
    # is re-pointed at each new scene by PyDeckMap). Stale cubes reset to 0 after
    # VOXEL_RESET_AFTER seconds.
    detection_store = VoxelStore(
        reset_after=Config.VOXEL_RESET_AFTER,
        layer_id="voxels",
    )

    # How every PyDeckMap gets built — at startup *and* on every JSON import.
    # Dashboard keeps these so set_scene() can't silently drop them. The grid is
    # built from each scene's box inside PyDeckMap; CELL_M is the cube size.
    map_options = {
        "camera_dome_m": Config.CAMERA_DOME_M,
        "cell_m": Config.VOXEL_CELL_M,
        "detection_store": detection_store,
        "overlap_config": {
            "min_count": Config.OVERLAP_MIN_COUNT,
            "max_count": Config.OVERLAP_MAX_COUNT,
            "max_cubes": Config.OVERLAP_MAX_CUBES,
        },
    }

    # Compose the scene -> map -> dashboard chain, plus the real-time pusher.
    scene = DemoSceneSource()
    dashboard = Dashboard(
        PyDeckMap(scene, **map_options),
        client_config=client_config,
        map_options=map_options,
    )
    sphere = SpherePusher(socketio, scene, hz=Config.SPHERE_HZ)

    # What the camera hub has told us, and which of its scenes is on the map.
    # The websocket client below fills it; the sidebar's scene picker reads it.
    hub_import = HubImport(http_base=Config.HUB_HTTP_URL, preferred=Config.HUB_SCENE)

    # Passing None when the hub is off is what makes the sidebar say "switched
    # off" instead of pretending to connect to something nobody asked for.
    register_socket_events(
        socketio, dashboard, sphere, detection_store,
        hub_import if Config.HUB_ENABLED else None,
    )

    @app.route("/")
    def index():
        return render_template("index.html")

    # HTTP control for the push demo — handy for a quick manual test:
    #   curl -X POST http://localhost:5000/api/sphere/start
    #   curl -X POST http://localhost:5000/api/sphere/stop
    @app.route("/api/sphere/<action>", methods=["POST"])
    def sphere_control(action: str):
        if action == "start":
            sphere.start()
            socketio.emit("sphere_state", {"running": True})
        elif action == "stop":
            sphere.stop()
            socketio.emit("sphere_state", {"running": False})
        else:
            return jsonify(error="unknown action; use start|stop"), 400
        return jsonify(running=sphere.running)

    # --- Video previews ---------------------------------------------------
    # /api/videos tells the sidebar which cameras have a clip; /videos/<name>
    # streams it. send_from_directory does the safe path join, so a filename
    # like ../../etc/passwd can't escape the folder.
    @app.route("/api/videos")
    def api_videos():
        library = VideoLibrary(app.config["VIDEO_FOLDER"])
        cams = dashboard.cameras()
        # Hub cameras already know which mp4 they play; that beats guessing from
        # the filename. Cameras from any other source simply have no hint.
        hints = {str(c["id"]): c["video"] for c in cams if c.get("video")}
        return jsonify(library.describe(cams, hints))

    # --- Live camera pictures, proxied from the hub -----------------------
    # A video card shows the hub's MJPEG stream. The browser asks *this* service
    # for it and we relay the bytes, so the card is same-origin: no CORS, no
    # mixed content, and the hub only has to be reachable from here. The paths
    # match hub_source.STREAM_PATH / SNAPSHOT_PATH, which is what each camera
    # record hands the UI.
    def _proxy_hub(uid: str, path: str):
        # Only cameras the hub actually reported: this endpoint must not become
        # a general-purpose proxy into the hub's API.
        if uid not in {str(c["id"]) for c in dashboard.cameras()}:
            return jsonify(error=f"unknown camera: {uid}"), 404

        url = f"{Config.HUB_HTTP_URL.rstrip('/')}{path}"
        try:
            upstream = urllib.request.urlopen(url, timeout=Config.HUB_STREAM_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - report, don't crash the page
            return jsonify(error=f"hub unreachable at {url}: {exc}"), 502

        def pump():
            # An MJPEG response never ends. When the browser closes the card,
            # Flask closes this generator, which drops the hub connection too
            # instead of leaving it streaming into nothing.
            with upstream:
                while True:
                    chunk = upstream.read(64 * 1024)
                    if not chunk:
                        return
                    yield chunk

        return Response(
            stream_with_context(pump()),
            content_type=upstream.headers.get("Content-Type", "application/octet-stream"),
            direct_passthrough=True,   # no gzip/chunk rewriting on a live stream
        )

    @app.route("/api/cameras/<uid>/stream.mjpg")
    def camera_stream(uid: str):
        return _proxy_hub(uid, f"/api/cameras/{uid}/stream.mjpg")

    @app.route("/api/cameras/<uid>/snapshot.jpg")
    def camera_snapshot(uid: str):
        return _proxy_hub(uid, f"/api/cameras/{uid}/snapshot.jpg")

    @app.route("/videos/<path:filename>")
    def videos(filename: str):
        library = VideoLibrary(app.config["VIDEO_FOLDER"])
        if not library.exists:
            return jsonify(error=f"no such folder: {library.root}"), 404
        # conditional=True enables range requests, which is what lets you seek
        # in the <video> element instead of downloading the whole clip first.
        return send_from_directory(library.root, filename, conditional=True)

    # --- AUTO-LOAD from default_load/ folder on startup (if present) -----
    # Put scene.json + cameras.json (or camera_*.json) in ./default_load/
    # The app will start with your real data loaded, frustums colored/oriented
    # correctly, and map centered. You can still use the UI "Load into scene"
    # to override later.
    default_folder = "default_load"
    if os.path.isdir(default_folder):
        scene_path = os.path.join(default_folder, "scene.json")
        cam_files = sorted(
            f for f in os.listdir(default_folder)
            if f.endswith(".json") and f != "scene.json"
        )

        scene_d = None
        if os.path.exists(scene_path):
            with open(scene_path) as f:
                scene_d = json.load(f)

        cameras_list = []
        for name in cam_files:
            with open(os.path.join(default_folder, name)) as ff:
                data = json.load(ff)
                if isinstance(data, list):
                    cameras_list.extend(data)
                elif data:
                    cameras_list.append(data)

        # Load if we have EITHER a scene.json OR camera files. Previously this
        # only fired when cameras existed, so a scene.json on its own was
        # silently ignored and the app stayed on the default demo scene.
        if scene_d is not None or cameras_list:
            print(
                f"Auto-loading from {default_folder}/ "
                f"(scene.json={'yes' if scene_d else 'no'}, {len(cameras_list)} camera(s))"
            )
            try:
                new_scene = JsonSceneSource(scene_d, cameras_list)
                dashboard.set_scene(new_scene, label=f"{default_folder}/", source="files")
                sphere.set_scene(new_scene)
            except Exception as exc:
                print("Auto-load failed:", exc)

    # --- LIVE IMPORT from the camera hub ---------------------------------
    # Started last, so the hub's scene replaces anything default_load/ set up:
    # the hub is the live source of truth for scenes and camera poses, and it
    # re-imports by itself whenever the hub reports a change.
    # Fingerprint of the last state we drew, so a repeated or empty-handed
    # registry event doesn't rebuild the scene and re-broadcast it to every
    # browser for nothing.
    last_drawn: dict[str, str] = {}

    def on_hub_state(state: dict) -> None:
        """A fresh list from the hub: remember it, and redraw if it's ours to redraw."""
        hub_import.ingest(state, now=time.time())
        scenes = len(hub_import.scenes)
        cameras = len(hub_import.cameras)

        if hub_import.suspended:
            # Someone loaded a scene from files; leave their map alone and just
            # refresh the picker so the new scene is there when they want it.
            socketio.emit("hub_scenes", hub_import.info())
            print(f"[hub] {scenes} scene(s), {cameras} camera(s) available (map left as loaded)")
            return

        fingerprint = hub_fingerprint(hub_import)
        if fingerprint == last_drawn.get("fingerprint"):
            # Same scenes, same poses, same stream states: nothing to redraw.
            return

        source = hub_import.build()
        if not source.cameras() and not source.hub_scenes:
            print("[hub] nothing to import (no scenes, no placeable cameras)")
            socketio.emit("hub_scenes", hub_import.info())
            return

        # recenter=False: this is the hub refreshing the scene already on screen,
        # and yanking the map every time a camera twitches would be unusable.
        publish_scene(
            socketio, dashboard, sphere, source, hub=hub_import,
            source="hub", recenter=False, label=hub_import.label(),
        )
        last_drawn["fingerprint"] = fingerprint
        chosen = hub_import.selected or "all scenes"
        names = ", ".join(c.get("name") or c["id"] for c in source.cameras())
        print(f"[hub] {chosen}: {len(source.cameras())} camera(s) — {names}")
        if source.skipped:
            print(f"[hub] skipped {len(source.skipped)} camera(s) with no position: "
                  f"{', '.join(source.skipped)}")

    hub = HubClient(
        Config.HUB_WS_URL,
        on_state=on_hub_state,
        reconnect_s=Config.HUB_RECONNECT_S,
    )
    hub_import.client = hub   # so hub_import.info() can report the link state

    @app.route("/api/hub")
    def api_hub():
        """Is the hub link up, and what did it last bring in?"""
        scene = dashboard.map.scene
        return jsonify(
            {
                "enabled": Config.HUB_ENABLED,
                **hub.status(),
                **hub_import.info(),
                "http_url": Config.HUB_HTTP_URL,
                "scene": scene.describe() if isinstance(scene, HubSceneSource) else None,
            }
        )

    @app.route("/api/hub/scenes")
    def api_hub_scenes():
        """The scene picker's list: every scene the hub is offering."""
        return jsonify(hub_import.info())

    if Config.HUB_ENABLED:
        hub.start()

    return app, socketio


app, socketio = create_app()


if __name__ == "__main__":
    # allow_unsafe_werkzeug lets the bundled dev server run inside Docker.
    # Use a production server (gunicorn + eventlet) for real deployments.
    socketio.run(
        app,
        host=Config.HOST,
        port=Config.PORT,
        allow_unsafe_werkzeug=True,
    )
