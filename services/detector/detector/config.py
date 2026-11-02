"""The one config file.

Everything the service can be told lives in a single YAML file (config.yaml is
the commented reference). This module turns it into plain dataclasses and
refuses anything it does not understand: a misspelt key is an error with a
suggestion, not a silently ignored line.

Values may use ${NAME} or ${NAME:-default} to pick something up from the
environment, which is how docker-compose points the service at the hub and the
dashboard without a second config mechanism.
"""
from __future__ import annotations

import dataclasses
import difflib
import os
import re
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml


class ConfigError(ValueError):
    """The config file is wrong; the message says where and why."""


# -- sections ----------------------------------------------------------------
@dataclass
class MotionConfig:
    threshold: float | str = "auto"     # change that counts: "auto" = 1.5 x the camera's noise, or grey levels (the C++: 2)
    background_alpha: float = 0.1       # compared with: 1 = the previous frame (the C++); <1 = running average
    memory_s: float = 0.3               # changes are added up over this long (the C++: for ever, .inf)
    cap: float = 5.0                    # most one frame may add, in units of the camera's noise (0 = no limit, the C++)
    sigma: float = 6.0                  # how far above its fog a camera's evidence must stand
    pool: int = 1                       # keep the sums at 1/pool resolution (2 = less CPU, a little less sensitive)
    decode_reduce: int = 1              # decode JPEGs at 1/1, 1/2, 1/4 or 1/8 size
    max_rays_per_camera: int = 16       # strongest spots per camera that cast a ray each tick
    max_motion_fraction: float = 0.25   # more of the image than this changing = skip the frame
    reset_after_s: float = 2.0          # forget the reference frame after a gap this long
    compare_frames: int = 1             # no longer used; accepted so that older config files still load
    ray_block: int | str = "auto"       # no longer used; accepted so that older config files still load


@dataclass
class RaysConfig:
    min_range_m: float = 20.0           # ignore anything closer to a camera than this
    max_range_m: float | None = None    # cut every ray at this length (None = no cut)
    use_hub_range: bool = False         # True = also stop each ray at its camera's range_m from the hub


@dataclass
class RealtimeConfig:
    sync_tolerance_s: float = 0.10      # frames this close in time count as simultaneous
    max_frame_age_s: float = 0.5        # older than this when its turn comes = dropped
    max_wait_s: float | None = None     # how long a ready set waits for missing cameras
    min_cameras: int | None = None      # fewest cameras worth a tick (None = hit_threshold)
    buffer_frames: int = 8              # frames kept per camera while they wait

    def wait_s(self) -> float:
        return self.sync_tolerance_s if self.max_wait_s is None else self.max_wait_s


@dataclass
class HubConfig:
    url: str = "ws://localhost:8765"
    cameras: str | list = "*"           # "*" or a list of uids / labels
    scenes: str | list = "*"            # "*" or a list of scene ids / names
    max_fps: float | None = None        # ask the hub to send no faster than this
    reconnect_min_s: float = 1.0
    reconnect_max_s: float = 30.0
    ping_every_s: float = 10.0          # clock-offset measurement


@dataclass
class GridConfig:
    center: list | None = None          # None = the scene's own box, from the hub
    size: list | float | None = None


@dataclass
class HeatConfig:
    half_life_s: float = 3.0            # 0 = no heat map
    max_voxels: int = 2000


@dataclass
class DebugConfig:
    enabled: bool = False               # write snapshots for viewer/debug_viewer.py
    dump_dir: str = "debug"
    max_hz: float = 2.0                 # at most this many snapshots per second
    history: int = 0                    # extra numbered snapshots to keep (0 = latest only)


@dataclass
class LogConfig:
    level: str = "INFO"
    stats_every_s: float = 10.0


@dataclass
class Config:
    # -- the three that matter most ---------------------------------------
    voxel_size: float = 10.0            # metres. Bigger = more forgiving, coarser
    hit_threshold: int = 2              # cameras that must agree on a voxel
    floor_voxels: int = 2               # voxel layers above the ground to ignore
    confirm_ticks: int = 2              # ticks in a row before a detection is reported
    min_agreement: float = 0.6          # share of the cameras that can see a voxel that must agree
    # -- where the maths runs ---------------------------------------------
    backend: str = "numpy"              # numpy | torch
    device: str = "auto"                # torch only: auto | cpu | cuda | cuda:0 | mps
    geodesy: str = "wgs84"              # wgs84 = place cameras from GPS, exactly | flat = the hub's enu as it is
    # -- the rest ---------------------------------------------------------
    motion: MotionConfig = field(default_factory=MotionConfig)
    rays: RaysConfig = field(default_factory=RaysConfig)
    realtime: RealtimeConfig = field(default_factory=RealtimeConfig)
    hub: HubConfig = field(default_factory=HubConfig)
    grid: GridConfig = field(default_factory=GridConfig)
    heat: HeatConfig = field(default_factory=HeatConfig)
    debug: DebugConfig = field(default_factory=DebugConfig)
    log: LogConfig = field(default_factory=LogConfig)
    outputs: list = field(default_factory=lambda: [{"type": "dashboard",
                                                    "url": "http://localhost:5000"}])

    def min_cameras(self) -> int:
        return self.realtime.min_cameras or self.hit_threshold

    # -- building ----------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict | None) -> Config:
        cfg = _build(cls, data or {}, "config")
        cfg.validate()
        return cfg

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    # -- sanity ------------------------------------------------------------
    def validate(self) -> None:
        def need(ok: bool, message: str) -> None:
            if not ok:
                raise ConfigError(message)

        need(self.voxel_size > 0, "voxel_size must be positive (metres)")
        need(self.hit_threshold >= 1, "hit_threshold must be at least 1 (cameras)")
        need(self.floor_voxels >= 0, "floor_voxels cannot be negative")
        need(self.confirm_ticks >= 1, "confirm_ticks must be at least 1")
        need(0.0 <= self.min_agreement <= 1.0, "min_agreement must be between 0 and 1")
        need(self.backend in ("numpy", "torch"), "backend must be 'numpy' or 'torch'")
        need(self.geodesy in ("wgs84", "flat"), "geodesy must be 'wgs84' or 'flat'")

        m = self.motion
        need(m.threshold == "auto" or (not isinstance(m.threshold, str) and m.threshold > 0),
             "motion.threshold must be 'auto' or a positive number of grey levels")
        need(0 < m.background_alpha <= 1, "motion.background_alpha must be in (0, 1]")
        need(m.memory_s >= 0, "motion.memory_s cannot be negative")
        need(m.cap >= 0, "motion.cap cannot be negative")
        need(m.sigma > 0, "motion.sigma must be positive")
        need(m.pool in (1, 2, 4), "motion.pool must be 1, 2 or 4")
        need(m.decode_reduce in (1, 2, 4, 8), "motion.decode_reduce must be 1, 2, 4 or 8")
        need(m.max_rays_per_camera >= 1, "motion.max_rays_per_camera must be at least 1")
        need(0 < m.max_motion_fraction <= 1, "motion.max_motion_fraction must be in (0, 1]")

        r = self.rays
        need(r.min_range_m >= 0, "rays.min_range_m cannot be negative")
        need(r.max_range_m is None or r.max_range_m > r.min_range_m,
             "rays.max_range_m must be larger than rays.min_range_m")

        t = self.realtime
        need(t.sync_tolerance_s > 0, "realtime.sync_tolerance_s must be positive")
        need(t.max_frame_age_s > 0, "realtime.max_frame_age_s must be positive")
        need(t.wait_s() >= 0, "realtime.max_wait_s cannot be negative")
        need(t.wait_s() < t.max_frame_age_s,
             "realtime.max_wait_s (default: sync_tolerance_s) must be shorter than "
             "max_frame_age_s, or frames would go stale while waiting")
        need(t.buffer_frames >= 2, "realtime.buffer_frames must be at least 2")
        need(self.min_cameras() >= 1, "realtime.min_cameras must be at least 1")

        need(self.hub.url.startswith(("ws://", "wss://")),
             f"hub.url must start with ws:// or wss:// (got {self.hub.url!r})")
        need(self.heat.half_life_s >= 0, "heat.half_life_s cannot be negative")
        need(self.debug.max_hz > 0, "debug.max_hz must be positive")
        need(isinstance(self.outputs, list), "outputs must be a list")
        for n, out in enumerate(self.outputs):
            need(isinstance(out, dict) and out.get("type"),
                 f"outputs[{n}] needs a 'type' (e.g. dashboard, jsonl)")


def load_config(path: str | os.PathLike) -> Config:
    """Read the YAML file at `path`."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc.strerror}") from exc
    try:
        data = yaml.safe_load(_expand_env(text))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}") from exc
    if data is not None and not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return Config.from_dict(data)


# -- helpers -----------------------------------------------------------------
_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand_env(text: str) -> str:
    """${NAME} and ${NAME:-default}. An unset name with no default is an error."""
    def swap(match: re.Match) -> str:
        name, default = match.group(1), match.group(2)
        value = os.environ.get(name)
        if value is None or value == "":
            if default is None:
                raise ConfigError(f"config uses ${{{name}}} but {name} is not set")
            return default
        return value

    # Comment lines are left alone so the reference file can mention ${...}.
    return "\n".join(line if line.lstrip().startswith("#") else _ENV.sub(swap, line)
                     for line in text.splitlines())


def _build(cls, data: Any, where: str):
    """Fill dataclass `cls` from a dict, complaining about anything unexpected."""
    if not isinstance(data, dict):
        raise ConfigError(f"{where} must be a mapping, got {type(data).__name__}")
    hints = typing.get_type_hints(cls)
    known = {f.name for f in dataclasses.fields(cls)}
    for key in data:
        if key not in known:
            close = difflib.get_close_matches(str(key), known, n=1)
            hint = f" (did you mean {close[0]!r}?)" if close else ""
            raise ConfigError(f"{where}: unknown key {key!r}{hint}")
    values = {}
    for key, raw in data.items():
        kind = hints[key]
        here = f"{where}.{key}" if where != "config" else key
        if dataclasses.is_dataclass(kind):
            values[key] = _build(kind, raw if raw is not None else {}, here)
        else:
            values[key] = _coerce(raw, kind, here)
    return cls(**values)


def _coerce(value: Any, kind: Any, where: str) -> Any:
    """Check `value` against the annotation, turning 2 into 2.0 where a float is wanted."""
    options = typing.get_args(kind) if _is_union(kind) else (kind,)
    if value is None:
        if type(None) in options:
            return None
        raise ConfigError(f"{where} cannot be empty")
    for option in options:
        option = typing.get_origin(option) or option
        if option is float and isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if option is int and isinstance(value, int) and not isinstance(value, bool):
            return value
        if option in (bool, str, list, dict) and isinstance(value, option):
            return value
    wanted = " or ".join(getattr(o, "__name__", str(o)) for o in options if o is not type(None))
    raise ConfigError(f"{where} should be {wanted}, got {value!r}")


def _is_union(kind: Any) -> bool:
    return typing.get_origin(kind) in (typing.Union, types.UnionType)


def in_container() -> bool:
    """True inside a Docker container."""
    return os.path.exists("/.dockerenv")


def container_hint(url: str, in_docker: bool | None = None) -> str | None:
    """A sentence to print when a connection to `url` fails, if `url` is the classic
    mistake: inside a container, localhost is the container itself, not the computer
    it runs on (and not the other container either)."""
    if in_docker is None:
        in_docker = in_container()
    if in_docker and urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1"):
        return ("inside a container, 127.0.0.1 / localhost is the container itself, not the computer it "
                "runs on (unless it uses host networking). Hub or dashboard on this computer: use "
                "host.docker.internal. In another container of the same compose project: use its "
                "service name, e.g. ws://hub:8765.")
    return None
