"""What the viewer says when there is little or nothing to draw: warming up, a quiet sky, a stalled service."""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "viewer"))
import debug_viewer as dv  # noqa: E402

from detector.snapshot import read_snapshot, write_snapshot  # noqa: E402
from tools.offline import run_offline  # noqa: E402
from tools.synth import demo_scene  # noqa: E402


def empty_sky():
    scene = demo_scene(sparkles=0, t0=1000.0)
    scene.objects = []
    return scene


def test_a_warming_camera_says_how_many_frames_are_still_to_go(tmp_path):
    results, _ = run_offline(demo_scene(sparkles=0, t0=1000.0), ticks=14, debug=True)
    early, late = results[3], results[11]
    assert {r.note for r in early.rays.values()} == {"warming"}
    assert max(r.warming for r in early.rays.values()) > max(r.warming for r in late.rays.values()) > 0
    write_snapshot(tmp_path / "latest.npz", early)
    meta = read_snapshot(tmp_path / "latest.npz").meta
    texts = [dv.describe_camera(r) for r in meta["rays"].values()]
    assert all(t.startswith("warming up: ") and "more frame(s)" in t for t in texts)


def test_a_quiet_camera_says_how_far_below_the_bar_it_is(tmp_path):
    results, _ = run_offline(empty_sky(), ticks=70, debug=True)
    tick = results[-1]
    assert {r.note for r in tick.rays.values()} == {"still"}
    assert all(0.0 < r.best < r.bar == 6.0 for r in tick.rays.values())
    write_snapshot(tmp_path / "latest.npz", tick)
    meta = read_snapshot(tmp_path / "latest.npz").meta
    assert all(dv.describe_camera(r).startswith("quiet: strongest spot ") and dv.describe_camera(r).endswith("needs 6")
               for r in meta["rays"].values())


def test_a_camera_with_rays_says_how_strong_its_best_spot_was():
    results, _ = run_offline(demo_scene(sparkles=0, t0=1000.0), ticks=45, debug=True)
    seen = [r for r in results[-1].rays.values() if r.cast]
    assert seen and all(r.best > r.bar for r in seen)
    assert all("strongest spot" in dv.describe_camera({"note": "", "best": r.best, "bar": r.bar}) for r in seen)


def test_older_snapshots_without_the_new_keys_still_read():
    assert dv.describe_camera({"cast": 0, "matched": 0, "note": "still"}) == "quiet"
    assert dv.describe_camera({"cast": 3, "matched": 3, "note": ""}) == ""
    assert dv.describe_camera({"note": "flood"}).startswith("whole picture changed")


def test_the_heartbeat_tells_a_quiet_sky_from_a_stalled_service():
    live, colour = dv.heartbeat(0.6)
    assert live.startswith("live") and colour == "#1b7f3b"
    stalled, colour = dv.heartbeat(25.0)
    assert stalled.startswith("NOT UPDATING") and "debug.enabled" not in stalled and colour == "#b00020"
    assert "running" in stalled and "folder" in stalled
    missing, _ = dv.heartbeat(None)
    assert "debug.enabled" in missing


def test_the_viewer_reports_that_it_is_alive_and_when_it_is_not(tmp_path, capsys):
    results, _ = run_offline(demo_scene(sparkles=0, t0=1000.0), ticks=45, debug=True)
    path = tmp_path / "latest.npz"
    write_snapshot(path, results[-1])
    viewer = dv.DebugViewer(tmp_path, {"rays", "hits"}, off_screen=True, window=(640, 400))
    assert viewer.refresh() and viewer.drawn == 1
    assert not viewer.refresh() and viewer.drawn == 1               # nothing new: not drawn again
    viewer._pulse()
    line = capsys.readouterr().out
    assert "live: newest snapshot" in line and "1 snapshot(s) drawn" in line and "detection(s)" in line
    old = time.time() - 40
    os.utime(path, (old, old))
    viewer._reported = 0.0
    viewer._pulse()
    assert "NOT UPDATING" in capsys.readouterr().out
