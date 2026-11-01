"""Snapshots for the debug viewer.

Not listed under `outputs:` -- it is switched on by `debug.enabled`. It keeps
only the newest tick (queue of one), writes at most `debug.max_hz` files a
second, and does the writing in a thread. With `debug.enabled: false` (the
default) none of this exists and the detector does not even collect the rays.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

from ..config import in_container
from ..detect import TickResult
from ..snapshot import write_snapshot
from .base import OutputSink, register


@register("debug")
class DebugSink(OutputSink):
    kind = "debug"

    def __init__(self, options: dict | None = None) -> None:
        options = {"queue": 1, "max_hz": 2.0, **(options or {})}
        super().__init__(options)
        self.folder = Path(self.options.get("dump_dir") or "debug")
        self.history = int(self.options.get("history") or 0)

    async def open(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        # Try a write NOW: "ready" would otherwise be logged, and the first real
        # write would fail a moment later, over and over.
        probe = self.folder / ".write_test"
        try:
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as exc:
            raise type(exc)(self._explain(exc)) from exc

    def _explain(self, exc: OSError) -> str:
        uid = os.getuid() if hasattr(os, "getuid") else None
        try:
            info = self.folder.stat()
            state = f"owned by uid {info.st_uid}, mode {info.st_mode & 0o777:03o}"
        except OSError:
            state = "not readable"
        who = f"uid {uid}" if uid is not None else "this user"
        if uid is None:
            fix = f"give this user write access to {self.folder}"
        elif in_container():
            fix = f"on the host run: sudo chown {uid} ./debug   (the folder mounted at {self.folder.resolve()})"
        else:
            fix = f"sudo chown {uid} {self.folder}"
        return (f"cannot write to {self.folder.resolve()}: {exc.strerror or exc} "
                f"(running as {who}; the folder is {state}). Fix: {fix}")

    async def handle(self, item) -> None:
        if isinstance(item, TickResult):
            await asyncio.to_thread(self._write, item)

    def _write(self, result: TickResult) -> None:
        latest = self.folder / "latest.npz"
        write_snapshot(latest, result)
        if self.history > 0:
            shutil.copyfile(latest, self.folder / f"snap_{int(result.ts * 1000)}.npz")
            for old in sorted(self.folder.glob("snap_*.npz"))[:-self.history]:
                old.unlink(missing_ok=True)
