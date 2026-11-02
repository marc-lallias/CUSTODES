"""The output interface.

An output is one place results go: the dashboard, a file, the debug viewer's
snapshot folder. To add one, subclass `OutputSink`, implement `handle`, and
give it a name with `@register("name")`.

What the base class guarantees, so that no output can ever slow detection:

  * `publish` (called by the detection loop) only drops the result into a
    short queue and returns. If the queue is full the OLDEST entry is thrown
    away: a late result is worth less than a fresh one.
  * Each output runs in its own task. If `open` or `handle` raises -- the
    dashboard is down, the disk is full -- the output is closed and retried
    with a growing pause, while everything else carries on.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from contextlib import suppress

from ..detect import TickResult

log = logging.getLogger("detector.output")

REGISTRY: dict[str, type] = {}


def register(*names: str):
    """Class decorator: make an output available as `type: <name>` in the config."""
    def wrap(cls):
        for name in names:
            REGISTRY[name] = cls
        return cls
    return wrap


class OutputSink:
    kind = "base"

    def __init__(self, options: dict | None = None) -> None:
        self.options = dict(options or {})
        self.name = str(self.options.get("name") or self.kind)
        self.max_hz = float(self.options.get("max_hz") or 0.0)      # 0 = every tick
        self.retry_s = float(self.options.get("retry_s") or 1.0)    # first pause after a failure
        self._pending: deque = deque(maxlen=max(1, int(self.options.get("queue") or 4)))
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._last_sent = 0.0
        self.connected = False
        self.sent = 0
        self.dropped = 0
        self.errors = 0

    # -- implement these ---------------------------------------------------
    async def open(self) -> None:
        """Connect / open the file. Raise if it cannot be done; it is retried."""

    async def handle(self, item) -> None:
        """Deliver one item: a TickResult, or a {"status": {...}} dict."""
        raise NotImplementedError

    async def goodbye(self) -> None:
        """Last words on a clean shutdown (still connected)."""

    async def close(self) -> None:
        """Disconnect / close. Called after errors too, so it must not assume
        `open` succeeded."""

    # -- used by the service -----------------------------------------------
    def publish(self, item) -> None:
        """Hand over an item. Never blocks, never raises."""
        if len(self._pending) == self._pending.maxlen:
            self.dropped += 1
        self._pending.append(item)
        if self._wake is not None:
            self._wake.set()

    async def start(self) -> None:
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name=f"output-{self.name}")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        if self.connected:
            with suppress(Exception):
                await asyncio.wait_for(self.goodbye(), timeout=2.0)
        with suppress(Exception):
            await asyncio.wait_for(self.close(), timeout=2.0)
        self.connected = False

    def describe(self) -> dict:
        return {"name": self.name, "connected": self.connected, "sent": self.sent,
                "dropped": self.dropped, "errors": self.errors}

    # -- the task ----------------------------------------------------------
    async def _run(self) -> None:
        pause = self.retry_s
        while True:
            try:
                await self.open()
                self.connected = True
                pause = self.retry_s
                log.info("output %s ready", self.name)
                while True:
                    while not self._pending:
                        self._wake.clear()
                        await self._wake.wait()
                    item = self._pending.popleft()
                    if self.max_hz and isinstance(item, TickResult):
                        now = time.monotonic()
                        if now - self._last_sent < 1.0 / self.max_hz:
                            self.dropped += 1
                            continue
                        self._last_sent = now
                    await self.handle(item)
                    self.sent += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.errors += 1
                log.warning("output %s: %s: %s (next try in %.0f s)", self.name,
                            type(exc).__name__, exc, pause)
            self.connected = False
            with suppress(Exception):
                await self.close()
            await asyncio.sleep(pause)
            pause = min(pause * 2.0, 30.0)
