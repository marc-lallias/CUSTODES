"""python -m skysim [--scenario NAME] [--mode live|recorded] [--list]

Runs one scenario (scenarios.py) in one of two modes, which the scenario chooses:
  live      renderer.py draws every image when it is due; the viewer shows the scene in 3-D
  recorded  player.py plays the scenario from a video, generated first if there is none
            that matches the config; nothing of the renderer stays in memory
"""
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

from .config import LIVE_SECTIONS, load_config  # noqa: E402
from .recording import NoVideo  # noqa: E402
from .scenarios import LOG_FORMAT, PROBLEMS, Run, add_arguments, list_scenarios, load_run  # noqa: E402

log = logging.getLogger("skysim")


class Choice:
    """The scenario being run, and the one to go on with once the viewer has picked another."""

    def __init__(self, job: Run, stop: asyncio.Event):
        self.args, self.current, self.stop = job.args, job.name, stop
        self.next: Run | None = None

    def all(self) -> list[dict]:
        return list_scenarios(self.args.config, self.args.mode)

    def pick(self, name: str) -> None:
        """Raises one of PROBLEMS, and goes on as before, if that scenario cannot be run."""
        args = copy.copy(self.args)
        args.scenario = name
        self.next = load_run(args)
        self.stop.set()


def _stamp(files: list[Path]) -> list[float] | None:
    try:
        return [f.stat().st_mtime for f in files]
    except OSError:              # being saved
        return None


async def watch_config(job: Run, engine) -> None:
    """Follow the config files.  Live mode applies `image` and `objects` at once, everything
    else needs a restart; in recorded mode the images are made, so everything does."""
    stamp, current = _stamp(job.files), load_config(*job.files)
    while True:
        await asyncio.sleep(1.0)
        now = _stamp(job.files)
        if now is None or now == stamp:
            continue
        stamp = now
        try:
            new = load_config(*job.files)
            obsolete = engine.check_outdated(load_run(job.args)) if engine.mode == "recorded" else []
        except PROBLEMS as exc:
            log.error("config not reloaded, fix %s: %s", " / ".join(str(f) for f in job.files), exc)
            continue
        changed = [k for k in new if k not in ("scene", "description") and new[k] != current.get(k)]
        if obsolete:
            log.warning("the video no longer matches the config (%s): restart the simulator to generate a new one",
                        "; ".join(obsolete))
            continue
        if engine.mode == "live":
            if "image" in changed:
                engine.update_image_cfg(new["image"])
                log.info("config reloaded: image %s", new["image"])
            if "objects" in changed:
                engine.command("reload_objects", objects_cfg=new["objects"])
                log.info("config reloaded: objects respawned")
            changed = [k for k in changed if k not in LIVE_SECTIONS]
            current = new
        if changed:
            log.warning("config sections %s changed: restart the simulator to apply them", ", ".join(changed))


async def _unless_stopped(coro, stop: asyncio.Event) -> None:
    """Run `coro` to its end, or cancel it as soon as the simulator has to stop."""
    task, stopped = asyncio.ensure_future(coro), asyncio.ensure_future(stop.wait())
    await asyncio.wait({task, stopped}, return_when=asyncio.FIRST_COMPLETED)
    stopped.cancel()
    if not task.done():
        task.cancel()
        await asyncio.wait({task})
    else:
        task.result()            # raises what went wrong


async def run(job: Run) -> Run | None:
    """Simulate until told to stop.  Returns the next run if the viewer picked another scenario."""
    from aiohttp import web

    from .node_server import SimNode
    from .viewer import make_app

    cfg, scene = job.cfg, job.scene
    if cfg["truth"].get("log_file"):
        Path(cfg["truth"]["log_file"]).parent.mkdir(parents=True, exist_ok=True)
    log.info("scenario %r, mode %s", job.name, cfg["mode"])
    log.info("scene %r from %s: %d camera(s), origin %.8f, %.8f", scene.name, cfg["scene"],
             len(scene.cameras), scene.frame.lat0, scene.frame.lon0)
    scene.log_cameras()

    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    choice = Choice(job, stop)
    if cfg["mode"] == "recorded":
        from .player import Player
        engine = Player(job)
    else:
        from .renderer import Engine
        engine = Engine(cfg, scene, loop)
    nodes = [SimNode(rt, engine, cfg) for rt in engine.cams]
    # an open page never closes its streams by itself: do not wait for it when stopping
    runner = web.AppRunner(make_app(engine, choice), access_log=None, shutdown_timeout=0.2)
    watcher = None

    async def serve() -> None:
        for n in nodes:
            await n.start()
        if cfg["viewer"]["enabled"]:
            await runner.setup()
            port = int(cfg["network"]["viewer_port"])
            await web.TCPSite(runner, cfg["network"]["bind_host"], port).start()
            log.info("viewer: http://localhost:%d", port)

    try:
        if engine.mode == "recorded":
            # Before there is a video: the viewer shows how far it is, and the hub, which waits up
            # to 30 s between two attempts to connect, is there when the first image comes.
            await serve()
        if job.files:
            watcher = asyncio.create_task(watch_config(job, engine))
        await _unless_stopped(engine.start(), stop)
        if engine.mode == "live" and not stop.is_set():
            await serve()
        await stop.wait()
        log.info("stopping")
    finally:
        if watcher:
            watcher.cancel()
        for n in nodes:
            await n.stop()
        await runner.cleanup()
        await engine.close()
    return choice.next


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="skysim", description="Sky camera simulator")
    add_arguments(ap)
    ap.add_argument("--list", action="store_true", help="show the scenarios and exit")
    args = ap.parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), stream=sys.stdout, format=LOG_FORMAT)
    if args.list:
        for s in list_scenarios(args.config, args.mode):
            print(f"{s['name']:20} {s['mode'] or 'ERROR':10} {s['error'] or s['description']}")
        return
    try:
        job = load_run(args)
    except PROBLEMS as exc:
        sys.exit(f"scenario {args.scenario!r}: {exc}")
    try:
        again = asyncio.run(run(job))
    except KeyboardInterrupt:
        return
    except NoVideo as exc:
        sys.exit(f"scenario {args.scenario!r}: {exc}")
    if again:
        # A fresh process: nothing of this scenario, or of its renderer, is left behind.
        log.info("going on with scenario %r", again.name)
        sys.stdout.flush()
        os.execv(sys.executable, [sys.executable, "-m", "skysim", *again.command_line()])


if __name__ == "__main__":
    main()
