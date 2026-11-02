"""The vectorised traversal must visit exactly the voxels the C++ DDA visits."""
import math

import numpy as np
import pytest

from detector import raycast
from detector.backend import get_backend
from reference_dda import cast_ray_into_grid, pixel_ray, rotation_matrix_yaw_pitch_roll

LO = np.array([-200.0, -150.0, 0.0])
CELL = 10.0
DIMS = (40, 30, 25)
HI = LO + np.array(DIMS) * CELL


def unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def voxels_per_ray(xp, origin, dirs):
    """{ray index: set of voxel ids} from the service's code."""
    t0, t1 = raycast.clip_to_box(xp, origin, xp.reals(dirs), LO, HI)
    t0, t1 = xp.numpy(t0), xp.numpy(t1)
    hit = np.nonzero(t1 > t0)[0]
    ray, voxel = raycast.traverse(xp, origin, xp.reals(dirs[hit]), xp.reals(t0[hit]),
                                  xp.reals(t1[hit]), LO, CELL, DIMS)
    ray, voxel = xp.numpy(ray), xp.numpy(voxel)
    return {int(r): set(voxel[ray == n].tolist()) for n, r in enumerate(hit)}


def reference(origin, direction, clamp_start=False):
    steps = cast_ray_into_grid(list(origin), list(direction), list(LO), CELL, DIMS, clamp_start)
    return {(i * DIMS[1] + j) * DIMS[2] + k for i, j, k in steps}


CASES = {
    "camera inside the grid": (np.array([13.7, -41.2, 77.3]), None),
    "camera outside, looking in": (np.array([-900.0, -700.0, 5.0]), [0.75, 0.6, 0.15]),
    "camera below, looking up": (np.array([20.0, 10.0, -300.0]), [0.05, -0.02, 1.0]),
}


@pytest.mark.parametrize("name", CASES)
def test_same_voxels_as_the_cpp_walk(name):
    origin, aim = CASES[name]
    rng = np.random.default_rng(1)
    dirs = unit(rng.normal(size=(1500, 3)) if aim is None else np.array(aim) + rng.normal(0, 0.25, (1500, 3)))
    mine = voxels_per_ray(get_backend("numpy"), origin, dirs)
    assert len(mine) > 100
    for r, voxels in mine.items():
        assert voxels == reference(origin, dirs[r]), f"ray {r} differs from the C++ walk"
    # and every ray the C++ says misses the grid, misses it here too
    for r in set(range(len(dirs))) - set(mine):
        assert not reference(origin, dirs[r])


def test_axis_aligned_and_diagonal_rays():
    origin = np.array([13.7, -41.2, 77.3])
    dirs = unit([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1],
                 [1, 1, 0], [1, 1, 1], [-1, 1, -1]])
    mine = voxels_per_ray(get_backend("numpy"), origin, dirs)
    assert len(mine) == len(dirs)
    for r, voxels in mine.items():
        assert voxels == reference(origin, dirs[r])


def test_rays_entering_through_an_upper_face_are_kept():
    """The one deliberate difference. The C++ computes int(N.0) = N for a ray
    that enters through a +x/+y/+z face, calls it out of range and drops the
    whole ray. Here such rays are walked normally."""
    origin = np.array([600.0, 500.0, 400.0])
    rng = np.random.default_rng(2)
    dirs = unit(np.array([-0.7, -0.6, -0.3]) + rng.normal(0, 0.25, (1500, 3)))
    mine = voxels_per_ray(get_backend("numpy"), origin, dirs)
    dropped_by_cpp = 0
    for r, voxels in mine.items():
        assert voxels == reference(origin, dirs[r], clamp_start=True)
        dropped_by_cpp += not reference(origin, dirs[r])
    assert dropped_by_cpp > 0.8 * len(mine)      # the original loses almost all of them


def test_near_and_far_cut_the_ray():
    xp = get_backend("numpy")
    origin = np.array([0.0, 0.0, 50.0])
    dirs = unit([[1.0, 0.0, 0.0]])
    t0, t1 = raycast.clip_to_box(xp, origin, dirs, LO, HI, near=30.0, far=95.0)
    assert (t0[0], t1[0]) == (30.0, 95.0)
    ray, voxel = raycast.traverse(xp, origin, dirs, t0, t1, LO, CELL, DIMS)
    i, j, k = raycast.voxel_ijk(voxel, DIMS)
    assert sorted(set(i.tolist())) == list(range(23, 30))      # x from 30 m to 95 m
    assert set(j.tolist()) == {15} and set(k.tolist()) == {5}


def test_ray_parallel_to_a_face_and_outside_it_misses():
    xp = get_backend("numpy")
    t0, t1 = raycast.clip_to_box(xp, np.array([0.0, 0.0, -5.0]), unit([[1.0, 0.0, 0.0]]), LO, HI)
    assert t1[0] <= t0[0]


def test_voxel_id_round_trip():
    i, j, k = np.array([0, 39, 7]), np.array([0, 29, 3]), np.array([0, 24, 11])
    back = raycast.voxel_ijk(raycast.voxel_id(i, j, k, DIMS), DIMS)
    assert all((a == b).all() for a, b in zip(back, (i, j, k)))


def test_pinhole_matches_the_cpp_pixel_rays():
    """Same pixel -> same ray as ray_voxel.cpp, once the camera axes are lined up."""
    from detector.camera import Camera

    cam = Camera("c", "c", "s", np.zeros(3), 0.0, 0.0, fov_deg=60.0, range_m=1000.0)
    # the C++ camera looks down -z with x right and y up
    cam.right, cam.up, cam.forward = np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), np.array([0, 0, -1.0])
    rot = rotation_matrix_yaw_pitch_roll(0.0, 0.0, 0.0)
    xp = get_backend("numpy")
    u = np.array([0.0, 100.0, 320.0, 639.0])
    v = np.array([0.0, 50.0, 240.0, 479.0])
    mine = cam.pixel_rays(xp, u, v, 640, 480)
    for n in range(len(u)):
        assert np.allclose(mine[n], pixel_ray(u[n], v[n], 640, 480, 60.0, rot), atol=1e-12)


def test_torch_backend_walks_the_same_voxels():
    pytest.importorskip("torch")
    origin = np.array([13.7, -41.2, 77.3])
    dirs = unit(np.random.default_rng(3).normal(size=(400, 3)))
    assert voxels_per_ray(get_backend("torch", "cpu"), origin, dirs) == \
        voxels_per_ray(get_backend("numpy"), origin, dirs)
