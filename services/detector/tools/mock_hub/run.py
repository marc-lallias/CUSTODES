#!/usr/bin/env python3
"""A simulated hub: the real hub_ws.py, serving a synthetic sky.

    python tools/mock_hub/run.py                       # ws://127.0.0.1:8765, 4 cameras
    python tools/mock_hub/run.py --lag north=0.4       # make one camera arrive late

hub_ws.py here is your file, byte for byte (tests/test_integration.py checks
its hash). registry.py and store.py are stand-ins for the two modules it
imports that were not shared. tests/consumer.py -- your reference client, also
unmodified -- is run against this to check the simulation behaves like a hub.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for folder in (str(ROOT), str(HERE)):       # HERE first: hub_ws imports protocol, registry, store
    if folder in sys.path:
        sys.path.remove(folder)
    sys.path.insert(0, folder)

import hub_ws  # noqa: E402
from registry import CameraRegistry  # noqa: E402
from store import SceneStore  # noqa: E402

from tools.synth import SynthScene, demo_scene  # noqa: E402


class SimulatedHub:
    def __init__(self, scenes: list[SynthScene] | None = None, host: str = "127.0.0.1",
                 port: int = 8765) -> None:
        self.scenes = scenes or [demo_scene()]
        self.host, self.port = host, port
        self.store = SceneStore(self.scenes)
        self.registry = CameraRegistry(self.store)
        self.server = hub_ws.HubWebsocketServer(self.store, self.registry, host=host, port=port)

    @property
    def url(self) -> str:
        return f"ws://{'127.0.0.1' if self.host == '0.0.0.0' else self.host}:{self.port}"

    async def start(self) -> None:
        await self.registry.start()
        await self.server.start()

    async def stop(self) -> None:
        await self.server.stop()
        await self.registry.stop()


async def _main(args) -> None:
    scene = demo_scene(cameras=args.cameras, sparkles=args.sparkles)
    for cam in scene.cameras:
        cam.fps = args.fps
        for item in args.lag:
            name, _, seconds = item.partition("=")
            if name in (cam.name, cam.uid):
                cam.lag_s = float(seconds)
    hub = SimulatedHub([scene], host=args.host, port=args.port)
    await hub.start()
    print(f"simulated hub on ws://{args.host}:{args.port} -- {len(scene.cameras)} camera(s), "
          f"scene {scene.scene_id}")
    try:
        await asyncio.Event().wait()
    finally:
        await hub.stop()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Simulated camera hub")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--cameras", type=int, default=4)
    p.add_argument("--fps", type=float, default=10.0)
    p.add_argument("--sparkles", type=int, default=2, help="noise flickers per frame")
    p.add_argument("--lag", nargs="*", default=[], metavar="CAMERA=SECONDS")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    try:
        asyncio.run(_main(p.parse_args()))
    except KeyboardInterrupt:
        pass
