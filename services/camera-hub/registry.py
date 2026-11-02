"""The runtime half: one frame source per enabled camera, kept in step with
whatever the SceneStore says should exist.

The store owns configuration; this owns processes. ``reconcile()`` is the only
thing that starts and stops sources, so there is one place where the running
state is brought back in line with the configured state.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from model import CameraSpec, Scene
from sources.base import FrameSource
from sources.file_source import FileFrameSource
from sources.remote_source import RemoteFrameSource
from store import SceneStore, StoreError

log = logging.getLogger("registry")

# Long enough for every decoder to open its container and be waiting on the
# barrier, short enough that the operator does not wonder if the button worked.
SYNC_LEAD_S = 1.5


class CameraRegistry:
    def __init__(
        self,
        store: SceneStore,
        *,
        jpeg_quality: int = 80,
        max_fps: float | None = None,
        max_width: int | None = 1280,
    ) -> None:
        self.store = store
        self.jpeg_quality = jpeg_quality
        self.max_fps = max_fps
        self.max_width = max_width
        self.sources: dict[str, FrameSource] = {}
        self._lock = asyncio.Lock()
        self._listeners: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.last_sync_restart: float | None = None

    # ------------------------- change notifications --------------------- #
    def watch(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._listeners.add(q)
        return q

    def unwatch(self, q: asyncio.Queue) -> None:
        self._listeners.discard(q)

    def notify(self, event: str, **payload: Any) -> None:
        message = {"op": "registry_event", "event": event, "ts": time.time(), **payload}
        for q in list(self._listeners):
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass

    # ------------------------------ views ------------------------------- #
    def source(self, camera_id: str) -> FrameSource | None:
        return self.sources.get(camera_id)

    def ids(self) -> list[str]:
        return sorted(self.sources)

    def camera_view(self, scene: Scene, spec: CameraSpec) -> dict[str, Any]:
        view = scene.camera_view(spec)
        source = self.sources.get(spec.uid)
        view["stream"] = source.describe() if source else {"kind": spec.kind, "state": "stopped"}
        return view

    def snapshot(self) -> dict[str, Any]:
        """Everything the dashboard needs in one shot: scenes, and the cameras
        inside them with their live stream state."""
        scenes = []
        cameras = []
        for scene in self.store.all_scenes():
            scenes.append(scene.to_view())
            for spec in sorted(scene.cameras.values(), key=lambda s: s.camera_id):
                cameras.append(self.camera_view(scene, spec))
        return {"scenes": scenes, "cameras": cameras, "server_time": time.time()}

    def camera_list(self) -> list[dict[str, Any]]:
        return self.snapshot()["cameras"]

    # ---------------------------- reconciliation ------------------------ #
    def _build(self, scene: Scene, spec: CameraSpec) -> FrameSource:
        if spec.kind == "remote":
            return RemoteFrameSource(
                spec.uid,
                spec.url or "",
                fps=spec.fps,
                quality=spec.quality,
                on_config=self._node_reported_pose,
            )
        path = self.store.video_path(spec)
        return FileFrameSource(
            spec.uid,
            path,
            jpeg_quality=int(spec.quality or self.jpeg_quality),
            max_fps=spec.fps or self.max_fps,
            max_width=self.max_width,
        )

    async def reconcile(self) -> dict[str, list[str]]:
        """Start what should run, stop what should not. Safe to call often."""
        self._loop = asyncio.get_running_loop()
        started, stopped = [], []
        async with self._lock:
            wanted: dict[str, tuple[Scene, CameraSpec]] = {
                spec.uid: (scene, spec)
                for scene, spec in self.store.all_cameras()
                if spec.enabled
            }
            for camera_id in list(self.sources):
                if camera_id not in wanted:
                    source = self.sources.pop(camera_id)
                    await source.stop()
                    stopped.append(camera_id)
            for uid, (scene, spec) in wanted.items():
                if uid in self.sources:
                    continue
                try:
                    source = self._build(scene, spec)
                except Exception as exc:
                    log.warning("cannot build source for %s: %s", spec.camera_id, exc)
                    continue
                self.sources[uid] = source
                await source.start()
                started.append(uid)
        if started or stopped:
            log.info("reconcile: started %s stopped %s", started or "-", stopped or "-")
        return {"started": started, "stopped": stopped}

    async def restart_camera(self, camera_id: str) -> None:
        scene, spec = self.store.camera(camera_id)
        async with self._lock:
            source = self.sources.pop(spec.uid, None)
            was_paused = getattr(source, "paused", False) if source else False
            if source:
                await source.stop()
            if not spec.enabled:
                return
            source = self._build(scene, spec)
            # Restarting is not resuming. A feed paused by the operator comes
            # back paused, holding frame 0, until they say otherwise.
            source.paused = was_paused
            self.sources[spec.uid] = source
            await source.start()
        self.notify("camera_restarted", camera_id=spec.uid)

    def set_paused(self, uid: str | None, paused: bool) -> list[str]:
        """Pause or resume one source, or every source when uid is None."""
        targets = [uid] if uid else list(self.sources)
        changed = []
        for key in targets:
            source = self.sources.get(key)
            if source is None:
                continue
            if getattr(source, "paused", False) != paused:
                source.paused = paused
                changed.append(key)
        if changed:
            self.notify("paused" if paused else "resumed", cameras=changed)
        return changed

    @property
    def all_paused(self) -> bool:
        return bool(self.sources) and all(
            getattr(s, "paused", False) for s in self.sources.values()
        )

    async def drop_camera(self, uid: str) -> None:
        async with self._lock:
            source = self.sources.pop(uid, None)
        if source:
            await source.stop()

    # --------------------------- synchronised start --------------------- #
    async def sync_restart(self, scene_id: str | None = None) -> dict[str, Any]:
        """Restart every mp4 feed so they all emit frame 0 at the same instant.

        The recordings are test material standing in for cameras that would be
        watching the same airspace at the same moment, so they are only useful
        when their timelines line up. Each decoder is stopped, rebuilt, and told
        to hold frame 0 until a shared start instant a moment in the future;
        without the lead time the first one to open its container would be
        seconds ahead of the last.

        Live nodes are left alone: their timing comes from their own sensors.
        """
        targets: list[tuple[Scene, CameraSpec]] = [
            (scene, spec)
            for scene, spec in self.store.all_cameras()
            if spec.kind == "file" and spec.enabled and (scene_id is None or scene.scene_id == scene_id)
        ]
        if not targets:
            return {"restarted": [], "start_at": None, "skipped": "no mp4 cameras"}

        start_at = time.time() + SYNC_LEAD_S
        async with self._lock:
            paused_before: dict[str, bool] = {}
            for _, spec in targets:
                source = self.sources.pop(spec.uid, None)
                if source:
                    paused_before[spec.uid] = getattr(source, "paused", False)
                    await source.stop()
            for scene, spec in targets:
                source = self._build(scene, spec)
                source.start_at = start_at  # the shared barrier
                source.paused = paused_before.get(spec.uid, False)
                self.sources[spec.uid] = source
                await source.start()

        self.last_sync_restart = start_at
        ids = sorted(spec.uid for _, spec in targets)
        log.info("synchronised restart of %d mp4 feed(s) at %.3f", len(ids), start_at)
        self.notify("sync_restart", cameras=ids, start_at=start_at)
        return {"restarted": ids, "start_at": start_at, "in_s": round(start_at - time.time(), 3)}

    # ------------------------ node reported poses ----------------------- #
    def _node_reported_pose(self, uid: str, config: dict[str, Any]) -> None:
        """A node reported its own configuration.

        Two shapes are accepted, because a node may already be writing the
        project's own camera descriptor and there is no reason to make it write
        a second format:

          pose shape        {"position": [...], "azimuth_deg": .., "fov_degrees": ..}
          descriptor shape  {"center": [...], "size": .., "coords": {"origin": [lat, lon, alt]}}

        In the descriptor shape, coords.origin is where the node stands and
        center is what it looks at, expressed in the node's own local frame —
        exactly the meaning that format has everywhere else in the project.

        The store is not thread safe, but this always arrives on the event
        loop, so applying it here is fine.
        """
        try:
            scene, spec = self.store.camera(uid)
        except StoreError:
            return

        pose = {k: config[k] for k in
                ("gps", "gps_camera_position", "camera_position", "look_at_offset",
                 "azimuth", "azimuth_deg", "elevation", "elevation_deg",
                 "fov", "fov_degrees", "distance", "range_m", "width", "height")
                if k in config}

        # The descriptor shape puts the node's own position in coords.origin.
        coords = config.get("coords")
        if isinstance(coords, dict) and coords.get("origin") and not any(
            k in pose for k in ("gps", "gps_camera_position", "camera_position")
        ):
            pose["gps"] = list(coords["origin"])

        # ...and what it looks at in center, as an offset from itself.
        if config.get("center") is not None and not any(
            k in pose for k in ("look_at_offset", "azimuth", "azimuth_deg")
        ):
            try:
                pose["look_at_offset"] = [float(v) for v in list(config["center"])[:3]]
            except (TypeError, ValueError):
                pass

        if not pose:
            # An older node reporting a local east/north offset: meaningless
            # without a scene, and dropping it in silence looks like the poll
            # is broken. Say it once, not on every poll.
            if "position" in config and not getattr(self, "_warned_enu", set()) & {uid}:
                if not hasattr(self, "_warned_enu"):
                    self._warned_enu = set()
                self._warned_enu.add(uid)
                log.warning(
                    "camera %s reports 'position' (local east/north) but no GPS; "
                    "cameras are placed by GPS now. Update the node's config file to "
                    "\"gps_camera_position\": [lat, lon, alt]. Ignoring this pose.",
                    spec.camera_id,
                )
            return
        try:
            changed = self.store.apply_node_pose(uid, pose)
        except StoreError:
            return
        if changed:
            self.store.save()
            log.info("camera %s moved: node reported a new pose", spec.camera_id)
            self.notify("camera_pose", camera_id=uid)

    # ------------------------------ shutdown ---------------------------- #
    async def shutdown(self) -> None:
        await asyncio.gather(*(s.stop() for s in self.sources.values()), return_exceptions=True)
        self.sources.clear()
