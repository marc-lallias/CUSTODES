"""python -m skysim [--config config/sim_config.yaml] [--scene scenes/scene-1.json]"""
from __future__ import annotations

import argparse
import asyncio
import copy
import logging
import os
import signal
import sys
from pathlib import Path

# headless OpenGL through EGL (Mesa llvmpipe in the container, or a GPU driver)
os.environ.setdefault("VTK_DEFAULT_OPENGL_WINDOW", "vtkEGLRenderWindow")

log = logging.getLogger("skysim")


def _resolve(path: str, config_path: Path | None) -> Path:
    p = Path(path)
    if p.is_absolute() or p.exists() or config_path is None:
        return p
    alt = (config_path.parent / p)
    return alt if alt.exists() else p


async def watch_config(path: Path, cfg: dict, engine) -> None:
    """Hot reload: `image` and `objects` apply live, everything else needs a restart."""
    from .config import LIVE_SECTIONS, load_config
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return
    current = copy.deepcopy(cfg)
    while True:
        await asyncio.sleep(1.0)
        try:
            m = path.stat().st_mtime
        except OSError:
            continue
        if m == mtime:
            continue
        mtime = m
        try:
            new = load_config(path)
        except Exception as exc:
            log.error("config not reloaded, fix %s: %s", path, exc)
            continue
        if new["image"] != current["image"]:
            engine.update_image_cfg(new["image"])
            log.info("config reloaded: image %s", new["image"])
        if new["objects"] != current["objects"]:
            engine.command("reload_objects", objects_cfg=new["objects"])
            log.info("config reloaded: objects respawned")
        others = [k for k in new if k not in LIVE_SECTIONS and k != "scene" and new[k] != current[k]]
        if others:
            log.warning("config sections %s changed: restart the simulator to apply them", ", ".join(others))
        current = new


async def run(args) -> None:
    from aiohttp import web

    from .config import load_config
    from .node_server import SimNode
    from .renderer import Engine
    from .scene import load_scene
    from .viewer import make_app

    cfg_path = Path(args.config) if args.config else None
    if cfg_path is not None and not cfg_path.exists():
        log.warning("config %s not found: using built-in defaults", cfg_path)
        cfg_path = None
    cfg = load_config(cfg_path)
    if args.scene:
        cfg["scene"] = args.scene
    scene_path = _resolve(cfg["scene"], cfg_path)
    if cfg["truth"].get("log_file"):
        lp = _resolve(cfg["truth"]["log_file"], None)
        lp.parent.mkdir(parents=True, exist_ok=True)
        cfg["truth"]["log_file"] = str(lp)
    scene = load_scene(scene_path, cfg)
    log.info("scene %r from %s: %d camera(s), origin %.8f, %.8f", scene.name, scene_path,
             len(scene.cameras), scene.frame.lat0, scene.frame.lon0)

    loop = asyncio.get_running_loop()
    engine = Engine(cfg, scene, loop)
    await loop.run_in_executor(None, engine.start_and_wait)

    nodes = [SimNode(rt, engine, cfg) for rt in engine.cams]
    for n in nodes:
        await n.start()
    runner = None
    if cfg["viewer"]["enabled"]:
        runner = web.AppRunner(make_app(engine), access_log=None)
        await runner.setup()
        port = int(cfg["network"]["viewer_port"])
        await web.TCPSite(runner, cfg["network"]["bind_host"], port).start()
        log.info("viewer: http://localhost:%d", port)
    watcher = asyncio.create_task(watch_config(cfg_path, cfg, engine)) if cfg_path else None

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    log.info("stopping")
    if watcher:
        watcher.cancel()
    for n in nodes:
        await n.stop()
    if runner:
        await runner.cleanup()
    engine.stop()
    await loop.run_in_executor(None, engine.thread.join, 5.0)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="skysim", description="Sky camera simulator")
    ap.add_argument("--config", default=os.environ.get("SKYSIM_CONFIG", "config/sim_config.yaml"))
    ap.add_argument("--scene", default=os.environ.get("SKYSIM_SCENE"), help="overrides `scene` in the config")
    ap.add_argument("--log-level", default=os.environ.get("LOG_LEVEL", "INFO"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), stream=sys.stdout,
                        format="%(asctime)s %(levelname)-7s %(name)-14s %(message)s")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
