"""Larger voxels tolerate worse calibration: the property, measured."""
import pytest

from detector import tolerance
from tools.demo import score
from tools.offline import run_offline
from tools.synth import demo_scene
from tools.tolerance_sweep import agreement_rate


def test_the_numbers_shown_on_the_dashboard():
    assert tolerance.position_tolerance_m(10.0) == 5.0
    assert tolerance.angle_tolerance_deg(10.0, 2000.0) == pytest.approx(0.1432, abs=1e-4)
    assert tolerance.max_speed_mps(10.0, 0.1) == pytest.approx(50.0)
    assert tolerance.auto_ray_block(10.0, 2000.0, 90.0, 640) == 1
    assert tolerance.auto_ray_block(40.0, 2000.0, 90.0, 640) == 6
    # and the other way round: errors -> the voxel size that forgives them
    assert tolerance.voxel_size_for(position_error_m=2.0, angle_error_deg=0.1, range_m=1000.0,
                                    speed_mps=30.0, sync_tolerance_s=0.1) == pytest.approx(13.49, abs=0.01)


def test_larger_voxels_forgive_larger_errors():
    rates = [agreement_rate(v, 7.5, trials=1500) for v in (5.0, 10.0, 20.0, 40.0)]
    assert rates == sorted(rates)
    assert rates[0] < 0.6 and rates[-1] > 0.95


def test_tolerance_scales_with_the_voxel_size():
    for fraction in (0.25, 0.5, 1.0):       # the same error, counted in voxels
        rates = [agreement_rate(v, fraction * v, trials=1500) for v in (5.0, 10.0, 20.0, 40.0)]
        assert max(rates) - min(rates) < 0.06


def test_half_a_voxel_is_a_safe_working_limit():
    assert agreement_rate(10.0, 0.0) == 1.0
    assert agreement_rate(10.0, 5.0, cameras=2, trials=3000) > 0.8
    assert agreement_rate(10.0, 5.0, cameras=4, need=3, trials=3000) > 0.85     # the default rule
    assert agreement_rate(10.0, 20.0, cameras=4, need=3, trials=3000) < 0.2     # two voxels off: lost
    # insisting on every camera costs about half the tolerance
    assert agreement_rate(10.0, 5.0, cameras=3, need=3, trials=3000) < 0.65


def test_a_misplaced_camera_is_forgiven_only_by_big_enough_voxels():
    """With pictures, end to end: one of two cameras is 17 m from where the hub says."""
    found = {}
    for voxel in (5.0, 40.0):
        scene = demo_scene(cameras=2, sparkles=0, t0=1000.0)
        scene.cameras[1].position_error = (12.0, 12.0, 0.0)
        results, _ = run_offline(scene, {"voxel_size": voxel}, ticks=100)
        found[voxel] = min(o["found"] for o in score(results, scene, voxel)["objects"].values())
    assert found[5.0] <= 0.2 and found[40.0] >= 0.9
