"""Find what flies: where the changes that several cameras have seen pile up.

One call to `Detector.process` is one tick. It is ray_voxel.cpp, made live:

    ray_voxel.cpp (a recording)             here (every tick)
    ------------------------------------    ------------------------------------------
    every changed pixel casts a ray and     each camera adds its changed pixels up in
    adds its change to every voxel on it    an image (motion.py). A voxel's value is the
                                            sum of that image over the voxel's footprint:
                                            the same number, without the 276,000 rays
    the grid goes to disk; a viewer shows   voxels are evaluated along the rays of each
    its brightest voxels                    camera's strongest spots, and kept where at
                                            least `hit_threshold` cameras each stand
                                            `motion.sigma` above their usual level;
                                            touching voxels are one detection

What is added to the C++, and why:

  * A voxel needs several CAMERAS, not just a large sum. One camera's ray is as
    bright along its whole length as at the object (the streaks in a C++ grid);
    a place only exists where another camera's evidence meets it. `hits` is the
    number of cameras that support a voxel, `min_agreement` asks that most of
    the cameras with the voxel in view take part, and each voxel's `value` is
    still the C++ sum.

  * Ghosts are dropped. The ray to one object can pass another camera's ray to
    a different object; two cameras then agree on empty sky. Such a group rests
    only on spots that belong to better-supported groups (`_without_ghosts`).

  * Nothing is stored per voxel. The C++ allocates the full N x N x N grid
    (500 MB at N = 500); here a tick handles the voxels its rays cross.

  * Rays stop at the floor: voxel layers below `floor_voxels` are never
    entered, so traffic, trees and people detect nothing.

  * A group is only reported once it has been found `confirm_ticks` ticks in a
    row.

Rays that reach no voxel another camera supports are "lone rays": something
only that camera saw.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import tolerance
from .camera import Camera, enu_to_gps
from .config import Config
from .coverage import box_coverage
from .motion import MotionDetector
from .raycast import clip_to_box, traverse, voxel_ijk
from .voxel_grid import VoxelGrid

# Clustering walks voxels one by one in Python; past this many the tick is
# flagged `saturated` and only the strongest are kept.
MAX_HOT_VOXELS = 4000
SAME_SPOT_PX = 12.0     # two groups this close in a camera's picture rest on the same spot there

_NEIGHBOURS = [(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)
               if (i, j, k) != (0, 0, 0)]


@dataclass
class CameraRays:
    """What one camera contributed to a tick."""
    uid: str
    cast: int = 0                 # rays that reached the grid
    matched: int = 0              # of those, rays that crossed a voxel above threshold
    note: str = ""                # why there are no rays: first | gap | flood | warming | still | outside
    # Filled only when the debug viewer is on (NumPy, one row per ray):
    dirs: np.ndarray | None = None
    t0: np.ndarray | None = None
    t1: np.ndarray | None = None
    weight: np.ndarray | None = None
    is_matched: np.ndarray | None = None
    noise: float = 0.0            # measured sigma of this camera's difference image, grey levels
    threshold: float = 0.0        # the change a pixel needed this tick, grey levels
    best: float = 0.0             # the strongest spot this tick, in sigmas
    bar: float = 0.0              # how many sigmas a spot needs to cast a ray
    warming: int = 0              # frames this camera still has to watch before it is believed

    @property
    def lone(self) -> int:
        return self.cast - self.matched


@dataclass
class Detection:
    position: list[float]         # [east, north, up] metres in the scene frame
    lnglat: list[float]           # [lng, lat, alt]
    hits: int                     # cameras that agree on its best voxels
    voxels: int                   # voxels in the group
    value: float                  # summed pixel change (the C++ accumulation)
    size_m: list[float]           # extent of the group along east, north, up
    seen: int = 1                 # ticks in a row this object has been found
    cameras: list[str] = field(default_factory=list)   # names of the cameras behind it


@dataclass
class TickResult:
    scene_id: str
    ts: float                     # the instant the frames show (epoch seconds)
    cameras: list[str]            # uids that supplied a frame
    voxels: np.ndarray            # (n, 3) i, j, k of the voxels above threshold
    hits: np.ndarray              # (n,) cameras per voxel
    value: np.ndarray             # (n,) summed pixel change per voxel
    heat_voxels: np.ndarray       # (m, 3) i, j, k
    heat: np.ndarray              # (m,) decayed, accumulated value
    detections: list[Detection]
    rays: dict[str, CameraRays]
    grid: dict                    # Detector.info(): grid, thresholds, tolerance
    saturated: bool = False
    groups: int = 0               # groups of voxels found, before confirm_ticks held some back
    spread_s: float = 0.0         # how far apart in time the frames were
    latency_s: float = 0.0        # filled in by the service at publish time
    timing_ms: dict = field(default_factory=dict)


class Detector:
    """One per scene. Not thread-safe: call it from one thread."""

    def __init__(self, cfg: Config, xp) -> None:
        self.cfg = cfg
        self.xp = xp
        self.scene: dict = {}
        self.grid: VoxelGrid | None = None
        self.cameras: dict[str, Camera] = {}
        self._motion: dict[str, MotionDetector] = {}
        self._frame_size: dict[str, tuple[int, int]] = {}
        self._heat_ids = np.zeros(0, dtype=np.int64)
        self._heat = np.zeros(0)
        self._heat_ts: float | None = None
        self._previous: list = []          # last tick's groups: (position, seen)
        self._previous_ts: float | None = None
        self.hub_descriptor: dict = {}
        self._info: dict | None = None
        self.version = 0

    # -- setup -------------------------------------------------------------
    def configure(self, scene: dict, cameras: list[dict]) -> None:
        """(Re)build the grid and the cameras from the hub's view of a scene."""
        cfg = self.cfg
        descriptor = dict(scene.get("descriptor") or {})
        for key in ("center", "size"):
            if key not in descriptor and key in scene:
                descriptor[key] = scene[key]
        if "coords" not in descriptor:
            if isinstance(scene.get("coords"), dict):          # a scene file, not the hub's list reply
                descriptor["coords"] = scene["coords"]
            elif isinstance(scene.get("origin"), dict):
                o = scene["origin"]
                descriptor["coords"] = {"origin": [o.get("lat", 0.0), o.get("lon", 0.0), o.get("alt", 0.0)]}
        self.hub_descriptor = dict(descriptor)   # the scene as the hub (and the dashboard) know it
        if cfg.grid.center is not None:
            descriptor["center"] = cfg.grid.center
        if cfg.grid.size is not None:
            descriptor["size"] = cfg.grid.size

        grid = VoxelGrid(descriptor, cell_m=cfg.voxel_size)
        old = self.grid
        if old is None or (old.x0, old.y0, old.z0, old.nx, old.ny, old.nz, old.cell) != (
                grid.x0, grid.y0, grid.z0, grid.nx, grid.ny, grid.nz, grid.cell):
            # a different lattice: old heat would land in the wrong cubes
            self._heat_ids, self._heat = np.zeros(0, dtype=np.int64), np.zeros(0)
        self.scene, self.grid = scene, grid
        self.dims = (grid.nx, grid.ny, grid.nz)
        self.lo = (grid.x0, grid.y0, grid.z0)
        self.hi = tuple(self.lo[a] + self.dims[a] * grid.cell for a in range(3))
        # Rays are clipped to this box: the grid with its floor layers cut off.
        self.clip_lo = (grid.x0, grid.y0, grid.z0 + cfg.floor_voxels * grid.cell)

        fresh: dict[str, Camera] = {}
        scene_id = scene.get("scene_id")
        for cam in cameras:
            if cam.get("scene_id") not in (None, scene_id) or cam.get("enabled") is False:
                continue
            camera = Camera.from_hub(cam, scene, cfg.geodesy)
            before = self.cameras.get(camera.uid)
            if before is not None and before.pose_key() != camera.pose_key():
                self._motion.pop(camera.uid, None)   # it moved: its old reference frame is void
            fresh[camera.uid] = camera
        for uid in set(self._motion) - set(fresh):
            del self._motion[uid]
            self._frame_size.pop(uid, None)
        self.cameras = fresh
        self._info = None
        self.version += 1

    # -- one tick ----------------------------------------------------------
    def process(self, images: dict[str, np.ndarray], ts: float, debug: bool = False) -> TickResult:
        """`images` maps camera uid -> grayscale frame, all from (about) time `ts`."""
        xp, cfg = self.xp, self.cfg
        cell, dims = self.grid.cell, self.dims
        started = time.perf_counter()

        # 1) every camera adds this frame's changes to what it has seen lately
        #    (motion.py); its strongest spots become rays
        rays: dict[str, CameraRays] = {}
        cast = []       # (uid, dirs, t0, t1, weight, ray index, voxel id) per camera with rays
        ready = []      # cameras that can be asked what they have seen
        for uid, image in images.items():
            camera = self.cameras.get(uid)
            if camera is None:
                continue
            height, width = image.shape
            motion = self._motion_for(camera, width, height).update(image, ts)
            if motion.note not in ("first", "gap", "flood", "warming"):
                ready.append(uid)
            if motion.count == 0:
                rays[uid] = CameraRays(uid, note=motion.note or "still")
                continue
            dirs = camera.pixel_rays(xp, motion.u, motion.v, width, height)
            t0, t1 = clip_to_box(xp, camera.position, dirs, self.clip_lo, self.hi,
                                 near=cfg.rays.min_range_m, far=self.ray_limit(camera))
            inside = t1 > t0
            count = xp.count_nonzero(inside)
            if count == 0:
                rays[uid] = CameraRays(uid, note="outside")
                continue
            dirs, t0, t1, weight = dirs[inside], t0[inside], t1[inside], motion.weight[inside]
            ray, voxel = traverse(xp, camera.position, dirs, t0, t1, self.lo, cell, dims)
            cast.append((uid, dirs, t0, t1, weight, xp.numpy(ray), xp.numpy(voxel)))
            rays[uid] = CameraRays(uid, cast=count)
        for uid, seen in rays.items():           # each camera's noise etc., for the log and the debug viewer
            mot = self._motion[uid]
            seen.noise, seen.threshold = mot.noise, mot.last_threshold
            seen.best, seen.bar, seen.warming = mot.best, cfg.motion.sigma, mot.warming
        t_rays = time.perf_counter()

        # 2) every voxel on those rays: what has EACH camera piled up on it?
        #    Summed over the cameras, that is the value the C++ grid would hold.
        #    A camera "supports" a voxel when its share stands `sigma` above its fog.
        hot = None
        if cast and len(ready) >= cfg.hit_threshold:
            ids = np.unique(np.concatenate([voxel for *_, voxel in cast]))
            centres = self.voxel_centres(np.stack(voxel_ijk(ids, dims), axis=1))
            support = np.zeros(len(ids), dtype=np.int64)
            in_view = np.zeros(len(ids), dtype=np.int64)
            piled = np.zeros(len(ids))
            strength = np.zeros(len(ids))
            who = np.zeros(len(ids), dtype=np.int64)            # one bit per camera that agrees
            for n, uid in enumerate(ready):
                camera = self.cameras[uid]
                seen, excess, spread, value = self._motion[uid].score(
                    centres, camera, cell, cfg.rays.min_range_m, self.ray_limit(camera))
                agrees = seen & (excess >= cfg.motion.sigma * spread)
                support += agrees
                who |= agrees.astype(np.int64) << n
                in_view += seen
                piled += np.where(seen, value, 0.0)
                strength += np.where(agrees, excess / spread, 0.0)
            # ...and is that enough of the cameras that had the voxel in view?
            needed = np.maximum(cfg.hit_threshold, np.ceil(cfg.min_agreement * in_view - 1e-9))
            passed = support >= needed
            if passed.any():
                hot, hits, value, strength = ids[passed], support[passed], piled[passed], strength[passed]
                who = who[passed]

        # 3) which rays got to a voxel that passed
        for uid, dirs, t0, t1, weight, ray, voxel in cast:
            reached = np.zeros(len(voxel), dtype=bool) if hot is None else np.isin(voxel, hot)
            is_matched = np.bincount(ray[reached], minlength=dirs.shape[0]) > 0
            rays[uid].matched = int(is_matched.sum())
            if debug:
                r = rays[uid]
                r.dirs, r.t0, r.t1, r.weight = (xp.numpy(dirs), xp.numpy(t0), xp.numpy(t1), xp.numpy(weight))
                r.is_matched = is_matched
        t_hits = time.perf_counter()

        # 4) from here on it is a handful of voxels
        saturated = False
        if hot is None:
            hot_ids, hot_hits = np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
            hot_value, hot_strength, hot_who = np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int64)
        else:
            hot_ids, hot_hits, hot_value, hot_strength, hot_who = hot, hits, value, strength, who
            if len(hot_ids) > MAX_HOT_VOXELS:
                saturated = True
                keep = np.sort(np.argsort(-hot_strength, kind="stable")[:MAX_HOT_VOXELS])
                hot_ids, hot_hits = hot_ids[keep], hot_hits[keep]
                hot_value, hot_strength, hot_who = hot_value[keep], hot_strength[keep], hot_who[keep]
        ijk = np.stack(voxel_ijk(hot_ids, dims), axis=1) if len(hot_ids) else np.zeros((0, 3), dtype=np.int64)
        detections, confirmed, groups = self._detections(ijk, hot_hits, hot_value, ts, hot_strength,
                                                         hot_who, ready)
        # groups not yet seen `confirm_ticks` times in a row are held back
        ijk, hot_ids = ijk[confirmed], hot_ids[confirmed]
        hot_hits, hot_value = hot_hits[confirmed], hot_value[confirmed]
        heat_ijk, heat = self._update_heat(hot_ids, hot_value, ts)
        done = time.perf_counter()

        return TickResult(
            scene_id=str(self.scene.get("scene_id", "")), ts=ts, cameras=list(images),
            voxels=ijk, hits=hot_hits, value=hot_value, heat_voxels=heat_ijk, heat=heat,
            detections=detections, rays=rays, grid=self.info(), saturated=saturated, groups=groups,
            timing_ms={"rays": (t_rays - started) * 1e3, "hits": (t_hits - t_rays) * 1e3,
                       "group": (done - t_hits) * 1e3, "detect": (done - started) * 1e3},
        )

    # -- pieces ------------------------------------------------------------
    def _motion_for(self, camera: Camera, width: int, height: int) -> MotionDetector:
        """The camera's accumulator, (re)made when its picture size changes."""
        if self._frame_size.get(camera.uid) != (width, height) or camera.uid not in self._motion:
            m = self.cfg.motion
            self._motion[camera.uid] = MotionDetector(
                self.xp, threshold=m.threshold, sigma=m.sigma, background_alpha=m.background_alpha,
                memory_s=m.memory_s, cap=m.cap, pool=m.pool, max_rays=m.max_rays_per_camera,
                max_fraction=m.max_motion_fraction, reset_after_s=m.reset_after_s)
            self._frame_size[camera.uid] = (width, height)
            self._info = None
            self.version += 1
        return self._motion[camera.uid]

    def _far_corner(self, camera: Camera) -> float:
        """Distance from the camera to the furthest corner of the grid."""
        far = [max(abs(self.lo[a] - camera.position[a]), abs(self.hi[a] - camera.position[a]))
               for a in range(3)]
        return math.sqrt(sum(d * d for d in far))

    def ray_limit(self, camera: Camera) -> float:
        """How far this camera's rays go, in metres. By default to the far edge
        of the box (as in the C++); rays.use_hub_range stops them at the
        camera's own range_m, rays.max_range_m caps them."""
        limit = math.inf
        if self.cfg.rays.use_hub_range and camera.range_m:
            limit = float(camera.range_m)
        if self.cfg.rays.max_range_m:
            limit = min(limit, float(self.cfg.rays.max_range_m))
        return limit

    def reach(self, camera: Camera) -> float:
        """The furthest a ray of this camera can actually get."""
        return min(self.ray_limit(camera), self._far_corner(camera))

    def voxel_centres(self, ijk: np.ndarray) -> np.ndarray:
        """(n, 3) voxel indices -> (n, 3) centre points in scene metres."""
        return np.asarray(self.lo) + (np.asarray(ijk, dtype=np.float64) + 0.5) * self.grid.cell

    def _detections(self, ijk: np.ndarray, hits: np.ndarray, value: np.ndarray, ts: float,
                    strength: np.ndarray | None = None, who: np.ndarray | None = None, ready=()):
        """Touching voxels are one object. It is placed at the middle of the
        voxels most cameras agree on, which trims the long tail two cameras
        leave along their line of sight when a third one disagrees with it.

        Returns the confirmed detections, which voxels belong to them, and how
        many groups there were before confirm_ticks held some back.
        """
        confirmed = np.zeros(len(ijk), dtype=bool)
        groups = []                         # (Detection, the voxels it is made of, the cameras behind it)
        if len(ijk):
            labels = cluster(ijk)
            centres = self.voxel_centres(ijk)
            cell = self.grid.cell
            for label in range(int(labels.max()) + 1):
                members = labels == label
                best = members & (hits == hits[members].max())
                if strength is not None:
                    # ...and, of those, the strongest: what has been added up fades, so
                    # the strongest voxels are where the object is NOW, not where it was
                    best &= strength >= 0.6 * strength[best].max()
                weight = np.maximum((value if strength is None else strength)[best], 1e-9)
                x, y, z = (float(v) for v in np.average(centres[best], axis=0, weights=weight))
                extent = (ijk[members].max(axis=0) - ijk[members].min(axis=0) + 1) * cell
                groups.append((Detection(
                    position=[round(x, 2), round(y, 2), round(z, 2)],
                    lnglat=[round(v, 7) if n < 2 else round(v, 2)
                            for n, v in enumerate(self._lnglat(x, y, z))],
                    hits=int(hits[members].max()),
                    voxels=int(members.sum()),
                    value=round(float(value[members].sum()), 1),
                    size_m=[float(v) for v in extent],
                ), members, _cameras(who[best], ready) if who is not None else set()))
            groups = self._without_ghosts(groups)
            for detection, _, behind in groups:
                detection.cameras = sorted(self.cameras[uid].name for uid in behind)

        # How many ticks in a row has each group been here? It continues a
        # group of the previous tick if it is within three voxels of it.
        fresh = self._previous_ts is not None and 0.0 <= ts - self._previous_ts <= 1.0
        recent = self._previous if fresh else []
        reach = 3.0 * self.grid.cell
        for detection, *_ in groups:
            near = [seen for position, seen in recent
                    if math.dist(position, detection.position) <= reach]
            detection.seen = 1 + max(near, default=0)
        self._previous = [(d.position, d.seen) for d, *_ in groups]
        self._previous_ts = ts

        out = []
        for detection, members, _ in groups:
            if detection.seen >= self.cfg.confirm_ticks:
                out.append(detection)
                confirmed |= members
        out.sort(key=lambda d: (-d.hits, -d.value))
        return out, confirmed, len(groups)

    def _without_ghosts(self, groups):
        """Drop groups that rest only on spots which belong to better-supported groups.

        The ray to one object can pass close to another camera's ray to a DIFFERENT
        object, and where it does, two cameras agree on a voxel with nothing in it.
        Such a ghost has nothing of its own: in every camera behind it, it sits on
        the picture of an object that MORE cameras agree on. (Where no object has
        more cameras than the ghost, as with two cameras in all, it cannot be told.)
        """
        if len(groups) < 2:
            return groups

        def pixel(n: int, uid: str):
            camera, (width, height) = self.cameras[uid], self._frame_size[uid]
            offset = np.asarray(groups[n][0].position) - camera.position
            depth = max(float(offset @ camera.forward), 1e-6)
            focal = camera.focal_px(width)
            return (width / 2.0 + focal * float(offset @ camera.right) / depth,
                    height / 2.0 - focal * float(offset @ camera.up) / depth)

        kept = []
        for n in sorted(range(len(groups)), key=lambda n: (-groups[n][0].hits, -groups[n][0].value)):
            detection, _, cameras = groups[n]
            borrowed = [uid for uid in cameras
                        if any(groups[k][0].hits > detection.hits and uid in groups[k][2]
                               and math.dist(pixel(k, uid), pixel(n, uid)) <= SAME_SPOT_PX for k in kept)]
            if not cameras or len(borrowed) < len(cameras):
                kept.append(n)
        return [groups[n] for n in sorted(kept)]

    def _lnglat(self, x: float, y: float, z: float) -> list[float]:
        """Scene metres -> [lng, lat, alt], the same way the cameras were placed."""
        if self.cfg.geodesy == "wgs84":
            lat, lon, alt = enu_to_gps(x, y, z, self.grid.origin)
            return [lon, lat, alt]
        return self.grid.to_lnglat(x, y, z)

    def _update_heat(self, ids: np.ndarray, value: np.ndarray, ts: float):
        """Heat = the C++ accumulation with a memory that fades: every voxel
        that passed the threshold adds its value, and everything halves every
        `heat.half_life_s`."""
        half_life = self.cfg.heat.half_life_s
        if half_life <= 0:
            return np.zeros((0, 3), dtype=np.int64), np.zeros(0)
        if self._heat_ts is not None and len(self._heat):
            self._heat = self._heat * 0.5 ** (max(0.0, ts - self._heat_ts) / half_life)
        self._heat_ts = ts
        if len(ids):
            merged, where = np.unique(np.concatenate([self._heat_ids, ids]), return_inverse=True)
            self._heat = np.bincount(where, weights=np.concatenate([self._heat, value]),
                                     minlength=len(merged))
            self._heat_ids = merged
        if len(self._heat):
            keep = self._heat >= max(0.02 * self._heat.max(), 1e-6)   # faded to 2%: gone
            if keep.sum() > self.cfg.heat.max_voxels:
                cut = np.partition(self._heat, -self.cfg.heat.max_voxels)[-self.cfg.heat.max_voxels]
                keep &= self._heat >= cut
            self._heat_ids, self._heat = self._heat_ids[keep], self._heat[keep]
        if not len(self._heat_ids):
            return np.zeros((0, 3), dtype=np.int64), np.zeros(0)
        return np.stack(voxel_ijk(self._heat_ids, self.dims), axis=1), self._heat.copy()

    # -- what the dashboard and the viewer are told about the setup ---------
    def info(self) -> dict[str, Any]:
        if self._info is None:
            cfg, grid = self.cfg, self.grid
            cams, views = [], []
            for uid, camera in self.cameras.items():
                width = self._frame_size.get(uid, (0, 0))[0]
                motion = self._motion.get(uid)
                cams.append({
                    "camera_id": uid, "name": camera.name,
                    "range_m": self.reach(camera),
                    "fov_deg": camera.fov_deg, "width": width or 640,
                    "block": motion.block if motion else 1,
                })
                w, h = self._frame_size.get(uid, (16, 9))
                limit = self.ray_limit(camera)
                views.append({
                    "camera_id": camera.uid, "name": camera.name,
                    "position": [float(v) for v in camera.position],
                    "forward": [float(v) for v in camera.forward],
                    "right": [float(v) for v in camera.right], "up": [float(v) for v in camera.up],
                    "fov_deg": camera.fov_deg, "range_m": camera.range_m,
                    "azimuth_deg": camera.azimuth_deg, "elevation_deg": camera.elevation_deg,
                    "aspect": h / w, "ray_limit_m": None if math.isinf(limit) else limit})
            lat, lon, alt = grid.origin
            self._info = {
                "version": self.version,
                "scene_id": str(self.scene.get("scene_id", "")),
                "scene": self.scene.get("name") or "",
                "voxel_size_m": grid.cell,
                "dims": list(self.dims),
                "bounds": {"lo": [float(v) for v in self.lo], "hi": [float(v) for v in self.hi]},
                "origin": {"lat": lat, "lon": lon, "alt": alt},
                "floor_voxels": cfg.floor_voxels,
                "floor_m": cfg.floor_voxels * grid.cell,
                "hit_threshold": cfg.hit_threshold,
                "confirm_ticks": cfg.confirm_ticks,
                "min_agreement": cfg.min_agreement,
                "descriptor": self.hub_descriptor,
                "backend": f"{self.xp.name}/{self.xp.device}",
                "cameras": views,
                "min_range_m": cfg.rays.min_range_m,
                "ray_limit": {"mode": "cap" if cfg.rays.max_range_m else "hub" if cfg.rays.use_hub_range else "box",
                              "max_m": cfg.rays.max_range_m},
                # the share of the watched box that k cameras can see at once
                "coverage": box_coverage(self.clip_lo, self.hi, views, cfg.rays.min_range_m),
                "tolerance": tolerance.describe(grid.cell, cfg.realtime.sync_tolerance_s, cams),
            }
        return self._info


def cluster(ijk: np.ndarray) -> np.ndarray:
    """Label voxels that touch (faces, edges or corners) with the same number."""
    cells = [tuple(c) for c in ijk.tolist()]
    index = {c: n for n, c in enumerate(cells)}
    labels = np.full(len(cells), -1, dtype=np.int64)
    current = 0
    for seed in range(len(cells)):
        if labels[seed] >= 0:
            continue
        labels[seed] = current
        todo = [seed]
        while todo:
            i, j, k = cells[todo.pop()]
            for di, dj, dk in _NEIGHBOURS:
                other = index.get((i + di, j + dj, k + dk))
                if other is not None and labels[other] < 0:
                    labels[other] = current
                    todo.append(other)
        current += 1
    return labels


def _cameras(bits: np.ndarray, ready) -> set:
    """The cameras whose bit is set in any of `bits`."""
    mask = int(np.bitwise_or.reduce(bits)) if len(bits) else 0
    return {uid for n, uid in enumerate(ready) if mask >> n & 1}
