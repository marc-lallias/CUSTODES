"""Simulated camera nodes: one websocket server per camera.

The protocol is pi_camera_node.py's, message for message:
  on connect      node -> {"op":"hello","role":"camera_node", ...device info..., "config":{...}}
  hello           client may send fps / quality, node answers with the info again
  time_sync       {"op":"time_sync_reply","t1","t2","t3","monotonic"}
  set             fps / quality (quality clamped 10..95) -> {"op":"ok","fps","quality"}
  get_config      {"op":"config", gps_camera_position, azimuth, elevation, fov_degrees, distance, width, height}
  ping            {"op":"pong","t","device_time"}
  frames          binary: 4-byte big-endian header length + compact JSON header + JPEG/PNG/raw
Each client gets a 2-frame queue that drops the oldest frame, like the real node.

Differences, on purpose and configurable:
  * the pose reported is the NOMINAL (scene / GPS) pose; images come from the
    TRUE pose (cameras.gps_error_m etc.)
  * fps / quality come from the config unless cameras.hub_can_override: true
    (never in recorded mode: the images are already made)
  * the device clock can be offset (cameras.clock_offset_ms): time_sync, ping
    and the frame "ts" all use that clock, so the hub's clock sync is exercised
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import websockets
from websockets.asyncio.server import serve

log = logging.getLogger("skysim.node")


class SimNode:
    def __init__(self, rt, engine, cfg: dict):
        self.rt = rt
        self.engine = engine
        self.host = cfg["network"]["bind_host"]
        self.compression = "deflate" if cfg["network"].get("ws_compression") else None
        self.server = None

    def info(self) -> dict:
        rt, sim = self.rt, self.rt.sim
        return {
            "op": "hello",
            "role": "camera_node",
            "camera_id": sim.camera_id,
            "backend": "skysim",
            "hostname": f"skysim-{sim.camera_id}",
            "device_time": rt.device_time(),
            "monotonic": time.monotonic(),
            "fps": rt.fps,
            "quality": rt.quality,
            "format": rt.fmt,
            "frames": rt.frames,
            "errors": rt.errors,
            "config": sim.reported_config(),
        }

    def _apply(self, data: dict, clamp: bool, warned: list) -> None:
        rt = self.rt
        fps, quality = data.get("fps"), data.get("quality")
        if not (fps or quality):
            return
        if not rt.hub_can_override:
            if not warned:
                log.info("[%s] hub asked for fps=%s quality=%s - keeping the config values fps=%s quality=%s (%s)",
                         rt.sim.camera_id, fps, quality, rt.fps, rt.quality,
                         "the video was made with them" if self.engine.mode == "recorded"
                         else "set cameras.hub_can_override: true to obey the hub")
                warned.append(True)
            return
        try:
            if fps and float(fps) > 0:
                rt.fps = float(fps)
            if quality:
                rt.quality = max(10, min(95, int(quality))) if clamp else int(quality)
        except (TypeError, ValueError):
            pass

    async def handler(self, ws) -> None:
        rt = self.rt
        peer = getattr(ws, "remote_address", None)
        log.info("[%s] client connected: %s", rt.sim.camera_id, peer)
        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        rt.hub_queues.add(queue)
        warned: list = []

        async def pump() -> None:
            while True:
                message = await queue.get()
                await ws.send(message)

        pump_task = None
        try:
            await ws.send(json.dumps(self.info()))
            pump_task = asyncio.create_task(pump(), name=f"pump-{rt.sim.camera_id}")
            async for message in ws:
                if isinstance(message, bytes):
                    continue
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                op = data.get("op")
                if op == "time_sync":
                    t2 = rt.device_time()
                    await ws.send(json.dumps({"op": "time_sync_reply", "t1": data.get("t1"), "t2": t2,
                                              "t3": rt.device_time(), "monotonic": time.monotonic()}))
                elif op == "hello":
                    self._apply(data, clamp=False, warned=warned)
                    await ws.send(json.dumps(self.info()))
                elif op == "set":
                    self._apply(data, clamp=True, warned=warned)
                    await ws.send(json.dumps({"op": "ok", "fps": rt.fps, "quality": rt.quality}))
                elif op == "get_config":
                    await ws.send(json.dumps({"op": "config", **rt.sim.reported_config()}))
                elif op == "ping":
                    await ws.send(json.dumps({"op": "pong", "t": data.get("t"), "device_time": rt.device_time()}))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            if pump_task:
                pump_task.cancel()
            rt.hub_queues.discard(queue)
            log.info("[%s] client disconnected: %s", rt.sim.camera_id, peer)

    async def start(self) -> None:
        self.server = await serve(self.handler, self.host, self.rt.sim.port, ping_interval=20,
                                  ping_timeout=20, max_size=2 ** 23, compression=self.compression)
        s = self.rt.sim
        log.info("camera %-4s listening on ws://%s:%d   (scene url %s)", s.camera_id, self.host, s.port, s.url)

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
