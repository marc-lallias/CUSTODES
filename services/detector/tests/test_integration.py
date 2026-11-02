"""Live, over real sockets: simulated hub -> the service -> stand-in dashboard.

The hub side is the real hub_ws.py (byte for byte) on stand-in registry/store
modules; the reference client consumer.py, unmodified, is run against it first
to check the simulation behaves like a hub.
"""
import asyncio
import hashlib
import json
import signal
import statistics
import sys
import time
from pathlib import Path

from PIL import Image

from tools.demo import free_port, score, stack
from tools.mock_dashboard import MockDashboard
from tools.mock_hub.run import SimulatedHub
from tools.synth import demo_scene

ROOT = Path(__file__).resolve().parents[1]
HUB_WS_SHA256 = "4ecb64f06e63f2500a6f0b200705f25350a5ab6da99efa87f4ef4912d306600f"   # as uploaded


def scene(cameras=4, sparkles=0, fps=8.0):
    s = demo_scene(cameras=cameras, sparkles=sparkles)
    for cam in s.cameras:
        cam.fps = fps
    return s


def test_hub_ws_py_is_the_file_that_was_shared():
    data = (ROOT / "tools" / "mock_hub" / "hub_ws.py").read_bytes()
    assert hashlib.sha256(data).hexdigest() == HUB_WS_SHA256


def test_the_reference_consumer_accepts_the_simulated_hub(tmp_path):
    """consumer.py, unmodified, is the judge of the simulated hub."""
    async def scenario():
        s = scene(cameras=3)
        hub = SimulatedHub([s], port=free_port())
        await hub.start()
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(ROOT / "tests" / "consumer.py"), "--url", hub.url, "--all",
                "--duration", "3", "--save-dir", str(tmp_path), "--print-every", "5",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(proc.communicate(), 40)
            return s, proc.returncode, out.decode(), err.decode()
        finally:
            await hub.stop()

    s, code, out, err = asyncio.run(scenario())
    assert code == 0, err
    assert "scene Synthetic sky: 1500 m cube at 47.90000,1.90000" in out
    assert "--- summary ---" in out and "src playback" in out
    for cam in s.cameras:
        assert cam.name in out                                       # listed, with its pose
        assert f"{cam.uid} is in scene Synthetic sky" in out         # camera_info before frames
        saved = json.loads((tmp_path / f"{cam.uid}.json").read_text())
        assert saved["camera"]["uid"] == cam.uid and saved["scene"]["descriptor"]["size"] == 1500.0
        frames = sorted((tmp_path / cam.uid).glob("*.jpg"))
        assert len(frames) >= 10
        assert Image.open(frames[0]).size == (640, 360)
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "consumer_output.txt").write_text(out)


def test_detections_reach_the_dashboard_in_the_right_place():
    async def scenario():
        async with stack(scene()) as s:
            await asyncio.sleep(12.0)    # 30 frames at 8 fps to learn the background, then 8 s of sky
            return s, list(s.collector.results), s.service.status()

    s, results, status = asyncio.run(scenario())
    sc = score(results, s.scene, 10.0, warmup_s=5.5)
    assert sc["ticks"] >= 30 and sc["false_detections"] <= 4
    for name, obj in sc["objects"].items():
        assert obj["found"] >= 0.85 and obj["median_error_m"] < 10.0, (name, obj)
    assert statistics.mean(r.latency_s for r in results[5:]) < 0.4
    assert all(r.spread_s <= 0.1 + 1e-6 for r in results)             # the sync tolerance held
    # the dashboard got cubes it can draw, the tolerance, and the object positions
    dash = s.dash
    assert len(dash.updates) >= 20 and dash.bad == 0
    assert all(0.0 <= v <= 1.0 for u in dash.updates for v in u["voxels"].values())
    assert dash.info["voxel_size_m"] == 10.0 and dash.info["tolerance"]["position_m"] == 5.0
    assert len(dash.info["tolerance"]["cameras"]) == 4 and dash.detections["detections"]
    assert status["hub"]["connected"] and status["outputs"][0]["connected"]


def test_a_lagging_camera_is_dropped_and_the_rest_stay_real_time():
    async def scenario():
        s = scene()
        s.cameras[2].lag_s = 0.35                    # one camera's frames arrive 350 ms late
        async with stack(s) as parts:
            await asyncio.sleep(12.0)    # 30 frames at 8 fps to learn the background, then 8 s of sky
            return parts, list(parts.collector.results), parts.service.status()

    s, results, status = asyncio.run(scenario())
    late, cams = s.scene.cameras[2].uid, status["scenes"][0]["cameras"]
    assert status["scenes"][0]["ticks"] >= 35                          # no slow-down
    assert statistics.mean(r.latency_s for r in results[10:]) < 0.3    # far below the 350 ms lag
    assert cams[late]["lag_ms"] > 300 and cams[late]["used"] <= 5
    assert cams[late]["unmatched"] + cams[late]["stale"] >= 30         # its frames were dropped
    assert all(late not in r.cameras for r in results[15:])
    sc = score(results, s.scene, 10.0, warmup_s=5.5)                                 # three cameras still find them
    assert all(o["found"] >= 0.8 for o in sc["objects"].values()), sc


def test_hub_restart_and_pose_change_are_followed():
    async def scenario():
        async with stack(scene(cameras=3)) as s:
            await asyncio.sleep(2.5)
            uid = s.scene.cameras[0].uid
            s.hub.registry.move_camera(uid, azimuth_deg=47.0)          # an operator re-aims a camera
            await asyncio.sleep(1.5)
            detector = next(iter(s.service.pipelines.values())).detector
            aimed = detector.cameras[uid].azimuth_deg
            port, before = s.hub.port, len(s.collector.results)
            await s.hub.stop()                                         # the hub goes away...
            await asyncio.sleep(1.0)
            down = len(s.collector.results)
            s.hub = SimulatedHub([s.scene], port=port)                 # ...and comes back
            await s.hub.start()
            await asyncio.sleep(4.0)
            return aimed, before, down, len(s.collector.results), s.service.hub.sessions

    aimed, before, down, after, sessions = asyncio.run(scenario())
    assert aimed == 47.0
    assert before >= 10 and after >= down + 10 and sessions >= 2


def test_the_service_only_talks_to_the_hub_and_the_dashboard(tmp_path):
    """Every socket call of a real run is recorded: two destinations, nothing listening."""
    async def scenario():
        s = scene(cameras=3)
        hub = SimulatedHub([s], port=free_port())
        dash = MockDashboard(s.descriptor(), port=free_port())
        await hub.start()
        await dash.start()
        config = tmp_path / "config.yaml"
        config.write_text(f"hub:\n  url: {hub.url}\noutputs:\n  - type: dashboard\n    url: {dash.url}\n"
                          f"debug:\n  enabled: true\n  dump_dir: {tmp_path / 'debug'}\n")
        log = tmp_path / "calls.jsonl"
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(ROOT / "tests" / "netguard.py"), "--config", str(config),
                cwd=str(ROOT), env={"NETGUARD_LOG": str(log), "PATH": "/usr/bin:/bin",
                                    "PYTHONPATH": ":".join(sys.path)},
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            deadline = time.monotonic() + 30
            while len(dash.updates) < 5 and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
            proc.send_signal(signal.SIGTERM)
            _, err = await asyncio.wait_for(proc.communicate(), 20)
            return hub.port, dash.port, len(dash.updates), dash.clears, proc.returncode, err.decode(), log
        finally:
            await dash.stop()
            await hub.stop()

    hub_port, dash_port, updates, clears, code, err, log = asyncio.run(scenario())
    assert updates >= 5, err                                  # it really ran, and detected
    assert code == 0 and clears == 1, err                     # and shut down cleanly on SIGTERM
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    connects = {tuple(c["address"]) for c in calls if c["kind"].startswith("connect")}
    assert {port for _, port in connects} == {hub_port, dash_port}
    assert {host for host, _ in connects} <= {"127.0.0.1", "::1", "localhost"}
    assert not [c for c in calls if c["kind"] in ("bind", "listen", "sendto")]
    assert (tmp_path / "debug" / "latest.npz").exists()       # debug on: a local file, not a socket
