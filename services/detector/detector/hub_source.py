"""Frames waiting their turn, and which of them belong together.

The hub sends every camera's frames down one socket, each stamped with the
moment it was taken. The cameras are not synchronised with each other, some
arrive late, and this machine may be too slow to look at every frame. This
file is the policy for all of that, and the rule is: REAL TIME FIRST.

  * Frames wait here still compressed. Decoding is the expensive part, so a
    frame that ends up dropped has cost almost nothing.
  * A frame that has waited longer than `max_frame_age_s` is dropped.
  * A tick uses at most one frame per camera: the NEWEST group of frames, from
    at least `min_cameras` cameras, taken within `sync_tolerance_s` of each
    other. Everything older than that group is dropped on the spot -- the
    service never works its way through a backlog.
  * A camera that is merely out of step (its shutter fires 40 ms after the
    others) is waited for, but only for `max_wait_s`, and not at all once it
    has missed several ticks in a row. One late camera does not make everyone
    late.

`FrameSync` is pure logic: the time comes in as an argument, so the tests
drive it with a made-up clock.
"""
from __future__ import annotations

import io
from collections import deque
from dataclasses import dataclass

import numpy as np
from PIL import Image

# A camera stops being waited for after missing this many ticks in a row.
GIVE_UP_AFTER = 5


@dataclass
class Frame:
    camera_id: str                  # the hub's uid for the camera
    ts: float                       # when it was taken, epoch seconds on the hub's clock
    jpeg: bytes
    seq: int = 0


@dataclass
class FrameSet:
    frames: dict[str, Frame]        # camera uid -> the frame chosen for this tick
    ts: float                       # the instant the set stands for (middle of the group)
    spread_s: float                 # newest minus oldest


@dataclass
class CameraStats:
    received: int = 0
    used: int = 0
    stale: int = 0                  # waited longer than max_frame_age_s
    skipped: int = 0                # a newer frame of the same camera was used instead
    unmatched: int = 0              # no group formed around it in time
    overflow: int = 0               # pushed out of a full buffer
    lag_s: float = 0.0              # how long after capture its frames arrive (smoothed)
    last_arrival: float = 0.0
    missed_in_a_row: int = 0

    def dropped(self) -> int:
        return self.stale + self.skipped + self.unmatched + self.overflow


class FrameSync:
    """The frames of one scene's cameras, and the choice of what to process."""

    def __init__(self, tolerance_s: float, max_age_s: float, min_cameras: int,
                 max_wait_s: float, buffer_frames: int = 8, live_window_s: float = 1.5) -> None:
        self.tolerance_s = float(tolerance_s)
        self.max_age_s = float(max_age_s)
        self.min_cameras = int(min_cameras)
        self.max_wait_s = float(max_wait_s)
        self.buffer_frames = int(buffer_frames)
        self.live_window_s = float(live_window_s)
        self.stats: dict[str, CameraStats] = {}
        self._buffers: dict[str, deque[Frame]] = {}
        self._ready_since: float | None = None

    # -- frames in ---------------------------------------------------------
    def push(self, frame: Frame, now: float) -> None:
        """File a frame that just arrived. `now` is the hub-clock time."""
        buf = self._buffers.setdefault(frame.camera_id, deque())
        stats = self.stats.setdefault(frame.camera_id, CameraStats())
        stats.received += 1
        stats.last_arrival = now
        lag = now - frame.ts
        stats.lag_s = lag if stats.received == 1 else stats.lag_s + 0.1 * (lag - stats.lag_s)
        if buf and frame.ts <= buf[-1].ts:
            stats.skipped += 1          # out of order, or a repeat: a newer one is already here
            return
        if len(buf) >= self.buffer_frames:
            buf.popleft()
            stats.overflow += 1
        buf.append(frame)

    def forget(self, camera_id: str) -> None:
        self._buffers.pop(camera_id, None)
        self.stats.pop(camera_id, None)

    def clear(self) -> None:
        for buf in self._buffers.values():
            buf.clear()
        self._ready_since = None

    # -- frames out --------------------------------------------------------
    def next_set(self, now: float) -> FrameSet | None:
        """The frames for the next tick, or None if it is not time yet."""
        # 1) frames that waited too long are gone
        for uid, buf in self._buffers.items():
            while buf and now - buf[0].ts > self.max_age_s:
                buf.popleft()
                self.stats[uid].stale += 1

        # 2) the newest group with enough cameras in it
        chosen = self._newest_group()
        if chosen is None:
            self._ready_since = None
            return None

        # 3) a camera that is merely out of step is worth a short wait
        if any(uid not in chosen for uid in self._worth_waiting_for(now)):
            if self._ready_since is None:
                self._ready_since = now
            if now - self._ready_since < self.max_wait_s:
                return None
        self._ready_since = None

        # 4) take it. Nothing older can be used any more, so drop it all.
        newest = max(f.ts for f in chosen.values())
        oldest = min(f.ts for f in chosen.values())
        window_start = newest - self.tolerance_s
        for uid, buf in self._buffers.items():
            used = chosen.get(uid)
            stats = self.stats[uid]
            while buf and (buf[0].ts < window_start or (used is not None and buf[0].ts <= used.ts)):
                frame = buf.popleft()
                if frame is used:
                    stats.used += 1
                elif used is not None:
                    stats.skipped += 1
                else:
                    stats.unmatched += 1
            stats.missed_in_a_row = 0 if used is not None else stats.missed_in_a_row + 1
        return FrameSet(frames=chosen, ts=(newest + oldest) / 2.0, spread_s=newest - oldest)

    def wait_hint(self, now: float) -> float | None:
        """Seconds until a waiting set is taken regardless (None: nothing is waiting)."""
        if self._ready_since is None:
            return None
        return max(0.0, self.max_wait_s - (now - self._ready_since))

    def why_waiting(self) -> str:
        """One line for the log when no tick is happening."""
        newest = [buf[-1].ts for buf in self._buffers.values() if buf]
        if len(newest) < self.min_cameras:
            return f"{len(newest)} camera(s) have a fresh frame, {self.min_cameras} needed"
        spread = max(newest) - min(newest)
        return (f"the cameras' newest frames are {spread * 1000:.0f} ms apart, "
                f"sync_tolerance_s is {self.tolerance_s * 1000:.0f} ms")

    # -- pieces ------------------------------------------------------------
    def _newest_group(self) -> dict[str, Frame] | None:
        """Slide a window `tolerance_s` wide back from the newest frame until it
        holds a frame from enough cameras. Each camera gives its newest frame
        inside the window."""
        ends = sorted({f.ts for buf in self._buffers.values() for f in buf}, reverse=True)
        for end in ends:
            start = end - self.tolerance_s
            group: dict[str, Frame] = {}
            for uid, buf in self._buffers.items():
                for frame in reversed(buf):
                    if frame.ts <= end:
                        if frame.ts >= start:
                            group[uid] = frame
                        break
            if len(group) >= self.min_cameras:
                return group
        return None

    def _worth_waiting_for(self, now: float) -> list[str]:
        """Cameras that are sending and have recently been part of a tick."""
        return [uid for uid, s in self.stats.items()
                if now - s.last_arrival <= self.live_window_s and s.missed_in_a_row < GIVE_UP_AFTER]


def decode_gray(jpeg: bytes, reduce: int = 1) -> np.ndarray | None:
    """JPEG bytes -> grayscale image (height x width, uint8), or None if broken.

    Grayscale is asked for at decode time, which skips the colour work
    entirely (about half the cost). `reduce` 2, 4 or 8 also shrinks the picture
    inside the decoder, which is nearly free -- but it averages pixels, so
    small faint objects get fainter. Prefer bigger voxels (fewer rays) first.
    """
    try:
        image = Image.open(io.BytesIO(jpeg))
        image.draft("L", (max(1, image.width // reduce), max(1, image.height // reduce)))
        if image.mode != "L":
            image = image.convert("L")
        return np.asarray(image)
    except Exception:
        return None
