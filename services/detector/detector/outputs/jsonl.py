"""Write every tick to a file, one JSON object per line.

No network. Handy as a flight recorder, for tests, and as the smallest example
of an output:

    outputs:
      - type: jsonl
        path: detections.jsonl
        only_detections: true     # skip ticks where nothing was found
        voxels: false             # true adds every voxel's hit value
"""
from __future__ import annotations

import json
from pathlib import Path

from ..detect import TickResult
from .base import OutputSink, register
from .payload import tick_record


@register("jsonl")
class JsonlSink(OutputSink):
    kind = "jsonl"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__(options)
        if not self.options.get("path"):
            raise ValueError("jsonl output: `path` is required")
        self.path = Path(self.options["path"])
        self.voxels = bool(self.options.get("voxels", False))
        self.only_detections = bool(self.options.get("only_detections", False))
        self._file = None

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self.path, "a", buffering=1, encoding="utf-8")

    async def handle(self, item) -> None:
        if isinstance(item, TickResult):
            if self.only_detections and not item.detections:
                return
            item = tick_record(item, voxels=self.voxels)
        self._file.write(json.dumps(item, separators=(",", ":")) + "\n")

    async def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
