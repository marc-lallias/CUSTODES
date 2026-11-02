"""Check the service against the sky simulator: is the aircraft found, and where?

    python tools/skysim_check.py --skysim /path/to/skysim
    python tools/skysim_check.py --skysim /path/to/skysim --size 6 --frames 150 --config config.yaml
    python tools/skysim_check.py --skysim /path/to/skysim --keep run1 --cpp      # keep frames + metadata.json

It drives the simulator's own renderer (aircraft, lens blur, sensor noise, JPEG) at exact 1/fps
instants, without the hub in between, feeds the frames to the detector and compares what it
reports with the simulator's truth log. Nothing here is real time: it answers "found or not, and
how far off", and prints how long a tick took.

With --cpp it also writes metadata.json for ray_voxel.cpp, so the C++ can be run on the very same
frames:   ./ray_voxel run1/metadata.json run1/frames run1/grid.bin

Written against the simulator as shared (skysim/renderer.py's Engine); it uses its internals.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import statistics
import struct
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def generate(skysim: Path, out: Path, frames: int, fps: float, objects: dict, scene_file: Path,
             sim_config: Path, start_s: float = 2.0) -> None:
    """Render `frames` frames per camera into out/frames/<camera>/NNNN.jpg, with index.json and truth.jsonl."""
    os.environ.setdefault("VTK_DEFAULT_OPENGL_WINDOW", "vtkEGLRenderWindow")      # render without a screen
    sys.path.insert(0, str(skysim))
    from skysim.config import load_config
    from skysim.renderer import Engine
    from skysim.scene import load_scene

    (out / "frames").mkdir(parents=True, exist_ok=True)
    cfg = load_config(sim_config)
    cfg["viewer"]["enabled"] = False
    cfg["cameras"]["always_capture"] = True
    cfg["cameras"]["fps"] = fps
    cfg["truth"]["log_file"] = str(out / "truth.jsonl")
    cfg["objects"].update(objects)
    (out / "truth.jsonl").unlink(missing_ok=True)
    scene = load_scene(scene_file, cfg)

    class Loop:                                    # stands in for asyncio: deliver right away
        def call_soon_threadsafe(self, fn, *args):
            fn(*args)

    class Now:                                     # stands in for the worker pool: run right away
        def submit(self, fn, *args, **kwargs):
            fn(*args, **kwargs)

    engine = Engine(cfg, scene, Loop())
    engine._setup()
    sent = {}
    for cam in engine.cams:
        cam.executor, cam.always_capture = Now(), True
        cam.deliver = (lambda message, full, prev, name=cam.sim.camera_id: sent.__setitem__(name, message))
        (out / "frames" / cam.sim.camera_id).mkdir(exist_ok=True)
    start = (time.time() - engine.t0) + start_s
    index = []
    for k in range(frames):
        instant = engine.t0 + start + k / fps
        for cam in engine.cams:
            engine._render_camera(cam, instant)
            message = sent.pop(cam.sim.camera_id)
            (header_len,) = struct.unpack_from(">I", message, 0)
            header = json.loads(message[4:4 + header_len])
            name = f"{cam.sim.camera_id}/{k:04d}.jpg"
            (out / "frames" / name).write_bytes(message[4 + header_len:])
            index.append({"k": k, "camera_id": cam.sim.camera_id, "ts": header["ts"], "file": name})
    if engine.truth_log is not None:
        try:
            engine.truth_log.f.close()
        except Exception:
            pass
    json.dump({"fps": fps, "frames": frames, "objects": cfg["objects"], "index": index,
               "cameras": [{"camera_id": c.sim.camera_id, "uid": c.sim.uid} for c in engine.cams]},
              open(out / "index.json", "w"))


class Recording:
    """The frames and the truth of one generated run."""

    def __init__(self, folder: Path) -> None:
        self.dir = folder
        meta = json.load(open(folder / "index.json"))
        self.frames, self.fps, self.objects = meta["frames"], meta["fps"], meta["objects"]
        self.names = [c["camera_id"] for c in meta["cameras"]]
        self.uid = {c["camera_id"]: c["uid"] for c in meta["cameras"]}
        self.ts = {(i["camera_id"], i["k"]): i["ts"] for i in meta["index"]}
        per_camera = collections.defaultdict(list)
        for line in open(folder / "truth.jsonl"):
            row = json.loads(line)
            per_camera[row["camera_id"]].append(row)
        rows = sorted(per_camera[self.names[0]], key=lambda r: r["seq"])
        self.truth = [[np.array(o["enu"]) for o in row["objects"]] for row in rows]      # per frame, per object

    def gray(self, camera: str, k: int) -> np.ndarray:
        from PIL import Image
        return np.asarray(Image.open(self.dir / "frames" / camera / f"{k:04d}.jpg").convert("L"))


def check(rec: Recording, scene: dict, cfg, warmup: int, reach: float) -> dict:
    """Run the detector (with the Config `cfg`) over the recording; score it after `warmup` frames."""
    from detector.backend import get_backend
    from detector.detect import Detector

    det = Detector(cfg, get_backend(cfg.backend, cfg.device))
    det.configure(scene, list(scene["cameras"].values()))
    objects = len(rec.truth[0])
    found, errors, false, ms, ticks = [0] * objects, [[] for _ in range(objects)], 0, [], 0
    for k in range(rec.frames):
        images = {rec.uid[name]: rec.gray(name, k) for name in rec.names}
        started = time.perf_counter()
        result = det.process(images, rec.ts[(rec.names[0], k)])
        ms.append((time.perf_counter() - started) * 1e3)
        if k < warmup:
            continue
        ticks += 1
        claimed = set()
        for n, truth in enumerate(rec.truth[k]):
            dist = [float(np.linalg.norm(np.asarray(d.position) - truth)) for d in result.detections]
            if dist and min(dist) <= reach:
                found[n] += 1
                errors[n].append(min(dist))
                claimed.add(dist.index(min(dist)))
        false += len(result.detections) - len(claimed)
    return {"ticks": ticks, "found": [f / ticks for f in found], "false_per_tick": false / ticks,
            "error_m": [statistics.median(e) if e else float("nan") for e in errors],
            "ms_per_tick": statistics.mean(ms[5:]),
            "cameras": {det.cameras[u].name: (m.noise, m.last_threshold) for u, m in det._motion.items()}}


def cpp_metadata(rec: Recording, scene: dict, out: Path) -> int:
    """metadata.json for ray_voxel.cpp: its camera looks down -z; world = Rz(yaw) Ry(roll) Rx(pitch)."""
    from detector.camera import flat_gps_to_enu
    origin = list(scene["coords"]["origin"])
    rows = []
    for index, cam in enumerate(scene["cameras"].values()):
        for k in range(rec.frames):
            rows.append({"camera_index": index, "frame_index": k,
                         "camera_position": flat_gps_to_enu(*cam["gps"], origin),
                         "yaw": -cam["azimuth_deg"], "pitch": 90.0 + cam["elevation_deg"], "roll": 0.0,
                         "fov_degrees": cam["fov_degrees"], "image_file": f"{cam['camera_id']}/{k:04d}.jpg"})
    json.dump(rows, open(out, "w"))
    return len(rows)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--skysim", required=True, type=Path, help="the simulator's folder (the one holding skysim/)")
    p.add_argument("--scene", type=Path, help="scene file (default: <skysim>/scenes/scene-1.json)")
    p.add_argument("--sim-config", type=Path, help="default: <skysim>/config/sim_config.yaml")
    p.add_argument("--config", type=Path, help="the detector's config.yaml (default: built-in defaults)")
    p.add_argument("--frames", type=int, default=120)
    p.add_argument("--fps", type=float, default=15.0)
    p.add_argument("--size", type=float, help="aircraft size in metres (objects.size_m)")
    p.add_argument("--objects", default="{}", help='more of the simulator\'s objects section, as JSON')
    p.add_argument("--warmup", type=int, default=45, help="frames before scoring starts")
    p.add_argument("--reach", type=float, default=40.0, help="a detection this close to an object counts as it, m")
    p.add_argument("--keep", type=Path, help="keep the frames here (and reuse them if they are already there)")
    p.add_argument("--cpp", action="store_true", help="also write metadata.json for ray_voxel.cpp (needs --keep)")
    args = p.parse_args()

    scene_file = args.scene or args.skysim / "scenes" / "scene-1.json"
    scene = json.load(open(scene_file))
    objects = json.loads(args.objects)
    if args.size:
        objects["size_m"] = args.size
    folder = args.keep or Path(tempfile.mkdtemp(prefix="skysim_check_"))
    if not (folder / "index.json").exists():
        print(f"rendering {args.frames} frames x {len(scene['cameras'])} cameras into {folder} ...", flush=True)
        generate(args.skysim, folder, args.frames, args.fps, objects, scene_file,
                 args.sim_config or args.skysim / "config" / "sim_config.yaml")
    rec = Recording(folder)
    from detector.config import Config, load_config
    cfg = load_config(args.config) if args.config else Config.from_dict({})     # the service's own loader
    got = check(rec, scene, cfg, args.warmup, args.reach)
    print(f"{rec.frames} frames at {rec.fps:g} fps, aircraft {rec.objects.get('size_m', '?')} m, {got['ticks']} ticks scored")
    for n, (share, error) in enumerate(zip(got["found"], got["error_m"])):
        print(f"  object {n}: found in {share:.0%} of ticks, median error {error:.1f} m")
    print(f"  false detections per tick {got['false_per_tick']:.2f}   detection {got['ms_per_tick']:.0f} ms per tick")
    print("  cameras (noise, threshold used, grey levels): "
          + ", ".join(f"{name} {noise:.2f}/{used:.2f}" for name, (noise, used) in got["cameras"].items()))
    if args.cpp:
        if not args.keep:
            sys.exit("--cpp needs --keep, so that the frames stay")
        rows = cpp_metadata(rec, scene, folder / "metadata.json")
        print(f"  wrote {folder / 'metadata.json'} ({rows} frames):  ./ray_voxel {folder}/metadata.json {folder}/frames {folder}/grid.bin")


if __name__ == "__main__":
    main()
