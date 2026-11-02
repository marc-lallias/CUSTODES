"""The detector on a synthetic sky where the truth is known. No network."""
import numpy as np
import pytest

from tools.demo import score
from tools.offline import make_detector, run_offline
from tools.synth import FlyingObject, SynthCamera, SynthScene, demo_scene, line

TICKS = 100     # 10 s at 10 fps: 3 s for the cameras to learn their background, the rest is scored


def sky(**kw):
    return demo_scene(t0=1000.0, **kw)


def test_objects_are_placed_where_they_really_are():
    scene = sky(sparkles=0)
    results, _ = run_offline(scene, ticks=TICKS)
    s = score(results, scene, 10.0)
    assert s["ticks"] >= 50
    assert s["false_detections"] <= 8                   # a ray to one object can graze another camera's view of the other
    names = {cam.name for cam in scene.cameras}
    assert all(len(d.cameras) >= d.hits >= 2 and set(d.cameras) <= names for r in results for d in r.detections)
    for name, obj in s["objects"].items():
        assert obj["found"] >= 0.95, name
        assert obj["median_error_m"] < 8.0, name        # they fly 4 m per tick; 0.3 s of added-up changes trail a little
        assert obj["max_error_m"] < 20.0, name


def test_nothing_is_reported_before_the_cameras_know_their_background():
    results, _ = run_offline(sky(sparkles=0), ticks=45)
    first = next(n for n, r in enumerate(results) if r.detections)
    assert first == 32                                  # 30 frames warming, then two ticks in a row
    assert all(r.note == "warming" for r in results[10].rays.values())


def test_one_camera_alone_gives_lone_rays_and_no_detection():
    results, _ = run_offline(sky(cameras=1, sparkles=0), ticks=70)
    cast = sum(r.cast for res in results for r in res.rays.values())
    lone = sum(r.lone for res in results for r in res.rays.values())
    assert cast > 50 and lone == cast
    assert not any(res.detections or len(res.voxels) for res in results)


def test_the_cap_keeps_one_frame_flashes_from_passing_for_objects():
    counts = {}
    for cap in (5.0, 0.0):
        scene = sky(sparkles=2)                         # two bright one-frame flashes per frame in every camera
        results, _ = run_offline(scene, {"motion": {"cap": cap}}, ticks=TICKS)
        s = score(results, scene, 10.0)
        assert all(o["found"] >= 0.95 for o in s["objects"].values())
        counts[cap] = s["false_detections"]
    assert counts[5.0] < counts[0.0] / 3


def test_hit_value_counts_cameras():
    results, _ = run_offline(sky(sparkles=0), {"hit_threshold": 4}, ticks=70)
    found = [d for r in results for d in r.detections]
    assert found and all(d.hits == 4 for d in found)
    assert all((r.hits == 4).all() for r in results)
    none, _ = run_offline(sky(sparkles=0), {"hit_threshold": 5}, ticks=70)
    assert not any(r.detections for r in none)


def low_scene():
    cameras = [SynthCamera("cam_1", "one", (-600.0, -600.0, 0.0), 45.0, 15.0),
               SynthCamera("cam_2", "two", (600.0, -600.0, 0.0), 315.0, 15.0),
               SynthCamera("cam_3", "three", (0.0, 700.0, 0.0), 180.0, 15.0)]
    low = FlyingObject("low", line((-150.0, -100.0, 14.0), (30.0, 20.0, 0.0)), radius_m=5.0)
    return SynthScene(cameras=cameras, objects=[low], t0=1000.0)


def test_floor_voxels_hide_what_is_near_the_ground():
    scene = low_scene()
    seen, _ = run_offline(scene, {"floor_voxels": 0}, ticks=80)
    assert score(seen, scene, 10.0)["objects"]["low"]["found"] > 0.8
    assert all(d.position[2] < 30.0 for r in seen for d in r.detections)
    # A voxel is judged through its footprint in each picture, so the floor is sharp to
    # within one voxel: this object reaches up to 19 m, and a 30 m floor hides it for good.
    hidden, _ = run_offline(low_scene(), {"floor_voxels": 3}, ticks=80)
    assert not any(r.detections for r in hidden)
    assert all((r.voxels[:, 2] >= 3).all() for r in hidden)


def test_confirm_ticks_holds_back_the_first_sightings():
    first = {}
    for needed in (1, 3):
        results, _ = run_offline(sky(sparkles=0), {"confirm_ticks": needed}, ticks=45)
        first[needed] = next(n for n, r in enumerate(results) if r.detections)
    assert first[3] == first[1] + 2
    assert all(d.seen >= 3 for d in results[-1].detections)


def test_grid_can_be_narrowed_in_the_config():
    info = make_detector(sky(), {"grid": {"center": [0, 0, 400], "size": [800, 800, 800]}}).info()
    assert info["dims"] == [80, 80, 80]
    assert info["descriptor"]["size"] == 1500.0             # what the hub (and dashboard) still use


def test_detector_says_what_its_voxel_size_tolerates():
    small = make_detector(sky(), {"voxel_size": 10.0}).info()
    large = make_detector(sky(), {"voxel_size": 40.0}).info()
    assert small["dims"] == [150, 150, 150] and small["floor_m"] == 20.0
    assert small["tolerance"]["position_m"] == 5.0 and large["tolerance"]["position_m"] == 20.0
    assert large["tolerance"]["angle_deg"] > 3.9 * small["tolerance"]["angle_deg"]
    assert small["tolerance"]["max_speed_mps"] == 50.0
    assert "10 m voxels tolerate" in small["tolerance"]["summary"]


def test_previous_frame_differencing_is_available_as_in_the_cpp():
    """background_alpha 1 and no cap: the C++ front end. Fine for objects that move a pixel or more per frame."""
    scene = sky(sparkles=0)
    results, _ = run_offline(scene, {"motion": {"background_alpha": 1.0, "cap": 0.0}}, ticks=60)
    assert next(n for n, r in enumerate(results) if r.detections) == 12     # only the 10 frames every camera watches
    assert all(o["found"] >= 0.9 for o in score(results, scene, 10.0, warmup_s=2.0)["objects"].values())


def test_torch_backend_gives_the_same_detections():
    pytest.importorskip("torch")
    a, _ = run_offline(sky(sparkles=0), {"backend": "numpy"}, ticks=50)
    b, _ = run_offline(sky(sparkles=0), {"backend": "torch", "device": "cpu"}, ticks=50)
    assert sum(len(r.detections) for r in a) > 20
    for ra, rb in zip(a, b):
        assert len(ra.detections) == len(rb.detections)
        for da, db in zip(ra.detections, rb.detections):
            assert np.allclose(da.position, db.position, atol=0.5) and da.hits == db.hits


def test_a_ghost_where_the_rays_to_two_objects_cross_is_dropped(monkeypatch):
    """Three cameras, two objects: the ray to one passes the other camera's ray to the other, and two
    cameras 'agree' on empty sky. The ghost rests only on spots that belong to the real objects."""
    scene = sky(cameras=3, sparkles=0)
    results, _ = run_offline(scene, ticks=TICKS)
    s = score(results, scene, 10.0)
    assert all(o["found"] >= 0.95 for o in s["objects"].values())
    assert s["false_detections"] <= 3
    from detector.detect import Detector
    monkeypatch.setattr(Detector, "_without_ghosts", lambda self, groups: groups)
    unfiltered, _ = run_offline(scene, ticks=TICKS)
    assert score(unfiltered, scene, 10.0)["false_detections"] > 20
