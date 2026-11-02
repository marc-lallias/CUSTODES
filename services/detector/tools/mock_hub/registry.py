"""Stand-in for the hub's registry.py, which was not part of what was shared.

See store.py. Here live the camera "sources": each renders a frame of the
synthetic sky every period, stamps it with the instant it shows, and hands it
to whoever subscribed -- which is the real hub_ws.py.
"""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass

from protocol import TS_PLAYBACK, FrameHeader

from tools.synth import SynthCamera, SynthScene


@dataclass
class Frame:
    header: FrameHeader
    payload: bytes


class SyntheticSource:
    """One camera's live stream."""

    def __init__(self, scene: SynthScene, cam: SynthCamera, quality: int = 85) -> None:
        self.scene, self.cam, self.quality = scene, cam, quality
        self.frames = 0
        self.paused = False
        self._subscribers: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=4)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    async def run(self) -> None:
        cam = self.cam
        period = 1.0 / cam.fps
        loop = asyncio.get_running_loop()
        seq = 0
        # shutters fire on a common grid, each camera shifted by its own phase
        due = math.ceil(time.time() / period) * period + cam.phase_s
        while True:
            await asyncio.sleep(max(0.0, due - time.time()))
            if time.time() - due > period:
                due = time.time()               # fell behind: skip ahead, do not burst
            if self._subscribers and not self.paused:
                jpeg = self.scene.jpeg(self.scene.render(cam, due, seq), self.quality)
                header = FrameHeader(
                    camera_id=cam.uid, seq=seq, ts=due, ts_source=TS_PLAYBACK,
                    ts_error=round(period / 3.0, 4), media_pts=round(seq * period, 4),
                    recv_ts=time.time(), width=cam.width, height=cam.height,
                    frame_bytes=len(jpeg), extra={"loop": 0, "file": f"{cam.name}.mp4"})
                frame = Frame(header, jpeg)
                if cam.lag_s > 0:               # a slow link: the frame turns up late
                    loop.call_later(cam.lag_s, self._publish, frame)
                else:
                    self._publish(frame)
                self.frames += 1
            seq += 1
            due += period

    def _publish(self, frame: Frame) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                queue.get_nowait()              # the subscriber is slow: newest wins
            queue.put_nowait(frame)


class CameraRegistry:
    def __init__(self, store) -> None:
        self.store = store
        self._sources: dict[str, SyntheticSource] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._watchers: set[asyncio.Queue] = set()

    async def start(self) -> None:
        await self.reconcile()

    async def stop(self) -> None:
        for uid in list(self._tasks):
            await self.drop_camera(uid)

    # -- what hub_ws.py calls ------------------------------------------------
    def ids(self) -> list[str]:
        return list(self._sources)

    def source(self, uid: str) -> SyntheticSource | None:
        return self._sources.get(uid)

    def camera_view(self, scene, spec) -> dict:
        view = scene.synth.camera_view(spec.synth)
        source = self._sources.get(spec.uid)
        if source is None:
            view["stream"]["state"] = "starting"
        elif source.paused:
            view["stream"].update(state="paused", paused=True)
        return view

    def snapshot(self) -> dict:
        return {"cameras": [self.camera_view(scene, spec) for scene, spec in self.store.all_cameras()],
                "scenes": [scene.to_view() for scene in self.store.all_scenes()]}

    def watch(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._watchers.add(queue)
        return queue

    def unwatch(self, queue: asyncio.Queue) -> None:
        self._watchers.discard(queue)

    def notify(self, event: str, **details) -> None:
        for queue in self._watchers:
            queue.put_nowait({"op": "registry_event", "event": event, **details})

    async def drop_camera(self, uid: str) -> None:
        self._sources.pop(uid, None)
        task = self._tasks.pop(uid, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def reconcile(self) -> None:
        wanted = {spec.uid: (scene, spec) for scene, spec in self.store.all_cameras()
                  if spec.synth.enabled}
        for uid in set(self._sources) - set(wanted):
            await self.drop_camera(uid)
        for uid, (scene, spec) in wanted.items():
            if uid not in self._sources:
                source = SyntheticSource(scene.synth, spec.synth)
                self._sources[uid] = source
                self._tasks[uid] = asyncio.create_task(source.run(), name=f"camera-{uid}")

    async def sync_restart(self, scene_id: str | None = None) -> dict:
        return {"restarted": [uid for uid in self._sources]}

    # -- for tests: change a pose the way an operator would -------------------
    def move_camera(self, uid: str, **pose) -> None:
        scene, spec = self.store.camera(uid)
        for key, value in pose.items():
            setattr(spec.synth, key, value)
        self.notify("camera_pose", camera_id=spec.uid, scene_id=scene.scene_id)
