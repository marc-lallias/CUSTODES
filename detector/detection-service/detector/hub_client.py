"""The hub, from the client side.

Follows INTEGRATION.md: connect, read the `welcome`, `list` once, `subscribe`,
then keep the socket open. Frames arrive as binary messages; on any
`registry_event` we `list` again and rebuild the picture. Frames are unpacked
with the hub's own protocol.py, used unmodified.

It also keeps one number up to date: how far this machine's clock is from the
hub's, measured with the hub's `ping` op. Frame timestamps are on the hub's
clock, and "how old is this frame" only makes sense on that same clock.

If the connection drops we reconnect for ever, backing off up to
`hub.reconnect_max_s`. The hub may restart; the service should not need to.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Callable

import websockets

from .config import HubConfig, container_hint
from .protocol import FrameHeader, unpack_frame

log = logging.getLogger("detector.hub")


class HubClient:
    def __init__(self, cfg: HubConfig,
                 on_state: Callable[[list, list], None],
                 on_frame: Callable[[FrameHeader, bytes], None],
                 on_disconnect: Callable[[], None] | None = None) -> None:
        self.cfg = cfg
        self.on_state = on_state            # (scenes, cameras) from every `list` reply
        self.on_frame = on_frame            # (header, jpeg bytes) for every frame
        self.on_disconnect = on_disconnect
        self.connected = False
        self.clock_offset = 0.0             # hub clock minus this machine's clock, seconds
        self.frames = 0
        self.sessions = 0
        self._best_rtt = float("inf")
        self._hinted = False

    def now(self) -> float:
        """The time on the hub's clock."""
        return time.time() + self.clock_offset

    # -- connection --------------------------------------------------------
    async def run(self) -> None:
        delay = self.cfg.reconnect_min_s
        while True:
            try:
                await self._session()
                log.warning("hub %s closed the connection", self.cfg.url)
            except asyncio.CancelledError:
                raise
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as exc:
                log.warning("hub %s: %s: %s", self.cfg.url, type(exc).__name__, exc)
                hint = None if self._hinted else container_hint(self.cfg.url)
                if hint:
                    self._hinted = True
                    log.warning("hint: %s", hint)
            except Exception:
                log.exception("hub session failed")
            if self.connected:
                self.connected = False
                delay = self.cfg.reconnect_min_s
                if self.on_disconnect:
                    self.on_disconnect()
            log.info("reconnecting to the hub in %.0f s", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2.0, self.cfg.reconnect_max_s)

    async def _session(self) -> None:
        async with websockets.connect(self.cfg.url, max_size=32 * 1024 * 1024,
                                      open_timeout=10) as ws:
            welcome = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            if welcome.get("server_time"):
                # rough first guess (off by the network delay); the pings refine it
                self.clock_offset = float(welcome["server_time"]) - time.time()
            self._best_rtt = float("inf")
            self.connected = True
            self.sessions += 1
            log.info("connected to hub %s: %d camera(s), %d scene(s)", self.cfg.url,
                     len(welcome.get("cameras") or []), len(welcome.get("scenes") or []))

            await ws.send(json.dumps({"op": "list"}))
            request = {"op": "subscribe", "cameras": self.cfg.cameras, "payload": "jpeg"}
            if self.cfg.max_fps:
                request["fps"] = self.cfg.max_fps
            await ws.send(json.dumps(request))

            pinger = asyncio.create_task(self._ping(ws), name="hub-ping")
            try:
                async for message in ws:
                    if isinstance(message, bytes):
                        self._on_binary(message)
                    else:
                        await self._on_text(ws, message)
            finally:
                pinger.cancel()

    # -- messages ----------------------------------------------------------
    def _on_binary(self, message: bytes) -> None:
        try:
            header, jpeg = unpack_frame(message)
        except (ValueError, TypeError) as exc:
            log.debug("unreadable frame: %s", exc)
            return
        if jpeg:
            self.frames += 1
            self.on_frame(header, jpeg)

    async def _on_text(self, ws, message: str) -> None:
        try:
            data = json.loads(message)
        except json.JSONDecodeError:
            return
        op = data.get("op")
        if op == "cameras":
            self.on_state(data.get("scenes") or [], data.get("cameras") or [])
        elif op == "registry_event":
            # something changed: ask for the whole picture again (INTEGRATION.md)
            log.info("hub: %s %s", data.get("event"),
                     data.get("camera_id") or data.get("scene_id") or "")
            await ws.send(json.dumps({"op": "list"}))
        elif op == "pong":
            self._on_pong(data)
        elif op == "subscribed":
            for key, why in (data.get("unknown_reasons") or {}).items():
                log.warning("hub will not stream camera %r: %s", key, why)
        elif op == "error":
            log.warning("hub error: %s", data.get("message"))

    # -- clock -------------------------------------------------------------
    async def _ping(self, ws) -> None:
        sent = 0
        try:
            while True:
                await ws.send(json.dumps({"op": "ping", "t": time.time()}))
                sent += 1
                await asyncio.sleep(1.0 if sent < 4 else self.cfg.ping_every_s)
        except Exception:
            return      # the session loop notices a dead socket by itself

    def _on_pong(self, data: dict) -> None:
        try:
            sent, server = float(data["t"]), float(data["server_time"])
        except (KeyError, TypeError, ValueError):
            return
        rtt = time.time() - sent
        if not 0.0 <= rtt <= 5.0:
            return
        # The quickest round trip is the one least distorted by queueing, so
        # only those update the offset. The bar creeps up so a network that
        # really did get slower is believed eventually.
        if rtt <= self._best_rtt * 1.25:
            self.clock_offset = server - (sent + rtt / 2.0)
            self._best_rtt = min(self._best_rtt, rtt)
        self._best_rtt *= 1.05
