"""Frame source base class: fan-out to async consumers + a thread safe buffer
for the Flask side (MJPEG / snapshots), which runs outside the event loop."""
from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from protocol import FrameHeader


@dataclass
class Frame:
    header: FrameHeader
    payload: bytes

    @property
    def camera_id(self) -> str:
        return self.header.camera_id

    @property
    def ts(self) -> float:
        return self.header.ts


@dataclass
class SourceStats:
    frames: int = 0
    dropped: int = 0
    errors: int = 0
    bytes_out: int = 0
    fps: float = 0.0
    last_frame_ts: float | None = None
    last_error: str | None = None
    connected_since: float | None = None
    clock_offset: float | None = None  # device clock -> hub clock, seconds
    clock_rtt: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "frames": self.frames,
            "dropped": self.dropped,
            "errors": self.errors,
            "bytes_out": self.bytes_out,
            "fps": round(self.fps, 2),
            "last_frame_ts": self.last_frame_ts,
            "last_error": self.last_error,
            "connected_since": self.connected_since,
            "clock_offset": self.clock_offset,
            "clock_rtt": self.clock_rtt,
        }


class LatestFrame:
    """Single slot buffer readable from any thread. Flask's MJPEG generator
    waits on the condition instead of polling, so it costs nothing when idle."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frame: Frame | None = None
        self._version = 0

    def set(self, frame: Frame) -> None:
        with self._cond:
            self._frame = frame
            self._version += 1
            self._cond.notify_all()

    def get(self) -> Frame | None:
        with self._cond:
            return self._frame

    def wait_next(self, last_version: int, timeout: float = 5.0) -> tuple[int, Frame | None]:
        with self._cond:
            if self._version == last_version:
                self._cond.wait(timeout)
            return self._version, self._frame


class FrameSource:
    """Produces frames for one camera and fans them out to subscribers.

    Subclasses implement _run() and call _publish() for every frame.
    """

    kind = "base"
    # Declared on the class, not only assigned in __init__, so these always
    # resolve even on a subclass or an older module that never ran this
    # __init__. A missing flag should never be able to raise mid-request.
    paused: bool = False
    start_at: float | None = None
    _published_any: bool = False

    def __init__(self, camera_id: str, *, max_queue: int = 4) -> None:
        self.camera_id = camera_id
        self.max_queue = max_queue
        self.stats = SourceStats()
        self.latest = LatestFrame()
        self.state = "stopped"  # stopped | starting | waiting | live | error | reconnecting
        # Shared barrier for a synchronised restart; only file sources honour it.
        self.start_at: float | None = None
        # Paused means the source itself stops advancing, not just that the
        # browser looks away: a paused recording holds its frame, and a restart
        # while paused sits on frame 0 until it is resumed.
        self.paused = False
        self._subs: set[asyncio.Queue[Frame]] = set()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._seq = 0
        self._fps_window: list[float] = []

    # ------------------------------ lifecycle ------------------------------ #
    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop = asyncio.Event()
        self.state = "starting"
        self._task = asyncio.create_task(self._supervise(), name=f"src-{self.camera_id}")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        self.state = "stopped"

    async def _supervise(self) -> None:
        try:
            await self._run()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the service alive whatever a source does
            self.stats.errors += 1
            self.stats.last_error = f"{type(exc).__name__}: {exc}"
            self.state = "error"

    async def _run(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    # ------------------------------ fan-out -------------------------------- #
    def subscribe(self) -> asyncio.Queue[Frame]:
        q: asyncio.Queue[Frame] = asyncio.Queue(maxsize=self.max_queue)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[Frame]) -> None:
        self._subs.discard(q)

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _publish(self, frame: Frame) -> None:
        """Never blocks: a slow consumer loses frames, it does not slow the camera.

        Pause is enforced HERE, at the one point every source funnels through,
        rather than left to each subclass to remember. A remote node keeps
        sending whether we asked it to stop or not, and a decoder that misses
        the flag would keep counting: gating the fan-out means a paused camera
        emits nothing, so frame counters, timestamps and viewers all hold.

        The first frame is always let through, so a camera paused from the
        moment it starts shows its opening frame instead of an empty panel.
        """
        if self.paused and self._published_any:
            return
        self._published_any = True
        frame.header.payload_bytes = len(frame.payload)
        frame.header.frame_bytes = len(frame.payload)
        self.latest.set(frame)
        self.stats.frames += 1
        self.stats.bytes_out += len(frame.payload)
        self.stats.last_frame_ts = frame.ts
        self._track_fps(frame.ts)
        for q in self._subs:
            if q.full():
                try:
                    q.get_nowait()  # drop the oldest, live view beats a backlog
                    self.stats.dropped += 1
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(frame)
            except asyncio.QueueFull:
                self.stats.dropped += 1

    def _track_fps(self, ts: float) -> None:
        self._fps_window.append(ts)
        if len(self._fps_window) > 30:
            self._fps_window.pop(0)
        if len(self._fps_window) >= 2:
            span = self._fps_window[-1] - self._fps_window[0]
            self.stats.fps = (len(self._fps_window) - 1) / span if span > 0 else 0.0

    # ------------------------------ reporting ------------------------------ #
    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def describe(self) -> dict[str, Any]:
        age = None
        if self.stats.last_frame_ts is not None:
            age = round(time.time() - self.stats.last_frame_ts, 3)
        return {
            "kind": self.kind,
            "state": self.state,
            "paused": getattr(self, "paused", False),
            "subscribers": self.subscriber_count,
            "frame_age_s": age,
            **self.stats.as_dict(),
        }
