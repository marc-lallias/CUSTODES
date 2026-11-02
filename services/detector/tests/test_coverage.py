"""How far rays go, where the cameras overlap, and what the log says when nothing is found.

The scene is the user's own scene file (tests/data/simu-11.json): four cameras at
the corners of a 6.3 km box, each with a hub range_m of 3.7-4.6 km. It is fed to the
detector exactly as it was pasted, in the shape of a scene FILE (cameras by uid,
`coords` at the top level, no `enu`), not of the hub's list reply.
"""
import json
import logging
from pathlib import Path

import numpy as np
import pytest

from detector.backend import get_backend
from detector.config import Config
from detector.coverage import box_coverage, count_cameras
from detector.detect import Detector
from detector.raycast import clip_to_box
from detector.service import ScenePipeline
from tools.offline import run_offline
from tools.synth import demo_scene

SCENE = json.loads((Path(__file__).parent / "data" / "simu-11.json").read_text())
XP = get_backend("numpy")


def detector(config=None):
    det = Detector(Config.from_dict(config or {}), XP)
    det.configure(SCENE, list(SCENE["cameras"].values()))
    return det


def test_a_scene_file_is_understood_as_well_as_the_hubs_reply():
    det = detector()
    assert det.grid.origin == [47.888845455998485, 2.16482162475586, 0]
    assert det.dims == (628, 628, 628)
    where = {c.name: c.position for c in det.cameras.values()}          # from gps: the file has no `enu`
    assert where["NE"] == pytest.approx([2450.95, 2520.55, -0.97], abs=0.05)       # exact WGS84: the simulator's own
    assert where["SW"] == pytest.approx([-2324.65, -2522.33, -0.92], abs=0.05)     # positions, to the centimetre
    assert det.info()["scene"] == "simu-11"


def test_rays_run_to_the_far_edge_of_the_box_unless_told_otherwise():
    ne = next(c for c in detector().cameras.values() if c.name == "NE")
    aimed = ne.pixel_rays(XP, np.array([320.0]), np.array([180.0]), 640, 360)        # the middle of the picture

    def length(config):
        det = detector(config)
        _, t1 = clip_to_box(XP, ne.position, aimed, det.clip_lo, det.hi, near=20.0, far=det.ray_limit(ne))
        return float(t1[0])

    assert length({}) > 6500                                            # the box edge: about 7 km away
    assert length({"rays": {"use_hub_range": True}}) == 4610            # the hub's range_m
    assert length({"rays": {"max_range_m": 3000}}) == 3000              # a cap
    assert length({"rays": {"use_hub_range": True, "max_range_m": 5000}}) == 4610    # the shorter wins
    assert detector().info()["ray_limit"] == {"mode": "box", "max_m": None}
    assert detector({"rays": {"use_hub_range": True}}).info()["ray_limit"]["mode"] == "hub"


def test_the_hub_ranges_alone_leave_nearly_all_of_this_box_unseen():
    """The finding that made rays run to the box edge by default."""
    to_the_edge = detector().info()["coverage"]
    hub_range = detector({"rays": {"use_hub_range": True}}).info()["coverage"]
    assert to_the_edge["2"] > 0.5 and to_the_edge["3"] > 0.1            # measured: 61 % and 17 %
    assert hub_range["2"] < 0.10 and hub_range["4"] == 0.0              # measured: 5 % and 0 %
    centre = np.array([[0.0, 0.0, 3139.0]])
    cams = detector({"rays": {"use_hub_range": True}}).info()["cameras"]
    assert count_cameras(centre, cams)[0] == 0                          # the middle of the box is out of every camera's range


def test_count_cameras():
    cam = {"position": [0, 0, 0], "forward": [0, 1, 0], "right": [1, 0, 0], "up": [0, 0, 1],
           "fov_deg": 90.0, "aspect": 0.5}
    points = [[0, 100, 0], [0, -100, 0], [150, 100, 0], [0, 100, 40], [0, 100, 60]]
    assert count_cameras(points, [cam]).tolist() == [1, 0, 0, 1, 0]     # ahead, behind, too far right, inside, too high
    assert count_cameras(points, [cam, cam]).tolist() == [2, 0, 0, 2, 0]
    assert count_cameras([[0, 100, 0]], [{**cam, "ray_limit_m": 80.0}]).tolist() == [0]
    assert count_cameras([[0, 100, 0]], [cam], min_range_m=150.0).tolist() == [0]
    share = box_coverage([-100, 10, -10], [100, 200, 10], [cam])
    assert 0.3 < share["1"] < 0.8


# -- the log tells you why nothing was detected --------------------------------
def pipeline(scene, config=None):
    return ScenePipeline(Config.from_dict(config or {}), XP, scene.scene_view())


def hint_for(scene, config=None, ticks=70):
    pipe = pipeline(scene, config)
    results, _ = run_offline(scene, config, ticks=ticks)
    for result in results:
        pipe.account(result)
    return pipe.take_hint()


def test_hint_when_no_camera_sees_anything_move():
    scene = demo_scene(sparkles=0, t0=1000.0)
    scene.objects = []
    hint = hint_for(scene)
    assert "6 sigma above its usual level" in hint and "warming" in hint


def test_hint_when_rays_never_meet():
    hint = hint_for(demo_scene(cameras=1, sparkles=0, t0=1000.0))
    assert "never met" in hint and "coverage layer" in hint


def test_hint_when_voxels_meet_but_never_last():
    hint = hint_for(demo_scene(sparkles=0, t0=1000.0), {"confirm_ticks": 50})
    assert "confirm_ticks 50" in hint


def test_no_hint_when_things_are_found():
    assert hint_for(demo_scene(sparkles=0, t0=1000.0)) is None


def test_the_log_says_how_much_of_the_box_can_be_seen(caplog):
    pipe = pipeline(demo_scene(t0=1000.0), {"hit_threshold": 2})
    with caplog.at_level(logging.INFO, logger="detector.service"):
        pipe._announce({"coverage": {"2": 0.05}, "ray_limit": {"mode": "hub"}})
        pipe._announce({"coverage": {"2": 0.05}, "ray_limit": {"mode": "hub"}})     # unchanged: silent
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(caplog.records) == 1 and "can never be detected" in warnings[0].getMessage()
    assert "use_hub_range" in warnings[0].getMessage()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="detector.service"):
        pipe._announce({"coverage": {"2": 0.61}, "ray_limit": {"mode": "box"}})
    assert caplog.records[0].levelno == logging.INFO and "61%" in caplog.records[0].getMessage()


def test_the_scene_report_tool_reads_a_scene_file():
    from tools.scene_report import report

    text = report(SCENE)
    assert "simu-11" in text and "6280 x 6280 x 6280 m" in text and "NE" in text
    assert "can never be detected" not in text                          # 61 % of the box is seen
    assert "one pixel is already wider than a 10 m voxel" in text              # NE and SE, in the middle of the box, on 640 px frames
    hub = report(SCENE, hub_range=True)
    assert "can never be detected" in hub and "leave rays.use_hub_range off" in hub
    assert "wider" not in report(SCENE, voxel=40.0, frame=(1280, 720))
