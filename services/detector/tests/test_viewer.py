"""Debug snapshots, and the viewer drawing them off screen."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from detector.snapshot import read_snapshot, write_snapshot
from tools.offline import run_offline
from tools.synth import demo_scene

ROOT = Path(__file__).resolve().parents[1]


def a_tick(debug=True):
    results, _ = run_offline(demo_scene(sparkles=0, t0=1000.0), ticks=45, debug=debug)
    return results[-1]


def test_snapshot_round_trip(tmp_path):
    tick = a_tick()
    write_snapshot(tmp_path / "latest.npz", tick)
    snap = read_snapshot(tmp_path / "latest.npz")
    assert len(snap.ray_dir) == sum(r.cast for r in tick.rays.values()) > 8
    assert int(snap.ray_matched.sum()) == sum(r.matched for r in tick.rays.values())
    assert (snap.vox_ijk == tick.voxels).all() and len(snap.heat) == len(tick.heat) > 0
    assert snap.meta["grid"]["tolerance"]["position_m"] == 5.0
    assert len(snap.meta["detections"]) == len(tick.detections) >= 2
    assert (tmp_path / "latest.npz").stat().st_size < 200_000  # small: voxels per ray are not stored
    assert not list(tmp_path.glob("*.tmp"))


def test_with_debug_off_no_rays_are_kept():
    tick = a_tick(debug=False)
    assert all(r.dirs is None and r.is_matched is None for r in tick.rays.values())


@pytest.mark.parametrize("show", ["all", "rays,hits,tolerance", "coverage,lone", "none"])
def test_viewer_draws_a_snapshot_off_screen(tmp_path, show):
    pytest.importorskip("pyvista")
    from PIL import Image

    write_snapshot(tmp_path / "latest.npz", a_tick())
    out = tmp_path / "view.png"
    done = subprocess.run([sys.executable, str(ROOT / "viewer" / "debug_viewer.py"), "--dir", str(tmp_path),
                           "--show", show, "--screenshot", str(out), "--window", "800x600"],
                          capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr[-2000:]
    image = np.asarray(Image.open(out).convert("RGB"))
    assert image.shape == (600, 800, 3)
    drawn = (image != 255).any(axis=2).mean()                  # share of pixels that are not background
    assert drawn > 0.01
