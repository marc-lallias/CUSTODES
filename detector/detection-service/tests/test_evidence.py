"""What each camera adds up (detector/motion.py), against the C++ it stands for."""
import math

import numpy as np
import pytest

from detector.backend import get_backend
from detector.camera import Camera
from detector.motion import MotionDetector
from reference_dda import cast_ray_into_grid

XP = get_backend("numpy")
CPP = dict(threshold=2.0, background_alpha=1.0, memory_s=math.inf, cap=0.0)     # exactly ray_voxel.cpp


def flat(value=100.0, shape=(40, 60)):
    return np.full(shape, value, dtype=np.float32)


def feed(detector, frames, dt=0.1):
    out = None
    for n, frame in enumerate(frames):
        out = detector.update(frame, n * dt)
    return out


def test_a_change_above_the_threshold_is_added_and_one_below_is_not():
    m = MotionDetector(XP, **CPP)
    up, tiny = flat(), flat()
    up[10, 20] += 10.0            # appears: +10, then disappears: another 10
    tiny[30, 5] += 2.0            # not MORE than 2: does not count
    feed(m, [flat(), up, flat(), tiny, flat()])
    assert m.seen[10, 20] == 20.0 and m.seen[30, 5] == 0.0
    assert m.seen.sum() == 20.0 and m.gain == 4.0


def test_only_the_last_memory_s_seconds_are_kept():
    m = MotionDetector(XP, threshold=2.0, background_alpha=1.0, memory_s=0.25, cap=0.0)
    up = flat()
    up[10, 20] += 10.0
    feed(m, [flat(), up, flat()])                       # added at 0.1 s and 0.2 s
    assert m.seen[10, 20] == 20.0
    for n in range(3, 7):                               # 0.3 ... 0.6 s: both have dropped out
        m.update(flat(), n * 0.1)
    assert m.seen[10, 20] == 0.0 and m.gain == 4.0      # (never fewer than four frames, at any frame rate)


def test_no_single_frame_may_add_more_than_the_cap():
    rng = np.random.default_rng(0)
    frames = [flat() + rng.normal(0, 1.0, (40, 60)).astype(np.float32) for _ in range(20)]
    flash = frames[-1].copy()
    flash[10, 20] += 80.0
    capped = MotionDetector(XP, threshold=2.0, background_alpha=1.0, memory_s=math.inf, cap=5.0)
    free = MotionDetector(XP, **CPP)
    for m in (capped, free):
        feed(m, frames[:-1])
        before = float(m.seen[10, 20])
        m.update(flash, 1.9)
        m.added = float(m.seen[10, 20]) - before
    assert free.added > 70.0
    assert capped.added == pytest.approx(5.0 * capped.noise, rel=0.05) and capped.added < 12.0


def scene_for_the_literal_check():
    camera = Camera("c", "c", "s", np.zeros(3), 0.0, 20.0, fov_deg=40.0, range_m=1000.0)
    lo, cell, dims = (-100.0, 200.0, 20.0), 10.0, (20, 20, 20)
    rng = np.random.default_rng(1)
    frames = []
    for k in range(8):
        frame = 100.0 + rng.normal(0.0, 2.0, (48, 64))
        frame[20:23, 10 + k:13 + k] += 30.0                 # something bright drifting right
        frames.append(frame.astype(np.float32))
    return camera, lo, cell, dims, frames


def literal_cpp(frames, camera, lo, cell, dims, threshold):
    """The main loop of ray_voxel.cpp: for every pair of consecutive frames, every pixel
    that changed by more than the threshold adds its change to every voxel on its ray."""
    grid = np.zeros(dims)
    height, width = frames[0].shape
    for previous, current in zip(frames, frames[1:]):
        diff = np.abs(current - previous)
        rows, cols = np.nonzero(diff > threshold)
        dirs = camera.pixel_rays(XP, cols + 0.5, rows + 0.5, width, height)
        for direction, change in zip(dirs, diff[rows, cols]):
            for i, j, k in cast_ray_into_grid(list(camera.position), list(direction), list(lo), cell, dims,
                                              clamp_start=True):
                grid[i, j, k] += change
    return grid


def smoothed(grid):
    """Mean over each voxel's 3x3x3 neighbourhood."""
    padded = np.pad(grid, 1, mode="edge")
    n = grid.shape[0]
    return sum(padded[a:a + n, b:b + n, c:c + n] for a in range(3) for b in range(3) for c in range(3)) / 27.0


def test_the_values_are_those_of_the_cpp_loop():
    """`seen`, read through a voxel's footprint, is what the C++ would have put in that voxel."""
    camera, lo, cell, dims, frames = scene_for_the_literal_check()
    literal = literal_cpp(frames, camera, lo, cell, dims, threshold=2.0)
    m = MotionDetector(XP, **CPP)
    feed(m, frames)
    ijk = np.stack(np.meshgrid(*[np.arange(n) for n in dims], indexing="ij"), axis=-1).reshape(-1, 3)
    in_view, _, _, value = m.score(np.asarray(lo) + (ijk + 0.5) * cell, camera, cell)
    mine = np.where(in_view, value, 0.0).reshape(dims)
    inside = in_view.reshape(dims)
    assert inside.mean() > 0.5
    assert mine[inside].sum() / literal[inside].sum() == pytest.approx(1.0, abs=0.1)        # the same total
    # voxel by voxel the C++ value depends on which pixel centres happen to fall in the voxel;
    # averaged over neighbours the two grids are the same picture
    assert np.corrcoef(mine[inside], literal[inside])[0, 1] > 0.6
    assert np.corrcoef(smoothed(mine)[inside], smoothed(literal)[inside])[0, 1] > 0.9
    # and the drifting object's ray stands out of the fog in both
    peak = np.unravel_index(int(np.argmax(smoothed(literal))), dims)
    assert smoothed(mine)[peak] > 2.0 * np.median(smoothed(mine)[inside])


def slow_far_object(frames=90, shape=(120, 160), amplitude=-18.0, speed=0.3, seed=2):
    """A soft blob one or two pixels wide that moves 0.3 pixel per frame: a plane 4 km away at 15 fps."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]]
    out, where = [], []
    for k in range(frames):
        x, y = 40.3 + speed * k, 60.4
        blob = amplitude * np.exp(-((xx + 0.5 - x) ** 2 + (yy + 0.5 - y) ** 2) / (2 * 0.8 ** 2))
        out.append(np.clip(np.rint(170.0 + blob + rng.normal(0.0, 1.5, shape)), 0, 255).astype(np.uint8))
        where.append((x, y))
    return out, where


def share_of_frames_with_a_spot_on_it(detector, frames, where, first=35):
    hits = 0
    for k, frame in enumerate(frames):
        got = detector.update(frame, k / 15.0)
        if k >= first and got.count and (np.hypot(np.asarray(got.u) - where[k][0],
                                                  np.asarray(got.v) - where[k][1]) <= 3.0).any():
            hits += 1
    return hits / (len(frames) - first)


def test_a_slow_far_object_needs_the_running_average():
    """The finding behind `background_alpha`: against the previous frame a far plane all but vanishes."""
    frames, where = slow_far_object()
    average = MotionDetector(XP, threshold=2.0, background_alpha=0.1, memory_s=0.3)
    previous = MotionDetector(XP, threshold=2.0, background_alpha=1.0, memory_s=0.3)
    assert share_of_frames_with_a_spot_on_it(average, frames, where) > 0.8
    assert share_of_frames_with_a_spot_on_it(previous, frames, where) < 0.3


def test_a_still_scene_casts_no_rays_and_a_camera_warms_up_first():
    rng = np.random.default_rng(3)
    m = MotionDetector(XP, threshold=2.0, background_alpha=0.1)
    notes, counts = [], []
    for k in range(60):
        got = m.update(np.clip(np.rint(150 + rng.normal(0, 1.5, (120, 160))), 0, 255).astype(np.uint8), k / 15.0)
        notes.append(got.note)
        counts.append(got.count)
    assert notes[0] == "first" and notes[1:31] == ["warming"] * 30 and notes[31] == ""
    assert sum(counts) <= 2                                  # pure noise: (almost) never 6 sigma
    assert not m.ready or m.noise == pytest.approx(1.5, abs=0.4)


def test_score_supports_the_voxel_the_object_is_in_and_not_its_neighbours():
    frames, where = slow_far_object()
    camera = Camera("c", "c", "s", np.zeros(3), 0.0, 0.0, fov_deg=40.0, range_m=5000.0)
    m = MotionDetector(XP, threshold=2.0, background_alpha=0.1, memory_s=0.3)
    for k, frame in enumerate(frames):
        m.update(frame, k / 15.0)
    ray = camera.pixel_rays(XP, np.array([where[-1][0]]), np.array([where[-1][1]]), 160, 120)[0]
    here = 3000.0 * ray                                      # 3 km out, on the object's line of sight
    aside = here + 200.0 * camera.right
    behind = -here
    seen, excess, spread, value = m.score(np.array([here, aside, behind]), camera, 10.0)
    assert seen.tolist() == [True, True, False]
    assert excess[0] > 6.0 * spread[0] and excess[1] < 6.0 * spread[1]
    assert value[0] > value[1] > 0.0                         # the fog is everywhere; the object is extra


def test_everything_changing_at_once_restarts_the_camera():
    rng = np.random.default_rng(4)
    m = MotionDetector(XP, threshold=2.0, background_alpha=1.0)
    frame = lambda level: np.clip(np.rint(level + rng.normal(0, 1.5, (60, 80))), 0, 255).astype(np.uint8)
    for k in range(20):
        m.update(frame(100), k * 0.1)
    assert m.update(frame(160), 2.0).note == "flood"         # the exposure jumped
    assert m.update(frame(160), 2.1).note == "warming"       # and that frame is the new reference
    assert m.update(frame(160), 9.0).note == "gap"           # a long silence: start over as well


def test_sums_can_be_kept_at_half_resolution():
    frames, where = slow_far_object()
    m = MotionDetector(XP, threshold=2.0, background_alpha=0.1, memory_s=0.3, pool=2)
    assert share_of_frames_with_a_spot_on_it(m, frames, where) > 0.7
    assert m.seen.shape == (60, 80)


@pytest.mark.parametrize("noise", [0.6, 1.5, 4.0])
def test_auto_threshold_follows_the_cameras_noise(noise):
    """A fixed 2 grey levels suits one noise level only: too quiet a camera and every chance pair of
    changes looks like an object, too noisy and everything changes all the time."""
    rng = np.random.default_rng(5)
    m = MotionDetector(XP, background_alpha=0.1)                     # threshold: auto
    rays = 0
    for k in range(80):
        frame = np.clip(np.rint(120 + rng.normal(0, noise, (120, 160))), 0, 255).astype(np.uint8)
        rays += m.update(frame, k / 15.0).count
    assert m.last_threshold == pytest.approx(1.5 * max(m.noise, 0.5), rel=1e-6)
    assert m.noise == pytest.approx(max(noise, 0.5) * 1.05, rel=0.25)
    assert rays <= 3                                                 # 49 frames of pure noise, 19,200 pixels each
