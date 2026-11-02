"""The loop: frames in, detections out.

    hub --frames--> per-scene buffers --newest matching set--> detector --> outputs

Three things run side by side and never wait for each other:

  * the hub reader keeps the socket drained and files frames, still
    compressed, into their scene's buffers (hub_client.py, hub_source.py);
  * the detection loop takes the newest matching set of frames and works on it
    in a worker thread, so the reader is never held up by the maths;
  * each output has its own short queue and its own task (outputs/base.py), so
    a slow or absent dashboard cannot slow detection.

When the machine cannot keep up, frames are dropped at the buffers, by design.

The service talks to exactly two kinds of places: the hub, and the outputs
listed in the config. It opens no listening port.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .backend import get_backend
from .config import Config
from .detect import Detector, TickResult
from .hub_client import HubClient
from .hub_source import Frame, FrameSet, FrameSync, decode_gray
from .outputs import build_outputs
from .protocol import FrameHeader

log = logging.getLogger("detector.service")


class ScenePipeline:
    """One scene: the frames waiting for it, and its detector."""

    def __init__(self, cfg: Config, xp, scene: dict) -> None:
        self.cfg = cfg
        self.scene_id = str(scene.get("scene_id"))
        self.name = scene.get("name") or self.scene_id
        rt = cfg.realtime
        self.sync = FrameSync(rt.sync_tolerance_s, rt.max_frame_age_s, cfg.min_cameras(),
                              rt.wait_s(), rt.buffer_frames)
        self.detector = Detector(cfg, xp)
        self.camera_ids: set[str] = set()
        self._lock = threading.Lock()
        self._pending: tuple | None = None
        # running totals, for the log and the status message
        self.ticks = 0
        self.busy_ms = 0.0
        self.latency_ms = 0.0
        self.found = 0
        self.rays_cast = 0
        self.rays_lone = 0
        self.decode_failures = 0
        self._reported = (0, 0.0, time.monotonic())
        self.win = self._new_window()        # what happened since the last report
        self.last_rays: dict = {}
        self._announced = None

    @staticmethod
    def _new_window() -> dict:
        return {"ticks": 0, "cast": 0, "groups": 0, "found": 0}

    def configure(self, scene: dict, cameras: list[dict]) -> None:
        """New picture from the hub. Called on the event loop; the worker picks
        it up before its next tick, so the detector is only ever touched by
        one thread."""
        with self._lock:
            self._pending = (scene, cameras)
        self.camera_ids = {str(c.get("uid") or c.get("camera_id")) for c in cameras
                           if c.get("enabled") is not False}
        for uid in set(self.sync.stats) - self.camera_ids:
            self.sync.forget(uid)

    def tick(self, frames: FrameSet, debug: bool) -> TickResult:
        """Decode the chosen frames and detect. Runs in the worker thread."""
        with self._lock:
            pending, self._pending = self._pending, None
        if pending is not None:
            self.detector.configure(*pending)
        started = time.perf_counter()
        images = {}
        for uid, frame in frames.frames.items():
            image = decode_gray(frame.jpeg, self.cfg.motion.decode_reduce)
            if image is None:
                self.decode_failures += 1
            else:
                images[uid] = image
        decoded = time.perf_counter()
        result = self.detector.process(images, frames.ts, debug=debug)
        result.spread_s = frames.spread_s
        result.timing_ms["decode"] = (decoded - started) * 1e3
        result.timing_ms["total"] = (time.perf_counter() - started) * 1e3
        return result

    def account(self, result: TickResult) -> None:
        self.ticks += 1
        self.busy_ms += result.timing_ms.get("total", 0.0)
        latency = result.latency_s * 1e3
        self.latency_ms = latency if self.ticks == 1 else self.latency_ms + 0.1 * (latency - self.latency_ms)
        self.found += len(result.detections)
        for rays in result.rays.values():
            self.rays_cast += rays.cast
            self.rays_lone += rays.lone
        self.last_rays = result.rays
        w = self.win
        w["ticks"] += 1
        w["found"] += len(result.detections)
        w["groups"] += result.groups
        w["cast"] += sum(rays.cast for rays in result.rays.values())
        self._announce(result.grid)

    def _announce(self, grid: dict) -> None:
        """Say how much of the box the cameras can see, once, and again if that changes."""
        cover = grid.get("coverage")
        if not cover:
            return
        need = self.cfg.hit_threshold
        share = 100.0 * cover.get(str(need), 0.0)
        limit = grid.get("ray_limit") or {}
        mode = limit.get("mode", "box")
        stamp = (round(share / 5.0), mode)
        if stamp == self._announced:
            return
        self._announced = stamp
        rays = {"box": "to the far edge of the box", "hub": "up to each camera's range_m from the hub",
                "cap": f"up to {limit.get('max_m') or 0:g} m"}[mode]
        text = (f"scene {self.scene_id}: rays run {rays}; {need} or more cameras can see {share:.0f}% "
                f"of the watched box (debug viewer: coverage layer)")
        if share < 15.0:
            log.warning("%s -- an object outside that overlap can never be detected.%s", text,
                        " rays.use_hub_range is on: turn it off to let rays run to the box edge." if mode == "hub" else "")
        else:
            log.info("%s", text)

    def take_hint(self) -> str | None:
        """Why nothing was detected since the last call, in one line (None: something was)."""
        w, self.win = self.win, self._new_window()
        if w["found"] or not w["ticks"]:
            return None
        if w["cast"] < w["ticks"]:              # not even one ray per tick: at most a stray spot of noise
            m = self.cfg.motion
            return (f"no camera has a spot standing {m.sigma:g} sigma above its usual level. Nothing moving in "
                    f"view, cameras still 'warming', or the object is too faint: try motion.sigma 5, a longer "
                    f"motion.memory_s, and check the hub sends full-size frames (README, 'Distance')")
        if w["groups"] == 0:
            return ("rays were cast but never met in a voxel that enough cameras agree on. Is the object inside "
                    "the cameras' overlap (debug viewer: coverage layer)? Are the camera poses right? Is "
                    "voxel_size smaller than one pixel at that range?")
        return (f"voxels met, but never for confirm_ticks {self.cfg.confirm_ticks} ticks in a row "
                f"(tick rate too low, or the object too intermittent): try confirm_ticks 1")

    def status(self) -> dict:
        return {
            "scene_id": self.scene_id,
            "name": self.name,
            "ticks": self.ticks,
            "ms_per_tick": round(self.busy_ms / self.ticks, 2) if self.ticks else None,
            "latency_ms": round(self.latency_ms, 1),
            "detections": self.found,
            "rays": {"cast": self.rays_cast, "lone": self.rays_lone},
            "cameras": {uid: {"received": s.received, "used": s.used, "stale": s.stale,
                              "skipped": s.skipped, "unmatched": s.unmatched,
                              "overflow": s.overflow, "lag_ms": round(s.lag_s * 1e3, 1)}
                        for uid, s in self.sync.stats.items()},
        }


class DetectionService:
    def __init__(self, cfg: Config, outputs: list | None = None) -> None:
        self.cfg = cfg
        self.xp = get_backend(cfg.backend, cfg.device)
        self.outputs = build_outputs(cfg) if outputs is None else list(outputs)
        self.hub = HubClient(cfg.hub, on_state=self._on_state, on_frame=self._on_frame,
                             on_disconnect=self._on_disconnect)
        self.pipelines: dict[str, ScenePipeline] = {}
        self.frames_ignored = 0
        self.started = time.time()
        self._scene_of: dict[str, str] = {}          # camera uid -> scene id
        self._wake: asyncio.Event | None = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="detect")

    # -- life cycle --------------------------------------------------------
    async def run(self) -> None:
        cfg = self.cfg
        self._wake = asyncio.Event()
        log.info("detector starting: %g m voxels, hit_threshold %d, floor %d layer(s), backend %s/%s",
                 cfg.voxel_size, cfg.hit_threshold, cfg.floor_voxels, self.xp.name, self.xp.device)
        log.info("hub %s | outputs: %s", cfg.hub.url, ", ".join(
            o["type"] + (f" -> {o['url']}" if o.get("url") else "") for o in cfg.outputs) or "none")
        if not isinstance(cfg.motion.threshold, str) and cfg.motion.threshold > 6:
            log.warning("motion.threshold is %g grey levels: that looks like a config file from the first "
                        "version (15). It is now the C++'s 'did this pixel change at all' threshold and "
                        "should be about 2.", cfg.motion.threshold)
        if cfg.hit_threshold < 2:
            log.warning("hit_threshold is 1: every single ray will count as a detection")
        for sink in self.outputs:
            await sink.start()
        helpers = [asyncio.create_task(self.hub.run(), name="hub"),
                   asyncio.create_task(self._report(), name="stats")]
        try:
            await self._loop()
        finally:
            for task in helpers:
                task.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            for sink in self.outputs:
                await sink.stop()
            self._pool.shutdown(wait=False, cancel_futures=True)

    async def _loop(self) -> None:
        """Take the newest ready set of frames, detect, publish. Repeat."""
        loop = asyncio.get_running_loop()
        debug = self.cfg.debug.enabled
        while True:
            self._wake.clear()
            worked, patience = False, None
            for pipeline in list(self.pipelines.values()):
                frames = pipeline.sync.next_set(self.hub.now())
                if frames is None:
                    hint = pipeline.sync.wait_hint(self.hub.now())
                    if hint is not None:
                        patience = hint if patience is None else min(patience, hint)
                    continue
                try:
                    result = await loop.run_in_executor(self._pool, pipeline.tick, frames, debug)
                except Exception:
                    log.exception("tick failed for scene %s; carrying on", pipeline.scene_id)
                    continue
                result.latency_s = self.hub.now() - result.ts
                pipeline.account(result)
                for sink in self.outputs:
                    sink.publish(result)
                worked = True
            if not worked:
                # sleep until a frame arrives, or until a waiting set runs out of patience
                timeout = 0.5 if patience is None else max(patience, 0.002)
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout)
                except asyncio.TimeoutError:
                    pass

    # -- from the hub ------------------------------------------------------
    def _on_state(self, scenes: list[dict], cameras: list[dict]) -> None:
        """The hub's full picture (reply to `list`): rebuild ours to match."""
        cfg = self.cfg
        wanted_scenes, wanted_cameras = cfg.hub.scenes, cfg.hub.cameras
        current: dict[str, ScenePipeline] = {}
        for scene in scenes:
            scene_id = str(scene.get("scene_id"))
            if wanted_scenes != "*" and scene_id not in wanted_scenes \
                    and scene.get("name") not in wanted_scenes:
                continue
            mine = [c for c in cameras if str(c.get("scene_id")) == scene_id
                    and (wanted_cameras == "*" or c.get("uid") in wanted_cameras
                         or c.get("camera_id") in wanted_cameras)]
            pipeline = self.pipelines.get(scene_id)
            if pipeline is None:
                pipeline = ScenePipeline(cfg, self.xp, scene)
                log.info("scene %s (%s): %d camera(s)", scene_id, pipeline.name, len(mine))
            pipeline.configure(scene, mine)
            if len(pipeline.camera_ids) < cfg.hit_threshold:
                log.warning("scene %s has %d camera(s) but hit_threshold is %d: nothing can be "
                            "detected there", scene_id, len(pipeline.camera_ids), cfg.hit_threshold)
            current[scene_id] = pipeline
        for scene_id in set(self.pipelines) - set(current):
            log.info("scene %s is gone", scene_id)
        self.pipelines = current
        self._scene_of = {uid: sid for sid, p in current.items() for uid in p.camera_ids}

    def _on_frame(self, header: FrameHeader, jpeg: bytes) -> None:
        pipeline = self.pipelines.get(self._scene_of.get(header.camera_id, ""))
        if pipeline is None:
            self.frames_ignored += 1
            return
        pipeline.sync.push(Frame(header.camera_id, float(header.ts), jpeg, int(header.seq)),
                           self.hub.now())
        self._wake.set()

    def _on_disconnect(self) -> None:
        for pipeline in self.pipelines.values():
            pipeline.sync.clear()

    # -- telling people how it is going -------------------------------------
    def status(self) -> dict:
        return {
            "uptime_s": round(time.time() - self.started, 1),
            "backend": f"{self.xp.name}/{self.xp.device}",
            "hub": {"url": self.cfg.hub.url, "connected": self.hub.connected,
                    "frames": self.hub.frames,
                    "clock_offset_ms": round(self.hub.clock_offset * 1e3, 1)},
            "scenes": [p.status() for p in self.pipelines.values()],
            "outputs": [sink.describe() for sink in self.outputs],
        }

    async def _report(self) -> None:
        every = self.cfg.log.stats_every_s
        if every <= 0:
            return
        while True:
            await asyncio.sleep(every)
            for p in self.pipelines.values():
                ticks0, busy0, t0 = p._reported
                now = time.monotonic()
                ticks, busy = p.ticks - ticks0, p.busy_ms - busy0
                p._reported = (p.ticks, p.busy_ms, now)
                if ticks == 0:
                    log.warning("scene %s: no ticks in the last %.0f s (%s)", p.scene_id,
                                now - t0, p.sync.why_waiting())
                else:
                    lone = 100.0 * p.rays_lone / p.rays_cast if p.rays_cast else 0.0
                    log.info("scene %s: %.1f ticks/s, %.1f ms/tick, latency %.0f ms, "
                             "%d detection(s) so far, %.0f%% of rays lone",
                             p.scene_id, ticks / (now - t0), busy / ticks, p.latency_ms,
                             p.found, lone)
                for uid, s in p.sync.stats.items():
                    log.info("  %-14s used %d, dropped %d (stale %d, skipped %d, unmatched %d, "
                             "overflow %d), lag %.0f ms", uid, s.used, s.dropped(), s.stale,
                             s.skipped, s.unmatched, s.overflow, s.lag_s * 1e3)
                for uid, seen in p.last_rays.items():
                    log.info("  %-14s noise %.1f grey levels, a pixel must change by %.1f%s", uid, seen.noise,
                             seen.threshold, f"  [{seen.note}]" if seen.note else "")
                hint = p.take_hint()
                if hint:
                    log.warning("scene %s: nothing detected in the last %.0f s: %s", p.scene_id, now - t0, hint)
            status = self.status()
            for sink in self.outputs:
                sink.publish({"status": status})
