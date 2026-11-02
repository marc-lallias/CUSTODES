"""Run the service:  python -m detector --config config.yaml

    --check   read the config, say what it means, and exit
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
import time
from contextlib import suppress
from pathlib import Path

from . import tolerance
from .config import Config, ConfigError, load_config
from .service import DetectionService

log = logging.getLogger("detector")


def describe(cfg: Config) -> str:
    """What the config amounts to, in plain words."""
    lines = [
        f"voxel_size      {cfg.voxel_size:g} m",
        f"hit_threshold   {cfg.hit_threshold} camera(s) must agree on a voxel",
        f"floor_voxels    {cfg.floor_voxels} -> nothing below {cfg.floor_voxels * cfg.voxel_size:g} m is looked at",
        f"confirm_ticks   {cfg.confirm_ticks}",
        f"backend         {cfg.backend}" + (f" ({cfg.device})" if cfg.backend == "torch" else ""),
        f"hub             {cfg.hub.url}",
        "outputs         " + ", ".join(f"{o['type']}" + (f" -> {o['url']}" if o.get("url") else "")
                                       for o in cfg.outputs),
        f"real time       frames within {cfg.realtime.sync_tolerance_s * 1e3:g} ms go together, "
        f"wait up to {cfg.realtime.wait_s() * 1e3:g} ms for a missing camera, "
        f"drop anything older than {cfg.realtime.max_frame_age_s * 1e3:g} ms",
        f"debug viewer    {'ON -> ' + cfg.debug.dump_dir if cfg.debug.enabled else 'off'}",
        "",
        "what this voxel size tolerates:",
    ]
    for range_m in (500.0, 1000.0, 2000.0):
        tol = tolerance.describe(cfg.voxel_size, cfg.realtime.sync_tolerance_s,
                                 [{"camera_id": "-", "range_m": range_m, "fov_deg": 90.0, "width": 640}])
        lines.append("  " + tol["summary"])
    return "\n".join(lines)


def config_line(path) -> str:
    """Which file was read, and when it was last saved (UTC). The first thing to
    check when an edit seems to have no effect: a container may be reading a copy."""
    path = Path(path).resolve()
    try:
        saved = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(path.stat().st_mtime)) + " UTC"
    except OSError:
        saved = "unknown"
    return f"{path} (last saved {saved})"


async def _serve(service: DetectionService) -> None:
    loop = asyncio.get_running_loop()
    me = asyncio.current_task()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):       # Windows
            loop.add_signal_handler(sig, me.cancel)
    try:
        await service.run()
    except asyncio.CancelledError:
        log.info("stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m detector",
                                     description="Flying-object detection service")
    parser.add_argument("--config", default=os.environ.get("DETECTOR_CONFIG", "config.yaml"))
    parser.add_argument("--check", action="store_true",
                        help="read the config, say what it means, and exit")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    if args.check:
        print(f"config          {config_line(args.config)}")
        print(describe(cfg))
        return 0
    logging.basicConfig(level=getattr(logging, cfg.log.level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    log.info("config %s", config_line(args.config))
    try:
        service = DetectionService(cfg)
    except (RuntimeError, ValueError) as exc:
        print(f"cannot start: {exc}", file=sys.stderr)
        return 2
    with suppress(KeyboardInterrupt):
        asyncio.run(_serve(service))
    return 0


if __name__ == "__main__":
    sys.exit(main())
