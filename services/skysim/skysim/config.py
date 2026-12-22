"""Configuration: built-in defaults, then config/sim_config.yaml, then the scenario.

Every key is documented in config/sim_config.yaml.  Anything missing from a file
falls back to the layer below it, so a scenario only holds what makes it
different (see scenarios.py).
"""
from __future__ import annotations

import copy
import logging
import math
import os
import re
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("skysim.config")

MODES = ("live", "recorded")
SHAPES = ("sphere", "drone", "plane", "box")
TRAJECTORIES = ("wander", "straight", "circle")

DEFAULTS: dict[str, Any] = {
    "description": "",
    "mode": "live",
    "recording": {"duration_s": 60.0, "dir": "/app/output/recordings"},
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
MAY_BE_RANGE = {"size_m", "speed_mps"}          # a number, or [min, max] to draw one from
CUSTOM_OBJECT = {"id": "", "shape": "", "size_m": 0, "speed_mps": 0, "color": "", "trajectory": "", "turn_rate_deg_s": 0,
                 "max_climb_deg": 0, "start_enu": [0, 0, 0], "heading_deg": 0, "circle_radius_m": 0}


def deep_merge(base: dict, override: dict, path: str = "") -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        where = f"{path}.{key}" if path else str(key)
        if key not in out:
            log.warning("unknown config key %r - check the spelling", where)
            out[key] = copy.deepcopy(value)
        elif where in FREE_FORM:
            out[key] = copy.deepcopy(value)
        elif isinstance(out[key], dict) and value is None:
            pass                        # a section with every line commented out changes nothing
        elif isinstance(value, dict) and isinstance(out[key], dict):
            out[key] = deep_merge(out[key], value, where)
        else:
            out[key] = copy.deepcopy(value)
    return out


def locate(path: str, config_file: Path | None) -> str:
    """A path given relative to the current folder or, failing that, to the config file."""
    if config_file is not None and not Path(path).exists() and (config_file.parent / path).exists():
        return str(config_file.parent / path)
    return str(path)


def read_config_file(path: str | Path) -> dict:
    """One YAML file as written, with its paths made independent of where it is read from."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"config file not found: {p}")
    with open(p, encoding="utf-8") as f:            # the file itself: yaml then names it in its errors
        user = yaml.safe_load(f) or {}
    if not isinstance(user, dict):
        raise ValueError(f"{p}: top level must be a mapping")
    if user.get("scene"):
        user["scene"] = locate(user["scene"], p)
    recording = user.get("recording")
    if isinstance(recording, dict) and recording.get("dir"):
        recording["dir"] = os.path.normpath(p.parent / recording["dir"])     # an absolute dir stays as it is
    return user


def load_config(*paths: str | Path | None) -> dict:
    """The defaults with every file laid over them in turn; the last one wins."""
    cfg = copy.deepcopy(DEFAULTS)
    for path in paths:
        if path:
            cfg = deep_merge(cfg, read_config_file(path))
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    """Raise a ValueError that names the wrong key, before anything is started with this config."""
    _check_numbers(cfg, DEFAULTS, "")
    _one_of("mode", cfg["mode"], MODES)
    if float(cfg["recording"]["duration_s"]) <= 0:
        raise ValueError("recording.duration_s must be > 0")
    c = cfg["cameras"]
    for uid, override in (c["overrides"] or {}).items():
        _check_numbers(override or {}, DEFAULTS["cameras"], f"cameras.overrides.{uid}.")
    _one_of("cameras.format", c["format"], ("jpeg", "png", "raw"))
    _one_of("cameras.fov_axis", c["fov_axis"], ("horizontal", "vertical", "diagonal"))
    if float(c["gps_error_m"]) < 0:
        raise ValueError("cameras.gps_error_m must be >= 0")
    o = cfg["objects"]
    _one_of("objects.zone.mode", o["zone"]["mode"], ("coverage", "scene", "box"))
    if int(o["count"]) < 0:
        raise ValueError("objects.count must be >= 0")
    _check_object("objects.", o)
    custom = o["custom"] or []
    if not isinstance(custom, list) or not all(isinstance(spec, dict) for spec in custom):
        raise ValueError("objects.custom must be a list of objects, each one starting with a dash")
    for i, spec in enumerate(custom):
        where = f"objects.custom[{i}]."
        for key in sorted(spec.keys() - CUSTOM_OBJECT.keys()):
            log.warning("unknown config key %r - check the spelling", where + key)
        _check_numbers({k: v for k, v in spec.items() if v is not None}, CUSTOM_OBJECT, where)
        _check_object(where, spec)


def _check_object(where: str, spec: dict) -> None:
    _one_of(where + "shape", spec.get("shape", SHAPES[0]), SHAPES)
    _one_of(where + "trajectory", spec.get("trajectory", TRAJECTORIES[0]), TRAJECTORIES)
    color = spec.get("color", "auto")
    if color != "auto" and not re.fullmatch("#?([0-9a-fA-F]{3}){1,2}", str(color)):
        raise ValueError(f'{where}color must be auto or "#rrggbb" (with the quotes), got {color!r}')


def _one_of(where: str, value, allowed: tuple) -> None:
    if value not in allowed:
        raise ValueError(f"{where} must be {' | '.join(allowed)}, got {value!r}")


def _check_numbers(values: dict, like: dict, where: str) -> None:
    """Whatever is a number, or a list of numbers, in `like` has to be one in `values` too."""
    for key in values.keys() & like.keys():
        value, example, name = values[key], like[key], where + key
        if name in FREE_FORM or name == "seed":            # seed: null = different every time
            continue
        if isinstance(example, dict):
            if not isinstance(value, dict):
                raise ValueError(f"{name} must hold settings, got {value!r}")
            _check_numbers(value, example, name + ".")
        elif isinstance(example, list):
            if not (isinstance(value, list) and len(value) == len(example) and all(map(_is_number, value))):
                raise ValueError(f"{name} must be a list of {len(example)} numbers, got {value!r}")
        elif isinstance(example, (int, float)) and not isinstance(example, bool) and not _is_number(value):
            if key not in MAY_BE_RANGE:
                raise ValueError(f"{name} must be a number, got {value!r}")
            if not (isinstance(value, list) and len(value) == 2 and all(map(_is_number, value))):
                raise ValueError(f"{name} must be a number or [min, max], got {value!r}")


def _is_number(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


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
