"""Downstream websocket API.

This is the endpoint another container connects to. It can list the cameras,
pick the ones it wants, and then receives, for each of them, the camera JSON
followed by a live stream of frames carrying the real life timestamp.

CONTROL MESSAGES (text, JSON) -- client to hub
  {"op":"list"}
  {"op":"subscribe","cameras":["camera_1","camera_2"],"payload":"jpeg","fps":10}
      cameras : list of ids, or "*" / omitted for every camera, present and future
      payload : "jpeg" (default) or "none" to get headers only (telemetry)
      fps     : optional client side rate limit
  {"op":"unsubscribe","cameras":["camera_1"]}
  {"op":"describe","camera_id":"camera_1"}
  {"op":"add_camera","camera_id":"cam_pi_1","url":"ws://pi:8000","config":{...}}
  {"op":"add_camera","camera_id":"camera_3","config":{...}}      # folder / mp4 camera
  {"op":"remove_camera","camera_id":"cam_pi_1"}
  {"op":"rescan"}
  {"op":"ping","t":<epoch>}

REPLIES (text, JSON) -- hub to client
  {"op":"welcome",...}                      on connect
  {"op":"cameras","cameras":[{...}]}        answer to list
  {"op":"camera_info","camera_id":..,"camera":{...}}   sent when a subscription starts
  {"op":"registry_event","event":"added"|"removed"|"updated","camera_id":..}
  {"op":"subscribed"|"unsubscribed"|"ok"|"error", ...}
  {"op":"pong","t":..,"server_time":..}

FRAMES (binary) -- hub to client
  4 byte big endian header length, JSON header, then the JPEG bytes.
  header.ts is the real life timestamp of the frame, epoch seconds UTC.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import replace
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed

from protocol import pack_frame
from registry import CameraRegistry
from store import SceneStore, StoreError

log = logging.getLogger("hub_ws")


CameraError = StoreError  # the API's error type is the store's


class Subscription:
    """One camera followed by one client."""

    def __init__(self, client: "ClientSession", camera_id: str) -> None:
        self.client = client
        self.camera_id = camera_id
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        self.task = asyncio.create_task(self._pump(), name=f"sub-{self.camera_id}")

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
            self.task = None

    async def _pump(self) -> None:
        server = self.client.server
        source = server.registry.source(self.camera_id)
        found = server.store.find_camera(self.camera_id)
        if source is None or found is None:
            return
        scene, spec = found
        queue = source.subscribe()
        try:
            await self.client.send_json(
                {
                    "op": "camera_info",
                    "camera_id": self.camera_id,
                    "name": spec.camera_id,
                    "scene_id": scene.scene_id,
                    "scene": scene.to_view(),
                    "camera": server.registry.camera_view(scene, spec),
                }
            )
            min_period = 1.0 / self.client.fps if self.client.fps else 0.0
            last_sent = 0.0
            while True:
                frame = await queue.get()
                now = time.monotonic()
                if min_period and (now - last_sent) < min_period:
                    continue
                last_sent = now
                # the Frame is shared by every subscriber: never mutate it here
                header = replace(
                    frame.header,
                    send_ts=time.time(),
                    extra={**frame.header.extra, "name": spec.camera_id,
                           "scene_id": scene.scene_id, "scene": scene.name},
                )
                payload = b"" if self.client.payload_mode == "none" else frame.payload
                await self.client.send_bytes(pack_frame(header, payload))
        except (asyncio.CancelledError, ConnectionClosed):
            raise
        finally:
            source = server.registry.source(self.camera_id)
            if source is not None:
                source.unsubscribe(queue)


class ClientSession:
    def __init__(self, server: "HubWebsocketServer", ws) -> None:
        self.server = server
        self.ws = ws
        self.id = f"{id(self):x}"
        self.subs: dict[str, Subscription] = {}
        self.follow_all = False
        self.payload_mode = "jpeg"
        self.fps: float | None = None
        self.connected_at = time.time()
        self.frames_sent = 0
        self._send_lock = asyncio.Lock()
        self.peer = getattr(ws, "remote_address", None)

    # ------------------------------- sending ------------------------------- #
    async def send_json(self, data: dict[str, Any]) -> None:
        async with self._send_lock:
            await self.ws.send(json.dumps(data))

    async def send_bytes(self, data: bytes) -> None:
        async with self._send_lock:
            await self.ws.send(data)
        self.frames_sent += 1

    async def error(self, message: str, **extra: Any) -> None:
        # extras go in first: op and message must never be shadowed by a caller
        # passing something like op="remove_camera", or clients switching on
        # msg["op"] would never see "error" at all.
        await self.send_json({**extra, "op": "error", "message": message})

    # -------------------------------- loop --------------------------------- #
    async def run(self) -> None:
        await self.send_json(
            {
                "op": "welcome",
                "server_time": time.time(),
                "client_id": self.id,
                "cameras": self.server.registry.ids(),
                "camera_names": {
                    spec.uid: spec.camera_id for _, spec in self.server.store.all_cameras()
                },
                "scenes": [s.scene_id for s in self.server.store.all_scenes()],
                "ops": [
                    "list", "list_scenes", "subscribe", "unsubscribe", "describe",
                    "describe_scene", "add_camera", "remove_camera", "create_scene",
                    "remove_scene", "sync_restart", "rescan", "ping",
                ],
            }
        )
        async for message in self.ws:
            if isinstance(message, bytes):
                await self.error("binary messages are not accepted from clients")
                continue
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                await self.error("invalid JSON")
                continue
            if not isinstance(data, dict):
                await self.error("expected a JSON object")
                continue
            try:
                await self.dispatch(data)
            except CameraError as exc:
                await self.error(str(exc), request=data.get("op"))
            except Exception as exc:
                log.exception("client %s op failed", self.id)
                await self.error(f"{type(exc).__name__}: {exc}", request=data.get("op"))

    async def close(self) -> None:
        for sub in list(self.subs.values()):
            await sub.stop()
        self.subs.clear()

    # ------------------------------ dispatch ------------------------------- #
    async def dispatch(self, data: dict[str, Any]) -> None:
        op = data.get("op")
        registry = self.server.registry
        store = self.server.store

        if op == "ping":
            await self.send_json({"op": "pong", "t": data.get("t"), "server_time": time.time()})

        elif op == "list":
            snap = registry.snapshot()
            await self.send_json({"op": "cameras", "cameras": snap["cameras"], "scenes": snap["scenes"]})

        elif op == "list_scenes":
            await self.send_json({"op": "scenes", "scenes": [s.to_view() for s in store.all_scenes()]})

        elif op == "describe":
            scene, spec = store.camera(str(data.get("camera_id")))
            await self.send_json(
                {
                    "op": "camera_info",
                    "camera_id": spec.camera_id,
                    "scene_id": scene.scene_id,
                    "scene": scene.to_view(),
                    "camera": registry.camera_view(scene, spec),
                }
            )

        elif op == "describe_scene":
            scene = store.scene(str(data.get("scene_id")))
            await self.send_json({"op": "scene_info", "scene_id": scene.scene_id,
                                  "scene": scene.to_view(),
                                  "descriptor": scene.to_descriptor()})

        elif op == "subscribe":
            await self._subscribe(data)

        elif op == "unsubscribe":
            requested = self._targets(data, default_all=True)
            if data.get("cameras") in (None, "*", ["*"]):
                self.follow_all = False
                targets = requested
            else:
                targets, _, _ = self._resolve(requested)
            for camera_id in targets:
                sub = self.subs.pop(camera_id, None)
                if sub:
                    await sub.stop()
            await self.send_json({"op": "unsubscribed", "cameras": sorted(targets)})

        elif op == "add_camera":
            await self._add_camera(data)

        elif op == "remove_camera":
            camera_id = str(data.get("camera_id") or "")
            spec = store.remove_camera(camera_id)
            await registry.drop_camera(spec.uid)  # the uid, not what the client typed
            store.save()
            registry.notify("camera_removed", camera_id=spec.uid, scene_id=spec.scene_id)
            await self.send_json({"op": "ok", "action": "remove_camera",
                                  "camera_id": spec.uid, "name": spec.camera_id})

        elif op == "create_scene":
            scene = store.create_scene(data.get("scene") or data)
            store.save()
            registry.notify("scene_added", scene_id=scene.scene_id)
            await self.send_json({"op": "ok", "action": "create_scene",
                                  "scene_id": scene.scene_id, "scene": scene.to_view()})

        elif op == "remove_scene":
            scene_id = str(data.get("scene_id") or "")
            camera_ids = store.delete_scene(scene_id)
            await registry.reconcile()
            store.save()
            registry.notify("scene_removed", scene_id=scene_id, cameras=camera_ids)
            await self.send_json({"op": "ok", "action": "remove_scene",
                                  "scene_id": scene_id, "cameras": camera_ids})

        elif op == "sync_restart":
            result = await registry.sync_restart(data.get("scene_id"))
            await self.send_json({"op": "ok", "action": "sync_restart", **result})

        elif op == "rescan":
            result = store.import_descriptors(force=True)
            await registry.reconcile()
            await self.send_json({"op": "ok", "action": "rescan", "result": result})

        else:
            await self.error(f"unknown op {op!r}")

    def _targets(self, data: dict[str, Any], *, default_all: bool = False) -> list[str]:
        cameras = data.get("cameras", data.get("camera_id"))
        if cameras in (None, "*", ["*"]):
            return self.server.registry.ids() if default_all else []
        if isinstance(cameras, str):
            return [cameras]
        return [str(c) for c in cameras]

    def _resolve(self, keys: list[str]) -> tuple[list[str], list[str], dict[str, str]]:
        """Requests may name a camera by uid or by its label. Labels only have
        to be unique inside a scene, so an ambiguous one is reported back with
        the candidates rather than resolved to whichever came first."""
        store = self.server.store
        uids: list[str] = []
        unknown: list[str] = []
        why: dict[str, str] = {}
        for key in keys:
            try:
                _, spec = store.camera(key)
            except StoreError as exc:
                unknown.append(key)
                why[key] = str(exc)
                continue
            if self.server.registry.source(spec.uid) is None:
                unknown.append(key)
                why[key] = "camera is not streaming"
                continue
            uids.append(spec.uid)
        return uids, unknown, why

    async def _subscribe(self, data: dict[str, Any]) -> None:
        registry = self.server.registry
        payload = str(data.get("payload", "jpeg")).lower()
        if payload not in ("jpeg", "none"):
            raise CameraError("payload must be 'jpeg' or 'none'")
        self.payload_mode = payload
        fps = data.get("fps")
        self.fps = float(fps) if fps else None

        wants_all = data.get("cameras") in (None, "*", ["*"])
        self.follow_all = self.follow_all or wants_all
        requested = self._targets(data, default_all=True)
        targets, unknown, why = self._resolve(requested)
        for camera_id in targets:
            if camera_id in self.subs:
                continue
            sub = Subscription(self, camera_id)
            self.subs[camera_id] = sub
            await sub.start()

        await self.send_json(
            {
                "op": "subscribed",
                "cameras": sorted(self.subs),
                "unknown": unknown,
                "unknown_reasons": why,
                "payload": self.payload_mode,
                "fps": self.fps,
                "follow_all": self.follow_all,
            }
        )

    async def _add_camera(self, data: dict[str, Any]) -> None:
        """Cameras belong to a scene. Name one, or let a single scene be
        implied when that is unambiguous."""
        registry = self.server.registry
        store = self.server.store
        scene_id = str(data.get("scene_id") or "").strip()
        if not scene_id:
            if len(store.scenes) == 1:
                scene_id = next(iter(store.scenes))
            else:
                raise CameraError("scene_id is required (create a scene first)")
        payload = {k: v for k, v in data.items() if k not in ("op", "scene_id")}
        spec = store.add_camera(scene_id, payload)
        await registry.reconcile()
        store.save()
        registry.notify("camera_added", camera_id=spec.uid, scene_id=scene_id)
        scene = store.scene(scene_id)
        await self.send_json(
            {
                "op": "ok",
                "action": "add_camera",
                "camera_id": spec.camera_id,
                "scene_id": scene_id,
                "camera": registry.camera_view(scene, spec),
            }
        )

    # --------------------- reacting to registry changes -------------------- #
    async def on_registry_event(self, event: dict[str, Any]) -> None:
        await self.send_json(event)
        camera_id = event.get("camera_id")
        if camera_id is None:
            return
        if event["event"] in ("camera_removed", "removed"):
            sub = self.subs.pop(camera_id, None)
            if sub:
                await sub.stop()
        elif event["event"] in ("camera_added", "added") and self.follow_all:
            if camera_id not in self.subs and self.server.registry.source(camera_id):
                sub = Subscription(self, camera_id)
                self.subs[camera_id] = sub
                await sub.start()
        elif event["event"] == "camera_restarted" and camera_id in self.subs:
            # rebind: the old source object is gone
            sub = self.subs.pop(camera_id)
            await sub.stop()
            if self.server.registry.source(camera_id):
                fresh = Subscription(self, camera_id)
                self.subs[camera_id] = fresh
                await fresh.start()

    def describe(self) -> dict[str, Any]:
        return {
            "client_id": self.id,
            "peer": f"{self.peer[0]}:{self.peer[1]}" if self.peer else None,
            "connected_at": self.connected_at,
            "subscriptions": sorted(self.subs),
            "follow_all": self.follow_all,
            "payload": self.payload_mode,
            "fps": self.fps,
            "frames_sent": self.frames_sent,
        }


class HubWebsocketServer:
    def __init__(self, store: SceneStore, registry: CameraRegistry,
                 host: str = "0.0.0.0", port: int = 8765) -> None:
        self.store = store
        self.registry = registry
        self.host = host
        self.port = port
        self.clients: set[ClientSession] = set()
        self._server = None
        self._events_task: asyncio.Task | None = None

    async def start(self) -> None:
        self._server = await websockets.serve(
            self._handle,
            self.host,
            self.port,
            ping_interval=20,
            ping_timeout=20,
            max_size=8 * 1024 * 1024,
        )
        self._events_task = asyncio.create_task(self._pump_events(), name="registry-events")
        log.info("websocket API listening on ws://%s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._events_task:
            self._events_task.cancel()
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, ws) -> None:
        session = ClientSession(self, ws)
        self.clients.add(session)
        log.info("client %s connected from %s", session.id, session.peer)
        try:
            await session.run()
        except ConnectionClosed:
            pass
        except Exception:
            log.exception("client %s crashed", session.id)
        finally:
            await session.close()
            self.clients.discard(session)
            log.info("client %s disconnected", session.id)

    async def _pump_events(self) -> None:
        """Broadcast registry changes so clients see cameras appear and vanish."""
        queue = self.registry.watch()
        try:
            while True:
                event = await queue.get()
                clients = list(self.clients)
                if not clients:
                    continue

                async def deliver(client):
                    try:
                        await client.on_registry_event(event)
                    except (ConnectionClosed, RuntimeError):
                        pass
                    except Exception:
                        log.exception("failed to deliver registry event to %s", client.id)

                # in parallel: a client that is slow to drain must not hold up
                # everyone else's view of the registry
                await asyncio.gather(*(deliver(c) for c in clients))
        except asyncio.CancelledError:
            raise
        finally:
            self.registry.unwatch(queue)

    def describe(self) -> list[dict[str, Any]]:
        return [c.describe() for c in self.clients]
