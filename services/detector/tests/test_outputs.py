"""Outputs: never in the way of detection, and the dashboard speaks send_voxels.py."""
import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np

from detector.config import Config
from detector.detect import TickResult
from detector.outputs import OutputSink, build_outputs
from detector.outputs.dashboard import DashboardSink
from tools.demo import Collector, free_port
from tools.mock_dashboard import MockDashboard
from tools.offline import make_detector
from tools.synth import demo_scene

ROOT = Path(__file__).resolve().parents[1]


def result(voxel_size, cells, hits):
    """A hand-made tick: these voxels passed, with these many cameras each."""
    info = make_detector(demo_scene(t0=1000.0), {"voxel_size": voxel_size}).info()
    return TickResult(scene_id="scene_synth", ts=1000.0, cameras=[],
                      voxels=np.array(cells, dtype=np.int64).reshape(-1, 3),
                      hits=np.array(hits, dtype=np.int64), value=np.ones(len(hits)),
                      heat_voxels=np.zeros((0, 3), dtype=np.int64), heat=np.zeros(0),
                      detections=[], rays={}, grid=info)


async def until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.02)


# -- detector voxels -> the dashboard's own 10 m cubes -------------------------
def test_same_size_voxels_keep_their_keys():
    cubes = DashboardSink({"cell_m": 10.0}).cubes(result(10.0, [(3, 4, 5), (70, 80, 90)], [2, 4]))
    assert cubes == {"3,4,5": 0.5, "70,80,90": 1.0}         # 2 of 4 cameras, 4 of 4


def test_a_big_voxel_is_sent_as_the_dashboard_cubes_it_covers():
    cubes = DashboardSink({"cell_m": 10.0}).cubes(result(20.0, [(3, 4, 5)], [3]))
    assert set(cubes) == {f"{i},{j},{k}" for i in (6, 7) for j in (8, 9) for k in (10, 11)}
    assert set(cubes.values()) == {0.75}
    assert len(DashboardSink({"cell_m": 10.0}).cubes(result(15.0, [(1, 1, 1)], [2]))) == 8   # 15..30 m


def test_small_voxels_light_the_dashboard_cube_they_sit_in():
    cubes = DashboardSink({"cell_m": 10.0}).cubes(result(5.0, [(6, 8, 10), (7, 9, 11), (20, 20, 20)], [2, 4, 3]))
    assert cubes == {"3,4,5": 1.0, "10,10,10": 0.75}        # two share a cube: the stronger wins


def test_the_cube_budget_keeps_the_strongest():
    cells = [(n, 0, 5) for n in range(50)]
    cubes = DashboardSink({"max_voxels": 10}).cubes(result(10.0, cells, [2] * 40 + [4] * 10))
    assert len(cubes) == 10 and set(cubes.values()) == {1.0}


# -- the wire ------------------------------------------------------------------
def test_the_stand_in_dashboard_understands_the_real_send_voxels_py():
    """send_voxels.py, unmodified, is the judge of the stand-in dashboard."""
    async def scenario():
        dash = MockDashboard({"center": [0, 0, 80], "size": [400, 400, 160]}, port=free_port())
        await dash.start()
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(ROOT / "tests" / "send_voxels.py"), "--once", "--url", dash.url,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(proc.communicate(), 60)
            assert proc.returncode == 0, err.decode()
            assert b"sent one frame" in out
            return dash.updates, dash.bad
        finally:
            await dash.stop()

    updates, bad = asyncio.run(scenario())
    assert len(updates) == 1 and bad == 0
    assert len(updates[0]["voxels"]) == 27 and updates[0]["voxels"]["26,20,6"] == 0.6


def test_the_dashboard_output_sends_what_send_voxels_py_sends():
    async def scenario():
        dash = MockDashboard(demo_scene().descriptor(), port=free_port())
        await dash.start()
        sink = DashboardSink({"url": dash.url, "channels": ["voxels", "info"], "max_hz": 0})
        await sink.start()
        try:
            sink.publish(result(10.0, [(3, 4, 5), (70, 80, 90)], [2, 4]))
            await until(lambda: dash.updates and dash.info)
            sink.publish(result(10.0, [], []))               # nothing found: nothing sent
            sink.publish(result(10.0, [(1, 1, 9)], [3]))
            await until(lambda: len(dash.updates) == 2)
        finally:
            await sink.stop()
            await asyncio.sleep(0.3)
            await dash.stop()
        return dash

    dash = asyncio.run(scenario())
    assert dash.updates[0] == {"voxels": {"3,4,5": 0.5, "70,80,90": 1.0}}
    assert dash.updates[1] == {"voxels": {"1,1,9": 0.75}} and dash.bad == 0
    assert dash.info["voxel_size_m"] == 10.0 and dash.info["tolerance"]["position_m"] == 5.0
    assert dash.clears == 1                                  # clear_voxels on the way out


def test_a_dashboard_that_is_down_is_retried_and_holds_nothing_up():
    async def scenario():
        port = free_port()
        sink = DashboardSink({"url": f"http://127.0.0.1:{port}", "retry_s": 0.1, "max_hz": 0})
        await sink.start()
        started = time.perf_counter()
        for _ in range(200):
            sink.publish(result(10.0, [(1, 2, 3)], [2]))     # must return at once, every time
        spent = time.perf_counter() - started
        await asyncio.sleep(0.4)
        errors, was_connected = sink.errors, sink.connected
        dash = MockDashboard(demo_scene().descriptor(), port=port)
        await dash.start()                                   # the dashboard comes up later
        try:
            await until(lambda: sink.connected, 10.0)
            sink.publish(result(10.0, [(1, 2, 3)], [2]))
            await until(lambda: dash.updates)
        finally:
            await sink.stop()
            await dash.stop()
        return spent, errors, was_connected, sink.dropped

    spent, errors, was_connected, dropped = asyncio.run(scenario())
    assert errors >= 1 and not was_connected
    assert dropped >= 190                                    # old results were thrown away, not queued


def test_a_slow_output_drops_results_instead_of_slowing_the_loop():
    class Slow(OutputSink):
        kind = "slow"

        def __init__(self):
            super().__init__({"queue": 2})
            self.seen = []

        async def handle(self, item):
            await asyncio.sleep(0.05)
            self.seen.append(item)

    async def scenario():
        sink = Slow()
        await sink.start()
        started = time.perf_counter()
        for n in range(1000):
            sink.publish(n)
        spent = time.perf_counter() - started
        await asyncio.sleep(0.3)
        await sink.stop()
        return sink, spent

    sink, spent = asyncio.run(scenario())
    assert spent < 0.05                                      # 1000 publishes, no waiting
    assert sink.dropped >= 990 and sink.seen[-1] == 999      # only the newest survive


def test_outputs_are_chosen_in_the_config(tmp_path):
    cfg = Config.from_dict({"outputs": [{"type": "jsonl", "path": str(tmp_path / "out.jsonl")},
                                        {"type": "tools.demo:Collector"}],
                            "debug": {"enabled": True, "dump_dir": str(tmp_path / "debug")}})
    sinks = build_outputs(cfg)
    assert [s.kind for s in sinks] == ["jsonl", "collector", "debug"]
    assert isinstance(sinks[1], Collector)

    async def scenario():
        await sinks[0].start()
        sinks[0].publish(result(10.0, [(1, 2, 3)], [2]))
        await until(lambda: sinks[0].sent == 1)
        await sinks[0].stop()

    asyncio.run(scenario())
    line = json.loads((tmp_path / "out.jsonl").read_text().splitlines()[0])
    assert line["scene_id"] == "scene_synth" and line["voxels"] == 1
