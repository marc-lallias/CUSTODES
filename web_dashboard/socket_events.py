"""WebSocket wiring.

All the real-time behaviour lives here, in one place:

  client connects        -> server sends a full ``snapshot``
  client toggles a layer -> server updates state and broadcasts ``layers_updated``

Broadcasting (rather than replying to just the sender) means several open
dashboards stay in sync — a small touch that shows why WebSockets earn their
place here over plain HTTP.
"""

from __future__ import annotations

from flask_socketio import SocketIO, emit

from dashboard import Dashboard
from models import LAYER_NAMES
from realtime import SpherePusher
from scene_json_source import JsonSceneSource


def register_socket_events(
    socketio: SocketIO, dashboard: Dashboard, sphere: SpherePusher
) -> None:
    @socketio.on("connect")
    def handle_connect() -> None:
        # Reply to this client only: hand it the whole scene to draw, plus the
        # current state of the live-sphere demo so a late joiner's toggle is
        # correct (and it'll start receiving frames immediately if it's on).
        snapshot = dashboard.snapshot()
        snapshot["sphere_running"] = sphere.running
        emit("snapshot", snapshot)

    @socketio.on("toggle_layer")
    def handle_toggle(data: dict) -> None:
        name = (data or {}).get("name")
        visible = (data or {}).get("visible")
        if name not in LAYER_NAMES:
            return  # ignore unknown layers rather than erroring out

        layers = dashboard.toggle(name, bool(visible))
        # Tell everyone (incl. the sender) the new visible-layer set + state.
        emit(
            "layers_updated",
            {"layers": layers, "state": dashboard.state.to_dict()},
            broadcast=True,
        )

    # --- Real-time push demo: start/stop the computed sphere -------------
    @socketio.on("start_sphere")
    def handle_start_sphere() -> None:
        sphere.start()
        # Sync every client's toggle (sphere state is shared/global).
        emit("sphere_state", {"running": True}, broadcast=True)

    @socketio.on("stop_sphere")
    def handle_stop_sphere() -> None:
        sphere.stop()
        emit("sphere_state", {"running": False}, broadcast=True)

    # --- JSON scene / cameras import from UI -----------------------------
    @socketio.on("load_json_scene")
    def handle_load_json(data: dict) -> None:
        scene_dict = (data or {}).get("scene")
        cameras_list = (data or {}).get("cameras")
        if not cameras_list:
            emit("import_error", {"error": "No cameras data provided"})
            return
        # cameras_list may be single dict or list; normalize to list
        if isinstance(cameras_list, dict):
            cameras_list = [cameras_list]
        try:
            new_scene = JsonSceneSource(scene_dict, cameras_list)
            dashboard.set_scene(new_scene)
            sphere.set_scene(new_scene)
            snap = dashboard.snapshot()
            snap["sphere_running"] = sphere.running
            emit("scene_reloaded", snap, broadcast=True)
        except Exception as exc:  # noqa: BLE001
            emit("import_error", {"error": str(exc)})

    # --- Future: video previews ------------------------------------------
    # When you add per-camera video, this is where the "change folder" control
    # lands. Sketch:
    #
    #   @socketio.on("set_video_folder")
    #   def handle_set_video_folder(data):
    #       folder = (data or {}).get("folder", "")
    #       # validate against an allow-list / the mounted volume, then:
    #       emit("video_folder_changed",
    #            {"folder": folder, "cameras": dashboard.cameras()},
    #            broadcast=True)
    #
    # The browser would then point each <video> at /videos/<folder>/<camera_id>.
