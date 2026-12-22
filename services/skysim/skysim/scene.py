"""Scene file -> simulated cameras.

Only what matters for the simulation is read from the scene JSON: the GPS
origin, the region of interest (center/size), and for each camera its GPS
position, azimuth, elevation, fov, resolution, range and websocket URL.

Two poses are kept per camera:
  nominal  what the scene / GPS says.  The simulated node REPORTS this one
           (get_config, hello), exactly like a real node with a real GPS.
  true     where the simulated camera really is.  With cameras.gps_error_m = r
           it sits on a horizontal circle of radius r around the GPS position,
           at a random bearing.  Images are rendered from the true pose.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

from .camera_model import PinholeCamera, focal_from_fov, orientation_from_az_el
from .config import camera_settings
from .geodesy import LocalFrame, ecef_to_geodetic, enu_rotation, geodetic_to_ecef

log = logging.getLogger("skysim.scene")

CAMERA_COLORS = ["#3ec6ff", "#b388ff", "#2ee6b0", "#7d9bff", "#5ef0ff", "#d78bff",
                 "#8fffc8", "#a0c4ff"]


@dataclass
class SimCamera:
    uid: str
    camera_id: str
    name: str
    url: str
    port: int
    color: str
    settings: dict
    # nominal pose (reported)
    lat: float
    lon: float
    alt: float
    azimuth: float
    elevation: float
    fov: float
    width: int
    height: int
    range_m: float | None
    scene_fps: float | None
    scene_quality: int | None
    # truth
    true_lat: float = 0.0
    true_lon: float = 0.0
    true_alt: float = 0.0
    true_azimuth: float = 0.0
    true_elevation: float = 0.0
    true_roll: float = 0.0
    gps_error_bearing_deg: float = 0.0
    nominal_position: np.ndarray = field(default_factory=lambda: np.zeros(3))
    cam: PinholeCamera | None = None          # true camera, used for rendering
    nominal_cam: PinholeCamera | None = None  # what the hub would build from the report

    @property
    def position(self) -> np.ndarray:
        return self.cam.position

    def reported_config(self) -> dict:
        """What pi_camera_node's Grabber.config() would return for this camera."""
        out = {
            "gps_camera_position": [self.lat, self.lon, self.alt],
            "azimuth": self.azimuth,
            "elevation": self.elevation,
            "fov_degrees": self.fov,
            "width": self.width,
            "height": self.height,
        }
        if self.range_m is not None:
            out["distance"] = self.range_m
        return out

    def truth_dict(self) -> dict:
        c = self.cam
        return {
            "uid": self.uid,
            "camera_id": self.camera_id,
            "port": self.port,
            "color": self.color,
            "reported": self.reported_config(),
            "true": {
                "gps": [self.true_lat, self.true_lon, self.true_alt],
                "azimuth": self.true_azimuth,
                "elevation": self.true_elevation,
                "roll": self.true_roll,
                "enu": [float(v) for v in c.position],
            },
            "nominal_enu": [float(v) for v in self.nominal_position],
            "gps_error": {
                "horizontal_m": float(np.linalg.norm((c.position - self.nominal_position)[:2])),
                "bearing_deg": self.gps_error_bearing_deg,
                "vector_enu": [float(v) for v in (c.position - self.nominal_position)],
            },
            "intrinsics": {
                "width": c.width, "height": c.height,
                "f_px": c.f,
                "cx_edge": c.cx, "cy_edge": c.cy,
                "K_opencv": c.K_opencv().tolist(),
                "hfov_deg": c.hfov_deg, "vfov_deg": c.vfov_deg, "dfov_deg": c.dfov_deg,
            },
            "axes_enu": {
                "forward": [float(v) for v in c.forward],
                "up": [float(v) for v in c.up],
                "right": [float(v) for v in c.right],
            },
        }


@dataclass
class Scene:
    name: str
    scene_id: str
    frame: LocalFrame
    roi_center: np.ndarray
    roi_size: float
    cameras: list[SimCamera]
    colour: str
    raw: dict

    def roi_bounds(self):
        h = self.roi_size / 2.0
        lo = self.roi_center - h
        hi = self.roi_center + h
        return lo, hi

    def log_cameras(self) -> None:
        for c in self.cameras:
            log.info("camera %-4s port %d  ENU (%.1f, %.1f, %.2f)  az %.2f el %.2f  hfov %.2f vfov %.2f  "
                     "gps error %.2f m @ %.0f deg", c.camera_id, c.port, *c.cam.position, c.true_azimuth,
                     c.true_elevation, c.cam.hfov_deg, c.cam.vfov_deg, float(c.settings["gps_error_m"] or 0.0),
                     c.gps_error_bearing_deg)

    def describe(self) -> dict:
        """The part of the viewer's scene message that does not depend on what flies."""
        lo, hi = self.roi_bounds()
        return {
            "name": self.name, "scene_id": self.scene_id, "colour": self.colour,
            "origin": [self.frame.lat0, self.frame.lon0, self.frame.h0],
            "roi": {"center": self.roi_center.tolist(), "size": self.roi_size,
                    "lo": lo.tolist(), "hi": hi.tolist()},
            "cameras": [c.truth_dict() for c in self.cameras],
        }


def _port_of(url: str) -> int:
    p = urlparse(url)
    if p.scheme not in ("ws", "wss"):
        raise ValueError(f"not a websocket url: {url!r}")
    if p.port is None:
        raise ValueError(f"url has no port: {url!r}")
    return int(p.port)


def load_scene(path: str | Path, cfg: dict) -> Scene:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    coords = raw.get("coords") or {}
    if coords.get("mode", "gps") != "gps":
        raise ValueError(f"only coords.mode 'gps' is supported, got {coords.get('mode')!r}")
    origin = coords.get("origin")
    if not origin or len(origin) < 2:
        raise ValueError("scene has no coords.origin [lat, lon, alt]")
    lat0, lon0 = float(origin[0]), float(origin[1])
    h0 = float(origin[2]) if len(origin) > 2 and origin[2] is not None else 0.0
    frame = LocalFrame(lat0, lon0, h0)

    center = np.array(raw.get("center") or [0, 0, 1500], dtype=np.float64)
    size = float(raw.get("size") or 4000.0)

    seed = cfg.get("seed")
    rng = np.random.default_rng(None if seed is None else int(seed))

    cams: list[SimCamera] = []
    used_ports: dict[int, str] = {}
    entries = sorted((raw.get("cameras") or {}).items(), key=lambda kv: kv[0])
    for i, (uid, c) in enumerate(entries):
        # draw the random numbers for every camera, whatever happens below, so
        # that enabling one camera does not reshuffle the errors of the others
        bearing = float(rng.uniform(0.0, 360.0))
        u_alt, u_az, u_el, u_roll = (float(v) for v in rng.uniform(-1.0, 1.0, size=4))

        camera_id = str(c.get("camera_id") or c.get("name") or uid)
        s = camera_settings(cfg, uid, camera_id)
        if not c.get("enabled", True) and not s.get("include_disabled"):
            log.info("camera %s (%s) is disabled in the scene: not served", camera_id, uid)
            continue
        url = c.get("url")
        if not url:
            log.warning("camera %s (%s) has no url: not served", camera_id, uid)
            continue
        try:
            port = _port_of(url)
        except ValueError as exc:
            log.warning("camera %s (%s): %s -> not served", camera_id, uid, exc)
            continue
        if port in used_ports:
            raise ValueError(f"port {port} used by both {used_ports[port]} and {camera_id}")
        used_ports[port] = camera_id

        if c.get("lat") is not None and c.get("lon") is not None:
            lat, lon = float(c["lat"]), float(c["lon"])
            alt = float(c.get("alt") or 0.0)
        elif c.get("gps"):
            lat, lon = float(c["gps"][0]), float(c["gps"][1])
            alt = float(c["gps"][2]) if len(c["gps"]) > 2 and c["gps"][2] is not None else 0.0
        else:
            log.warning("camera %s has no GPS position: not served", camera_id)
            continue

        width = int(c.get("width") or 1280)
        height = int(c.get("height") or 720)
        fov = float(c.get("fov_degrees") or 60.0)
        az = float(c.get("azimuth_deg") or 0.0)
        el = float(c.get("elevation_deg") or 0.0)
        range_m = float(c["range_m"]) if c.get("range_m") is not None else None

        cam = SimCamera(
            uid=uid, camera_id=camera_id, name=str(c.get("name") or ""), url=url, port=port,
            color=CAMERA_COLORS[len(cams) % len(CAMERA_COLORS)], settings=s,
            lat=lat, lon=lon, alt=alt, azimuth=az, elevation=el, fov=fov,
            width=width, height=height, range_m=range_m,
            scene_fps=float(c["fps"]) if c.get("fps") else None,
            scene_quality=int(c["quality"]) if c.get("quality") else None,
        )

        # ---------------- true pose ----------------------------------- #
        r = float(s.get("gps_error_m") or 0.0)
        dz = float(s.get("altitude_error_m") or 0.0) * u_alt
        R_nom = enu_rotation(lat, lon)                      # rows E, N, U in ECEF
        off_local = np.array([r * math.sin(math.radians(bearing)),
                              r * math.cos(math.radians(bearing)), dz])
        ecef_nom = geodetic_to_ecef(lat, lon, alt)
        ecef_true = ecef_nom + off_local @ R_nom
        tlat, tlon, talt = (float(v) for v in ecef_to_geodetic(ecef_true))
        cam.true_lat, cam.true_lon, cam.true_alt = tlat, tlon, talt
        cam.gps_error_bearing_deg = bearing if r > 0 else 0.0
        cam.true_azimuth = az + float(s.get("azimuth_error_deg") or 0.0) * u_az
        cam.true_elevation = el + float(s.get("elevation_error_deg") or 0.0) * u_el
        cam.true_roll = float(s.get("roll_error_deg") or 0.0) * u_roll

        f_px = focal_from_fov(width, height, fov, s.get("fov_axis", "horizontal"))

        pos_true = frame.geodetic_to_enu(tlat, tlon, talt)
        fwd, up, right = orientation_from_az_el(frame.basis_at(tlat, tlon),
                                                cam.true_azimuth, cam.true_elevation, cam.true_roll)
        cam.cam = PinholeCamera(pos_true, fwd, up, right, width, height, f_px)

        pos_nom = frame.geodetic_to_enu(lat, lon, alt)
        cam.nominal_position = pos_nom
        nf, nu, nr = orientation_from_az_el(frame.basis_at(lat, lon), az, el, 0.0)
        cam.nominal_cam = PinholeCamera(pos_nom, nf, nu, nr, width, height, f_px)

        cams.append(cam)

    if not cams:
        raise ValueError("no usable camera in the scene")
    return Scene(name=str(raw.get("name") or "scene"), scene_id=str(raw.get("scene_id") or ""),
                 frame=frame, roi_center=center, roi_size=size, cameras=cams,
                 colour=str(raw.get("colour") or "#ffb02e"), raw=raw)
