"""Scenarios and the recorded mode.

Runs offline on throw-away folders.  In the image, which has every dependency:
    docker run --rm -v "$PWD":/repo:ro -w /repo --entrypoint python skysim:latest \
        services/skysim/tests/test_scenarios.py          (or: python -m pytest <this file>)

Covers what a scenario file changes and which mistakes it is refused for, when a
video is generated again, the video files, the timeline of the player, and that
the recorded mode never loads the renderer's libraries.  The last test renders a
small real recording (a few seconds; skipped without pyvista).
"""
import argparse
import asyncio
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import SkipTest

_SKYSIM = Path(__file__).resolve().parents[1]     # services/skysim
_ROOT = Path(__file__).resolve().parents[3]       # repository root
sys.path.insert(0, str(_SKYSIM))
os.environ["PYTHONPATH"] = str(_SKYSIM)           # for the recorder, which is another process
for _name in ("SKYSIM_CONFIG", "SKYSIM_SCENARIO", "SKYSIM_SCENE", "SKYSIM_MODE"):
    os.environ.pop(_name, None)

from skysim.player import Player  # noqa: E402
from skysim.recording import (AviWriter, Recording, TrackWriter, content_of, folder_of, read_avi_index,  # noqa: E402
                              why_generate)
from skysim.scenarios import PROBLEMS, add_arguments, list_scenarios, load_run  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="skysim-test-")      # removed at the end
COMMON = "scene: scene.json\nseed: 1\ncameras: {fps: 5}\nobjects: {count: 3, size_m: 10}\nrecording: {dir: videos}\n"


def _scene(*cameras) -> dict:
    return {"name": "S", "size": 2000.0, "center": [0, 0, 1000], "coords": {"mode": "gps", "origin": [47.9, 1.9, 0.0]},
            "cameras": {f"u{i}": {"camera_id": name, "url": f"ws://skysim:{6000 + i}", "lat": 47.9 + 0.01 * i, "lon": 1.9,
                                  "azimuth_deg": 180.0, "elevation_deg": 20.0, "fov_degrees": 60.0, "width": 320,
                                  "height": 180} for i, name in enumerate(cameras)}}


class _Folder:
    """A config folder with one scene of two cameras, A and B, and the given scenarios."""

    def __init__(self, common=COMMON, **scenarios):
        self.dir = Path(tempfile.mkdtemp(dir=_TMP.name))
        (self.dir / "scenarios").mkdir()
        (self.dir / "sim_config.yaml").write_text(common)
        self.scene(_scene("A", "B"))
        for name, text in scenarios.items():
            self.write(name, text)

    def scene(self, scene: dict, name="scene.json"):
        (self.dir / name).write_text(json.dumps(scene))

    def write(self, name: str, text: str):
        (self.dir / "scenarios" / f"{name}.yaml").write_text(text)

    def run(self, name="default", *options):
        ap = argparse.ArgumentParser()
        add_arguments(ap)
        return load_run(ap.parse_args(["--config", str(self.dir / "sim_config.yaml"), "--scenario", name, *options]))


def _refused(fn) -> str:
    try:
        fn()
    except PROBLEMS as exc:
        return str(exc)
    raise AssertionError("accepted")


# ---------------------------------------------------------------- scenario files
def test_a_scenario_only_changes_what_it_says():
    f = _Folder(few="objects: {count: 1}\nmode: recorded\ndescription: One\nimage:\n  # noise_sigma: 9\n")
    default, few = f.run().cfg, f.run("few").cfg
    assert (default["mode"], few["mode"]) == ("live", "recorded")
    assert few["objects"] == {**default["objects"], "count": 1}
    assert few["objects"]["size_m"] == 10                      # from sim_config.yaml
    assert few["image"] == default["image"]                    # a section left empty changes nothing
    assert f.run("few", "--mode", "live").cfg["mode"] == "live"


def test_which_scene_is_used():
    f = _Folder(own="scene: ../other.json\n", plain="objects: {count: 1}\n")
    f.scene({**_scene("C"), "name": "other"}, "other.json")
    f.scene({**_scene("D"), "name": "shared"}, "shared.json")
    assert f.run("plain").scene.name == "S"
    os.environ["SKYSIM_SCENE"] = str(f.dir / "shared.json")
    try:
        assert f.run("plain").scene.name == "shared"           # the scene this installation shares with its hub
        assert f.run("own").scene.name == "other"              # unless the scenario names one
        assert f.run("own", "--scene", str(f.dir / "scene.json")).scene.name == "S"
    finally:
        del os.environ["SKYSIM_SCENE"]


def test_the_list_shows_wrong_files_too():
    f = _Folder(good="description: Good one\n", bad="objects: {shape: helicopter}\n", worse="objects: {count: 3\n")
    rows = {r["name"]: r for r in list_scenarios(f.dir / "sim_config.yaml")}
    assert list(rows) == ["default", "bad", "good", "worse"]
    assert rows["good"]["description"] == "Good one" and not rows["good"]["error"]
    assert "objects.shape" in rows["bad"]["error"] and rows["worse"]["error"]


def test_mistakes_are_refused_by_name():
    for text, said in {
        "mode: record": "mode",
        "objects: {trajectory: zigzag}": "objects.trajectory",
        "objects: {size_m: big}": "objects.size_m",
        "objects: {zone: {box_size: 3}}": "objects.zone.box_size",
        "objects: {custom: {id: P1}}": "objects.custom",
        "objects: {custom: [{start_enu: [1, 2]}]}": "objects.custom[0].start_enu",
        "objects:\n  custom:\n    - id: P1\n      color: #ff0000\n": "objects.custom[0].color",
        "cameras: {overrides: {A: {fps: fast}}}": "cameras.overrides.A.fps",
        "image: 3": "image",
        "mode: recorded\nrecording: {duration_s: 0}": "recording.duration_s",
        "mode: recorded\ncameras: {format: raw}": "cameras.format",
        "mode: recorded\ncameras: {fps: 0}": "cameras.fps",
        "mode: recorded\nseed: null": "seed",
    }.items():
        f = _Folder(x=text)
        message = _refused(lambda: f.run("x"))
        assert said in message, f"{text!r}: {message}"
    assert "default, x" in _refused(lambda: f.run("nowhere"))
    os.environ["SKYSIM_MODE"] = "vido"
    try:
        assert "live | recorded" in _refused(lambda: f.run("x"))
    finally:
        del os.environ["SKYSIM_MODE"]


def test_shipped_scenarios():
    os.environ["SKYSIM_SCENE"] = str(_ROOT / "infra" / "cameras" / "skysim-scene.json")
    try:
        ap = argparse.ArgumentParser()
        add_arguments(ap)
        config = _SKYSIM / "config" / "sim_config.yaml"
        rows = list_scenarios(config)
        assert len(rows) > 1
        for row in rows:
            assert not row["error"], row
            assert row["description"], f"{row['name']} has no description"
            load_run(ap.parse_args(["--config", str(config), "--scenario", row["name"]]))
    finally:
        del os.environ["SKYSIM_SCENE"]


# ---------------------------------------------------------------- when a video is generated
def _fake_video(run, seconds=1.0, phases=(0.0, 0.0)):
    """A recording of `run` whose images are b"<camera> <i>" and whose object is at x = time."""
    folder = folder_of(run)
    folder.mkdir(parents=True)
    cameras, instants = {}, set()
    for c, phase in zip(run.scene.cameras, phases):
        fps = float(c.settings["fps"])
        w = TrackWriter(folder, c.camera_id, c.width, c.height, fps, phase, "jpeg")
        for i in range(int(seconds * fps)):
            t = (i + phase) / fps
            instants.add(t)
            w.avi.add(f"{c.camera_id} {i}".encode())
            w.add_truth({"camera_id": c.camera_id, "seq": i + 1, "ts": t, "t_capture": t, "t_sim": t, "objects": [
                {"id": "O1", "color": "#ffffff", "u": 1.0, "v": 2.0, "in_image": True, "occluded": False, "enu": [t, 0, 9]}]})
        cameras[c.camera_id] = w.close()
    lines = [json.dumps({"t": t, "objects": [{"id": "O1", "enu": [t, 0, 9]}]}) + "\n" for t in sorted(instants)]
    (folder / "objects.jsonl").write_text("".join(lines))
    (folder / "recording.json").write_text(json.dumps({
        "duration_s": seconds, "cameras": cameras, "objects": [{"id": "O1"}], "zone": None, "landmarks": [],
        "content": content_of(run.cfg, run.scene)}))
    return folder


def test_a_video_is_generated_again_only_when_it_would_look_different():
    f = _Folder(v="mode: recorded\n")

    def why():
        run = f.run("v")
        return why_generate(folder_of(run), content_of(run.cfg, run.scene))

    assert why() == ["there is no video yet"]
    _fake_video(f.run("v"))
    assert why() == []
    for same in ("description: New words\n", "viewer: {fps: 3}\n", "truth: {log_file: t.jsonl}\n",
                 "cameras: {clock_offset_ms: 20, hub_can_override: true}\n"):
        f.write("v", "mode: recorded\n" + same)
        assert why() == [], same
    for other, said in {"objects: {count: 4}\n": "objects.count: 3 -> 4", "seed: 2\n": "seed: 1 -> 2",
                        "recording: {duration_s: 30}\n": "duration_s: 60.0 -> 30", "image: {noise_sigma: 0}\n": "image.noise",
                        "cameras: {fps: 8}\n": "cameras.A.fps: 5 -> 8", "cameras: {gps_error_m: 3}\n": "cameras.A.true_gps",
                        "world: {sun_elevation_deg: 5}\n": "world.sun_elevation_deg"}.items():
        f.write("v", "mode: recorded\n" + other)
        assert any(said in reason for reason in why()), (other, why())
    f.write("v", "mode: recorded\n")
    moved = _scene("A", "B")
    moved["cameras"]["u1"]["azimuth_deg"] = 90.0
    f.scene(moved)
    assert any("cameras.B.true_az_el_roll" in reason for reason in why()), why()


def test_damaged_videos_are_generated_again():
    for harm in ("rm A.avi", "truncate -s -40 A.avi", ": > B.avi", "rm recording.json", "echo '[]' > recording.json",
                 "echo { > recording.json", "sed -i 1d A.truth.jsonl", "echo junk > objects.jsonl"):
        f = _Folder(v="mode: recorded\n")
        run = f.run("v")
        folder = _fake_video(run)
        subprocess.run(harm, shell=True, cwd=folder, check=True)
        assert why_generate(folder, content_of(run.cfg, run.scene)), harm


# ---------------------------------------------------------------- the video files
def test_avi_gives_the_images_back():
    images = [b"\xff\xd8" + b"x" * n for n in (1, 2, 300, 301)]               # odd sizes are padded
    path = Path(_TMP.name) / "a.avi"
    w = AviWriter(path, 320, 180, 7.5)
    for image in images:
        w.add(image)
    with open(path, "rb") as f:
        _refused(lambda: read_avi_index(f.fileno()))                         # not finished
    w.close()
    data = path.read_bytes()
    assert struct.unpack("<I", data[4:8])[0] == len(data) - 8
    with open(path, "rb") as f:
        assert [data[at:at + size] for at, size in read_avi_index(f.fileno())] == images


# ---------------------------------------------------------------- playing
def test_the_timeline_of_the_player():
    # B: another rate, not in step with A, and no whole number of images in the loop
    f = _Folder(v="mode: recorded\ncameras: {overrides: {B: {fps: 3}}}\n")
    run = f.run("v")
    _fake_video(run, seconds=1.5, phases=(0.0, 0.4))
    player = Player(run)
    with Recording(folder_of(run)) as player.recording:
        player.t0 = 1000.0
        for track, count in zip(player.recording.tracks.values(), (7, 4)):
            assert len(track) == count
            due = [player._due(track, n) for n in range(5 * count)]
            assert all(b > a for a, b in zip(due, due[1:]))
            assert abs(due[count] - due[0] - 1.5) < 1e-9                     # a loop lasts what the config says
            for n, t in enumerate(due[1:], start=1):
                assert player._next(track, t) == n                           # due now
                assert player._next(track, t - 1e-3) == n                    # the next one
                assert player._next(track, t + 1e-3) == n + 1                # just missed
        assert player.recording.objects_at(0.0)[0]["enu"][0] == 0.0
        assert abs(player.recording.objects_at(0.95)[0]["enu"][0] - 0.8) < 1e-9


def test_what_a_hub_receives():
    f = _Folder(v="mode: recorded\ncameras: {clock_offset_ms: 250}\ntruth: {log_file: truth.jsonl}\n")
    run = f.run("v")
    run.cfg["truth"]["log_file"] = str(f.dir / "truth.jsonl")
    _fake_video(run, seconds=0.6)                                            # 3 images: several loops in 1.5 s

    async def listen():
        player = Player(run)
        await player.start()                                                 # no generation: the video is right
        a, b = asyncio.Queue(), asyncio.Queue()
        player.by_id["A"].hub_queues.add(a)
        player.by_id["B"].hub_queues.add(b)
        await asyncio.sleep(1.5)
        assert player.state_message()["recording"]["playing"]
        await player.close()
        return [[a.get_nowait() for _ in range(a.qsize())], [b.get_nowait() for _ in range(b.qsize())]]

    received = asyncio.run(listen())
    truth = [json.loads(line) for line in (f.dir / "truth.jsonl").read_text().splitlines()]
    stamps = []
    for camera, messages in zip("AB", received):
        assert len(messages) >= 7
        headers = []
        for m in messages:
            (n,) = struct.unpack(">I", m[:4])
            h, image = json.loads(m[4:4 + n]), m[4 + n:]
            i = round(h["media_pts"] * 5)
            assert image == f"{camera} {i}".encode() and h["payload_bytes"] == len(image)
            assert (h["camera_id"], h["width"], h["height"], h["format"]) == (camera, 320, 180, "jpeg")
            record = next(r for r in truth if (r["camera_id"], r["seq"]) == (camera, h["seq"]))
            assert record["ts"] == h["ts"] and record["objects"][0]["enu"][0] == i / 5
            headers.append(h)
        assert [h["seq"] for h in headers] == list(range(1, len(headers) + 1))
        assert all(abs(b["ts"] - a["ts"] - 0.2) < 1e-6 for a, b in zip(headers, headers[1:])), "also from loop to loop"
        assert len({h["extra"]["loop"] for h in headers}) >= 2
        steps = [(h["ts"] - 0.25) * 5 for h in headers]                      # the device clock runs 250 ms ahead
        assert all(abs(k - round(k)) < 1e-3 for k in steps), "on the k / fps grid, as in live mode"
        stamps.append([h["ts"] for h in headers])
    assert stamps[0] == stamps[1], "synchronized cameras share their instants"


def test_recorded_mode_loads_no_rendering_library():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import skysim.__main__, skysim.player, skysim.node_server, "
            "skysim.viewer; print([m for m in ('vtk', 'vtkmodules', 'pyvista', 'cv2', 'scipy', 'PIL', 'matplotlib') "
            "if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code, str(_SKYSIM)], capture_output=True, text=True)
    if "No module named" in out.stderr:
        raise SkipTest(out.stderr.strip().splitlines()[-1])
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


# ---------------------------------------------------------------- the real thing, small
def test_recording_end_to_end():
    try:
        import pyvista  # noqa: F401
    except ImportError as exc:
        raise SkipTest(str(exc)) from None
    f = _Folder(v="mode: recorded\nrecording: {duration_s: 1}\nworld: {ground_texture_px: 512, sky_px_per_deg: 4}\n")
    run = f.run("v")

    async def play():
        player = Player(run)
        await player.start()                                                 # generates, in a process of its own
        image = await player.camera_snapshot(player.cams[0])
        state = player.state_message()
        await player.close()
        return image, state

    image, state = asyncio.run(play())
    assert image.startswith(b"\xff\xd8") and [o["id"] for o in state["objects"]] == ["O1", "O2", "O3"]
    folder = folder_of(run)
    assert why_generate(folder, content_of(run.cfg, run.scene)) == []
    assert [p.name for p in folder.parent.iterdir()] == ["v"]                # nothing half made is left
    with Recording(folder) as r:
        assert [len(t) for t in r.tracks.values()] == [5, 5]
        for track in r.tracks.values():
            for i in range(5):
                seen, there = track.truth(i)["objects"], r.objects_at(track.time_of(i))
                assert track.image(i).startswith(b"\xff\xd8")
                assert all(abs(a - b) < 0.01 for s, o in zip(seen, there) for a, b in zip(s["enu"], o["enu"]))


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
            except SkipTest as exc:
                print(f"SKIP  {name}  {exc}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL  {name}  {type(exc).__name__}: {exc}")
    sys.exit(1 if failed else 0)
