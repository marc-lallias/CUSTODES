#!/usr/bin/env python3
"""Example of the other container: connects to the hub, picks cameras, and
receives each one's scene descriptor and pose plus a live frame stream with
real life timestamps.

  python consumer.py --url ws://localhost:8765 --cameras camera_1 camera_2
  python consumer.py --url ws://localhost:8765 --all --save-dir ./captured

Frames are saved as <camera_id>/<epoch with milliseconds>.jpg, so the file name
itself carries the capture time.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import struct
import time
from collections import defaultdict, deque
from pathlib import Path

import websockets

_LEN = struct.Struct(">I")


def unpack_frame(message: bytes) -> tuple[dict, bytes]:
    (hlen,) = _LEN.unpack_from(message, 0)
    start = _LEN.size
    header = json.loads(message[start : start + hlen].decode("utf-8"))
    return header, message[start + hlen :]


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + f".{int(ts % 1 * 1000):03d}Z"


async def run(args) -> None:
    save_dir = Path(args.save_dir) if args.save_dir else None
    counts: dict[str, int] = defaultdict(int)
    # bounded: this process is expected to run for weeks
    lags: dict[str, deque] = defaultdict(lambda: deque(maxlen=5000))
    infos: dict[str, dict] = {}
    started = time.time()

    async with websockets.connect(args.url, max_size=32 * 1024 * 1024) as ws:
        welcome = json.loads(await ws.recv())
        print(f"connected: protocol {welcome.get('protocol')}, cameras {welcome.get('cameras')}")

        # 1. ask what exists
        await ws.send(json.dumps({"op": "list"}))
        while True:
            msg = await ws.recv()
            if isinstance(msg, bytes):
                continue
            data = json.loads(msg)
            if data.get("op") == "cameras":
                for scene in data.get("scenes", []):
                    print(f"  scene {scene['name'] or scene['scene_id']}: "
                          f"{scene['size']:.0f} m cube at "
                          f"{scene['origin']['lat']:.5f},{scene['origin']['lon']:.5f}")
                for cam in data["cameras"]:
                    where = ("looking up" if cam["steep"]
                             else f"az {cam['azimuth_deg']:.0f}°")
                    print(
                        f"    {cam['camera_id']:<12} {cam['kind']:<7} "
                        f"{cam['lat']:.5f},{cam['lon']:.5f}  {where}  "
                        f"el {cam['elevation_deg']:.0f}°  fov {cam['fov_degrees']:.0f}°  "
                        f"state={cam['stream']['state']}"
                    )
                break

        # 2. subscribe to the ones we want
        request = {"op": "subscribe", "payload": "jpeg"}
        request["cameras"] = "*" if args.all else args.cameras
        if args.fps:
            request["fps"] = args.fps
        await ws.send(json.dumps(request))

        # 3. consume frames
        while True:
            if args.duration and time.time() - started > args.duration:
                break
            try:
                message = await asyncio.wait_for(ws.recv(), timeout=30)
            except asyncio.TimeoutError:
                print("no data for 30s")
                continue

            if isinstance(message, str):
                data = json.loads(message)
                op = data.get("op")
                if op == "camera_info":
                    infos[data["camera_id"]] = data["camera"]
                    scene = data.get("scene") or {}
                    print(f"\n{data['camera_id']} is in scene "
                          f"{scene.get('name') or data.get('scene_id')}; its descriptor:")
                    print(json.dumps(scene.get("descriptor", {}), indent=2))
                    if save_dir:
                        save_dir.mkdir(parents=True, exist_ok=True)
                        (save_dir / f"{data['camera_id']}.json").write_text(
                            json.dumps({"camera": data["camera"], "scene": scene}, indent=2)
                        )
                elif op in ("subscribed", "unsubscribed", "registry_event", "error", "ok"):
                    print(f"<< {data}")
                continue

            header, jpeg = unpack_frame(message)
            camera_id = header["camera_id"]
            counts[camera_id] += 1
            # end to end lag: now, against the real life instant of the frame
            lag_ms = (time.time() - header["ts"]) * 1000
            lags[camera_id].append(lag_ms)

            if counts[camera_id] % args.print_every == 0:
                recent = list(lags[camera_id])[-50:]
                print(
                    f"{camera_id:<12} seq {header['seq']:<6} "
                    f"ts {header['ts']:.3f} ({iso(header['ts'])}) "
                    f"src {header['ts_source']:<17} "
                    f"lag {lag_ms:6.1f} ms  median {statistics.median(recent):6.1f} ms  "
                    f"{len(jpeg) // 1024:>4} KB"
                )

            if save_dir and jpeg:
                out = save_dir / camera_id
                out.mkdir(parents=True, exist_ok=True)
                (out / f"{header['ts']:.3f}.jpg").write_bytes(jpeg)

    print("\n--- summary ---")
    for camera_id, n in sorted(counts.items()):
        series = list(lags[camera_id])
        print(
            f"{camera_id:<12} {n:>6} frames  "
            f"lag median {statistics.median(series):6.1f} ms  max {max(series):6.1f} ms"
            + ("  (last 5000)" if n > 5000 else "")
        )


def parse_args():
    p = argparse.ArgumentParser(description="Camera hub consumer example")
    p.add_argument("--url", default=os.environ.get("HUB_URL", "ws://localhost:8765"))
    p.add_argument("--cameras", nargs="*", default=[], help="camera ids to subscribe to")
    p.add_argument("--all", action="store_true", help="subscribe to every camera, present and future")
    p.add_argument("--fps", type=float, default=None, help="client side rate limit")
    p.add_argument("--save-dir", default=os.environ.get("SAVE_DIR"), help="write frames here")
    p.add_argument("--duration", type=float, default=None, help="stop after N seconds")
    p.add_argument("--print-every", type=int, default=25)
    args = p.parse_args()
    if not args.cameras and not args.all:
        args.all = True
    return args


if __name__ == "__main__":
    try:
        asyncio.run(run(parse_args()))
    except KeyboardInterrupt:
        pass
