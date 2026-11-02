"""Edge cases that the happy path tests never touched."""
import asyncio
import json
import struct
import sys
import time

from pathlib import Path as _Path
_HUB = _Path(__file__).resolve().parents[1]    # services/camera-hub
_ROOT = _Path(__file__).resolve().parents[3]   # repository root
sys.path.insert(0, str(_HUB))
sys.path.insert(0, str(_ROOT / "services" / "camera-node"))

import websockets

HUB = "ws://127.0.0.1:8765"
_LEN = struct.Struct(">I")
results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


async def recv_until(ws, op, timeout=10, collect_frames=None):
    end = time.time() + timeout
    while time.time() < end:
        try:
            msg = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
        except asyncio.TimeoutError:
            return None
        if isinstance(msg, bytes):
            if collect_frames is not None:
                n = _LEN.unpack_from(msg, 0)[0]
                collect_frames.append(json.loads(msg[4 : 4 + n]))
            continue
        data = json.loads(msg)
        if data.get("op") == op:
            return data
    return None



async def drain(ws, seconds, frames):
    """Keep receiving for N seconds, collecting frame headers."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            msg = await asyncio.wait_for(ws.recv(), timeout=max(0.05, end - time.time()))
        except asyncio.TimeoutError:
            return
        if isinstance(msg, bytes):
            n = _LEN.unpack_from(msg, 0)[0]
            frames.append(json.loads(msg[4:4 + n]))


async def t_remove_while_subscribed():
    """Removing a camera must stop its stream and tell the subscriber."""
    async with websockets.connect(HUB) as ws:
        await recv_until(ws, "welcome")
        await ws.send(json.dumps({"op": "subscribe", "cameras": ["camera_3"]}))
        await recv_until(ws, "subscribed")
        frames = []
        await recv_until(ws, "camera_info", collect_frames=frames)
        await drain(ws, 1.5, frames)
        before = len(frames)
        check("stream flowing before removal", before > 5, f"{before} frames")

        await ws.send(json.dumps({"op": "remove_camera", "camera_id": "camera_3"}))
        ev = await recv_until(ws, "registry_event", timeout=5, collect_frames=frames)
        check("removal event delivered", ev is not None and ev.get("event") == "removed", str(ev))

        await drain(ws, 1.0, frames)
        mark = len(frames)
        await drain(ws, 1.5, frames)
        check("stream stopped after removal", len(frames) == mark, f"{len(frames) - mark} extra frames")


async def t_follow_all_picks_up_new():
    """A client subscribed with '*' must receive cameras added later."""
    async with websockets.connect(HUB) as ws:
        await recv_until(ws, "welcome")
        await ws.send(json.dumps({"op": "subscribe", "cameras": "*"}))
        await recv_until(ws, "subscribed")
        frames = []

        await ws.send(json.dumps({
            "op": "add_camera", "camera_id": "camera_3",
            "config": {"center": [-800, 1500, 1100], "size": 3000,
                       "coords": {"mode": "gps", "origin": [47.8955, 1.9125, 96.5]}}}))
        ok = await recv_until(ws, "ok", timeout=8, collect_frames=frames)
        check("re-add camera_3 accepted", ok is not None, str(ok)[:80] if ok else "no reply")

        await drain(ws, 2.5, frames)
        got = {f["camera_id"] for f in frames}
        check("follow_all streams the new camera", "camera_3" in got, f"got {sorted(got)}")


async def t_two_consumers_independent():
    """Two consumers on the same camera, one throttled, must not affect each other."""
    fast, slow = [], []

    async def client(store, fps=None):
        async with websockets.connect(HUB) as ws:
            await recv_until(ws, "welcome")
            req = {"op": "subscribe", "cameras": ["camera_1"]}
            if fps:
                req["fps"] = fps
            await ws.send(json.dumps(req))
            end = time.time() + 4
            while time.time() < end:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=1)
                except asyncio.TimeoutError:
                    continue
                if isinstance(msg, bytes):
                    n = _LEN.unpack_from(msg, 0)[0]
                    store.append(json.loads(msg[4 : 4 + n]))

    await asyncio.gather(client(fast), client(slow, fps=2))
    check("unthrottled consumer at full rate", len(fast) > 40, f"{len(fast)} frames in 4s")
    check("throttled consumer respects fps", 4 <= len(slow) <= 14, f"{len(slow)} frames in 4s")
    if fast and slow:
        shared = {f["seq"] for f in fast} & {f["seq"] for f in slow}
        check("both consumers see the same sequence space", len(shared) > 0, f"{len(shared)} shared seqs")


async def t_error_cases():
    async with websockets.connect(HUB) as ws:
        await recv_until(ws, "welcome")

        await ws.send(json.dumps({"op": "remove_camera", "camera_id": "does_not_exist"}))
        err = await recv_until(ws, "error", timeout=5)
        check("unknown camera removal errors cleanly", err is not None, str(err)[:70])
        check("error is labelled op=error, not the request name",
              err is not None and err.get("op") == "error" and err.get("request") == "remove_camera",
              str(err)[:90])

        await ws.send(json.dumps({"op": "subscribe", "cameras": ["ghost_cam"]}))
        sub = await recv_until(ws, "subscribed", timeout=5)
        check("unknown camera reported in 'unknown'", sub and sub.get("unknown") == ["ghost_cam"], str(sub)[:90])

        await ws.send("not json at all")
        err = await recv_until(ws, "error", timeout=5)
        check("malformed JSON handled", err is not None, str(err)[:60])

        await ws.send(json.dumps({"op": "nonsense_op"}))
        err = await recv_until(ws, "error", timeout=5)
        check("unknown op handled", err is not None, str(err)[:60])

        await ws.send(json.dumps({"op": "add_camera", "camera_id": "camera_1",
                                  "config": {"center": [0, 0, 1], "size": 1,
                                             "coords": {"mode": "gps", "origin": [1, 1, 1]}}}))
        err = await recv_until(ws, "error", timeout=5)
        check("duplicate camera id rejected", err is not None, str(err)[:70])

        await ws.send(json.dumps({"op": "add_camera", "camera_id": "no_video_cam",
                                  "config": {"center": [0, 0, 1], "size": 1,
                                             "coords": {"mode": "gps", "origin": [1, 1, 1]}}}))
        err = await recv_until(ws, "error", timeout=5)
        check("missing mp4 rejected with a clear message", err is not None, str(err)[:90])

        await ws.send(json.dumps({"op": "ping", "t": time.time()}))
        pong = await recv_until(ws, "pong", timeout=5)
        check("session survives all the bad input", pong is not None, "")


async def t_dead_remote():
    """A node that is not there must not wedge the hub."""
    async with websockets.connect(HUB) as ws:
        await recv_until(ws, "welcome")
        await ws.send(json.dumps({"op": "add_camera", "camera_id": "dead_pi",
                                  "url": "ws://127.0.0.1:59999",
                                  "config": {"center": [0, 0, 100], "size": 200,
                                             "coords": {"mode": "gps", "origin": [47.9, 1.9, 0]}}}))
        ok = await recv_until(ws, "ok", timeout=8)
        check("unreachable node still registers", ok is not None, "")
        await asyncio.sleep(3)
        await ws.send(json.dumps({"op": "list"}))
        lst = await recv_until(ws, "cameras", timeout=8)
        cam = None
        if lst:
            cam = next((c for c in lst["cameras"] if c["camera_id"] == "dead_pi"), None)
        check("unreachable node reports its state",
              cam is not None and cam["stream"]["state"] in ("error", "reconnecting", "starting"),
              cam["stream"]["state"] if cam else "not found")
        check("unreachable node records the error",
              cam is not None and cam["stream"]["last_error"], (cam or {}).get("stream", {}).get("last_error", "")[:60])

        await ws.send(json.dumps({"op": "remove_camera", "camera_id": "dead_pi"}))
        okr = await recv_until(ws, "ok", timeout=5)
        check("reconnecting camera can be removed", okr is not None, "")


async def main():
    for fn in (t_remove_while_subscribed, t_follow_all_picks_up_new, t_two_consumers_independent,
               t_error_cases, t_dead_remote):
        print(f"\n--- {fn.__name__} ---", flush=True)
        try:
            await fn()
        except Exception as exc:
            check(fn.__name__, False, f"raised {type(exc).__name__}: {exc}")
    failed = [r for r in results if not r[1]]
    print(f"\n==== {len(results) - len(failed)}/{len(results)} passed ====")
    for name, _, detail in failed:
        print(f"  FAILED: {name}  {detail}")


def start_hub():
    import os, subprocess
    env = dict(os.environ,
               CAMERAS_DIR=str(_ROOT / "infra" / "cameras"),
               VIDEO_DIR=str(_ROOT / "infra" / "cameras" / "source_mp4"),
               STATE_DIR="/tmp/state", MAP_OFFLINE="1")
    log = open("/tmp/hub.log", "w")
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=str(_HUB),
                            stdout=log, stderr=subprocess.STDOUT, env=env)
    for _ in range(60):
        time.sleep(0.5)
        try:
            import socket
            s = socket.create_connection(("127.0.0.1", 8765), timeout=0.5); s.close()
            time.sleep(1.5)
            return proc
        except OSError:
            if proc.poll() is not None:
                raise RuntimeError("hub exited: " + open("/tmp/hub.log").read()[-800:])
    raise RuntimeError("hub never listened")


hub = start_hub()
try:
    asyncio.run(main())
finally:
    hub.terminate()
    hub.wait(timeout=10)
