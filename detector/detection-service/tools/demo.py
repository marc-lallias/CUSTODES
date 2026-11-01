#!/usr/bin/env python3
"""Everything on one machine, with no real hub or dashboard.

    python -m tools.demo --seconds 20
    python -m tools.demo --forever --debug-dir debug      # then open http://127.0.0.1:5000
                                                          # and: python viewer/debug_viewer.py --dir debug

Starts the simulated hub (your hub_ws.py on a synthetic sky), the stand-in
dashboard, and the real detection service between them. Because the sky is
synthetic, the true position of every object is known, so the run ends with a
score: how often each object was found and how far off it was placed.

`stack()` is also what the integration tests use.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import socket
import statistics
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from detector.config import Config  # noqa: E402
from detector.detect import TickResult  # noqa: E402
from detector.outputs import OutputSink, build_outputs  # noqa: E402
from detector.service import DetectionService  # noqa: E402
from detector.voxel_grid import CELL_M  # noqa: E402
from tools.mock_dashboard import MockDashboard  # noqa: E402
from tools.mock_hub.run import SimulatedHub  # noqa: E402
from tools.synth import SynthScene, demo_scene  # noqa: E402


class Collector(OutputSink):
    """An output that just keeps everything, for scoring and for tests."""
    kind = "collector"

    def __init__(self, options: dict | None = None) -> None:
        super().__init__({"queue": 100000, **(options or {})})
        self.results: list[TickResult] = []
        self.status: list[dict] = []

    async def handle(self, item) -> None:
        (self.results if isinstance(item, TickResult) else self.status).append(item)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def merge(base: dict, extra: dict | None) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


@asynccontextmanager
async def stack(scene: SynthScene, config: dict | None = None, hub_port: int = 0,
                dash_port: int = 0, cell_m: float = CELL_M, host: str = "127.0.0.1"):
    """Simulated hub + stand-in dashboard + the service, wired together."""
    hub = SimulatedHub([scene], host=host, port=hub_port or free_port())
    dash = MockDashboard(scene.descriptor(), cell_m=cell_m, host=host, port=dash_port or free_port())
    await hub.start()
    await dash.start()
    cfg = Config.from_dict(merge({
        "hub": {"url": hub.url, "reconnect_min_s": 0.2, "reconnect_max_s": 1.0},
        "outputs": [{"type": "dashboard", "url": dash.url, "cell_m": cell_m,
                     "channels": ["voxels", "info", "detections"]}],
        "log": {"stats_every_s": 0},
    }, config))
    collector = Collector()
    service = DetectionService(cfg, outputs=build_outputs(cfg) + [collector])
    task = asyncio.create_task(service.run(), name="service")
    parts = SimpleNamespace(hub=hub, dash=dash, service=service, collector=collector,
                            cfg=cfg, scene=scene, task=task)
    try:
        yield parts
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await parts.dash.stop()
        await parts.hub.stop()


def score(results: list[TickResult], scene: SynthScene, voxel_size: float,
          warmup_s: float = 4.5) -> dict:
    """Compare what was detected with where the objects really were."""
    reach = 3.0 * voxel_size
    errors = {o.name: [] for o in scene.objects}
    ticks = false = 0
    for r in results:
        if r.ts - results[0].ts < warmup_s:
            continue
        ticks += 1
        claimed = set()
        for name, where in scene.truth(r.ts).items():
            if not r.detections:
                continue
            miss = [float(np.linalg.norm(np.asarray(d.position) - where)) for d in r.detections]
            best = int(np.argmin(miss))
            if miss[best] <= reach:
                errors[name].append(miss[best])
                claimed.add(best)
        false += len(r.detections) - len(claimed)
    return {
        "ticks": ticks,
        "false_detections": false,
        "objects": {name: {"found": round(len(e) / ticks, 3) if ticks else 0.0,
                           "median_error_m": round(statistics.median(e), 2) if e else None,
                           "max_error_m": round(max(e), 2) if e else None}
                    for name, e in errors.items()},
    }


async def _main(args) -> None:
    scene = demo_scene(cameras=args.cameras, sparkles=args.sparkles)
    for cam in scene.cameras:
        cam.fps = args.fps
    config = {"voxel_size": args.voxel, "hit_threshold": args.hits, "backend": args.backend,
              "log": {"stats_every_s": 5, "level": "INFO"}}
    if args.debug_dir:
        config["debug"] = {"enabled": True, "dump_dir": args.debug_dir}
    async with stack(scene, config, hub_port=args.hub_port, dash_port=args.dash_port,
                     host=args.host) as s:
        print(f"simulated hub  {s.hub.url}\nstand-in dashboard  {s.dash.url}   (open it in a browser)")
        if args.forever:
            await asyncio.Event().wait()
        await asyncio.sleep(args.seconds)
        results = list(s.collector.results)
        status = s.service.status()
        print("\n--- result ---")
        for sc in status["scenes"]:
            print(f"{sc['ticks']} ticks, {sc['ms_per_tick']} ms per tick, latency {sc['latency_ms']} ms, "
                  f"rays {sc['rays']['cast']} cast / {sc['rays']['lone']} lone")
            for uid, c in sc["cameras"].items():
                print(f"  {uid}: used {c['used']} of {c['received']}, stale {c['stale']}, "
                      f"skipped {c['skipped']}, unmatched {c['unmatched']}, lag {c['lag_ms']} ms")
        print("score against the true positions:", score(results, scene, args.voxel))
        print(f"dashboard received {len(s.dash.updates)} voxel_update message(s), "
              f"{s.dash.bad} bad key(s), detector_info: {'yes' if s.dash.info else 'no'}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Simulated hub + stand-in dashboard + the service")
    p.add_argument("--seconds", type=float, default=20.0)
    p.add_argument("--forever", action="store_true")
    p.add_argument("--cameras", type=int, default=4)
    p.add_argument("--fps", type=float, default=10.0)
    p.add_argument("--sparkles", type=int, default=2, help="noise flickers per frame per camera")
    p.add_argument("--voxel", type=float, default=10.0)
    p.add_argument("--hits", type=int, default=2)
    p.add_argument("--backend", default="numpy")
    p.add_argument("--debug-dir", default=None, help="write snapshots for the debug viewer here")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--hub-port", type=int, default=8765)
    p.add_argument("--dash-port", type=int, default=5000)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        asyncio.run(_main(p.parse_args()))
    except KeyboardInterrupt:
        pass
