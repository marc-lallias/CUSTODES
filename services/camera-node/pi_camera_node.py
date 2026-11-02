#!/usr/bin/env python3
"""Raspberry Pi camera node.

Runs on the Pi, serves one websocket, and streams JPEG frames to the hub with
the real life capture timestamp of each frame.

Capture backends, tried in order (override with CAPTURE=picamera2|usb|file):
  picamera2  the Pi camera module (CSI ribbon)
  usb        any V4L2 / USB camera through OpenCV
  file       loop an mp4, so the node can be tested without hardware

Protocol (mirror of the hub side):
  client -> node   {"op":"hello","role":"hub","fps":10,"quality":80}
                   {"op":"time_sync","t1":<client epoch>}
                   {"op":"get_config"}
                   {"op":"set","fps":5,"quality":70}
  node -> client   {"op":"hello", ...device info..., "config": {...}}
                   {"op":"time_sync_reply","t1":..,"t2":..,"t3":..}
                   {"op":"config","gps_camera_position":[lat,lon,alt],
                    "azimuth":..,"elevation":..,"fov_degrees":..,"distance":..}
                   binary frames: 4 byte header length, JSON header, JPEG

The config is read from --config-file (JSON) and re-read whenever the file
changes on disk, so a camera that gets re-aimed or moved reports its new pose
without a restart. The hub polls for it; see sources/remote_source.py.

About the timestamp: picamera2 gives a SensorTimestamp taken from the kernel
monotonic clock at exposure time. The node measures the offset between that
clock and the wall clock once per frame batch and reports the exposure instant
as an epoch value, which is far closer to the truth than stamping after the
JPEG encode. Backends without that information fall back to the wall clock read
immediately after the grab.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import socket
import struct
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import websockets

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)-7s %(message)s")
log = logging.getLogger("pi-node")

_LEN = struct.Struct(">I")
TS_SENSOR = "sensor"


def pack_frame(header: dict, payload: bytes) -> bytes:
    header["payload_bytes"] = len(payload)
    header["frame_bytes"] = len(payload)
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    return _LEN.pack(len(raw)) + raw + payload


# --------------------------------------------------------------------------- #
# capture backends
# --------------------------------------------------------------------------- #
class Capture:
    """Common interface: read() -> (bgr_frame, capture_epoch, extra)."""

    name = "base"

    def open(self) -> None: ...
    def read(self) -> tuple[np.ndarray, float, dict] | None: ...
    def close(self) -> None: ...


class PiCamera2Capture(Capture):
    name = "picamera2"

    def __init__(self, width: int, height: int, fps: float) -> None:
        self.width, self.height, self.fps = width, height, fps
        self.cam = None

    def open(self) -> None:
        from picamera2 import Picamera2  # imported here: absent on a laptop

        self.cam = Picamera2()
        config = self.cam.create_video_configuration(
            main={"size": (self.width, self.height), "format": "RGB888"},
            controls={"FrameRate": self.fps},
        )
        self.cam.configure(config)
        self.cam.start()
        time.sleep(0.4)  # let AE/AWB settle

    def read(self):
        request = self.cam.capture_request()
        try:
            frame = request.make_array("main")
            meta = request.get_metadata()
        finally:
            request.release()
        # SensorTimestamp is CLOCK_MONOTONIC nanoseconds at start of exposure
        sensor_ns = meta.get("SensorTimestamp")
        if sensor_ns:
            offset = time.time() - time.monotonic()  # monotonic -> epoch
            capture_ts = sensor_ns / 1e9 + offset
            extra = {
                "exposure_us": meta.get("ExposureTime"),
                "gain": meta.get("AnalogueGain"),
                "clock": "sensor_monotonic",
            }
        else:
            capture_ts = time.time()
            extra = {"clock": "wall"}
        return cv2.cvtColor(frame, cv2.COLOR_RGB2BGR), capture_ts, extra

    def close(self) -> None:
        if self.cam:
            self.cam.stop()
            self.cam.close()


class UsbCapture(Capture):
    name = "usb"

    def __init__(self, device: str, width: int, height: int, fps: float) -> None:
        self.device, self.width, self.height, self.fps = device, width, height, fps
        self.cap = None

    def open(self) -> None:
        source: Any = int(self.device) if str(self.device).isdigit() else self.device
        self.cap = cv2.VideoCapture(source)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self.cap.set(cv2.CAP_PROP_FPS, self.fps)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # newest frame, not a backlog
        if not self.cap.isOpened():
            raise RuntimeError(f"cannot open capture device {self.device!r}")

    def read(self):
        ok = self.cap.grab()  # grab first: this is the moment of capture
        capture_ts = time.time()
        if not ok:
            return None
        ok, frame = self.cap.retrieve()
        if not ok:
            return None
        return frame, capture_ts, {"clock": "wall_after_grab"}

    def close(self) -> None:
        if self.cap:
            self.cap.release()


class FileCapture(Capture):
    name = "file"

    def __init__(self, path: str, fps: float) -> None:
        self.path, self.fps = path, fps
        self.cap = None
        self.index = 0
        self.loops = 0
        self.video_fps = fps

    def open(self) -> None:
        if not Path(self.path).exists():
            raise RuntimeError(f"video file not found: {self.path}")
        self.cap = cv2.VideoCapture(self.path)
        if not self.cap.isOpened():
            raise RuntimeError(f"cannot open {self.path}")
        v = self.cap.get(cv2.CAP_PROP_FPS)
        self.video_fps = v if 0.1 < v < 240 else self.fps

    def read(self):
        ok, frame = self.cap.read()
        if not ok:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self.loops += 1
            self.index = 0
            ok, frame = self.cap.read()
            if not ok:
                return None
        capture_ts = time.time()
        extra = {"clock": "wall", "media_pts": round(self.index / self.video_fps, 4), "loop": self.loops}
        self.index += 1
        return frame, capture_ts, extra

    def close(self) -> None:
        if self.cap:
            self.cap.release()


def build_capture(args) -> Capture:
    wanted = args.capture
    order = [wanted] if wanted != "auto" else ["picamera2", "usb", "file"]
    errors = []
    for kind in order:
        try:
            if kind == "picamera2":
                cap = PiCamera2Capture(args.width, args.height, args.fps)
            elif kind == "usb":
                cap = UsbCapture(args.device, args.width, args.height, args.fps)
            elif kind == "file":
                cap = FileCapture(args.file, args.fps)
            else:
                raise RuntimeError(f"unknown capture backend {kind!r}")
            cap.open()
            log.info("capture backend: %s", cap.name)
            return cap
        except Exception as exc:
            errors.append(f"{kind}: {exc}")
            log.warning("backend %s unavailable: %s", kind, exc)
    raise RuntimeError("no capture backend available -> " + " | ".join(errors))


# --------------------------------------------------------------------------- #
# grabber: one capture loop shared by every connected client
# --------------------------------------------------------------------------- #
class Grabber:
    def __init__(self, args) -> None:
        self.args = args
        self.config_path = Path(args.config_file) if args.config_file else None
        self._config: dict = {}
        self._config_mtime: float | None = None
        self.capture: Capture | None = None
        self.seq = 0
        self.quality = args.quality
        self.fmt = getattr(args, "format", "jpeg")
        self.fps = args.fps
        self.subscribers: set[asyncio.Queue] = set()
        self.frames = 0
        self.errors = 0
        self.last_ts: float | None = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.capture = await loop.run_in_executor(None, build_capture, self.args)
        self._task = asyncio.create_task(self._loop(), name="grabber")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        if self.capture:
            self.capture.close()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        period = 1.0 / self.fps if self.fps else 0.0
        next_due = time.monotonic()
        while True:
            if not self.subscribers and not self.args.always_capture:
                await asyncio.sleep(0.1)  # nobody watching: idle, save the CPU
                next_due = time.monotonic()
                continue
            try:
                result = await loop.run_in_executor(None, self.capture.read)
            except Exception as exc:
                self.errors += 1
                log.error("capture failed: %s", exc)
                await asyncio.sleep(0.5)
                continue
            if result is None:
                self.errors += 1
                await asyncio.sleep(0.1)
                continue

            frame, capture_ts, extra = result
            if self.args.max_width and frame.shape[1] > self.args.max_width:
                scale = self.args.max_width / frame.shape[1]
                frame = cv2.resize(frame, (self.args.max_width, int(frame.shape[0] * scale)))
            # encode the frame. jpeg = small + lossy (default); png = lossless,
            # bigger; raw = uncompressed BGR bytes, every pixel exactly, biggest.
            if self.fmt == "raw":
                payload = frame.tobytes()
                ok = True
            elif self.fmt == "png":
                ok, buf = await loop.run_in_executor(
                    None, lambda f=frame: cv2.imencode(".png", f))
                payload = bytes(buf) if ok else b""
            else:
                ok, buf = await loop.run_in_executor(
                    None,
                    lambda f=frame: cv2.imencode(".jpg", f, [int(cv2.IMWRITE_JPEG_QUALITY), self.quality]),
                )
                payload = bytes(buf) if ok else b""
            if not ok:
                self.errors += 1
                continue

            self.seq += 1
            self.frames += 1
            self.last_ts = capture_ts
            media_pts = extra.pop("media_pts", None)
            header = {
                "camera_id": self.args.camera_id,
                "seq": self.seq,
                "ts": capture_ts,  # real life capture time, device clock
                "ts_source": TS_SENSOR,
                "ts_error": period / 2 if period else None,
                "media_pts": media_pts,
                "width": int(frame.shape[1]),
                "height": int(frame.shape[0]),
                "channels": int(frame.shape[2]) if frame.ndim == 3 else 1,
                "format": self.fmt,
                "extra": {**extra, "node": self.args.camera_id, "backend": self.capture.name},
            }
            message = pack_frame({k: v for k, v in header.items() if v is not None}, payload)
            for q in list(self.subscribers):
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(message)
                except asyncio.QueueFull:
                    pass

            if period:
                now = time.monotonic()
                next_due = max(next_due + period, now - period)
                if next_due > now:
                    await asyncio.sleep(next_due - now)

    def config(self) -> dict:
        """Where this camera is and where it points.

        Read from the config file when there is one, re-read when the file has
        been touched since last time, so re-aiming a camera does not need a
        restart. Command line values fill in whatever the file leaves out.
        """
        if self.config_path is not None:
            try:
                mtime = self.config_path.stat().st_mtime
                if mtime != self._config_mtime:
                    self._config = json.loads(self.config_path.read_text(encoding="utf-8"))
                    self._config_mtime = mtime
                    log.info("re-read %s", self.config_path)
            except FileNotFoundError:
                self._config = {}
            except (OSError, json.JSONDecodeError) as exc:
                log.warning("cannot read config file: %s", exc)

        out = dict(self._config)
        for key, value in (
            ("gps_camera_position", self.args.gps),
            ("azimuth", self.args.azimuth),
            ("elevation", self.args.elevation),
            ("fov_degrees", self.args.fov),
            ("distance", self.args.distance),
        ):
            if value is not None and key not in out:
                out[key] = value
        if self.capture is not None:
            out.setdefault("width", self.args.max_width or self.args.width)
            out.setdefault("height", self.args.height)

        # A camera is placed by GPS. An older config giving a local east/north
        # offset has no meaning without knowing which scene it belongs to, and
        # the hub would drop it without a word, so say so here where the file
        # actually is.
        if "position" in out and not any(
            k in out for k in ("gps_camera_position", "gps", "camera_position", "lat")
        ):
            log.warning(
                "config has 'position' (local east/north) but no GPS. Cameras are "
                "placed by GPS now: use \"gps_camera_position\": [lat, lon, alt]. "
                "The hub will ignore this pose."
            )
        return out

    def info(self) -> dict:
        return {
            "op": "hello",
            "role": "camera_node",
            "camera_id": self.args.camera_id,
            "backend": self.capture.name if self.capture else None,
            "hostname": socket.gethostname(),
            "device_time": time.time(),
            "monotonic": time.monotonic(),
            "fps": self.fps,
            "quality": self.quality,
            "format": self.fmt,
            "frames": self.frames,
            "errors": self.errors,
            "config": self.config(),
        }


# --------------------------------------------------------------------------- #
# websocket server
# --------------------------------------------------------------------------- #
async def serve(args) -> None:
    grabber = Grabber(args)
    await grabber.start()

    async def handler(ws) -> None:
        peer = getattr(ws, "remote_address", None)
        log.info("client connected: %s", peer)
        queue = grabber.subscribe()
        await ws.send(json.dumps(grabber.info()))

        async def pump() -> None:
            while True:
                message = await queue.get()
                await ws.send(message)

        pump_task = asyncio.create_task(pump(), name="pump")
        try:
            async for message in ws:
                if isinstance(message, bytes):
                    continue
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    continue
                op = data.get("op")
                if op == "time_sync":
                    t2 = time.time()
                    await ws.send(
                        json.dumps(
                            {
                                "op": "time_sync_reply",
                                "t1": data.get("t1"),
                                "t2": t2,
                                "t3": time.time(),
                                "monotonic": time.monotonic(),
                            }
                        )
                    )
                elif op == "hello":
                    if data.get("fps"):
                        grabber.fps = float(data["fps"])
                    if data.get("quality"):
                        grabber.quality = int(data["quality"])
                    await ws.send(json.dumps(grabber.info()))
                elif op == "set":
                    if data.get("fps"):
                        grabber.fps = float(data["fps"])
                    if data.get("quality"):
                        grabber.quality = max(10, min(95, int(data["quality"])))
                    await ws.send(json.dumps({"op": "ok", "fps": grabber.fps, "quality": grabber.quality}))
                elif op == "get_config":
                    await ws.send(json.dumps({"op": "config", **grabber.config()}))
                elif op == "ping":
                    await ws.send(json.dumps({"op": "pong", "t": data.get("t"), "device_time": time.time()}))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            pump_task.cancel()
            grabber.unsubscribe(queue)
            log.info("client disconnected: %s", peer)

    async with websockets.serve(
        handler, args.host, args.port, ping_interval=20, ping_timeout=20, max_size=2**23
    ):
        # 0.0.0.0 means "every interface", which is not an address anything
        # can connect TO. Print the ones that are, so there is no guessing
        # about what to hand the hub.
        log.info("camera node %s listening on ws://%s:%d", args.camera_id, args.host, args.port)
        for label, url in _reachable_urls(args.port):
            log.info("  give the hub:  %-34s %s", url, label)
        try:
            await asyncio.Future()
        finally:
            await grabber.stop()


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Raspberry Pi camera node")
    env = os.environ.get
    p.add_argument("--camera-id", default=env("CAMERA_ID", socket.gethostname()))
    p.add_argument("--host", default=env("HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(env("PORT", 8000)))
    p.add_argument("--capture", default=env("CAPTURE", "auto"), choices=["auto", "picamera2", "usb", "file"])
    p.add_argument("--device", default=env("DEVICE", "0"), help="USB camera index or /dev/videoN")
    p.add_argument("--file", default=env("FILE", "/data/mock.mp4"), help="video used by the file backend")
    p.add_argument("--width", type=int, default=int(env("WIDTH", 1280)))
    p.add_argument("--height", type=int, default=int(env("HEIGHT", 720)))
    p.add_argument("--max-width", type=int, default=int(env("MAX_WIDTH", 1280)))
    p.add_argument("--fps", type=float, default=float(env("FPS", 15)))
    p.add_argument("--quality", type=int, default=int(env("QUALITY", 80)))
    p.add_argument("--format", choices=["jpeg", "png", "raw"], default=env("FORMAT", "jpeg"),
                   help="jpeg=lossy (default); png=lossless; raw=uncompressed BGR (every pixel)")
    p.add_argument("--config-file", default=env("CONFIG_FILE"),
                   help="JSON file holding this camera's pose; re-read when it changes")
    p.add_argument("--azimuth", type=float, default=_envf("AZIMUTH"),
                   help="bearing in degrees clockwise from north")
    p.add_argument("--elevation", type=float, default=_envf("ELEVATION"),
                   help="degrees above the horizon")
    p.add_argument("--fov", type=float, default=_envf("FOV"), help="horizontal field of view, degrees")
    p.add_argument("--gps", default=env("GPS"),
                   help="where this camera is: 'lat,lon,alt', e.g. '47.9012,1.9034,118'")
    p.add_argument("--distance", type=float, default=_envf("DISTANCE"),
                   help="how far to draw its coverage on the map, metres")
    p.add_argument(
        "--always-capture",
        action="store_true",
        default=env("ALWAYS_CAPTURE", "0") in ("1", "true", "yes"),
        help="keep capturing even with no client connected",
    )
    args = p.parse_args(argv)
    args.gps = _triple(args.gps)
    return args


def _reachable_urls(port: int) -> list[tuple[str, str]]:
    """Addresses the hub could actually use to reach this node."""
    urls = [("same machine as the hub", f"ws://localhost:{port}")]
    try:
        # No traffic is sent; this just asks the routing table which local
        # address would be used to reach the outside world.
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.0.2.1", 9))  # reserved, never routed
            urls.append(("hub elsewhere on the network", f"ws://{probe.getsockname()[0]}:{port}"))
        finally:
            probe.close()
    except OSError:
        pass
    if os.path.exists("/.dockerenv"):
        urls.append(
            ("hub in another container", f"ws://{socket.gethostname()}:{port}  (compose service name)")
        )
    return urls


def _envf(name: str) -> float | None:
    raw = os.environ.get(name)
    try:
        return float(raw) if raw not in (None, "") else None
    except ValueError:
        return None


def _triple(raw):
    if not raw:
        return None
    if isinstance(raw, (list, tuple)):
        return [float(v) for v in raw][:3]
    try:
        return [float(v) for v in str(raw).replace(";", ",").split(",")][:3]
    except ValueError:
        return None


if __name__ == "__main__":
    try:
        asyncio.run(serve(parse_args()))
    except KeyboardInterrupt:
        pass