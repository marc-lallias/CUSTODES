"""Where results go.

The config lists the outputs to run:

    outputs:
      - type: dashboard              # Socket.IO, as the dashboard's send_voxels.py
        url: http://dashboard:5000
      - type: jsonl                  # a file, one JSON object per tick
        path: detections.jsonl

Adding one takes a class and a name (see base.py):

    @register("mything")
    class MyThing(OutputSink):
        async def handle(self, item): ...

or, without touching this package, name the class in the config:

      - type: my_module:MyThing
"""
from __future__ import annotations

import importlib

from .base import REGISTRY, OutputSink, register
from . import dashboard, debug_dump, jsonl  # noqa: F401  (importing registers them)

__all__ = ["OutputSink", "register", "build_outputs", "REGISTRY"]


def build_outputs(cfg) -> list[OutputSink]:
    """One sink per entry of `outputs:`, plus the debug snapshots if enabled."""
    sinks = []
    for options in cfg.outputs:
        kind = str(options["type"])
        cls = REGISTRY.get(kind)
        if cls is None and ":" in kind:
            module, _, name = kind.partition(":")
            cls = getattr(importlib.import_module(module), name)
        if cls is None:
            raise ValueError(f"outputs: unknown type {kind!r} (have: {', '.join(sorted(REGISTRY))}; "
                             f"or 'module:Class')")
        sinks.append(cls(dict(options)))
    if cfg.debug.enabled:
        sinks.append(debug_dump.DebugSink({"dump_dir": cfg.debug.dump_dir,
                                           "max_hz": cfg.debug.max_hz,
                                           "history": cfg.debug.history}))
    return sinks
