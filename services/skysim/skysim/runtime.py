"""What the live renderer (renderer.py) and the video player (player.py) share:
the state of one camera, its queues and its frame header.  To a hub, both are
the same cameras.

Keep this module light.  In recorded mode it must not pull in VTK, OpenCV or
SciPy: that memory is exactly what the mode is there to give back.
"""
from __future__ import annotations

import collections
import json
import logging
import math
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("skysim.truth")

_LEN = struct.Struct(">I")


def pack_frame(header: dict, payload: bytes) -> bytes:
    """Byte-for-byte the framing of pi_camera_node.pack_frame."""
    header["payload_bytes"] = len(payload)
    header["frame_bytes"] = len(payload)
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    return _LEN.pack(len(raw)) + raw + payload


def payload_of(message: bytes) -> bytes:
    """The image inside a packed frame."""
    (n,) = _LEN.unpack_from(message, 0)
    return message[_LEN.size + n:]


def put_drop_oldest(q, item) -> None:
    """Same policy as pi_camera_node: a slow client gets the newest frames."""
    if q.full():
        try:
            q.get_nowait()
        except Exception:
            pass
    try:
        q.put_nowait(item)
    except Exception:
        pass


def resolve_future(fut, value) -> None:
    if not fut.done():
        fut.set_result(value)


class RateMeter:
    def __init__(self, n: int = 30):
        self.times = collections.deque(maxlen=n)

    def tick(self, t: float) -> None:
        self.times.append(t)

    def rate(self, now: float) -> float:
        if len(self.times) < 2 or now - self.times[-1] > 3.0:
            return 0.0
        span = self.times[-1] - self.times[0]
        return (len(self.times) - 1) / span if span > 0 else 0.0


class CameraRuntime:
    """Live state of one simulated camera, shared by the thread that makes the frames and asyncio."""

    def __init__(self, sim, index: int, rng):
        s = sim.settings
        self.sim = sim
        self.index = index
        self.fps = float(s["fps"])
        self.quality = int(s["jpeg_quality"])
        self.fmt = str(s["format"])
        self.hub_can_override = bool(s["hub_can_override"])
        self.always_capture = bool(s["always_capture"])
        self.clock_offset = float(s["clock_offset_ms"] or 0.0) / 1000.0
        self.ts_jitter = float(s["timestamp_jitter_ms"] or 0.0) / 1000.0
        self.phase = 0.0 if s["synchronized"] else float(rng.uniform())
        # asyncio side registries
        self.hub_queues: set = set()
        self.full_queues: set = set()
        self.preview_queues: set = set()
        self.snapshot_waiters: list = []
        self.oneshot = False
        self.last_jpeg: bytes | None = None
        self.last_preview: bytes | None = None
        # render side
        self.cur_rate = 0.0
        self.next_due: float | None = None
        self.pending = 0
        self.seq = 0
        self.frames = 0
        self.errors = 0
        self.dropped = 0
        self.render_ms = 0.0
        self.meter = RateMeter()
        self.last_truth: list = []
        self.executor = ThreadPoolExecutor(1, thread_name_prefix=f"post-{sim.camera_id}")

    # clock of the simulated device (what time_sync / ts use)
    def device_time(self) -> float:
        return time.time() + self.clock_offset

    def rate(self, preview_fps: float) -> float:
        if self.hub_queues or self.full_queues or self.always_capture:
            return self.fps
        if self.preview_queues:
            return min(self.fps, preview_fps)
        return 0.0

    def grid_next(self, now: float, period: float) -> float:
        off = self.phase * period
        return off + math.ceil((now - off) / period) * period

    def next_header(self, T: float, jitter_rng) -> dict:
        """Count one more frame, captured at T, and describe it the way pi_camera_node does."""
        self.seq += 1
        self.frames += 1
        self.meter.tick(T)
        period = 1.0 / self.fps if self.fps else 0.0
        ts = T + self.clock_offset
        if self.ts_jitter:
            ts += self.ts_jitter * float(jitter_rng.normal())
        sim = self.sim
        return {"camera_id": sim.camera_id, "seq": self.seq, "ts": ts, "ts_source": "sensor",
                "ts_error": period / 2 if period else None, "media_pts": None,
                "width": sim.width, "height": sim.height, "channels": 3, "format": self.fmt,
                "extra": {"clock": "sim", "node": sim.camera_id, "backend": "skysim"}}

    # called on the asyncio loop
    def deliver(self, msg, full, preview) -> None:
        if msg is not None:
            for q in list(self.hub_queues):
                put_drop_oldest(q, msg)
        if full is not None:
            self.last_jpeg = full
            for q in list(self.full_queues):
                put_drop_oldest(q, full)
            waiters, self.snapshot_waiters = self.snapshot_waiters, []
            for fut in waiters:
                resolve_future(fut, full)
        if preview is not None:
            self.last_preview = preview
            for q in list(self.preview_queues):
                put_drop_oldest(q, preview)

    def status(self, now: float) -> dict:
        mode = "hub" if (self.hub_queues or self.always_capture) else ("viewer" if self.cur_rate else "idle")
        return {"id": self.sim.camera_id, "port": self.sim.port, "url": self.sim.url,
                "color": self.sim.color, "hub_clients": len(self.hub_queues),
                "viewers": len(self.full_queues) + len(self.preview_queues), "mode": mode,
                "fps": self.fps, "quality": self.quality, "format": self.fmt,
                "rate": self.cur_rate, "fps_actual": round(self.meter.rate(now), 2),
                "frames": self.frames, "dropped": self.dropped, "errors": self.errors,
                "render_ms": round(self.render_ms, 1)}


class ViewerFeed:
    """The images that go to the viewer page over its websocket."""

    def __init__(self):
        self.clients: set = set()

    # called on the asyncio loop
    def deliver(self, msg: bytes) -> None:
        for q in list(self.clients):
            put_drop_oldest(q, msg)


class TruthLog:
    def __init__(self, path: str):
        self.f = open(path, "a", encoding="utf-8", buffering=1)
        self.lock = threading.Lock()
        log.info("ground-truth log: %s", path)

    def write(self, rec: dict) -> None:
        line = json.dumps(rec, separators=(",", ":"))
        with self.lock:
            self.f.write(line + "\n")
