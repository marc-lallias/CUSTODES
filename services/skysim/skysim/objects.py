"""Flying objects.

Motion is integrated with a fixed 10 ms step and kept in a history buffer, so
the state can be queried at ANY instant (each camera exposes at its own
instants).  Positions between two steps are interpolated with a cubic Hermite
spline (position + velocity), which is exact to well under a millimetre for
these speeds and turn rates.

Trajectories
  wander    constant speed, flies towards random waypoints inside the flight
            zone, turning smoothly (max turn rate, max climb angle)
  straight  constant speed and heading; when it leaves the zone it re-enters
            on the other side along a new random line
  circle    level circle inside the zone at constant speed
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

import numpy as np

from .config import value_or_range

log = logging.getLogger("skysim.objects")

OBJECT_COLORS = ["#ff4b4b", "#ffe14b", "#ff5fd2", "#b6f542", "#ff8a3d", "#ffffff",
                 "#ff9ecb", "#f5f5a0"]
DT = 0.01
HISTORY_S = 90.0


@dataclass
class ObjectSpec:
    oid: str
    shape: str
    size_m: float
    speed: float
    color: str
    trajectory: str
    turn_rate: float        # rad/s
    max_climb: float        # rad
    start: np.ndarray | None = None
    heading_deg: float | None = None
    circle_radius: float | None = None
    paint: str = "#2b2f33"   # colour seen by the cameras; `color` identifies it in the viewer


@dataclass
class _Body:
    spec: ObjectSpec
    pos: np.ndarray
    dir: np.ndarray
    target: np.ndarray | None = None
    circle_center: np.ndarray | None = None
    circle_radius: float = 0.0
    circle_phase: float = 0.0
    circle_sense: float = 1.0
    jumped: bool = False          # teleported during the last step (no interpolation across it)
    extra: dict = field(default_factory=dict)


class FlightZone:
    """Where objects are allowed to fly: a cloud of allowed points + its bounding box."""

    def __init__(self, points: np.ndarray, cell: float, description: str):
        self.points = points
        self.cell = cell
        self.lo = points.min(axis=0) - cell / 2
        self.hi = points.max(axis=0) + cell / 2
        self.center = (self.lo + self.hi) / 2
        self.description = description

    def random_point(self, rng) -> np.ndarray:
        p = self.points[rng.integers(len(self.points))]
        return p + rng.uniform(-self.cell / 2, self.cell / 2, size=3)

    def contains_box(self, p, margin=0.0) -> bool:
        return bool(np.all(p >= self.lo - margin) and np.all(p <= self.hi + margin))


def build_zone(cfg: dict, scene) -> FlightZone:
    z = cfg["objects"]["zone"]
    zmin, zmax = float(z["min_altitude_m"]), float(z["max_altitude_m"])
    mode = z["mode"]
    if mode == "box":
        c = np.asarray(z["box_center"], dtype=float)
        s = np.asarray(z["box_size"], dtype=float)
        n = 12
        g = [np.linspace(c[i] - s[i] / 2, c[i] + s[i] / 2, n) for i in range(3)]
        pts = np.stack(np.meshgrid(*g, indexing="ij"), axis=-1).reshape(-1, 3)
        return FlightZone(pts, float(min(s) / n), f"box {c.tolist()} size {s.tolist()}")

    lo, hi = scene.roi_bounds()
    lo = lo.copy()
    hi = hi.copy()
    lo[2] = max(lo[2], zmin)
    hi[2] = min(hi[2], zmax)
    if hi[2] <= lo[2]:
        lo[2], hi[2] = zmin, max(zmin + 100.0, zmax)
    n = 36
    cell = float(max(hi - lo) / n)
    axes = [np.arange(lo[i] + cell / 2, hi[i], cell) for i in range(3)]
    pts = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    if mode == "scene":
        return FlightZone(pts, cell, "scene region of interest")

    need = int(z["min_cameras"])
    count = np.zeros(len(pts), dtype=int)
    for c in scene.cameras:
        u, v, d = c.cam.project(pts)
        ok = c.cam.in_image(u, v, d, margin=-0.04 * c.width)  # keep 4% away from the borders
        if c.range_m:
            ok &= np.linalg.norm(pts - c.cam.position, axis=1) <= c.range_m
        count += ok
    keep = count >= need
    if keep.sum() < 20:
        log.warning("fewer than 20 zone cells are seen by %d cameras: using the whole scene box", need)
        return FlightZone(pts, cell, "scene region of interest (coverage too small)")
    zone = FlightZone(pts[keep], cell, f"seen by >= {need} cameras")
    log.info("flight zone: %d cells of %.0f m, x %.0f..%.0f  y %.0f..%.0f  z %.0f..%.0f (%s)",
             keep.sum(), cell, zone.lo[0], zone.hi[0], zone.lo[1], zone.hi[1],
             zone.lo[2], zone.hi[2], zone.description)
    return zone


def make_specs(cfg: dict, rng) -> list[ObjectSpec]:
    o = cfg["objects"]
    specs: list[ObjectSpec] = []

    def color_for(i, requested):
        return OBJECT_COLORS[i % len(OBJECT_COLORS)]

    def paint_for(i, requested):
        if requested and requested != "auto":
            return str(requested)
        return OBJECT_COLORS[i % len(OBJECT_COLORS)]

    for i in range(int(o["count"])):
        specs.append(ObjectSpec(
            oid=f"O{i + 1}", shape=o["shape"], size_m=value_or_range(o["size_m"], rng),
            speed=value_or_range(o["speed_mps"], rng), color=color_for(i, o["color"]),
            paint=paint_for(i, o["color"]),
            trajectory=o["trajectory"], turn_rate=math.radians(float(o["turn_rate_deg_s"])),
            max_climb=math.radians(float(o["max_climb_deg"]))))
    for j, c in enumerate(o.get("custom") or []):
        i = len(specs)
        specs.append(ObjectSpec(
            oid=str(c.get("id") or f"O{i + 1}"),
            shape=c.get("shape", o["shape"]),
            size_m=value_or_range(c.get("size_m", o["size_m"]), rng),
            speed=value_or_range(c.get("speed_mps", o["speed_mps"]), rng),
            color=color_for(i, None),
            paint=paint_for(i, c.get("color", o["color"])),
            trajectory=c.get("trajectory", o["trajectory"]),
            turn_rate=math.radians(float(c.get("turn_rate_deg_s", o["turn_rate_deg_s"]))),
            max_climb=math.radians(float(c.get("max_climb_deg", o["max_climb_deg"]))),
            start=np.asarray(c["start_enu"], dtype=float) if c.get("start_enu") is not None else None,
            heading_deg=float(c["heading_deg"]) if c.get("heading_deg") is not None else None,
            circle_radius=float(c["circle_radius_m"]) if c.get("circle_radius_m") else None,
        ))
    return specs


def _unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def _limit_climb(d, max_climb):
    d = _unit(d)
    s = math.sin(max_climb)
    if abs(d[2]) > s:
        h = d[:2]
        hn = np.linalg.norm(h)
        h = h / hn if hn > 1e-9 else np.array([1.0, 0.0])
        d = np.array([h[0] * math.cos(max_climb), h[1] * math.cos(max_climb), math.copysign(s, d[2])])
    return d


def _rotate_towards(a, b, max_angle):
    a, b = _unit(a), _unit(b)
    cosang = float(np.clip(a @ b, -1.0, 1.0))
    ang = math.acos(cosang)
    if ang <= max_angle or ang < 1e-9:
        return b
    axis = np.cross(a, b)
    if np.linalg.norm(axis) < 1e-9:           # opposite: turn about vertical
        axis = np.array([0.0, 0.0, 1.0])
    axis = _unit(axis)
    c, s = math.cos(max_angle), math.sin(max_angle)
    return _unit(a * c + np.cross(axis, a) * s + axis * (axis @ a) * (1 - c))


class FlightModel:
    def __init__(self, specs: list[ObjectSpec], zone: FlightZone, rng, t_start: float = 0.0):
        self.specs = specs
        self.zone = zone
        self.rng = rng
        self.bodies = [self._spawn(s) for s in specs]
        n = len(specs)
        cap = int(HISTORY_S / DT) + 2
        self._cap = cap
        self._pos = np.zeros((cap, n, 3))
        self._vel = np.zeros((cap, n, 3))
        self._jump = np.zeros((cap, n), dtype=bool)
        self._t0 = float(t_start)  # sim time of history slot 0 of the ring (logical)
        self._count = 0       # number of valid steps stored
        self._start = 0       # ring index of the oldest step
        self._record()

    # ------------------------------------------------------------------ #
    def _spawn(self, s: ObjectSpec) -> _Body:
        rng, zone = self.rng, self.zone
        pos = s.start.copy() if s.start is not None else zone.random_point(rng)
        if s.heading_deg is not None:
            h = math.radians(s.heading_deg)
            d = np.array([math.sin(h), math.cos(h), 0.0])
        else:
            h = rng.uniform(0, 2 * math.pi)
            d = np.array([math.sin(h), math.cos(h), rng.uniform(-0.1, 0.1)])
        b = _Body(spec=s, pos=pos.astype(float), dir=_unit(d))
        if s.trajectory == "wander":
            b.target = self._new_target(b)
        elif s.trajectory == "straight" and s.start is None:
            self._new_straight_line(b)
        elif s.trajectory == "circle":
            r = s.circle_radius or float(rng.uniform(300.0, 900.0))
            center = s.start.copy() if s.start is not None else zone.random_point(rng)
            b.circle_center, b.circle_radius = center, r
            b.circle_phase = float(rng.uniform(0, 2 * math.pi))
            b.circle_sense = 1.0 if rng.uniform() < 0.5 else -1.0
            b.pos = center + r * np.array([math.cos(b.circle_phase), math.sin(b.circle_phase), 0.0])
        return b

    def _new_target(self, b: _Body) -> np.ndarray:
        turn_radius = b.spec.speed / max(b.spec.turn_rate, 1e-3)
        min_dist = max(400.0, 4.0 * turn_radius)
        for _ in range(50):
            t = self.zone.random_point(self.rng)
            if np.linalg.norm(t - b.pos) >= min_dist:
                return t
        return self.zone.random_point(self.rng)

    def _new_straight_line(self, b: _Body) -> None:
        """Pick a random chord through the zone: start on one side, head across."""
        a = self.zone.random_point(self.rng)
        c = self.zone.random_point(self.rng)
        d = c - a
        d[2] *= 0.3  # mostly level flight
        d = _limit_climb(d, b.spec.max_climb)
        # back up from `a` to the zone box boundary
        lo, hi = self.zone.lo, self.zone.hi
        t_back = np.inf
        for i in range(3):
            if abs(d[i]) > 1e-9:
                t_back = min(t_back, ((a[i] - lo[i]) / d[i]) if d[i] > 0 else ((a[i] - hi[i]) / d[i]))
        t_back = 0.0 if not np.isfinite(t_back) else max(0.0, t_back)
        b.pos = a - d * t_back
        b.dir = d

    def _step_body(self, b: _Body, dt: float) -> None:
        s = b.spec
        if s.trajectory == "circle":
            w = b.circle_sense * s.speed / b.circle_radius
            b.circle_phase += w * dt
            ph = b.circle_phase
            b.pos = b.circle_center + b.circle_radius * np.array([math.cos(ph), math.sin(ph), 0.0])
            b.dir = _unit(b.circle_sense * np.array([-math.sin(ph), math.cos(ph), 0.0]))
            return
        if s.trajectory == "wander":
            desired = _limit_climb(b.target - b.pos, s.max_climb)
            b.dir = _rotate_towards(b.dir, desired, s.turn_rate * dt)
            b.pos = b.pos + b.dir * s.speed * dt
            arrive = max(150.0, 2.5 * s.speed / max(s.turn_rate, 1e-3))
            if np.linalg.norm(b.target - b.pos) < arrive:
                b.target = self._new_target(b)
            return
        # straight: when it has left the zone (and is moving away), start again
        b.pos = b.pos + b.dir * s.speed * dt
        if not self.zone.contains_box(b.pos, margin=200.0) and (b.pos - self.zone.center) @ b.dir > 0:
            if s.start is not None:          # custom object: fly its own line again
                b.pos = s.start.copy()
            else:
                self._new_straight_line(b)
            b.jumped = True

    def _record(self) -> None:
        idx = (self._start + self._count) % self._cap
        for i, b in enumerate(self.bodies):
            self._pos[idx, i] = b.pos
            self._vel[idx, i] = b.dir * b.spec.speed
            self._jump[idx, i] = b.jumped
            b.jumped = False
        if self._count < self._cap:
            self._count += 1
        else:
            self._start = (self._start + 1) % self._cap
            self._t0 += DT

    @property
    def t_last(self) -> float:
        return self._t0 + (self._count - 1) * DT

    def advance_to(self, t: float) -> None:
        while self.t_last < t:
            for b in self.bodies:
                self._step_body(b, DT)
            self._record()

    def state_at(self, t: float):
        """(positions (n,3), velocities (n,3)) at sim time t (seconds since start)."""
        n = len(self.bodies)
        if n == 0:
            return np.zeros((0, 3)), np.zeros((0, 3))
        self.advance_to(t)
        rel = (t - self._t0) / DT
        rel = min(max(rel, 0.0), self._count - 1.000001)
        k = int(math.floor(rel))
        a = rel - k
        i0 = (self._start + k) % self._cap
        i1 = (self._start + k + 1) % self._cap
        p0, p1 = self._pos[i0], self._pos[i1]
        v0, v1 = self._vel[i0] * DT, self._vel[i1] * DT
        # cubic Hermite
        h00 = 2 * a ** 3 - 3 * a ** 2 + 1
        h10 = a ** 3 - 2 * a ** 2 + a
        h01 = -2 * a ** 3 + 3 * a ** 2
        h11 = a ** 3 - a ** 2
        pos = h00 * p0 + h10 * v0 + h01 * p1 + h11 * v1
        vel = (1 - a) * self._vel[i0] + a * self._vel[i1]
        j = self._jump[i1]
        if j.any():                   # never interpolate across a teleport
            pos[j] = p1[j]
            vel[j] = self._vel[i1][j]
        return pos, vel

    def trail(self, t: float, seconds: float, samples: int) -> np.ndarray:
        """(samples, n, 3) positions over [t - seconds, t]."""
        ts = np.linspace(t - seconds, t, samples)
        return np.stack([self.state_at(float(x))[0] for x in ts])
