"""python -m skysim.recorder --scenario NAME [--force]

Renders a scenario into a video (recording.py), as fast as the CPU allows.  The
simulator runs this by itself when a scenario in recorded mode has no up-to-date
video; run it by hand to prepare one in advance.

It is a process of its own so that everything rendering needs - OpenGL context,
textures, Mesa's threads, close to 2 GB at the peak - goes back to the system the
moment the video is finished, whatever VTK would have kept.

The images come from the live engine itself, called at exact instants instead
of in real time: a recorded frame and a live frame are the same picture.

Progress goes to stdout as "<done> <total>" lines, the log to stderr.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("VTK_DEFAULT_OPENGL_WINDOW", "vtkEGLRenderWindow")

from .recording import NoVideo, TrackWriter, content_of, folder_of, why_generate  # noqa: E402
from .runtime import payload_of  # noqa: E402
from .scenarios import LOG_FORMAT, PROBLEMS, Run, add_arguments, load_run  # noqa: E402

log = logging.getLogger("skysim.recorder")

BACKLOG = 3            # images a camera may have waiting for noise and encoding


class _Inline:
    """Stands in for the asyncio loop: frames are handed over right away, in the camera's own thread."""

    def call_soon_threadsafe(self, fn, *args) -> None:
        fn(*args)


def record(run: Run, report=lambda done, total: None) -> None:
    """Render `run` into its folder.  An older video there stays until the new one is complete."""
    folder = folder_of(run)
    partial = folder.with_name(f".{run.name}.partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    try:
        _render(run, partial, report)
        shutil.rmtree(folder, ignore_errors=True)
        partial.rename(folder)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise


def _render(run: Run, folder: Path, report) -> None:
    from .renderer import Engine

    content = content_of(run.cfg, run.scene)
    duration = float(run.cfg["recording"]["duration_s"])
    cfg = {**run.cfg, "truth": {"log_file": None}}          # the player writes that one, with its own times
    engine = Engine(cfg, run.scene, _Inline(), clock=lambda: 0.0)
    engine._setup()

    writers: dict[str, TrackWriter] = {}
    schedule = []
    for rt in engine.cams:
        rt.always_capture, rt.clock_offset, rt.ts_jitter = True, 0.0, 0.0      # ts = seconds into the video
        w = TrackWriter(folder, rt.sim.camera_id, rt.sim.width, rt.sim.height, rt.fps, rt.phase, rt.fmt)
        writers[rt.sim.camera_id] = w
        rt.deliver = lambda message, full, preview, avi=w.avi: avi.add(payload_of(message))
        frames = max(1, int(duration * rt.fps + 1e-6))
        schedule += [((i + rt.phase) / rt.fps, rt.index) for i in range(frames)]
    engine.truth_log = SimpleNamespace(write=lambda rec: writers[rec["camera_id"]].add_truth(rec))
    schedule.sort()

    last = None
    with open(folder / "objects.jsonl", "w", encoding="utf-8") as objects:
        for done, (t, index) in enumerate(schedule):
            rt = engine.cams[index]
            while rt.pending >= BACKLOG:
                time.sleep(0.001)
            _check(rt)
            engine._render_camera(rt, t)
            if t != last:
                state = {"t": t, "objects": engine.state_message()["objects"]}
                objects.write(json.dumps(state, separators=(",", ":")) + "\n")
                last = t
            report(done + 1, len(schedule))
    for rt in engine.cams:
        rt.executor.shutdown(wait=True)
        _check(rt)

    scene = engine.scene_message()
    meta = {"scenario": run.name, "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "duration_s": duration,
            "cameras": {camera_id: w.close() for camera_id, w in writers.items()},
            "objects": scene["objects"], "zone": scene["zone"], "landmarks": scene["landmarks"],
            "content": content}
    (folder / "recording.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def _check(rt) -> None:
    if rt.errors:
        raise NoVideo(f"camera {rt.sim.camera_id}: an image could not be made or written, see the log above")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="skysim.recorder", description="Render a scenario into a video")
    add_arguments(ap)
    ap.add_argument("--force", action="store_true", help="also when the video is up to date")
    args = ap.parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), stream=sys.stderr, format=LOG_FORMAT)
    for sig in (signal.SIGTERM, signal.SIGINT):                   # an exception, so the partial folder goes away
        signal.signal(sig, lambda signum, _: sys.exit(128 + signum))
    os.nice(10)                                                   # the hub and the detector may be working
    try:
        run = load_run(args)
        folder = folder_of(run)
        if not args.force and not why_generate(folder, content_of(run.cfg, run.scene)):
            log.info("the video of scenario %r is up to date: %s", run.name, folder)
            return
        started = time.time()
        record(run, _Progress())
    except (*PROBLEMS, NoVideo) as exc:
        sys.exit(f"scenario {args.scenario!r}: {exc}")
    size = sum(f.stat().st_size for f in folder.iterdir()) / 1e6
    log.info("recorded %s: %.0f MB in %.0f s", folder, size, time.time() - started)


class _Progress:
    """Prints how far the recording is, twice a second at most."""

    def __init__(self):
        self.last = 0.0

    def __call__(self, done: int, total: int) -> None:
        now = time.monotonic()
        if done in (1, total) or now - self.last > 0.5:
            self.last = now
            print(done, total, flush=True)


if __name__ == "__main__":
    main()
