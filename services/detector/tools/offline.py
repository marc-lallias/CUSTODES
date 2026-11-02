"""Run the detector on the synthetic sky with no network and no clock.

Frames are rendered, JPEG-compressed and decoded exactly as they would be
live, then handed straight to `Detector.process`. Deterministic, so the unit
tests, the benchmark and the tolerance sweep all use it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from detector.backend import get_backend  # noqa: E402
from detector.config import Config  # noqa: E402
from detector.detect import Detector  # noqa: E402
from detector.hub_source import decode_gray  # noqa: E402
from tools.synth import SynthScene  # noqa: E402


def make_detector(scene: SynthScene, config: dict | None = None) -> Detector:
    cfg = Config.from_dict(config or {})
    detector = Detector(cfg, get_backend(cfg.backend, cfg.device))
    detector.configure(scene.scene_view(), [scene.camera_view(c) for c in scene.cameras])
    return detector


def frames_at(scene: SynthScene, n: int, fps: float = 10.0, jpeg: bool = True):
    """Every camera's frame number n, and the instant the group stands for."""
    t = scene.t0 + n / fps
    phases = [c.phase_s for c in scene.cameras]
    images = {}
    for cam in scene.cameras:
        image = scene.render(cam, t + cam.phase_s, n)
        images[cam.uid] = decode_gray(scene.jpeg(image)) if jpeg else image
    return images, t + (min(phases) + max(phases)) / 2.0


def run_offline(scene: SynthScene, config: dict | None = None, ticks: int = 60,
                fps: float = 10.0, debug: bool = False, jpeg: bool = True):
    """Returns (results, detector)."""
    detector = make_detector(scene, config)
    results = []
    for n in range(ticks):
        images, ts = frames_at(scene, n, fps, jpeg)
        results.append(detector.process(images, ts, debug=debug))
    return results, detector
