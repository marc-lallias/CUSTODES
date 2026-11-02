"""The camera model against the hub's documented example, and against an
independently written projection (tools/synth.py)."""
import math

import numpy as np
import pytest

from detector.backend import get_backend
from detector.camera import Camera, enu_to_gps, flat_gps_to_enu, gps_to_enu, local_axes
from tools.synth import SynthCamera, SynthScene

# The camera and scene shown in INTEGRATION.md
HUB_SCENE = {"scene_id": "scene_269dc2df", "origin": {"lat": 47.9, "lon": 1.9, "alt": 100.0},
             "descriptor": {"center": [0.0, 0.0, 2000.0], "size": 4000.0,
                            "coords": {"mode": "gps", "origin": [47.9, 1.9, 100.0]}}}
HUB_CAMERA = {"uid": "cam_4aa3e798", "camera_id": "north_east", "scene_id": "scene_269dc2df",
              "gps": [47.9, 1.91, 100.0], "lat": 47.9, "lon": 1.91, "alt": 100.0,
              "azimuth_deg": 45.0, "elevation_deg": 30.0, "fov_degrees": 90.0,
              "width": 1280, "height": 720, "range_m": 2000.0, "enu": [746.32, 0.0, 0.0],
              "fov_vertical_deg": 58.72}
XP = get_backend("numpy")


def test_reads_the_hub_example():
    cam = Camera.from_hub(HUB_CAMERA, HUB_SCENE, geodesy="flat")           # the hub's own metres, as they are
    assert (cam.uid, cam.name) == ("cam_4aa3e798", "north_east")
    assert cam.position.tolist() == [746.32, 0.0, 0.0]
    exact = Camera.from_hub(HUB_CAMERA, HUB_SCENE)                         # default: from the GPS position, WGS84
    assert exact.position == pytest.approx([747.70, 0.05, -0.04], abs=0.03)   # a parallel curves north of due east
    assert cam.range_m == 2000.0
    # the hub's own vertical field of view, at the stream's size and at full size
    assert cam.vertical_fov_deg(640, 360) == pytest.approx(58.72, abs=0.01)
    assert cam.vertical_fov_deg(1280, 720) == pytest.approx(58.72, abs=0.01)


def test_position_from_gps_matches_the_hubs_enu():
    without_enu = {k: v for k, v in HUB_CAMERA.items() if k != "enu"}
    cam = Camera.from_hub(without_enu, HUB_SCENE, geodesy="flat")
    assert cam.position == pytest.approx([746.32, 0.0, 0.0], abs=0.01)
    assert gps_to_enu(47.9, 1.9, 100.0, [47.9, 1.9, 100.0]) == [0.0, 0.0, 0.0]


def test_azimuth_is_a_compass_bearing_and_elevation_points_up():
    cam = Camera.from_hub(HUB_CAMERA, HUB_SCENE, geodesy="flat")          # azimuth 45 = north-east, 30 up
    east, north, up = cam.forward
    assert east == pytest.approx(north) and east > 0
    assert up == pytest.approx(math.sin(math.radians(30.0)))
    north_cam = Camera("c", "c", "s", np.zeros(3), 0.0, 0.0, 90.0, 1000.0)
    assert north_cam.forward == pytest.approx([0, 1, 0]) and north_cam.right == pytest.approx([1, 0, 0])
    east_cam = Camera("c", "c", "s", np.zeros(3), 90.0, 0.0, 90.0, 1000.0)
    assert east_cam.forward == pytest.approx([1, 0, 0], abs=1e-12)


@pytest.mark.parametrize("azimuth,elevation", [(0, 0), (45, 30), (200, 75), (310, -10), (123, 90)])
def test_axes_are_square_to_each_other(azimuth, elevation):
    cam = Camera("c", "c", "s", np.zeros(3), azimuth, elevation, 90.0, 1000.0)
    for a, b in ((cam.right, cam.up), (cam.right, cam.forward), (cam.up, cam.forward)):
        assert abs(float(a @ b)) < 1e-12
    for axis in (cam.right, cam.up, cam.forward):
        assert np.linalg.norm(axis) == pytest.approx(1.0)
    assert abs(cam.right[2]) < 1e-12                    # no roll: the image's right edge is level


def test_image_axes():
    cam = Camera("c", "c", "s", np.zeros(3), 0.0, 0.0, 90.0, 1000.0)
    rays = cam.pixel_rays(XP, np.array([320.0, 640.0, 320.0]), np.array([180.0, 180.0, 0.0]), 640, 360)
    assert rays[0] == pytest.approx(cam.forward)        # the middle of the image looks straight ahead
    assert rays[1] @ cam.right > 0.5                    # right edge looks right (45 degrees for 90 fov)
    assert rays[1] @ cam.forward == pytest.approx(rays[1] @ cam.right)
    assert rays[2] @ cam.up > 0                         # top row looks up


@pytest.mark.parametrize("azimuth,elevation", [(0, 0), (45, 30), (200, 75), (310, -10), (123, 90), (359, 89)])
def test_agrees_with_the_independent_projection(azimuth, elevation):
    """pixel -> ray here, then world -> pixel in tools/synth.py, must land back on the pixel."""
    position = (120.0, -340.0, 15.0)
    synth = SynthCamera("c", "c", position, azimuth, elevation, fov_degrees=70.0, width=640, height=360)
    world = SynthScene(cameras=[synth])
    cam = Camera.from_hub(world.camera_view(synth), world.scene_view(), geodesy="flat")
    rng = np.random.default_rng(0)
    u, v = rng.uniform(0, 640, 50), rng.uniform(0, 360, 50)
    rays = cam.pixel_rays(XP, u, v, 640, 360)
    scene = SynthScene(cameras=[synth])
    for n in range(len(u)):
        pu, pv, depth = scene.project(synth, cam.position + 700.0 * rays[n])
        assert depth > 0
        assert (pu, pv) == pytest.approx((u[n], v[n]), abs=1e-6)


# -- where the cameras are: exact WGS84 -----------------------------------------
ORIGIN = [47.888845455998485, 2.16482162475586, 0.0]        # the scene in tests/data/simu-11.json
NE_GPS = (47.91151, 2.197609, 0.0)


def test_gps_positions_are_exact_wgs84():
    """The sky simulator places its cameras with exact WGS84; its NE camera is at (2450.9, 2520.6, -1.0)."""
    enu = gps_to_enu(*NE_GPS, ORIGIN)
    assert enu == pytest.approx([2450.95, 2520.55, -0.97], abs=0.05)
    assert enu_to_gps(*enu, ORIGIN) == pytest.approx(list(NE_GPS), abs=1e-7)
    assert gps_to_enu(*ORIGIN, ORIGIN) == pytest.approx([0.0, 0.0, 0.0], abs=1e-6)
    flat = flat_gps_to_enu(*NE_GPS, ORIGIN)                  # what the hub's shortcut gives for the same camera
    assert 4.0 < math.dist(flat[:2], enu[:2]) < 7.0


def test_a_cameras_horizon_is_its_own():
    """3.5 km from the origin the Earth has curved by 0.03 degrees: elevation is measured from there."""
    axes = local_axes(NE_GPS[0], NE_GPS[1], ORIGIN)
    assert np.allclose(axes @ axes.T, np.eye(3), atol=1e-12)
    tilt = math.acos(min(1.0, float(axes[2] @ [0.0, 0.0, 1.0])))
    assert 0.0004 < tilt < 0.0007
    scene = {"scene_id": "s", "coords": {"origin": ORIGIN}}
    cam = Camera.from_hub({"uid": "c", "gps": list(NE_GPS), "azimuth_deg": 222, "elevation_deg": 35,
                           "fov_degrees": 70}, scene)
    level = Camera.from_hub({"uid": "c", "gps": list(NE_GPS), "azimuth_deg": 222, "elevation_deg": 35,
                             "fov_degrees": 70}, scene, geodesy="flat")
    assert 0.0002 < math.acos(min(1.0, float(cam.forward @ level.forward))) < 0.0007
