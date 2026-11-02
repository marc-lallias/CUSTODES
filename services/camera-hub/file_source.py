"""Mock camera backed by a pre-recorded mp4 (cameras/source_mp4/<id>.mp4).

Decoding happens in a worker thread because OpenCV blocks. Playback is paced
against the wall clock so that one second of video takes one second, and every
frame carries the real life time at which it was emitted (ts_source
"playback"): a consumer recording those frames gets a timeline that matches
what a live camera would have produced.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import cv2

from protocol import TS_PLAYBACK, FrameHeader
from sources.base import Frame, FrameSource


class FileFrameSource(FrameSource):
    kind = "file"

    def __init__(
        self,
        camera_id: str,
        path: Path,
        *,
        loop: bool = True,
        jpeg_quality: int = 80,
        max_fps: float | None = None,
        max_width: int | None = 1280,
    ) -> None:
        super().__init__(camera_id)
        self.path = Path(path)
        self.loop_video = loop
        self.jpeg_quality = int(jpeg_quality)
        self.max_fps = max_fps
        self.max_width = max_width
        # Epoch instant at which frame 0 should be emitted. Set by a
        # synchronised restart so several mp4 feeds share one timeline.
        self.start_at: float | None = None
        self.video_fps: float = 0.0
        self.frame_count: int = 0
        self.loops: int = 0

    def describe(self) -> dict:
        d = super().describe()
        d.update(
            {
                "source": str(self.path),
                "video_fps": round(self.video_fps, 3),
                "frame_count": self.frame_count,
                "loops": self.loops,
                "start_at": self.start_at,
            }
        )
        return d

    async def _run(self) -> None:
        if not self.path.exists():
            self.state = "error"
            self.stats.last_error = f"missing video file {self.path}"
            return

        loop = asyncio.get_running_loop()
        self.state = "live"
        self.stats.connected_since = time.time()
        # cv2 decode + JPEG encode in a thread; results come back through the queue
        queue: asyncio.Queue = asyncio.Queue(maxsize=8)
        stop_flag = {"stop": False}

        def push(item) -> None:
            """Runs on the event loop thread. Drops the oldest when saturated."""
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                self.stats.dropped += 1
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                self.stats.dropped += 1

        def worker() -> None:
            try:
                self._decode_loop(loop, push, stop_flag)
            except Exception as exc:  # surfaced by the consumer below
                self._safe_call(loop, push, exc)
            finally:
                self._safe_call(loop, push, None)

        task = loop.run_in_executor(None, worker)
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    self.state = "error"
                    self.stats.errors += 1
                    self.stats.last_error = f"{type(item).__name__}: {item}"
                    break
                self._publish(item)
        finally:
            stop_flag["stop"] = True
            if self.state != "error":
                self.state = "stopped"
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass

    @staticmethod
    def _safe_call(loop: asyncio.AbstractEventLoop, fn, arg) -> None:
        try:
            loop.call_soon_threadsafe(fn, arg)
        except RuntimeError:
            pass  # event loop already closed

    # ------------------------------------------------------------------ #
    def _decode_loop(self, loop: asyncio.AbstractEventLoop, push, stop_flag: dict) -> None:
        cap = cv2.VideoCapture(str(self.path))
        if not cap.isOpened():
            raise RuntimeError(f"cannot open {self.path}")

        self.video_fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        if not (0.1 < self.video_fps < 240):
            self.video_fps = 25.0
        self.frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

        fps = self.video_fps
        if self.max_fps:
            fps = min(fps, self.max_fps)
        period = 1.0 / fps
        encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality]

        # A synchronised restart hands every file source the same instant. Rather
        # than block until then and only afterwards start decoding, express the
        # barrier as the first frame's due time and let the normal pacing hold
        # it. Each decoder then spends the lead time reading and encoding frame
        # 0, and releases it exactly on the shared instant, so the decode cost
        # (tens of ms, and different for every file) no longer leaks into the
        # timestamps.
        if self.start_at:
            next_due = time.monotonic() + (self.start_at - time.time())
            self.state = "waiting"
        else:
            next_due = time.monotonic()
        index = 0
        try:
            emitted_any = False
            while not stop_flag["stop"] and not self._stop.is_set():
                # Paused: hold position. The decoder does not advance, so the
                # video sits exactly where it was — at frame 0 after a restart.
                # One frame is always let through first, so a feed paused from
                # the moment it starts shows frame 0 rather than nothing.
                if self.paused and emitted_any:
                    self.state = "paused"
                    time.sleep(0.05)
                    next_due = time.monotonic()
                    continue
                if self.state == "paused":
                    self.state = "live"

                ok, frame = cap.read()
                if not ok:
                    if not self.loop_video:
                        break
                    self.loops += 1
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    index = 0
                    ok, frame = cap.read()
                    if not ok:
                        raise RuntimeError("video produced no frames")

                if self.max_width and frame.shape[1] > self.max_width:
                    scale = self.max_width / frame.shape[1]
                    frame = cv2.resize(
                        frame, (self.max_width, int(frame.shape[0] * scale)), interpolation=cv2.INTER_AREA
                    )

                ok, buf = cv2.imencode(".jpg", frame, encode_params)
                if not ok:
                    raise RuntimeError("jpeg encode failed")

                # pace to real time before stamping, so ts is the emission instant
                now = time.monotonic()
                if next_due > now:
                    time.sleep(next_due - now)
                next_due = max(next_due + period, time.monotonic() - period)

                if self.state == "waiting":
                    self.state = "live"
                wall = time.time()
                header = FrameHeader(
                    camera_id=self.camera_id,
                    seq=self.next_seq(),
                    ts=wall,
                    ts_source=TS_PLAYBACK,
                    ts_error=period / 2,
                    media_pts=round(index / self.video_fps, 4),
                    recv_ts=wall,
                    width=int(frame.shape[1]),
                    height=int(frame.shape[0]),
                    extra={"loop": self.loops, "file": self.path.name},
                )
                index += 1
                emitted_any = True
                self._safe_call(loop, push, Frame(header=header, payload=bytes(buf)))
        finally:
            cap.release()
