"""Recorded mode: plays a scenario from its video instead of rendering it.

Takes the place of renderer.Engine for the camera servers and the viewer.  The
hub sees no difference: same ports, same protocol, same images, and every frame
is stamped with the instant it is played at.  The video starts over when it ends.

What it costs: next to nothing.  The renderer lives in another process (recorder.py)
that is gone once the video exists.  Images are read from disk one at a time and
sent as they are, never decoded, to the viewer page too, and nothing is read while
nobody is connected.

The timeline: image i of a camera is due at t0 + loops * duration + (i + phase) / fps,
so all cameras stay on one clock, and on the k / fps grid of the live mode.
"""
from __future__ import annotations

import asyncio
import logging
import math
import sys
import time

import numpy as np

from .recording import NoVideo, Recording, Track, content_of, differences, folder_of, why_generate
from .runtime import CameraRuntime, TruthLog, ViewerFeed, pack_frame

log = logging.getLogger("skysim.player")


class Player:
    mode = "recorded"

    def __init__(self, run):
        self.run, self.cfg, self.scene = run, run.cfg, run.scene
        seed = int(self.cfg.get("seed") or 0)
        rng = np.random.default_rng(seed + 5)
        self.cams = [CameraRuntime(c, i, rng) for i, c in enumerate(self.scene.cameras)]
        for rt in self.cams:
            rt.hub_can_override = False                      # the images are already made
        self.by_id = {rt.sim.camera_id: rt for rt in self.cams}
        self.ov_rt = ViewerFeed()                            # no 3-D view without the renderer: the cameras
        self.jrng = np.random.default_rng(seed + 23)
        path = self.cfg["truth"].get("log_file")
        self.truth_log = TruthLog(path) if path else None
        self.recording: Recording | None = None              # None until there is a video to play
        self.progress: tuple[int, int, float | None] = (0, 0, None)      # images done, total, seconds left
        self.outdated: list[str] = []                        # what changed in the config since the start
        self.t0 = 0.0
        self._tasks: list[asyncio.Task] = []

    # ---------------------------------------------------------------- #
    async def start(self) -> None:
        """Get the video, generating it if there is none for this very content, and play it."""
        folder, content = folder_of(self.run), content_of(self.cfg, self.scene)
        why = why_generate(folder, content)
        if why:
            log.info("generating the video of scenario %r: %s", self.run.name, "; ".join(why))
            exit_code = await self._generate()
            if why_generate(folder, content):
                raise NoVideo(f"the video could not be generated (exit code {exit_code}), see the log above")
        self.recording = Recording(folder)
        self.t0 = float(math.floor(time.time()))
        self._tasks = [asyncio.create_task(self._play(rt, self.recording.tracks[rt.sim.camera_id]))
                       for rt in self.cams]
        log.info("playing %s: %g s in a loop, %s", folder, self.recording.duration, ", ".join(
            f"{name} {len(t)} images at {t.fps:g} fps" for name, t in self.recording.tracks.items()))

    async def close(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.recording is not None:
            self.recording.close()

    async def _generate(self) -> int:
        """Have recorder.py make the video, in a process of its own, and follow how far it is."""
        started, told = None, 0
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "skysim.recorder", *self.run.command_line(),
                                                    stdout=asyncio.subprocess.PIPE)
        try:
            async for line in proc.stdout:
                numbers = line.split()
                if len(numbers) != 2 or not all(n.isdigit() for n in numbers):
                    continue                                 # some library talking
                done, total = (int(n) for n in numbers)
                now = time.monotonic()
                started = started or now
                left = (now - started) / (done - 1) * (total - done) if done > 1 else None
                self.progress = (done, total, left)
                if left is not None and 10 * done // total > told:
                    told = 10 * done // total
                    log.info("video %d %% (%d / %d images), %.0f s left", 100 * done // total, done, total, left)
            return await proc.wait()
        finally:
            if proc.returncode is None:                      # stopped, or another scenario was picked
                proc.terminate()
                await proc.wait()

    def check_outdated(self, run) -> list[str]:
        """What `run`, the config as it is now, would show differently from the video being played."""
        playing = self.recording.content if self.recording else content_of(self.cfg, self.scene)
        self.outdated = differences(playing, content_of(run.cfg, run.scene))
        return self.outdated

    # ---------------------------------------------------------------- #
    def _due(self, track: Track, n: int) -> float:
        """When image n is played, counting on through the loops."""
        loops, i = divmod(n, len(track))
        return self.t0 + loops * self.recording.duration + track.time_of(i)

    def _next(self, track: Track, now: float) -> int:
        """The first image due at `now` or later."""
        loops, position = divmod(now - self.t0, self.recording.duration)
        i = math.ceil(position * track.fps - track.phase - 1e-6)
        return int(loops) * len(track) + min(max(i, 0), len(track))

    async def _play(self, rt: CameraRuntime, track: Track) -> None:
        n = self._next(track, time.time())
        while True:
            now = time.time()
            if abs(now - self._due(track, n)) > 1.5 / track.fps:         # late, or the clock was set
                current = self._next(track, now)
                rt.dropped += max(0, current - n)
                n = current
            await asyncio.sleep(self._due(track, n) - now)
            watched = rt.hub_queues or rt.full_queues or self.ov_rt.clients or rt.always_capture
            rt.cur_rate = track.fps if watched else 0.0
            if watched:
                try:
                    self._send(rt, track, n)
                except Exception:
                    rt.errors += 1
                    log.exception("camera %s: image %d of the video not sent", rt.sim.camera_id, n % len(track))
            n += 1

    def _send(self, rt: CameraRuntime, track: Track, n: int) -> None:
        loops, i = divmod(n, len(track))
        T, image, truth = self._due(track, n), track.image(i), track.truth(i)
        header = rt.next_header(T, self.jrng)
        message = None
        if rt.hub_queues or rt.always_capture:
            header["media_pts"] = round(track.time_of(i), 4)             # like pi_camera_node playing a file
            header["extra"]["loop"] = loops
            message = pack_frame(dict(header), image)
            if self.truth_log is not None:
                self.truth_log.write({**truth, "seq": header["seq"], "ts": header["ts"], "t_capture": T})
        rt.deliver(message, image, None)
        if self.ov_rt.clients:
            labels = [{"k": "object", "t": o["id"], "s": "hidden" if o["occluded"] else f"{o['enu'][2]:.0f} m",
                       "c": o["color"], "x": o["u"], "y": o["v"]} for o in truth["objects"] if o["in_image"]]
            self.ov_rt.deliver(pack_frame({"type": "camera", "camera": rt.sim.camera_id, "seq": header["seq"],
                                           "w": rt.sim.width, "h": rt.sim.height, "format": rt.fmt,
                                           "labels": labels}, image))

    # ============ what the viewer asks for =========================== #
    async def camera_snapshot(self, rt: CameraRuntime) -> bytes:
        track = self.recording.tracks[rt.sim.camera_id]
        return track.image((self._next(track, time.time()) - 1) % len(track))

    def scene_message(self) -> dict:
        r = self.recording
        return {"type": "scene", **self.scene.describe(), "objects": r.objects if r else [],
                "zone": r.zone if r else None, "landmarks": r.landmarks if r else [], "image": self.cfg["image"]}

    def state_message(self) -> dict:
        now = time.time()
        done, total, left = self.progress
        out = {"type": "state", "now": now, "t": None, "epoch": None, "objects": [],
               "cameras": [rt.status(now) for rt in self.cams], "overview_fps": 0.0,
               "recording": {"playing": self.recording is not None, "progress": done / total if total else 0.0,
                             "seconds_left": left, "duration_s": float(self.cfg["recording"]["duration_s"]),
                             "outdated": self.outdated}}
        if self.recording is not None:
            position = (now - self.t0) % self.recording.duration
            out.update(t=round(position, 3), epoch=now, objects=self.recording.objects_at(position))
        return out
