"""WebSocket wiring.

All the real-time behaviour lives here, in one place:

  client connects        -> server sends a full ``snapshot``
  client toggles a layer -> server updates state and broadcasts ``layers_updated``
  detection server pushes -> server merges into the voxel store and, if the
                             "Voxels" layer is on, broadcasts the fresh layer

Broadcasting (rather than replying to just the sender) means several open
dashboards stay in sync — a small touch that shows why WebSockets earn their
place here over plain HTTP.

The voxel store passed in here is the SAME instance the PyDeckMap draws from, so
a detection update and a fresh page load can never disagree about the voxels.
"""

from __future__ import annotations

from flask_socketio import SocketIO, emit

from dashboard import Dashboard
from models import LAYER_NAMES
from realtime import SpherePusher
from scene_json_source import JsonSceneSource
from voxel_store import VoxelStore


def publish_scene(
    socketio: SocketIO,
    dashboard: Dashboard,
    sphere: SpherePusher,
    scene,
    hub=None,
    source: str = "import",
    recenter: bool = True,
    label: str | None = None,
) -> dict:
    """Put a scene on every open dashboard.

    The one road to the map: the hub's background refresh, the scene picker and
    the file import all come through here, so they cannot disagree about what a
    reload means. ``source`` tells the browser who did it and ``recenter``
    whether to fly the map — true when a person asked for this scene, false for
    a background refresh of the scene they are already looking at.
    """
    dashboard.set_scene(scene, label=label, source=source)
    sphere.set_scene(scene)
    snapshot = dashboard.snapshot()
    snapshot["sphere_running"] = sphere.running
    snapshot["source"] = source
    snapshot["recenter"] = recenter
    if hub is not None:
        snapshot["hub"] = hub.info()
    socketio.emit("scene_reloaded", snapshot)
    return snapshot


def register_socket_events(
    socketio: SocketIO,
    dashboard: Dashboard,
    sphere: SpherePusher,
    detection_store: VoxelStore,
    hub=None,
) -> None:
    """Wire every socket handler.

    ``detection_store`` is the web-server's live voxel store; the detection
    server streams deltas into it via the ``voxel_update`` event. ``hub`` is the
    :class:`hub_source.HubImport` holding what the camera hub has reported and
    which of its scenes is currently on the map.
    """

    def _broadcast_voxels() -> None:
        """Push the current detection voxels to clients, but only if the
        "Voxels" layer is switched on — otherwise there's nothing to show and we
        save the payload. Uses the ``dynamic_layer`` channel the browser already
        upserts, so a live update never disturbs toggles or the camera."""
        if dashboard.state.is_visible("voxels"):
            socketio.emit("dynamic_layer", detection_store.to_layer_spec())

    @socketio.on("connect")
    def handle_connect() -> None:
        # Reply to this client only: hand it the whole scene to draw, plus the
        # current state of the live-sphere demo so a late joiner's toggle is
        # correct (and it'll start receiving frames immediately if it's on).
        snapshot = dashboard.snapshot()
        snapshot["sphere_running"] = sphere.running
        # The scene picker is drawn from this: which hub scenes exist, which one
        # is on the map, and whether the hub link is up.
        if hub is not None:
            snapshot["hub"] = hub.info()
        emit("snapshot", snapshot)

        # The live-detection voxels are push-driven (not part of the snapshot's
        # base layers), so hand this new client the current set directly if the
        # layer is on. Without this, a client joining mid-stream would see no
        # voxels until the detector happened to push its next frame.
        if dashboard.state.is_visible("voxels"):
            spec = dashboard.map.voxels_layer_spec()
            if spec:
                emit("dynamic_layer", spec)

    @socketio.on("toggle_layer")
    def handle_toggle(data: dict) -> None:
        name = (data or {}).get("name")
        visible = (data or {}).get("visible")
        if name not in LAYER_NAMES:
            return  # ignore unknown layers rather than erroring out

        layers = dashboard.toggle(name, bool(visible))
        # Tell everyone (incl. the sender) the new visible-layer set + state.
        # The overlap meta rides along because switching that layer on is what
        # computes it — this is when the sidebar learns the real cube count.
        emit(
            "layers_updated",
            {
                "layers": layers,
                "state": dashboard.state.to_dict(),
                "overlap": dashboard.map.overlap_meta(),
            },
            broadcast=True,
        )

    # --- Live voxels from the detection server ---------------------------
    @socketio.on("voxel_update")
    def handle_voxel_update(data: dict) -> None:
        """Voxels from the detection server: ``{"voxels": {"i,j,k": value, ...}}``.

        Hand them to the store and, if the "Voxels" layer is on, broadcast the
        redrawn cubes to every browser via the dynamic-layer channel.
        """
        voxels = (data or {}).get("voxels") or {}
        detection_store.update(voxels)
        _broadcast_voxels()

    @socketio.on("clear_voxels")
    def handle_clear_voxels() -> None:
        detection_store.clear()
        # Tell every client to drop the layer.
        socketio.emit("remove_dynamic_layer", {"id": detection_store.layer_id})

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

    # --- Scene picker: choose one of the hub's scenes --------------------
    @socketio.on("select_hub_scene")
    def handle_select_scene(data: dict) -> None:
        """Show one hub scene (or all of them, with ``scene_id: null``).

        Broadcast, not a reply: everyone watching this dashboard is looking at
        the same map, so they all follow the choice.
        """
        if hub is None:
            emit("import_error", {"error": "the camera hub is not enabled"})
            return
        scene_id = (data or {}).get("scene_id") or None
        known = {s["scene_id"] for s in hub.summaries()}
        if scene_id and scene_id not in known:
            emit("import_error", {"error": f"no such scene: {scene_id}"})
            return
        if hub.is_empty():
            emit("import_error", {"error": "the hub has not reported any scene yet"})
            return
        hub.select(scene_id)
        publish_scene(socketio, dashboard, sphere, hub.build(), hub=hub,
                      source="scene-picked", label=hub.label())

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
            # A person put this scene on the map by hand; the hub must stop
            # replacing it on its next update. Picking a hub scene resumes.
            if hub is not None:
                hub.suspended = True
            publish_scene(socketio, dashboard, sphere, new_scene, hub=hub,
                          source="files", label="Loaded from files")
        except Exception as exc:  # noqa: BLE001
            emit("import_error", {"error": str(exc)})
