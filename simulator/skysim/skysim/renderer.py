"""Render engine.

Threads
  render       owns every VTK object (an OpenGL context belongs to the thread
               that created it): camera frames, overview frames, flight model
  post-<cam>   one per camera so frames stay in order: sub-pixel objects, blur,
               noise, encoding.  OpenCV releases the GIL, so cameras run in
               parallel on a multi-core machine
  asyncio      websockets + http; finished frames are handed over with
               loop.call_soon_threadsafe

Timing
  Every frame has an exact capture instant T (epoch seconds) and the scene is
  computed AT T (object positions interpolated to T), so image content and the
  frame header "ts" agree exactly (plus the clock offset / jitter you may
  configure on purpose).  With cameras.synchronized all cameras capture on the
  same grid k / fps, like hardware-triggered cameras.  If the machine cannot
  keep up, frames are dropped - never stamped late.
"""
from __future__ import annotations

import collections
import json
import logging
import math
import queue
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .camera_model import PinholeCamera, orientation_from_az_el
from .geodesy import bearing_elevation_to_vector
from .objects import FlightModel, build_zone, make_specs
from .postproc import (NoiseBanks, Splat, apply_sensor, draw_splat, encode, hex_bgr, jpeg,
                       make_preview, splat_radius)

log = logging.getLogger("skysim.render")

_LEN = struct.Struct(">I")
TRAIL_SECONDS = 45.0
TRAIL_SAMPLES = 90
SPLAT_SHADE = 0.8        # average lit brightness of a small object vs its base colour


def pack_frame(header: dict, payload: bytes) -> bytes:
    """Byte-for-byte the framing of pi_camera_node.pack_frame."""
    header["payload_bytes"] = len(payload)
    header["frame_bytes"] = len(payload)
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    return _LEN.pack(len(raw)) + raw + payload


def put_drop_oldest(q, item) -> None:
    """Same policy as pi_camera_node: a slow client gets the newest frames."""
    if q.full():
        try:
            q.get_nowait()
        except Exception:
            pass
    try:
        q.put_nowait(item)
    except Exception:
        pass


def _resolve(fut, value) -> None:
    if not fut.done():
        fut.set_result(value)


class RateMeter:
    def __init__(self, n: int = 30):
        self.times = collections.deque(maxlen=n)

    def tick(self, t: float) -> None:
        self.times.append(t)

    def rate(self, now: float) -> float:
        if len(self.times) < 2 or now - self.times[-1] > 3.0:
            return 0.0
        span = self.times[-1] - self.times[0]
        return (len(self.times) - 1) / span if span > 0 else 0.0


# --------------------------------------------------------------------------- #
class CameraRuntime:
    """Live state of one simulated camera, shared by the render thread and asyncio."""

    def __init__(self, sim, index: int, rng):
        s = sim.settings
        self.sim = sim
        self.index = index
        self.fps = float(s["fps"])
        self.quality = int(s["jpeg_quality"])
        self.fmt = str(s["format"])
        self.hub_can_override = bool(s["hub_can_override"])
        self.always_capture = bool(s["always_capture"])
        self.clock_offset = float(s["clock_offset_ms"] or 0.0) / 1000.0
        self.ts_jitter = float(s["timestamp_jitter_ms"] or 0.0) / 1000.0
        self.phase = 0.0 if s["synchronized"] else float(rng.uniform())
        # asyncio side registries
        self.hub_queues: set = set()
        self.full_queues: set = set()
        self.preview_queues: set = set()
        self.snapshot_waiters: list = []
        self.oneshot = False
        self.last_jpeg: bytes | None = None
        self.last_preview: bytes | None = None
        # render side
        self.cur_rate = 0.0
        self.next_due: float | None = None
        self.pending = 0
        self.seq = 0
        self.frames = 0
        self.errors = 0
        self.dropped = 0
        self.render_ms = 0.0
        self.meter = RateMeter()
        self.last_truth: list = []
        self.executor = ThreadPoolExecutor(1, thread_name_prefix=f"post-{sim.camera_id}")

    # clock of the simulated device (what time_sync / ts use)
    def device_time(self) -> float:
        return time.time() + self.clock_offset

    def rate(self, preview_fps: float) -> float:
        if self.hub_queues or self.full_queues or self.always_capture:
            return self.fps
        if self.preview_queues:
            return min(self.fps, preview_fps)
        return 0.0

    def grid_next(self, now: float, period: float) -> float:
        off = self.phase * period
        return off + math.ceil((now - off) / period) * period

    # called on the asyncio loop
    def deliver(self, msg, full, preview) -> None:
        if msg is not None:
            for q in list(self.hub_queues):
                put_drop_oldest(q, msg)
        if full is not None:
            self.last_jpeg = full
            for q in list(self.full_queues):
                put_drop_oldest(q, full)
            waiters, self.snapshot_waiters = self.snapshot_waiters, []
            for fut in waiters:
                _resolve(fut, full)
        if preview is not None:
            self.last_preview = preview
            for q in list(self.preview_queues):
                put_drop_oldest(q, preview)

    def status(self, now: float) -> dict:
        mode = "hub" if (self.hub_queues or self.always_capture) else \
            ("viewer" if (self.full_queues or self.preview_queues) else "idle")
        return {"id": self.sim.camera_id, "port": self.sim.port, "url": self.sim.url,
                "color": self.sim.color, "hub_clients": len(self.hub_queues),
                "viewers": len(self.full_queues) + len(self.preview_queues), "mode": mode,
                "fps": self.fps, "quality": self.quality, "format": self.fmt,
                "rate": self.cur_rate, "fps_actual": round(self.meter.rate(now), 2),
                "frames": self.frames, "dropped": self.dropped, "errors": self.errors,
                "render_ms": round(self.render_ms, 1)}


class OverviewRuntime:
    def __init__(self, cfg):
        v = cfg["viewer"]
        self.fps = float(v["fps"])
        self.width, self.height = int(v["width"]), int(v["height"])
        self.clients: set = set()
        self.next_due: float | None = None
        self.pending = 0
        self.seq = 0
        self.meter = RateMeter()
        self.executor = ThreadPoolExecutor(1, thread_name_prefix="post-overview")

    def deliver(self, msg) -> None:
        for q in list(self.clients):
            put_drop_oldest(q, msg)


class TruthLog:
    def __init__(self, path: str):
        self.f = open(path, "a", encoding="utf-8", buffering=1)
        self.lock = threading.Lock()
        log.info("ground-truth log: %s", path)

    def write(self, rec: dict) -> None:
        line = json.dumps(rec, separators=(",", ":"))
        with self.lock:
            self.f.write(line + "\n")


def default_view(scene) -> dict:
    c = scene.roi_center
    return {"mode": "orbit", "target": [float(c[0]), float(c[1]), 900.0],
            "dist": float(1.75 * scene.roi_size), "az": 25.0, "el": 27.0, "fov": 42.0,
            "camera": None, "object": None,
            "frustums": True, "trails": True, "sight": True, "labels": True}


def _vtk_matrix(M: np.ndarray):
    import vtk
    m = vtk.vtkMatrix4x4()
    m.DeepCopy(np.asarray(M, dtype=float).ravel().tolist())
    return m


def _make_texture(img: np.ndarray):
    import pyvista as pv
    tex = pv.Texture(img)
    tex.SetInterpolate(True)
    tex.SetMipmap(True)
    tex.SetRepeat(False)
    tex.SetEdgeClamp(True)
    if hasattr(tex, "SetMaximumAnisotropicFiltering"):
        tex.SetMaximumAnisotropicFiltering(8.0)
    return tex


# --------------------------------------------------------------------------- #
class WorldAssets:
    """CPU-side geometry and textures, built once and shared by every rig."""

    def __init__(self, scene, cfg):
        from .textures import ground_texture, sky_texture
        from .world import build_landmarks, frustum_meshes, make_ground, make_sky_dome
        import pyvista as pv

        t = time.perf_counter()
        w = cfg["world"]
        rng = np.random.default_rng(int(cfg.get("seed") or 0) + 11)
        self.ground_img, self.ground_img_sites, self.half = ground_texture(scene, cfg, rng)
        self.ground_mesh = make_ground(scene.frame, self.half, float(w["ground_altitude_m"]))
        self.sky_img = sky_texture(cfg)
        self.landmarks = build_landmarks(scene, cfg)
        self.domes = {c.uid: make_sky_dome(c.cam.position, scene.frame.basis_at(c.true_lat, c.true_lon))
                      for c in scene.cameras}
        lo, hi = scene.roi_bounds()
        self.roi_box = pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))
        self.frustums = {c.uid: frustum_meshes(c.cam, c.range_m or 4000.0) for c in scene.cameras}
        self.sun = bearing_elevation_to_vector(float(w["sun_azimuth_deg"]), float(w["sun_elevation_deg"]))
        log.info("world built in %.1f s: ground %dx%d px (%.1f m/px), sky %dx%d px, %d landmarks",
                 time.perf_counter() - t, *self.ground_img.shape[1::-1],
                 2 * self.half / self.ground_img.shape[1], *self.sky_img.shape[1::-1], len(self.landmarks))


class Rig:
    """One offscreen plotter.  Only ever touched from the render thread."""

    def __init__(self, width: int, height: int, assets: WorldAssets, dome_uids, overview: bool,
                 scene=None):
        import pyvista as pv
        import vtk
        from .world import rgb01

        self.pv, self.vtk = pv, vtk
        self.W, self.H = int(width), int(height)
        self.overview = overview
        pl = pv.Plotter(off_screen=True, window_size=[self.W, self.H], lighting="none")
        self.pl = pl
        self.rw = pl.render_window
        self.vcam = pl.renderer.GetActiveCamera()
        self._rgb = vtk.vtkUnsignedCharArray()
        self._z = vtk.vtkFloatArray()
        if overview:
            pl.set_background((0.50, 0.62, 0.74), top=(0.16, 0.27, 0.43))
        else:
            pl.set_background((0.0, 0.0, 0.0))

        # camera views: plain ground; overview: ground with the camera sites painted on it
        ground = assets.ground_img_sites if overview else assets.ground_img
        pl.add_mesh(assets.ground_mesh, texture=_make_texture(ground), lighting=False)
        for lm in assets.landmarks:
            kw = dict(ambient=0.35, diffuse=0.75, specular=0.1)
            if lm["rgb"] is not None:
                pl.add_mesh(lm["mesh"], scalars=lm["rgb"], rgb=True, **kw)
            else:
                pl.add_mesh(lm["mesh"], color=rgb01(lm["color"]), **kw)

        self.domes = {}
        if dome_uids:
            sky_tex = _make_texture(assets.sky_img)
            for uid in dome_uids:
                a = pl.add_mesh(assets.domes[uid], texture=sky_tex, lighting=False)
                a.SetVisibility(False)
                self.domes[uid] = a

        sun = pv.Light(position=tuple(assets.sun * 1.0e6), focal_point=(0, 0, 0), intensity=1.0,
                       light_type="scene light")
        sun.positional = False
        fill = pv.Light(position=tuple(np.array([-assets.sun[0], -assets.sun[1], 0.4]) * 1.0e6),
                        focal_point=(0, 0, 0), intensity=0.3, light_type="scene light")
        fill.positional = False
        pl.add_light(sun)
        pl.add_light(fill)

        self.objects: list = []
        self.frustum_actors = {}
        if overview:
            pl.add_mesh(assets.roi_box, style="wireframe", color=rgb01(scene.colour), line_width=2,
                        opacity=0.85, lighting=False)
            for c in scene.cameras:
                surf, edges = assets.frustums[c.uid]
                col = rgb01(c.color)
                sa = pl.add_mesh(surf, color=col, opacity=0.07, lighting=False)
                ea = pl.add_mesh(edges, color=col, line_width=2, opacity=0.9, lighting=False)
                self.frustum_actors[c.uid] = (sa, ea)
            cpos = np.array([c.cam.position for c in scene.cameras])
            cpts = pv.PolyData(cpos)
            cpts.point_data["rgb"] = np.array([[int(255 * v) for v in rgb01(c.color)] for c in scene.cameras],
                                              dtype=np.uint8)
            pl.add_mesh(cpts, scalars="rgb", rgb=True, render_points_as_spheres=True, point_size=16,
                        lighting=False)
            self.cam_positions = cpos
            self.cam_colors = [c.color for c in scene.cameras]
        self.obj_points = self.obj_points_actor = None
        self.trails: list = []
        self.sight = self.sight_actor = None

    # ---------------------------------------------------------------- #
    def set_objects(self, specs) -> None:
        from .world import make_object_mesh, rgb01

        pv, pl = self.pv, self.pl
        for a in self.objects:
            pl.remove_actor(a)
        self.objects = []
        for s in specs:
            mesh = make_object_mesh(s.shape, s.size_m)
            a = pl.add_mesh(mesh, color=rgb01(s.color if self.overview else s.paint),
                            ambient=0.35, diffuse=0.75, specular=0.15,
                            smooth_shading=(s.shape == "sphere"))
            a.SetVisibility(False)
            self.objects.append(a)
        if not self.overview:
            return
        for extra in [self.obj_points_actor, self.sight_actor] + [t[1] for t in self.trails]:
            if extra is not None:
                pl.remove_actor(extra)
        self.obj_points = self.obj_points_actor = self.sight = self.sight_actor = None
        self.trails = []
        n = len(specs)
        if n == 0:
            return
        cols = np.array([[int(255 * v) for v in rgb01(s.color)] for s in specs], dtype=np.uint8)
        self.obj_points = pv.PolyData(np.zeros((n, 3)))
        self.obj_points.point_data["rgb"] = cols
        self.obj_points_actor = pl.add_mesh(self.obj_points, scalars="rgb", rgb=True,
                                            render_points_as_spheres=True, point_size=11, lighting=False)
        S = TRAIL_SAMPLES
        for s in specs:
            poly = pv.PolyData(np.zeros((S, 3)), lines=np.concatenate([[S], np.arange(S)]))
            a = pl.add_mesh(poly, color=rgb01(s.color), line_width=2, opacity=0.9, lighting=False)
            self.trails.append((poly, a))
        ncam = len(self.cam_positions)
        P = ncam * n
        lines = np.column_stack([np.full(P, 2), np.arange(0, 2 * P, 2), np.arange(1, 2 * P, 2)]).ravel()
        self.sight = pv.PolyData(np.zeros((2 * P, 3)), lines=lines)
        self.sight.cell_data["rgb"] = np.repeat(
            np.array([[int(255 * v) for v in rgb01(c)] for c in self.cam_colors], dtype=np.uint8), n, axis=0)
        self.sight_actor = pl.add_mesh(self.sight, scalars="rgb", rgb=True, line_width=1.5, opacity=0.7,
                                       lighting=False)

    def set_camera(self, position, forward, up, vfov_deg, near, far) -> None:
        c = self.vcam
        p = np.asarray(position, dtype=float)
        c.SetPosition(*p)
        c.SetFocalPoint(*(p + np.asarray(forward, dtype=float) * 1000.0))
        c.SetViewUp(*np.asarray(up, dtype=float))
        c.SetViewAngle(float(vfov_deg))
        c.SetClippingRange(float(near), float(far))

    def show_dome(self, uid) -> None:
        for k, a in self.domes.items():
            a.SetVisibility(k == uid)

    def render_bgr(self) -> np.ndarray:
        from vtk.util.numpy_support import vtk_to_numpy
        self.rw.Render()
        self.rw.GetPixelData(0, 0, self.W - 1, self.H - 1, 0, self._rgb, 0)
        a = vtk_to_numpy(self._rgb).reshape(self.H, self.W, 3)
        return cv2.cvtColor(cv2.flip(a, 0), cv2.COLOR_RGB2BGR)

    def depth_window(self, xa, ya, xb, yb, near, far) -> np.ndarray:
        """Eye-space depth (m along the optical axis) of image pixels [ya:yb, xa:xb]."""
        from vtk.util.numpy_support import vtk_to_numpy
        self.rw.GetZbufferData(int(xa), int(self.H - yb), int(xb - 1), int(self.H - 1 - ya), self._z)
        d = vtk_to_numpy(self._z).astype(np.float64).reshape(yb - ya, xb - xa)[::-1]
        zn = 2.0 * d - 1.0
        return 2.0 * near * far / ((far + near) - zn * (far - near))


# --------------------------------------------------------------------------- #
class Engine:
    def __init__(self, cfg: dict, scene, loop):
        self.cfg = cfg
        self.scene = scene
        self.loop = loop
        self.seed = int(cfg.get("seed") or 0)
        rng = np.random.default_rng(self.seed + 5)
        self.cams = [CameraRuntime(c, i, rng) for i, c in enumerate(scene.cameras)]
        self.by_id = {rt.sim.camera_id: rt for rt in self.cams}
        self.ov_rt = OverviewRuntime(cfg)
        self.image_cfg = dict(cfg["image"])
        self.preview_width = int(cfg["viewer"]["preview_width"])
        self.preview_fps = float(cfg["viewer"]["preview_fps"])
        self.view = default_view(scene)
        self.commands: queue.Queue = queue.Queue()
        self.banks = NoiseBanks(self.seed + 17)
        self.jrng = np.random.default_rng(self.seed + 23)
        self.truth_log = TruthLog(cfg["truth"]["log_file"]) if cfg["truth"].get("log_file") else None
        self.t0 = time.time()
        self.snapshot = None
        self.specs: list = []
        self.zone = None
        self.flight = None
        self.respawns = 0
        self._plock = threading.Lock()
        self._stop = threading.Event()
        self.ready = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, name="render", daemon=True)

    # ============ called from asyncio ============================== #
    def start_and_wait(self) -> None:
        self.thread.start()
        self.ready.wait()
        if self.error:
            raise RuntimeError(f"renderer failed to start: {self.error}") from self.error

    def stop(self) -> None:
        self._stop.set()
        self.commands.put(("stop", {}))

    def command(self, name: str, **kw) -> None:
        self.commands.put((name, kw))

    def camera_snapshot(self, rt):
        fut = self.loop.create_future()
        rt.snapshot_waiters.append(fut)
        rt.oneshot = True
        return fut

    def overview_snapshot(self, view: dict | None = None):
        fut = self.loop.create_future()
        v = dict(self.view)
        v.update(view or {})
        self.command("ov_snapshot", view=v, fut=fut)
        return fut

    def update_image_cfg(self, image_cfg: dict) -> None:
        self.image_cfg = dict(image_cfg)          # atomic swap, read by the workers

    def scene_message(self) -> dict:
        sc = self.scene
        lo, hi = sc.roi_bounds()
        specs = self.specs
        return {
            "type": "scene", "name": sc.name, "scene_id": sc.scene_id, "colour": sc.colour,
            "origin": [sc.frame.lat0, sc.frame.lon0, sc.frame.h0],
            "roi": {"center": sc.roi_center.tolist(), "size": sc.roi_size, "lo": lo.tolist(), "hi": hi.tolist()},
            "cameras": [c.truth_dict() for c in sc.cameras],
            "objects": [{"id": s.oid, "shape": s.shape, "size_m": s.size_m, "speed_mps": s.speed,
                         "color": s.color, "trajectory": s.trajectory} for s in specs],
            "zone": None if self.zone is None else {"lo": self.zone.lo.tolist(), "hi": self.zone.hi.tolist(),
                                                    "description": self.zone.description},
            "landmarks": getattr(self, "landmark_info", []),
            "image": self.image_cfg,
            "viewer": {"width": self.ov_rt.width, "height": self.ov_rt.height, "fps": self.ov_rt.fps},
            "view": self.view,
        }

    def state_message(self) -> dict:
        now = time.time()
        cams = [rt.status(now) for rt in self.cams]
        snap = self.snapshot
        out = {"type": "state", "now": now, "t": None, "epoch": None, "objects": [], "cameras": cams,
               "overview_fps": round(self.ov_rt.meter.rate(now), 2)}
        if snap is None:
            return out
        T, t, pos, vel, specs = snap
        out["t"], out["epoch"] = round(t, 3), T
        if not len(specs):
            return out
        lat, lon, h = self.scene.frame.enu_to_geodetic(pos)
        seen = [[] for _ in specs]
        for rt in self.cams:
            c = rt.sim.cam
            u, v, z = c.project(pos)
            ok = c.in_image(u, v, z)
            rng_m = np.linalg.norm(pos - c.position, axis=1)
            for i in np.nonzero(ok)[0]:
                seen[i].append({"cam": rt.sim.camera_id, "color": rt.sim.color, "u": round(float(u[i]), 2),
                                "v": round(float(v[i]), 2), "range_m": round(float(rng_m[i]), 1),
                                "px": round(float(c.f * specs[i].size_m / z[i]), 2)})
        for i, s in enumerate(specs):
            vx, vy, vz = (float(x) for x in vel[i])
            out["objects"].append({
                "id": s.oid, "color": s.color, "shape": s.shape, "size_m": round(s.size_m, 2),
                "speed_mps": round(math.sqrt(vx * vx + vy * vy + vz * vz), 2),
                "enu": [round(float(x), 2) for x in pos[i]],
                "lla": [round(float(lat[i]), 8), round(float(lon[i]), 8), round(float(h[i]), 2)],
                "heading_deg": round(math.degrees(math.atan2(vx, vy)) % 360.0, 1),
                "climb_deg": round(math.degrees(math.atan2(vz, math.hypot(vx, vy))), 1),
                "seen_by": seen[i]})
        return out

    # ============ render thread ===================================== #
    def _run(self) -> None:
        try:
            self._setup()
        except BaseException as exc:          # report to the starter, then die
            self.error = exc
            log.exception("renderer setup failed")
            self.ready.set()
            return
        self.ready.set()
        try:
            self._loop()
        except Exception:
            log.exception("render loop crashed")
        finally:
            for rig in list(self.cam_rigs.values()) + [self.ov]:
                try:
                    rig.pl.close()
                except Exception:
                    pass

    def _setup(self) -> None:
        import pyvista as pv
        pv.OFF_SCREEN = True
        pv.global_theme.multi_samples = 0     # MSAA off: 9x faster; the lens blur does the smoothing
        pv.global_theme.smooth_shading = False
        pv.global_theme.allow_empty_mesh = True
        self.assets = WorldAssets(self.scene, self.cfg)
        self.landmark_info = [{"name": lm["name"], "enu": [float(x) for x in lm["position"]],
                               "color": lm["color"]} for lm in self.assets.landmarks]
        by_res: dict = {}
        for c in self.scene.cameras:
            by_res.setdefault((c.width, c.height), []).append(c.uid)
        self.cam_rigs = {res: Rig(res[0], res[1], self.assets, uids, overview=False)
                         for res, uids in by_res.items()}
        self.ov = Rig(self.ov_rt.width, self.ov_rt.height, self.assets,
                      [c.uid for c in self.scene.cameras], overview=True, scene=self.scene)
        self._spawn(self.cfg["objects"])
        # warm up every rig once (first render compiles shaders, uploads textures)
        t = time.perf_counter()
        for rig in list(self.cam_rigs.values()) + [self.ov]:
            rig.render_bgr()
        log.info("renderer ready (first render %.2f s)", time.perf_counter() - t)

    def _spawn(self, objects_cfg: dict) -> None:
        cfg = dict(self.cfg)
        cfg["objects"] = objects_cfg
        rng = np.random.default_rng(self.seed + 7777 * self.respawns)
        self.respawns += 1
        specs = make_specs(cfg, rng)
        self.zone = build_zone(cfg, self.scene)
        now_t = time.time() - self.t0
        self.flight = FlightModel(specs, self.zone, rng, t_start=now_t)
        self.specs = specs
        for rig in list(self.cam_rigs.values()) + [self.ov]:
            rig.set_objects(specs)
        log.info("%d object(s): %s", len(specs), ", ".join(
            f"{s.oid} {s.shape} {s.size_m:.1f} m {s.speed:.1f} m/s {s.trajectory}" for s in specs) or "none")
        self._publish(time.time())

    def _publish(self, T: float, pos=None, vel=None) -> None:
        t = T - self.t0
        if pos is None:
            pos, vel = self.flight.state_at(t)
        self.snapshot = (T, t, np.array(pos, dtype=float), np.array(vel, dtype=float), list(self.specs))

    def _drain_commands(self) -> None:
        while True:
            try:
                name, kw = self.commands.get_nowait()
            except queue.Empty:
                return
            try:
                if name == "stop":
                    self._stop.set()
                elif name == "view":
                    self.view = _clean_view(self.view, kw["view"], self)
                elif name == "respawn":
                    self._spawn(kw.get("objects_cfg") or self.cfg["objects"])
                elif name == "reload_objects":
                    self.cfg = dict(self.cfg)
                    self.cfg["objects"] = kw["objects_cfg"]
                    self._spawn(kw["objects_cfg"])
                elif name == "ov_snapshot":
                    self._render_overview(time.time(), _clean_view(self.view, kw["view"], self), kw["fut"])
            except Exception:
                log.exception("command %s failed", name)

    def _loop(self) -> None:
        last_pub = 0.0
        while not self._stop.is_set():
            self._drain_commands()
            if self._stop.is_set():
                break
            now = time.time()
            best = None
            for rt in self.cams:
                rate = rt.rate(self.preview_fps)
                if rate <= 0:
                    rt.cur_rate, rt.next_due = 0.0, None
                    if rt.oneshot:
                        cand = (now, 0, rt.index, "cam")
                        best = cand if best is None or cand < best else best
                    continue
                if rt.next_due is None or rt.cur_rate != rate:
                    rt.cur_rate = rate
                    rt.next_due = rt.grid_next(now, 1.0 / rate)
                cand = (rt.next_due, 1, rt.index, "cam")
                best = cand if best is None or cand < best else best
            ov = self.ov_rt
            if ov.clients:
                period = 1.0 / ov.fps
                if ov.next_due is None:
                    ov.next_due = math.ceil(now / period) * period
                cand = (ov.next_due, 2, -1, "ov")
                best = cand if best is None or cand < best else best
            else:
                ov.next_due = None

            if best is None or best[0] > now + 0.0005:
                if now - last_pub > 0.25:      # keep the flight model current while idle
                    self._publish(now)
                    last_pub = now
                wait = 0.02 if best is None else min(0.02, best[0] - now)
                self._stop.wait(max(0.0005, wait))
                continue

            due, _, idx, kind = best
            try:
                if kind == "cam":
                    self._camera_job(self.cams[idx], due, now)
                else:
                    self._overview_job(due, now)
            except Exception:
                log.exception("%s render failed", kind)
                if kind == "cam":
                    self.cams[idx].errors += 1
                    self.cams[idx].next_due = None
                    time.sleep(0.2)

    def _camera_job(self, rt: CameraRuntime, due: float, now: float) -> None:
        if rt.cur_rate > 0:
            period = 1.0 / rt.cur_rate
            if now - due > period:                 # late: jump to the latest grid instant
                skip = int((now - due) // period)
                rt.dropped += skip
                due += skip * period
            rt.next_due = due + period
            with self._plock:
                busy = rt.pending >= 2
            if busy:                                # post-processing backlog: drop
                rt.dropped += 1
                return
        else:
            due = now                               # one-shot snapshot of an idle camera
        rt.oneshot = False
        self._render_camera(rt, due)

    def _overview_job(self, due: float, now: float) -> None:
        ov = self.ov_rt
        period = 1.0 / ov.fps
        if now - due > period:
            due += int((now - due) // period) * period
        ov.next_due = due + period
        with self._plock:
            busy = ov.pending >= 2
        if busy:
            return
        self._render_overview(due, self.view, None)

    # ---------------------------------------------------------------- #
    def _render_camera(self, rt: CameraRuntime, T: float) -> None:
        from .world import AREA_FACTOR, FAR_CLIP, NEAR_CLIP, object_matrix

        tp = time.perf_counter()
        sim, cam = rt.sim, rt.sim.cam
        t = T - self.t0
        pos, vel = self.flight.state_at(t)
        rig = self.cam_rigs[(cam.width, cam.height)]
        rig.set_camera(cam.position, cam.forward, cam.up, cam.vfov_deg, NEAR_CLIP, FAR_CLIP)
        rig.show_dome(sim.uid)
        W, H = cam.width, cam.height
        min_px = float(self.image_cfg.get("min_mesh_px") or 0.0)
        specs = self.specs
        truth, splats, meshes = [], [], []
        if specs:
            u, v, z = cam.project(pos)
        for i, s in enumerate(specs):
            actor = rig.objects[i]
            ui, vi, zi = float(u[i]), float(v[i]), float(z[i])
            diam = cam.f * s.size_m / zi if zi > 0 else 0.0
            rec = {"id": s.oid, "color": s.color, "u": round(ui, 3), "v": round(vi, 3),
                   "depth": round(zi, 2), "diameter_px": round(diam, 3),
                   "in_image": bool(zi > 0 and 0 <= ui < W and 0 <= vi < H),
                   "drawn": "none", "occluded": False}
            if zi > NEAR_CLIP and diam >= min_px:
                actor.SetUserMatrix(_vtk_matrix(object_matrix(s.shape, pos[i], vel[i])))
                actor.SetVisibility(True)
                rec["drawn"] = "mesh"
                meshes.append((i, ui, vi, zi, s.size_m))
            else:
                actor.SetVisibility(False)
                R = splat_radius(diam)
                if zi > NEAR_CLIP and -R <= ui <= W + R and -R <= vi <= H + R:
                    area = AREA_FACTOR.get(s.shape, 0.5) * math.pi * diam * diam / 4.0
                    col = tuple(c * SPLAT_SHADE for c in hex_bgr(s.paint))
                    splats.append((i, Splat(s.oid, ui, vi, zi, diam, area, col)))
                    rec["drawn"] = "splat"
            truth.append(rec)

        img = rig.render_bgr()

        # occlusion from the depth buffer (landmarks, ground, other objects)
        for i, sp in splats:
            R = splat_radius(sp.diameter_px)
            cx, cy = int(math.floor(sp.u)), int(math.floor(sp.v))
            xa, xb = max(0, cx - R), min(W, cx + R + 1)
            ya, yb = max(0, cy - R), min(H, cy + R + 1)
            if xa >= xb or ya >= yb:
                continue
            zwin = rig.depth_window(xa, ya, xb, yb, NEAR_CLIP, FAR_CLIP)
            sp.visible = (zwin >= sp.depth - max(3.0, 0.01 * sp.depth)).astype(np.float32)
            sp.x0, sp.y0 = xa, ya
            if xa <= cx < xb and ya <= cy < yb:
                truth[i]["occluded"] = bool(sp.visible[cy - ya, cx - xa] < 0.5)
        for i, ui, vi, zi, size in meshes:
            cx, cy = int(math.floor(ui)), int(math.floor(vi))
            if 0 <= cx < W and 0 <= cy < H:
                zc = float(rig.depth_window(cx, cy, cx + 1, cy + 1, NEAR_CLIP, FAR_CLIP)[0, 0])
                truth[i]["occluded"] = bool(zc < zi - size - max(3.0, 0.01 * zi))
        rt.render_ms = (time.perf_counter() - tp) * 1000.0

        rt.seq += 1
        rt.frames += 1
        rt.meter.tick(T)
        rt.last_truth = truth
        period = 1.0 / rt.fps if rt.fps else 0.0
        ts = T + rt.clock_offset
        if rt.ts_jitter:
            ts += rt.ts_jitter * float(self.jrng.normal())
        header = {"camera_id": sim.camera_id, "seq": rt.seq, "ts": ts, "ts_source": "sensor",
                  "ts_error": period / 2 if period else None, "media_pts": None,
                  "width": W, "height": H, "channels": 3, "format": rt.fmt,
                  "extra": {"clock": "sim", "node": sim.camera_id, "backend": "skysim"}}
        flags = {"hub": bool(rt.hub_queues) or rt.always_capture,
                 "full": bool(rt.full_queues) or bool(rt.snapshot_waiters),
                 "preview": bool(rt.preview_queues)}
        self._publish(T, pos, vel)
        with self._plock:
            rt.pending += 1
        rt.executor.submit(self._post_camera, rt, img, [sp for _, sp in splats], truth, header, flags, T, t,
                           pos.copy())

    def _post_camera(self, rt, img, splats, truth, header, flags, T, t, pos) -> None:
        try:
            for sp in splats:
                draw_splat(img, sp)
            rng = np.random.default_rng((self.seed * 1000003 + rt.index * 7919 + header["seq"]) & 0xFFFFFFFF)
            img = apply_sensor(img, self.image_cfg, self.banks, rng)
            msg = full = prev = None
            if flags["hub"]:
                payload = encode(img, rt.fmt, rt.quality)
                if payload is None:
                    raise RuntimeError("encoding failed")
                msg = pack_frame({k: v for k, v in header.items() if v is not None}, payload)
                if flags["full"] and rt.fmt == "jpeg":
                    full = payload
            if flags["full"] and full is None:
                full = jpeg(img, rt.quality)
            if flags["preview"]:
                prev = make_preview(img, self.preview_width, truth)
            try:
                self.loop.call_soon_threadsafe(rt.deliver, msg, full, prev)
            except RuntimeError:
                return                              # loop closed: shutting down
            if self.truth_log is not None and (flags["hub"] or flags["full"]):
                lat, lon, h = self.scene.frame.enu_to_geodetic(pos) if len(pos) else ([], [], [])
                objs = []
                for i, rec in enumerate(truth):
                    o = dict(rec)
                    o["enu"] = [round(float(x), 3) for x in pos[i]]
                    o["lla"] = [float(lat[i]), float(lon[i]), round(float(h[i]), 3)]
                    objs.append(o)
                self.truth_log.write({"camera_id": rt.sim.camera_id, "seq": header["seq"], "ts": header["ts"],
                                      "t_capture": T, "t_sim": round(t, 6), "objects": objs})
        except Exception:
            rt.errors += 1
            log.exception("post-processing failed for %s", rt.sim.camera_id)
        finally:
            with self._plock:
                rt.pending -= 1

    # ---------------------------------------------------------------- #
    def _overview_pose(self, view: dict, pos):
        from .world import FAR_CLIP, NEAR_CLIP
        W, H = self.ov.W, self.ov.H
        if view.get("mode") == "through" and view.get("camera") in self.by_id:
            c = self.by_id[view["camera"]].sim.cam
            f = (H / 2.0) / math.tan(math.radians(c.vfov_deg) / 2.0)
            return PinholeCamera(c.position, c.forward, c.up, c.right, W, H, f), NEAR_CLIP, FAR_CLIP, \
                self.by_id[view["camera"]].sim.uid
        target = np.asarray(view["target"], dtype=float)
        if view.get("mode") == "follow":
            ids = [s.oid for s in self.specs]
            if view.get("object") in ids:
                target = np.asarray(pos[ids.index(view["object"])], dtype=float)
        fwd, up, right = orientation_from_az_el(np.eye(3), float(view["az"]), -float(view["el"]))
        dist = float(view["dist"])
        position = target - fwd * dist
        f = (H / 2.0) / math.tan(math.radians(float(view["fov"])) / 2.0)
        near = max(1.0, dist * 0.002)
        return PinholeCamera(position, fwd, up, right, W, H, f), near, dist * 3.0 + 60000.0, None

    def _render_overview(self, T: float, view: dict, fut) -> None:
        rig = self.ov
        t = T - self.t0
        pos, vel = self.flight.state_at(t)
        cam, near, far, through = self._overview_pose(view, pos)
        rig.set_camera(cam.position, cam.forward, cam.up, cam.vfov_deg, near, far)
        rig.show_dome(through)
        for uid, (sa, ea) in rig.frustum_actors.items():
            vis = bool(view.get("frustums", True)) and uid != through
            sa.SetVisibility(vis)
            ea.SetVisibility(vis)
        from .world import object_matrix
        n = len(self.specs)
        for i, s in enumerate(self.specs):
            rig.objects[i].SetUserMatrix(_vtk_matrix(object_matrix(s.shape, pos[i], vel[i])))
            rig.objects[i].SetVisibility(True)
        if n:
            rig.obj_points.points = pos.copy()
            show_tr = bool(view.get("trails", True))
            if show_tr:
                tr = self.flight.trail(t, TRAIL_SECONDS, TRAIL_SAMPLES)
            for i, (poly, a) in enumerate(rig.trails):
                a.SetVisibility(show_tr)
                if show_tr:
                    poly.points = tr[:, i, :].copy()
            show_s = bool(view.get("sight", True))
            rig.sight_actor.SetVisibility(show_s)
            if show_s:
                seg = np.zeros((2 * len(self.cams) * n, 3))
                k = 0
                for rt in self.cams:
                    c = rt.sim.cam
                    u, v, z = c.project(pos)
                    ok = c.in_image(u, v, z)
                    for i in range(n):
                        seg[k] = c.position
                        seg[k + 1] = pos[i] if ok[i] else c.position
                        k += 2
                rig.sight.points = seg
        img = rig.render_bgr()
        labels = self._labels(cam, pos, view)
        self.ov_rt.seq += 1
        self.ov_rt.meter.tick(T)
        header = {"type": "overview", "seq": self.ov_rt.seq, "t": round(t, 3), "epoch": T,
                  "w": rig.W, "h": rig.H, "labels": labels,
                  "view": {k: view[k] for k in view if k != "target"} | {
                      "target": [round(float(x), 1) for x in view["target"]]}}
        if fut is None:
            self._publish(T, pos, vel)
        with self._plock:
            self.ov_rt.pending += 1
        self.ov_rt.executor.submit(self._post_overview, img, header, fut)

    def _labels(self, cam: PinholeCamera, pos, view) -> list:
        if not view.get("labels", True):
            return []
        pts, meta = [], []
        for i, s in enumerate(self.specs):
            pts.append(pos[i])
            meta.append((s.oid, f"{pos[i][2]:.0f} m", s.color, "object"))
        for rt in self.cams:
            if view.get("mode") == "through" and view.get("camera") == rt.sim.camera_id:
                continue
            pts.append(rt.sim.cam.position)
            meta.append((rt.sim.camera_id, f":{rt.sim.port}", rt.sim.color, "camera"))
        for lm in self.assets.landmarks:
            pts.append(lm["label_pos"])
            meta.append((lm["name"], "", lm["color"], "landmark"))
        if not pts:
            return []
        u, v, z = cam.project(np.asarray(pts, dtype=float))
        ok = cam.in_image(u, v, z)
        return [{"t": m[0], "s": m[1], "c": m[2], "k": m[3], "x": round(float(u[j]), 1),
                 "y": round(float(v[j]), 1)} for j, m in enumerate(meta) if ok[j]]

    def _post_overview(self, img, header, fut) -> None:
        try:
            if fut is not None:
                data = jpeg(burn_labels(img, header["labels"]), 90)
                self.loop.call_soon_threadsafe(_resolve, fut, data)
            else:
                msg = pack_frame(header, jpeg(img, 82))
                self.loop.call_soon_threadsafe(self.ov_rt.deliver, msg)
        except RuntimeError:
            pass
        except Exception:
            log.exception("overview post-processing failed")
        finally:
            with self._plock:
                self.ov_rt.pending -= 1


def _clean_view(old: dict, new: dict, engine) -> dict:
    v = dict(old)
    for key in ("mode", "camera", "object"):
        if key in new:
            v[key] = new[key]
    for key, lo, hi in (("dist", 20.0, 200000.0), ("az", -1e9, 1e9), ("el", -89.9, 89.9), ("fov", 5.0, 100.0)):
        if key in new and new[key] is not None:
            try:
                v[key] = min(hi, max(lo, float(new[key])))
            except (TypeError, ValueError):
                pass
    v["az"] = v["az"] % 360.0
    if "target" in new and new["target"] is not None and len(new["target"]) == 3:
        v["target"] = [float(x) for x in new["target"]]
    for key in ("frustums", "trails", "sight", "labels"):
        if key in new:
            v[key] = bool(new[key])
    if v["mode"] not in ("orbit", "through", "follow"):
        v["mode"] = "orbit"
    return v


def burn_labels(img: np.ndarray, labels: list) -> np.ndarray:
    """Draw the overview labels into the image (for snapshots / screenshots)."""
    from PIL import Image, ImageDraw
    from .textures import font, hex_rgb

    im = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(im)
    f1, f2 = font(15), font(12)
    placed = []
    order = {"object": 0, "camera": 1, "landmark": 2}
    for lb in sorted(labels, key=lambda b: order.get(b["k"], 3)):
        x, y, col = lb["x"], lb["y"], hex_rgb(lb["c"])
        if lb["k"] == "object":
            d.ellipse([x - 10, y - 10, x + 10, y + 10], outline=col, width=2)
        elif lb["k"] == "camera":
            d.rectangle([x - 6, y - 6, x + 6, y + 6], outline=(255, 255, 255), width=2)
        w = d.textlength(lb["t"], font=f1) + (d.textlength(lb["s"], font=f2) + 6 if lb["s"] else 0) + 8
        spot = None
        for dx, dy in ((13, -22), (13, 6), (-13 - w, -22), (-13 - w, 6)):
            r = (x + dx - 5, y + dy, x + dx + w, y + dy + 18)
            if not any(r[0] < p[2] and p[0] < r[2] and r[1] < p[3] and p[1] < r[3] for p in placed):
                spot = (dx, dy, r)
                break
        if spot is None:
            if lb["k"] == "landmark":
                continue
            spot = (13, -22, (x + 8, y - 22, x + 13 + w, y - 4))
        placed.append(spot[2])
        tx, ty = x + spot[0], y + spot[1]
        d.rectangle([tx - 5, ty + 1, tx - 2, ty + 17], fill=col)
        d.text((tx, ty), lb["t"], font=f1, fill=(255, 255, 255), stroke_width=3, stroke_fill=(24, 28, 33))
        if lb["s"]:
            w = d.textlength(lb["t"], font=f1)
            d.text((tx + w + 6, ty + 3), lb["s"], font=f2, fill=(210, 218, 224), stroke_width=3,
                   stroke_fill=(24, 28, 33))
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
