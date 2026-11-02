#!/usr/bin/env python3
"""Look inside the detector.

A separate program. It only reads the snapshot files the service writes when
`debug.enabled` is true, so it cannot slow detection down, and it can run on
any machine that sees the same folder.

    python viewer/debug_viewer.py --dir debug                   # live: follows latest.npz
    python viewer/debug_viewer.py --file debug/snap_123.npz     # one saved tick
    python viewer/debug_viewer.py --dir debug --screenshot out.png --show all --focus

Tick the boxes (or press the key shown) to choose what is drawn:

    y  rays that reach a supported voxel     one line per strong spot, coloured by camera
    n  lone rays                             spots nothing in another camera stands behind, in grey
    x  voxels hit by each ray                every voxel those rays pass through
    h  hit value per voxel                   voxels above threshold, coloured and numbered
                                             by how many cameras agree
    i  heat map                              where detections have been lately
    g  voxel size & tolerance                one voxel and its tolerance, to scale, at each
                                             detection -- and the numbers
    z  zoom to the strongest detection       o  back to the whole scene

Kept light for a small field computer: it redraws only when a new snapshot
appears (once a second by default), builds a layer only while its box is
ticked, caps how many rays and voxels it draws, and the one heavy layer (x) is
worked out here, on demand, never by the service.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from detector import raycast  # noqa: E402
from detector.backend import NumpyBackend  # noqa: E402
from detector.coverage import count_cameras  # noqa: E402
from detector.snapshot import read_snapshot  # noqa: E402

# key, what the box says, shown at start, keyboard key
LAYERS = [
    ("rays", "rays that reach a voxel other cameras support", True, "y"),
    ("lone", "lone rays (only that camera saw it)", False, "n"),
    ("ray_voxels", "voxels hit by each ray", False, "x"),
    ("hits", "hit value per voxel", True, "h"),
    ("heat", "heat map", False, "i"),
    ("tolerance", "voxel size & tolerance", True, "g"),
    ("coverage", "where cameras overlap (coverage)", False, "c"),
]
CAMERA_COLOURS = ["#1f77b4", "#2ca02c", "#9467bd", "#e377c2", "#17becf", "#8c564b", "#bcbd22", "#ff7f0e"]
HIT_COLOURS = {2: "#f2c300", 3: "#f07f09"}          # 4 cameras and more: red
MOST_AGREED = "#d7191c"


STALE_S = 3.0           # no new snapshot for this long = the service is not delivering any


def describe_camera(r: dict) -> str:
    """One short phrase: why a camera drew what it drew. Tolerates older snapshots (missing keys)."""
    note, best, bar = r.get("note", ""), float(r.get("best") or 0.0), float(r.get("bar") or 0.0)
    if note == "warming":
        left = int(r.get("warming") or 0)
        return f"warming up: {left} more frame(s) before it is believed" if left else "warming up"
    if note == "still":
        return f"quiet: strongest spot {best:.1f} sigma, needs {bar:g}" if bar else "quiet"
    if note == "first":
        return "first frame"
    if note == "gap":
        return "frames stopped for a while: starting over"
    if note == "flood":
        return "whole picture changed (exposure?): starting over"
    if note == "outside":
        return "spots are outside the watched box"
    if best and bar:
        return f"strongest spot {best:.1f} sigma, needs {bar:g}"
    return note


def heartbeat(age: float | None) -> tuple[str, str]:
    """(text, colour): are new snapshots still arriving? `age` = seconds since the file was written."""
    if age is None:
        return ("no snapshot file yet\nIs debug.enabled true, and is this the folder the service writes to?",
                "#b00020")
    if age < STALE_S:
        return f"live: newest snapshot {age:.1f} s old", "#1b7f3b"
    return (f"NOT UPDATING: newest snapshot is {age:.0f} s old\n"
            "Is the service running and getting frames?\nIs this the folder it writes to?", "#b00020")


class DebugViewer:
    def __init__(self, source, show, off_screen: bool = False, window=(1280, 800),
                 max_rays: int = 1500, max_ray_voxels: int = 20000, max_labels: int = 40) -> None:
        import pyvista as pv

        self.pv = pv
        self.source = Path(source)
        self.show = {key: key in show for key, *_ in LAYERS}
        self.off_screen = off_screen
        self.max_rays, self.max_ray_voxels, self.max_labels = max_rays, max_ray_voxels, max_labels
        self.snap = None
        self._stamp = None
        self._actors: dict[str, list] = {}       # layer -> what it put on screen
        self._widgets: dict[str, object] = {}
        self._framed = False
        self.drawn = 0                           # snapshots drawn so far
        self._reported = 0.0                     # when the terminal last got a line
        self.plotter = pv.Plotter(off_screen=off_screen, window_size=list(window),
                                  title="detector debug viewer")
        self.plotter.set_background("white")
        self._build_controls()

    # -- the snapshot --------------------------------------------------------
    def file(self) -> Path:
        return self.source if self.source.suffix == ".npz" else self.source / "latest.npz"

    def _load(self) -> bool:
        """Read the snapshot if it is new. True when there is something new to draw."""
        try:
            stamp = self.file().stat().st_mtime_ns
        except OSError:
            return False
        if stamp == self._stamp:
            return False
        try:
            self.snap = read_snapshot(self.file())
        except Exception:
            return False                          # caught mid-replace: next time
        self._stamp = stamp
        return True

    @property
    def grid(self) -> dict:
        return self.snap.meta["grid"]

    def centres(self, ijk) -> np.ndarray:
        return (np.asarray(self.grid["bounds"]["lo"])
                + (np.asarray(ijk, dtype=float) + 0.5) * self.grid["voxel_size_m"])

    def camera_colour(self, uid: str) -> str:
        uids = [c["camera_id"] for c in self.grid["cameras"]]
        return CAMERA_COLOURS[uids.index(uid) % len(CAMERA_COLOURS)] if uid in uids else "#444444"

    # -- putting things on screen, and taking them off ------------------------
    def _mesh(self, layer: str, mesh, **look) -> None:
        look.setdefault("show_scalar_bar", False)
        actor = self.plotter.add_mesh(mesh, reset_camera=False, pickable=False, **look)
        self._actors.setdefault(layer, []).append(actor)

    def _text(self, layer: str, text: str, position, size: int = 9, colour: str = "black") -> None:
        actor = self.plotter.add_text(text, position=position, font_size=size, color=colour)
        self._actors.setdefault(layer, []).append(actor)

    def _labels(self, layer: str, points, labels, size: int = 12, colour: str = "black",
                dots: bool = False) -> None:
        actor = self.plotter.add_point_labels(
            np.asarray(points, dtype=float), list(labels), font_size=size, text_color=colour,
            shape=None, show_points=dots, point_size=9, point_color=colour,
            always_visible=True, reset_camera=False)
        self._actors.setdefault(layer, []).append(actor)

    def _clear(self, layer: str) -> None:
        for actor in self._actors.pop(layer, []):
            self.plotter.remove_actor(actor, reset_camera=False, render=False)
        if layer == "heat":
            try:
                self.plotter.remove_scalar_bar("heat", render=False)
            except Exception:
                pass

    def _cubes(self, centres, scale: float = 1.0, scalars=None):
        """One cube per point, as a single mesh."""
        size = self.grid["voxel_size_m"] * scale
        cloud = self.pv.PolyData(np.asarray(centres, dtype=float))
        if scalars is not None:
            cloud["heat"] = np.asarray(scalars, dtype=float)
        return cloud.glyph(geom=self.pv.Cube(x_length=size, y_length=size, z_length=size),
                           scale=False, orient=False)

    # -- the six layers --------------------------------------------------------
    def _ray_segments(self, chosen: np.ndarray) -> dict[str, np.ndarray]:
        """{camera uid: points, two per ray} for the chosen rays."""
        s = self.snap
        index = np.nonzero(chosen)[0]
        if len(index) > self.max_rays:
            index = index[np.linspace(0, len(index) - 1, self.max_rays).astype(int)]
        where = {c["camera_id"]: np.asarray(c["position"], dtype=float) for c in self.grid["cameras"]}
        out = {}
        for n in np.unique(s.ray_cam[index]):
            uid = s.meta["ray_cameras"][int(n)]
            mine = index[s.ray_cam[index] == n]
            points = np.empty((2 * len(mine), 3))
            points[0::2] = where[uid] + s.ray_t0[mine, None] * s.ray_dir[mine]
            points[1::2] = where[uid] + s.ray_t1[mine, None] * s.ray_dir[mine]
            out[uid] = points
        return out

    def _layer_rays(self) -> None:
        for uid, points in self._ray_segments(self.snap.ray_matched).items():
            self._mesh("rays", self.pv.line_segments_from_points(points),
                       color=self.camera_colour(uid), line_width=2)

    def _layer_lone(self) -> None:
        for uid, points in self._ray_segments(~self.snap.ray_matched).items():
            self._mesh("lone", self.pv.line_segments_from_points(points),
                       color="#9a9a9a", line_width=1, opacity=0.6)

    def _layer_ray_voxels(self) -> None:
        """Recomputed here with the service's own raycast.py."""
        s, g, xp = self.snap, self.grid, NumpyBackend()
        lo, cell, dims = g["bounds"]["lo"], g["voxel_size_m"], tuple(g["dims"])
        where = {c["camera_id"]: np.asarray(c["position"], dtype=float) for c in g["cameras"]}
        cameras = [n for n in range(len(s.meta["ray_cameras"])) if (s.ray_cam == n).any()]
        budget = self.max_ray_voxels // max(1, len(cameras))
        for n in cameras:
            uid = s.meta["ray_cameras"][n]
            mine = np.nonzero(s.ray_cam == n)[0][:300]
            _, ids = raycast.traverse(xp, where[uid], s.ray_dir[mine].astype(float),
                                      s.ray_t0[mine].astype(float), s.ray_t1[mine].astype(float),
                                      lo, cell, dims)
            ids = np.unique(ids)
            if len(ids) > budget:
                ids = ids[:: math.ceil(len(ids) / budget)]
            centres = self.centres(np.stack(raycast.voxel_ijk(ids, dims), axis=1))
            if len(ids) <= 3000:
                self._mesh("ray_voxels", self._cubes(centres), color=self.camera_colour(uid), opacity=0.12)
            else:                                  # too many for cubes on a small machine
                self._mesh("ray_voxels", self.pv.PolyData(centres), color=self.camera_colour(uid),
                           style="points", point_size=3, opacity=0.5)

    def _layer_hits(self) -> None:
        s = self.snap
        if len(s.vox_ijk) == 0:
            return
        centres = self.centres(s.vox_ijk)
        for value in np.unique(s.vox_hits):
            self._mesh("hits", self._cubes(centres[s.vox_hits == value]),
                       color=HIT_COLOURS.get(int(value), MOST_AGREED), show_edges=True,
                       edge_color="black", opacity=0.55 if self.show["tolerance"] else 0.85)
        strongest = np.argsort(-s.vox_value)[: self.max_labels]
        self._labels("hits", centres[strongest], [str(int(h)) for h in s.vox_hits[strongest]], size=14)

    def _layer_heat(self) -> None:
        s = self.snap
        if len(s.heat_ijk) == 0:
            return
        self._mesh("heat", self._cubes(self.centres(s.heat_ijk), scale=0.7, scalars=s.heat),
                   scalars="heat", cmap="YlOrRd", opacity=0.55, show_scalar_bar=True,
                   scalar_bar_args={"title": "heat", "vertical": True, "color": "black",
                                    "position_x": 0.93, "position_y": 0.30, "height": 0.4,
                                    "width": 0.04, "n_labels": 3, "fmt": "%.0f"})

    def _layer_tolerance(self) -> None:
        g = self.grid
        tol, size = g["tolerance"], g["voxel_size_m"]
        for d in self.snap.meta["detections"]:
            self._mesh("tolerance", self.pv.Cube(center=d["position"], x_length=size, y_length=size,
                                                 z_length=size),
                       style="wireframe", color="black", line_width=2)
            self._mesh("tolerance", self.pv.Sphere(radius=tol["position_m"], center=d["position"],
                                                   theta_resolution=18, phi_resolution=18),
                       color="#2a9d8f", opacity=0.35)
        lines = [f"VOXEL {size:g} m    (black box = one voxel, green ball = its tolerance)",
                 f"tolerates   camera position  +/-{tol['position_m']:g} m"]
        if tol.get("angle_deg") is not None:
            lines.append(f"            camera aim       +/-{tol['angle_deg']:.2f} deg at {tol['angle_at_range_m']:g} m")
        lines.append(f"            object speed     up to {tol['max_speed_mps']:g} m/s "
                     f"({tol['sync_s'] * 1000:g} ms sync)")
        for cam in tol["cameras"]:
            lines.append(f"  {cam['name'][:14]:<14} aim +/-{cam['angle_deg']:.2f} deg = +/-{cam['pixels']} px, "
                         f"sums at 1/{cam['ray_block']} resolution")
        lines.append(f"hit threshold {g['hit_threshold']}, agreement {g.get('min_agreement', 0):g}, "
                     f"confirm {g.get('confirm_ticks', 1)} tick(s), floor {g['floor_m']:g} m")
        limit = g.get("ray_limit") or {}
        lines.append({"box": "rays run to the far edge of the box", "hub": "rays stop at each camera's hub range_m",
                      "cap": f"rays capped at {limit.get('max_m') or 0:g} m"}[limit.get("mode", "box")]
                     + (f"   |   {100 * g['coverage'].get(str(g['hit_threshold']), 0):.0f}% of the box is seen "
                        f"by {g['hit_threshold']}+ cameras" if g.get("coverage") else ""))
        self._text("tolerance", "\n".join(lines), "upper_right", size=8)

    def _layer_coverage(self) -> None:
        """The volume that enough cameras can see: the only place anything can be detected."""
        g = self.grid
        cams = g["cameras"]
        if not cams or "ray_limit_m" not in cams[0]:           # a snapshot from an older service
            return
        lo, hi = np.array(g["bounds"]["lo"], dtype=float), np.array(g["bounds"]["hi"], dtype=float)
        lo[2] += g["floor_m"]
        n = 18                                                  # coarse on purpose: this is a haze, not a measurement
        step = (hi - lo) / n
        axes = [lo[a] + (np.arange(n) + 0.5) * step[a] for a in range(3)]
        points = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
        seen = count_cameras(points, cams, g.get("min_range_m", 0.0))
        need = int(g["hit_threshold"])
        shades = ["#9ecae1", "#4292c6", "#2171b5", "#08306b"]
        brick = self.pv.Cube(x_length=step[0], y_length=step[1], z_length=step[2])
        for count in range(need, len(cams) + 1):
            mask = seen == count
            if mask.any():
                mesh = self.pv.PolyData(points[mask]).glyph(geom=brick, scale=False, orient=False)
                self._mesh("coverage", mesh, color=shades[min(count - need, 3)], opacity=0.10)
        share = 100.0 * float((seen >= need).mean())
        self._text("coverage", f"coverage: {share:.0f}% of the box is seen by {need}+ cameras "
                               f"(light blue = {need}, darker = more)", "lower_right", size=9)

    # -- always there: the box, the floor, the cameras, the detections ---------
    def _draw_context(self) -> None:
        self._clear("context")
        g = self.grid
        lo, hi = g["bounds"]["lo"], g["bounds"]["hi"]
        self._mesh("context", self.pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])),
                   style="wireframe", color="#8a8a8a", line_width=1)
        if g["floor_m"] > 0:                      # the layers that are ignored
            self._mesh("context", self.pv.Box(bounds=(lo[0], hi[0], lo[1], hi[1], lo[2],
                                                      lo[2] + g["floor_m"])),
                       color="#c9a227", opacity=0.18)
        reach = 0.07 * float(np.linalg.norm(np.subtract(hi, lo)))
        for cam in g["cameras"]:                  # a little pyramid showing where each one looks
            p, f, r, u = (np.asarray(cam[k], dtype=float) for k in ("position", "forward", "right", "up"))
            half = math.tan(math.radians(cam["fov_deg"]) / 2.0)
            corners = [p + reach * (f + sx * half * r + sy * half * float(cam.get("aspect") or 9.0 / 16.0) * u)
                       for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            points = []
            for a, b in zip(corners, corners[1:] + corners[:1]):
                points += [p, a, a, b]
            self._mesh("context", self.pv.line_segments_from_points(np.array(points)),
                       color=self.camera_colour(cam["camera_id"]), line_width=2)
        if g["cameras"]:
            self._labels("context", [c["position"] for c in g["cameras"]],
                         [c["name"] for c in g["cameras"]], size=11, dots=True)
        found = self.snap.meta["detections"]
        if found:
            self._labels("context", [d["position"] for d in found],
                         [f"  E {d['position'][0]:.0f}  N {d['position'][1]:.0f}  U {d['position'][2]:.0f} m"
                          f"  ({' + '.join(d['cameras']) if d.get('cameras') else str(d['hits']) + ' cameras'})" for d in found], size=11, colour="#b00020", dots=True)

    def _draw_status(self) -> None:
        self._clear("status")
        m, g = self.snap.meta, self.grid
        names = {c["camera_id"]: c["name"] for c in g["cameras"]}
        when = time.strftime("%H:%M:%S", time.gmtime(m["ts"])) + f".{int(m['ts'] % 1 * 10)}"
        lines = [f"{g.get('scene') or m['scene_id']}   tick {when} UTC   {len(m['cameras'])} camera(s)   "
                 f"{len(m['detections'])} detection(s)   {m['timing_ms'].get('total', m['timing_ms'].get('detect', 0)):.0f} ms"
                 f"   latency {m['latency_ms']:.0f} ms" + ("   SATURATED" if m.get("saturated") else "")]
        for uid, r in m["rays"].items():
            lone = r["cast"] - r["matched"]
            why = describe_camera(r)
            lines.append(f"  {names.get(uid, uid)[:14]:<14} {r['cast']:>3} rays, {lone:>3} lone"
                         + (f"   [{why}]" if why else ""))
        self._text("status", "\n".join(lines), "upper_left", size=9)

    def _brief(self) -> str:
        """The latest tick in one line, for the terminal."""
        if self.snap is None:
            return "nothing drawn yet"
        m = self.snap.meta
        names = {c["camera_id"]: c["name"] for c in self.grid["cameras"]}
        cameras = ", ".join(f"{names.get(uid, uid)[:8]} " + (r["note"] or f"{r['cast']} rays")
                            for uid, r in m["rays"].items())
        return f"{cameras}; {len(m['detections'])} detection(s)"

    def _pulse(self) -> None:
        """Say, on screen and in the terminal, whether snapshots are still arriving."""
        try:
            age = max(0.0, time.time() - self.file().stat().st_mtime)
        except OSError:
            age = None
        text, colour = heartbeat(age)
        self._clear("heartbeat")
        self._text("heartbeat", text, "lower_right", size=11, colour=colour)
        if not self.off_screen:
            self.plotter.render()
        now = time.time()
        if now - self._reported >= 5.0:
            self._reported = now
            print(f"{time.strftime('%H:%M:%S')}  {text.splitlines()[0]}  |  {self._brief()}  |  "
                  f"{self.drawn} snapshot(s) drawn", flush=True)

    # -- controls --------------------------------------------------------------
    def _control_y(self, n: int) -> int:
        return 14 + 30 * (len(LAYERS) - 1 - n)

    def _build_controls(self) -> None:
        if self.off_screen:
            return
        for n, (key, _, _, letter) in enumerate(LAYERS):
            try:
                self._widgets[key] = self.plotter.add_checkbox_button_widget(
                    lambda on, key=key: self.set_layer(key, bool(on)), value=self.show[key],
                    position=(12, self._control_y(n)), size=22, border_size=2,
                    color_on="#2a9d8f", color_off="#d0d0d0", background_color="#404040")
            except Exception:
                pass
            self.plotter.add_key_event(letter, lambda key=key: self.set_layer(key, not self.show[key]))
        self.plotter.add_key_event("z", self.focus)
        self.plotter.add_key_event("o", self.overview)
        try:
            self.plotter.enable_terrain_style()   # "up" stays up, as in voxelmotionviewer.py
        except Exception:
            pass

    def _label_controls(self) -> None:
        self._clear("controls")
        for n, (key, label, _, letter) in enumerate(LAYERS):
            mark = "" if key in self._widgets else ("[x] " if self.show[key] else "[  ] ")
            self._text("controls", f"{mark}{label}   ({letter})", (44, self._control_y(n) + 3), size=9)

    def set_layer(self, key: str, on: bool) -> None:
        self.show[key] = on
        widget = self._widgets.get(key)
        if widget is not None:
            widget.GetRepresentation().SetState(1 if on else 0)
        self._draw_layer(key)
        self._label_controls()
        self.plotter.render()

    def _draw_layer(self, key: str) -> None:
        self._clear(key)
        if self.show[key] and self.snap is not None:
            getattr(self, f"_layer_{key}")()

    # -- view ------------------------------------------------------------------
    def overview(self) -> None:
        lo, hi = np.asarray(self.grid["bounds"]["lo"]), np.asarray(self.grid["bounds"]["hi"])
        centre, span = (lo + hi) / 2.0, float(np.linalg.norm(hi - lo))
        self.plotter.camera_position = [tuple(centre + span * np.array([-0.9, -1.3, 0.75])),
                                        tuple(centre), (0.0, 0.0, 1.0)]

    def focus(self) -> None:
        """Close-up of the strongest detection (they are sorted strongest first)."""
        found = self.snap.meta["detections"] if self.snap is not None else []
        if not found:
            return
        p = np.asarray(found[0]["position"], dtype=float)
        away = 16.0 * self.grid["voxel_size_m"]
        self.plotter.camera_position = [tuple(p + away * np.array([-0.8, -1.1, 0.5])), tuple(p),
                                        (0.0, 0.0, 1.0)]

    # -- running ---------------------------------------------------------------
    def refresh(self, *_) -> bool:
        """Redraw if the service has written a new snapshot."""
        if not self._load():
            return False
        self.drawn += 1
        self._clear("waiting")
        self._draw_context()
        for key, *_ in LAYERS:
            self._draw_layer(key)
        self._draw_status()
        self._label_controls()
        if not self._framed:
            self.overview()
            self._framed = True
        if not self.off_screen:
            self.plotter.render()
        return True

    def screenshot(self, path, focus: bool = False) -> None:
        if not self.refresh():
            raise SystemExit(f"no snapshot at {self.file()} (is debug.enabled true?)")
        if focus:
            self.focus()
        self.plotter.screenshot(str(path))

    def run(self, hz: float = 1.0, self_test: float = 0.0) -> None:
        print(f"following {self.file()}, looking every {1.0 / hz:g} s. A status line is printed here every 5 s; "
              f"if none appears, the window's timer is not running.", flush=True)
        if not self.refresh():
            self._text("waiting", f"waiting for {self.file()} ...\n(set debug.enabled: true in the "
                                  f"service's config)", "upper_left", size=11)
            self._label_controls()
        started, flipped = time.time(), []
        self._pulse()

        def on_timer(step) -> None:
            self.refresh()
            self._pulse()
            if self_test:                         # flip every layer once, then leave
                keys = [key for key, *_ in LAYERS]
                if len(flipped) < len(keys):
                    key = keys[len(flipped)]
                    self.set_layer(key, not self.show[key])
                    flipped.append(key)
                elif time.time() - started > self_test:
                    self.plotter.close()

        self.plotter.add_timer_event(max_steps=10 ** 9, duration=max(100, int(1000.0 / hz)),
                                     callback=on_timer)
        self.plotter.show()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Debug viewer for the detection service")
    p.add_argument("--dir", default="debug", help="the service's debug.dump_dir")
    p.add_argument("--file", default=None, help="one snapshot file instead of following --dir")
    p.add_argument("--hz", type=float, default=1.0, help="how often to look for a new snapshot")
    p.add_argument("--show", default="rays,hits,tolerance",
                   help="layers ticked at start: " + ",".join(k for k, *_ in LAYERS) + " | all | none")
    p.add_argument("--screenshot", default=None, help="draw once off screen, save a PNG, exit")
    p.add_argument("--focus", action="store_true", help="with --screenshot: close-up of a detection")
    p.add_argument("--window", default="1280x800")
    p.add_argument("--max-rays", type=int, default=1500)
    p.add_argument("--self-test", type=float, default=0.0, help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    try:
        import pyvista  # noqa: F401
    except ImportError:
        print("the viewer needs PyVista:  pip install -r requirements-viewer.txt", file=sys.stderr)
        return 2
    every = [key for key, *_ in LAYERS]
    show = set(every) if args.show == "all" else set() if args.show == "none" else set(args.show.split(","))
    if show - set(every):
        p.error(f"unknown layer(s): {', '.join(sorted(show - set(every)))}")
    window = tuple(int(v) for v in args.window.lower().split("x"))
    viewer = DebugViewer(args.file or args.dir, show, off_screen=bool(args.screenshot),
                         window=window, max_rays=args.max_rays)
    if args.screenshot:
        viewer.screenshot(args.screenshot, focus=args.focus)
        print(f"wrote {args.screenshot}")
    else:
        viewer.run(hz=args.hz, self_test=args.self_test)
    return 0


if __name__ == "__main__":
    sys.exit(main())
