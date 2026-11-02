"""Live link to the camera hub's websocket API.

One background thread holds a websocket open to the hub (``ws://<host>:8765``),
asks it once for everything, and then re-asks whenever the hub says something
changed. Each fresh answer is handed to a callback, which in this app rebuilds
the scene and pushes it to every browser — see ``app.py``.

The session, exactly as the hub's INTEGRATION.md describes it:

    connect                 -> hub sends ``welcome``
    send {"op": "list"}     -> hub replies ``{"op": "cameras", scenes, cameras}``
    hub sends ``registry_event`` on any change -> we send ``list`` again

We never subscribe: frames are not wanted here, only the scene and the poses.
Registry events are broadcast to every connected client regardless of
subscription, so change notifications still arrive — the dashboard learns about
a new camera the moment the hub does, with no polling and no image bytes.

The thread is a daemon and reconnects with a fixed delay, so the dashboard
starts fine with the hub down and picks it up when it comes back. Nothing here
imports Flask; the callback is the only way out.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any, Callable

try:  # optional dependency: without it the dashboard still runs, hub-less
    import websockets
except ImportError:  # pragma: no cover - exercised only on a bare install
    websockets = None


class HubClient:
    """Keeps a hub connection open and calls ``on_state`` with each fresh list.

    ``on_state`` receives the raw reply dict — ``{"op", "scenes", "cameras"}`` —
    and is called from the client's own thread. It must not raise; if it does,
    the error is logged and the connection is kept.
    """

    def __init__(
        self,
        url: str,
        on_state: Callable[[dict[str, Any]], None],
        reconnect_s: float = 5.0,
        refresh_min_interval_s: float = 0.5,
        log: Callable[[str], None] = print,
    ):
        self.url = url
        self.on_state = on_state
        self.reconnect_s = max(float(reconnect_s), 0.5)
        # Bursts are normal — adding a scene fires several events in a row — so
        # a refresh is followed by a short quiet period that coalesces the rest.
        self.refresh_min_interval_s = max(float(refresh_min_interval_s), 0.0)
        self.log = log

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None   # set by stop(), from any thread
        self._stopping = False

        # Status, for /api/hub and the startup log.
        self.connected = False
        self.last_error: str | None = None
        self.last_update: float | None = None
        self.updates = 0

    # -- lifecycle ---------------------------------------------------------
    @property
    def available(self) -> bool:
        return websockets is not None

    def start(self) -> None:
        """Begin connecting, in the background. Safe to call twice."""
        if self._thread is not None:
            return
        if not self.available:
            self.last_error = "the 'websockets' package is not installed"
            self.log(f"[hub] disabled: {self.last_error} (pip install websockets)")
            return
        self._thread = threading.Thread(target=self._thread_main, name="hub-client", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        """Ask the thread to finish and wait briefly for it."""
        self._stopping = True
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            loop.call_soon_threadsafe(wake.set)
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def status(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "available": self.available,
            "connected": self.connected,
            "updates": self.updates,
            "last_update": self.last_update,
            "last_error": self.last_error,
        }

    # -- the thread's event loop -------------------------------------------
    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run())
        except Exception as exc:  # noqa: BLE001 - a dead thread must say why
            self.log(f"[hub] client thread stopped: {exc!r}")

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()

        while not self._stopping:
            try:
                async with websockets.connect(self.url, max_size=2**23) as ws:
                    await self._session(ws)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any failure means retry
                self._note_error(f"{type(exc).__name__}: {exc}")
            finally:
                self.connected = False

            if self._stopping:
                break
            # Sleep before retrying, but wake immediately on stop().
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.reconnect_s)
            except asyncio.TimeoutError:
                pass

    async def _session(self, ws) -> None:
        """One connection: welcome, first list, then follow the changes."""
        welcome = json.loads(await ws.recv())
        self.connected = True
        self.last_error = None
        self.log(
            f"[hub] connected to {self.url} — "
            f"{len(welcome.get('cameras') or [])} camera(s), "
            f"{len(welcome.get('scenes') or [])} scene(s)"
        )

        refresh = asyncio.Event()
        refresh.set()  # the initial list
        refresher = asyncio.create_task(self._refresher(ws, refresh))
        try:
            async for message in ws:
                if self._stopping:
                    break
                if isinstance(message, (bytes, bytearray)):
                    continue  # we never subscribe, so this is not ours to read
                data = json.loads(message)
                op = data.get("op")
                if op == "cameras":
                    self._deliver(data)
                elif op == "registry_event":
                    self.log(f"[hub] {data.get('event')} {data.get('camera_id') or ''}".rstrip())
                    refresh.set()
                elif op == "error":
                    self._note_error(str(data.get("error") or data))
        finally:
            refresher.cancel()

    async def _refresher(self, ws, refresh: asyncio.Event) -> None:
        """Send ``list`` when something changed, at most every so often.

        The settle delay comes *before* the send, so a burst of events (adding a
        scene fires several) collapses into one list rather than one per event.
        The first list — the one that fills an empty dashboard — skips it.
        """
        first = True
        while True:
            await refresh.wait()
            if not first and self.refresh_min_interval_s:
                await asyncio.sleep(self.refresh_min_interval_s)
            first = False
            refresh.clear()
            await ws.send(json.dumps({"op": "list"}))

    def _deliver(self, state: dict[str, Any]) -> None:
        self.updates += 1
        self.last_update = time.time()
        try:
            self.on_state(state)
        except Exception as exc:  # noqa: BLE001 - a bad callback must not kill the link
            self._note_error(f"callback failed: {type(exc).__name__}: {exc}")

    def _note_error(self, message: str) -> None:
        # Only log a *changed* error: a hub that stays down would otherwise
        # print the same line every reconnect_s forever.
        if message != self.last_error:
            self.log(f"[hub] {message}")
        self.last_error = message
