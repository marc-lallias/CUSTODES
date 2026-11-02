"""Configuration: built-in defaults deep-merged with the user's YAML file.

Every key is documented in config/sim_config.yaml.  Anything missing from the
user's file falls back to the defaults below, so the file can stay short.
"""
from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("skysim.config")

DEFAULTS: dict[str, Any] = {
    "scene": "/app/scenes/scene-1.json",
    "seed": 42,
    "network": {"bind_host": "0.0.0.0", "viewer_port": 8090, "ws_compression": False},
    "cameras": {
        "include_disabled": False,
        "gps_error_m": 0.0,
        "altitude_error_m": 0.0,
        "azimuth_error_deg": 0.0,
        "elevation_error_deg": 0.0,
        "roll_error_deg": 0.0,
        "fov_axis": "horizontal",
        "fps": 15.0,
        "jpeg_quality": 80,
        "format": "jpeg",
        "hub_can_override": False,
        "always_capture": False,
        "synchronized": True,
        "clock_offset_ms": 0.0,
        "timestamp_jitter_ms": 0.0,
        "overrides": {},
    },
    "objects": {
        "count": 3,
        "shape": "drone",
        "size_m": 12.0,
        "speed_mps": 25.0,
        "color": "#2b2f33",
        "trajectory": "wander",
        "turn_rate_deg_s": 15.0,
        "max_climb_deg": 20.0,
        "zone": {
            "mode": "coverage",
            "min_cameras": 2,
            "min_altitude_m": 150.0,
            "max_altitude_m": 3000.0,
            "box_center": [0.0, 0.0, 1500.0],
            "box_size": [4000.0, 4000.0, 2000.0],
        },
        "custom": [],
    },
    "image": {
        "noise_sigma": 3.0,
        "salt_pepper": 0.0,
        "blur_sigma_px": 0.6,
        "brightness_flicker": 0.0,
        "min_mesh_px": 6.0,
    },
    "world": {
        "ground_altitude_m": -2.0,
        "ground_half_size_m": 12000.0,
        "ground_texture_px": 4096,
        "ground_image": None,
        "ground_image_bounds": None,
        "sky_grid": True,
        "sky_px_per_deg": 17,
        "sun_azimuth_deg": 160.0,
        "sun_elevation_deg": 50.0,
        "landmarks": "default",
    },
    "viewer": {
        "enabled": True,
        "fps": 10.0,
        "width": 1280,
        "height": 720,
        "preview_width": 480,
        "preview_fps": 8.0,
    },
    "truth": {"log_file": None},
}

# keys whose change can be applied while running (others need a restart)
LIVE_SECTIONS = ("image", "objects")


FREE_FORM = {"cameras.overrides", "objects.custom", "world.landmarks"}


def deep_merge(base: dict, override: dict, path: str = "") -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        where = f"{path}.{key}" if path else str(key)
        if key not in out:
            log.warning("unknown config key %r - check the spelling", where)
            out[key] = copy.deepcopy(value)
        elif where in FREE_FORM:
            out[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(out[key], dict):
            out[key] = deep_merge(out[key], value, where)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: str | Path | None) -> dict:
    user: dict = {}
    if path:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"config file not found: {p}")
        user = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if not isinstance(user, dict):
            raise ValueError(f"{p}: top level must be a mapping")
    cfg = deep_merge(DEFAULTS, user)
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    c = cfg["cameras"]
    if c["format"] not in ("jpeg", "png", "raw"):
        raise ValueError("cameras.format must be jpeg | png | raw")
    if c["fov_axis"] not in ("horizontal", "vertical", "diagonal"):
        raise ValueError("cameras.fov_axis must be horizontal | vertical | diagonal")
    if float(c["gps_error_m"]) < 0:
        raise ValueError("cameras.gps_error_m must be >= 0")
    o = cfg["objects"]
    if o["shape"] not in ("sphere", "drone", "plane", "box"):
        raise ValueError("objects.shape must be sphere | drone | plane | box")
    if o["trajectory"] not in ("wander", "straight", "circle"):
        raise ValueError("objects.trajectory must be wander | straight | circle")
    if o["zone"]["mode"] not in ("coverage", "scene", "box"):
        raise ValueError("objects.zone.mode must be coverage | scene | box")
    if int(o["count"]) < 0:
        raise ValueError("objects.count must be >= 0")


def camera_settings(cfg: dict, uid: str, camera_id: str) -> dict:
    """Global camera settings with the per-camera override applied (by camera_id or uid)."""
    base = {k: v for k, v in cfg["cameras"].items() if k != "overrides"}
    overrides = cfg["cameras"].get("overrides") or {}
    for key in (uid, camera_id):
        if key in overrides and overrides[key]:
            base.update(overrides[key])
    return base


def value_or_range(value, rng) -> float:
    """A config value that may be a number or [min, max]."""
    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise ValueError(f"expected a number or [min, max], got {value!r}")
        lo, hi = float(value[0]), float(value[1])
        return float(rng.uniform(min(lo, hi), max(lo, hi)))
    return float(value)
