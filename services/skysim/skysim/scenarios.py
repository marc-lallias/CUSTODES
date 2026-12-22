"""Scenarios: which simulation to run.

A scenario is one small YAML file in config/scenarios/, laid over the common
settings of config/sim_config.yaml.  It only says what makes it different, and
whether it is rendered live or played from a video (`mode`).  Its name is its
file name.  "default" is sim_config.yaml on its own, unless there is a file of
that name too.

Used by the simulator and by the recorder, which must agree on what a scenario
means: both go through load_run().
"""
from __future__ import annotations

import argparse
import logging
import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import MODES, load_config, locate, read_config_file
from .recording import content_of
from .scene import Scene, load_scene

DEFAULT = "default"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)-14s %(message)s"
PROBLEMS = (ValueError, TypeError, LookupError, OSError, yaml.YAMLError)     # what a wrong file raises


@dataclass
class Run:
    """One simulation, ready to start."""
    name: str
    files: list[Path]        # the YAML files it was read from; the last one wins
    cfg: dict
    scene: Scene
    args: argparse.Namespace

    def command_line(self) -> list[str]:
        """The arguments that make another process load this very run."""
        out = ["--scenario", self.name, "--config", self.args.config, "--log-level", self.args.log_level]
        for option in ("scene", "mode"):
            if getattr(self.args, option):
                out += [f"--{option}", getattr(self.args, option)]
        return out


def add_arguments(ap: argparse.ArgumentParser) -> None:
    env = os.environ.get
    ap.add_argument("--scenario", default=env("SKYSIM_SCENARIO") or DEFAULT,
                    help="name of a file in the config's scenarios/ folder, without .yaml (env SKYSIM_SCENARIO)")
    ap.add_argument("--mode", choices=MODES, default=env("SKYSIM_MODE") or None,
                    help="overrides the `mode` of the scenario (env SKYSIM_MODE)")
    ap.add_argument("--config", default=env("SKYSIM_CONFIG") or "config/sim_config.yaml",
                    help="the settings every scenario starts from (env SKYSIM_CONFIG)")
    ap.add_argument("--scene", help="scene file, whatever the scenario says "
                                    "(env SKYSIM_SCENE: for scenarios that do not name one)")
    ap.add_argument("--log-level", default=env("LOG_LEVEL") or "INFO")


def scenario_files(config: str | Path) -> dict[str, Path | None]:
    """Name -> file of every scenario next to `config`."""
    files = sorted(p for p in (Path(config).parent / "scenarios").glob("[!.]*") if p.suffix in (".yaml", ".yml"))
    return {DEFAULT: None, **{p.stem: p for p in files}}


def list_scenarios(config: str | Path, mode: str | None = None) -> list[dict]:
    """What there is to choose from.  A file that cannot be read is listed with its error."""
    rows, common = [], _if_exists(config)
    for name, file in scenario_files(config).items():
        try:
            cfg = load_config(common, file)
            own = read_config_file(file or common) if file or common else {}
            description = own.get("description") or ("" if file else "The settings of sim_config.yaml as they are")
            rows.append({"name": name, "mode": mode or cfg["mode"], "description": description, "error": None})
        except PROBLEMS as exc:
            rows.append({"name": name, "mode": None, "description": "", "error": str(exc)})
    return rows


def load_run(args: argparse.Namespace) -> Run:
    """Read a scenario and its scene.  Raises one of PROBLEMS if something in them is wrong."""
    known = scenario_files(args.config)
    if args.scenario not in known:
        raise ValueError(f"there is no such scenario, only: {', '.join(known)}")
    if args.mode not in (None, *MODES):
        raise ValueError(f"the mode must be {' | '.join(MODES)}, not {args.mode!r}")
    common, file = _if_exists(args.config), known[args.scenario]
    own = read_config_file(file) if file else {}
    cfg = load_config(common, file)
    cfg["mode"] = args.mode or cfg["mode"]
    # SKYSIM_SCENE is the scene this installation shares with its hub; a scenario
    # that names its own scene means it.
    scene = args.scene or (None if own.get("scene") else os.environ.get("SKYSIM_SCENE"))
    if scene:
        cfg["scene"] = locate(scene, common)
    run = Run(args.scenario, [f for f in (common, file) if f], cfg, load_scene(cfg["scene"], cfg), args)
    if cfg["mode"] == "recorded":
        content_of(cfg, run.scene)           # raises if this cannot be recorded
    return run


def _if_exists(config: str | Path) -> Path | None:
    if Path(config).exists():
        return Path(config)
    logging.getLogger("skysim").warning("config %s not found: using built-in defaults", config)
    return None
