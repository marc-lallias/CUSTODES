"""Live camera reached over a websocket (a Raspberry Pi node).

Two things matter here:

1. Reconnection. A Pi on wifi will drop; the source retries with backoff and
   the camera stays registered the whole time.

2. Clock discipline. A Pi without NTP can be seconds off, which would poison
   every timestamp. On connect (and every `sync_interval` seconds) the hub runs
   an NTP style exchange:

       t1 hub sends       t2 pi receives      t3 pi replies      t4 hub receives
       offset = ((t2 - t1) + (t3 - t4)) / 2
       rtt    = (t4 - t1) - (t3 - t2)

   The device timestamp is kept as `ts_device`, and `ts` becomes the same
   instant expressed on the hub clock, flagged `sensor_corrected`. Consumers
   comparing frames from several cameras are then on one timeline.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import time

import websockets

from protocol import (
    TS_RECEIVE,
    TS_SENSOR,
    TS_SENSOR_CORRECTED,
    FrameHeader,
    unpack_frame,
)
from sources.base import Frame, FrameSource


class RemoteFrameSource(FrameSource):
    kind = "remote"

    def __init__(
        self,
        camera_id: str,
        url: str,
        *,
        fps: float | None = None,
        quality: int | None = None,
        sync_interval: float = 60.0,
        connect_timeout: float = 10.0,
        config_interval: float = 15.0,
        on_config=None,
    ) -> None:
        super().__init__(camera_id)
        self.url = url
        self.fps = fps
        self.quality = quality
        self.sync_interval = sync_interval
        self.connect_timeout = connect_timeout
        # A camera on a mast can be re-aimed, and a portable one moves. Poll the
        # node for its own pose so the map does not quietly go stale.
        self.config_interval = config_interval
        self.on_config = on_config
        self.device_info: dict = {}
        self.node_config: dict = {}
        self.config_updated_at: float | None = None
        self._offset: float | None = None
        self._rtt: float | None = None
        self._attempts = 0

    def describe(self) -> dict:
        d = super().describe()
        d.update(
            {
                "url": self.url,
                "device": self.device_info,
                "attempts": self._attempts,
                "node_config": self.node_config,
                "config_updated_at": self.config_updated_at,
            }
        )
        return d

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            self._attempts += 1
            self.state = "reconnecting" if self._attempts > 1 else "starting"
            try:
                async with websockets.connect(
                    self.url,
                    open_timeout=self.connect_timeout,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=32 * 1024 * 1024,
                    close_timeout=3,
                ) as ws:
                    backoff = 1.0
                    self.state = "live"
                    self.stats.connected_since = time.time()
                    await self._session(ws)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.stats.errors += 1
                self.stats.last_error = f"{type(exc).__name__}: {exc}"
                self.state = "error"
            if self._stop.is_set():
                break
            self.state = "reconnecting"
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                break  # stop requested during the wait
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2, 30.0)

    # ------------------------------------------------------------------ #
    async def _session(self, ws) -> None:
        hello = {"op": "hello", "role": "hub", "camera_id": self.camera_id}
        if self.fps:
            hello["fps"] = self.fps
        if self.quality:
            hello["quality"] = self.quality
        await ws.send(json.dumps(hello))

        await self._sync_clock(ws)
        await ws.send(json.dumps({"op": "get_config"}))
        last_sync = last_config = time.time()

        async for message in ws:
            if self._stop.is_set():
                break
            if isinstance(message, bytes):
                self._on_frame(message)
            else:
                self._on_text(message)
            now = time.time()
            if now - last_sync > self.sync_interval:
                await self._sync_clock(ws)
                last_sync = now
            if self.config_interval and now - last_config > self.config_interval:
                await ws.send(json.dumps({"op": "get_config"}))
                last_config = now

    def _on_text(self, message: str) -> None:
        try:
            data = json.loads(message)
        except json.JSONDecodeError:
            return
        op = data.get("op")
        if op == "hello":
            self.device_info = {k: v for k, v in data.items() if k != "op"}
            if isinstance(data.get("config"), dict):
                self._on_config(data["config"])
        elif op == "config":
            self._on_config({k: v for k, v in data.items() if k != "op"})
        elif op == "error":
            self.stats.errors += 1
            self.stats.last_error = str(data.get("message"))

    def _on_frame(self, message: bytes) -> None:
        # A node has no idea we paused, so drop its frames without decoding the
        # header. _publish would refuse them anyway; this saves the work.
        if self.paused and self._published_any:
            return
        recv = time.time()
        try:
            header, payload = unpack_frame(message)
        except Exception as exc:
            self.stats.errors += 1
            self.stats.last_error = f"bad frame: {exc}"
            return

        header.camera_id = self.camera_id  # the hub id wins over the device's own
        header.seq = self.next_seq()
        header.recv_ts = recv

        device_ts = header.ts
        if device_ts and self._offset is not None:
            header.ts_device = device_ts
            header.ts = device_ts + self._offset
            header.ts_source = TS_SENSOR_CORRECTED
            header.ts_error = (self._rtt or 0.0) / 2
        elif device_ts:
            header.ts_source = header.ts_source or TS_SENSOR
        else:
            header.ts = recv
            header.ts_source = TS_RECEIVE
            header.ts_error = None

        # A wildly wrong device clock (no RTC, no NTP) is worse than no clock.
        if abs(header.ts - recv) > 120:
            header.extra["clock_warning"] = round(header.ts - recv, 3)
            header.ts_device = device_ts
            header.ts = recv
            header.ts_source = TS_RECEIVE

        self._publish(Frame(header=header, payload=payload))

    def _on_config(self, config: dict) -> None:
        """A node told us where it is and where it points. Only hand it upward
        when something actually differs, so a camera someone positioned by hand
        is not rewritten on every poll by an unchanged reading."""
        if not isinstance(config, dict) or not config:
            return
        if config == self.node_config:
            return
        self.node_config = config
        self.config_updated_at = time.time()
        if self.on_config is None:
            return
        try:
            self.on_config(self.camera_id, config)
        except Exception as exc:
            self.stats.last_error = f"config callback failed: {exc}"

    async def _sync_clock(self, ws, rounds: int = 5) -> None:
        offsets: list[float] = []
        rtts: list[float] = []
        for _ in range(rounds):
            t1 = time.time()
            await ws.send(json.dumps({"op": "time_sync", "t1": t1}))
            try:
                reply = await asyncio.wait_for(self._await_sync(ws), timeout=5.0)
            except asyncio.TimeoutError:
                return
            if reply is None:
                return
            t4 = time.time()
            t2 = float(reply.get("t2", 0.0))
            t3 = float(reply.get("t3", t2))
            if not t2:
                return
            offsets.append(((t2 - t1) + (t3 - t4)) / 2.0)
            rtts.append((t4 - t1) - (t3 - t2))
            await asyncio.sleep(0.02)

        if not offsets:
            return
        # keep the sample with the smallest round trip: least queueing noise
        best = min(range(len(rtts)), key=lambda i: rtts[i])
        self._offset = -offsets[best]
        self._rtt = rtts[best]
        self.stats.clock_offset = round(self._offset, 6)
        self.stats.clock_rtt = round(self._rtt, 6)
        if len(offsets) > 2:
            self.stats.clock_offset = round(-statistics.median(offsets), 6)

    async def _await_sync(self, ws) -> dict | None:
        """Read until the time_sync reply arrives, publishing frames meanwhile."""
        while True:
            message = await ws.recv()
            if isinstance(message, bytes):
                self._on_frame(message)
                continue
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                continue
            if data.get("op") == "time_sync_reply":
                return data
            self._on_text(message)  # config replies keep flowing during a sync
