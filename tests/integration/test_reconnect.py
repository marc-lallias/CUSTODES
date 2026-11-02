"""A Pi on wifi will drop. The source must notice, keep the camera registered,
reconnect on its own, and re-measure the clock offset afterwards."""
import asyncio
import os
import socket
import subprocess
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repository root
sys.path.insert(0, os.path.join(_ROOT, "services", "camera-hub"))

from sources.remote_source import RemoteFrameSource  # noqa: E402

NODE = os.path.join(_ROOT, "services", "camera-node", "pi_camera_node.py")
VIDEO = os.path.join(_ROOT, "infra", "cameras", "source_mp4", "camera_2.mp4")
PORT = 8123
results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def start_node():
    p = subprocess.Popen(
        [sys.executable, NODE, "--camera-id", "flaky", "--port", str(PORT),
         "--capture", "file", "--file", VIDEO, "--fps", "10", "--max-width", "480"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env=dict(os.environ, LOG_LEVEL="ERROR"))
    for _ in range(60):
        time.sleep(0.25)
        try:
            s = socket.create_connection(("127.0.0.1", PORT), timeout=0.3); s.close()
            return p
        except OSError:
            if p.poll() is not None:
                raise RuntimeError("node died")
    raise RuntimeError("node never listened")


async def main():
    node = start_node()
    src = RemoteFrameSource("flaky", f"ws://127.0.0.1:{PORT}", fps=10)
    await src.start()
    await asyncio.sleep(3)

    d = src.describe()
    check("connected and streaming", d["state"] == "live" and d["frames"] > 10, f"{d['frames']} frames")
    first_offset = d["clock_offset"]
    check("clock offset measured", first_offset is not None, f"offset={first_offset}")
    frames_before = d["frames"]
    last_ts_before = d["last_frame_ts"]

    # --- the node disappears -------------------------------------------------
    print("\n>>> killing the node")
    node.terminate()
    node.wait(timeout=10)
    await asyncio.sleep(3)

    d = src.describe()
    check("source notices the drop",
          d["state"] in ("reconnecting", "error"), f"state={d['state']}")
    check("camera keeps its identity while down", src.camera_id == "flaky", "")
    check("no frames invented while disconnected",
          d["last_frame_ts"] == last_ts_before, f"last_ts moved by {(d['last_frame_ts'] or 0) - (last_ts_before or 0)}")
    check("the failure is recorded", bool(d["last_error"]), str(d["last_error"])[:50])
    check("retry attempts are counted", d["attempts"] > 1, f"attempts={d['attempts']}")

    # --- and comes back ------------------------------------------------------
    print("\n>>> restarting the node")
    node = start_node()
    resumed = False
    for _ in range(40):  # backoff can be a few seconds
        await asyncio.sleep(1)
        d = src.describe()
        if d["state"] == "live" and d["frames"] > frames_before + 5:
            resumed = True
            break
    d = src.describe()
    check("reconnects on its own", resumed, f"state={d['state']} frames={d['frames']}")
    check("clock re-synced after reconnect", d["clock_offset"] is not None,
          f"offset={d['clock_offset']} rtt={d['clock_rtt']}")

    frame = src.latest.get()
    ok = frame is not None and frame.header.ts_source == "sensor_corrected"
    check("timestamps are corrected again", ok,
          frame.header.ts_source if frame else "no frame")
    if frame:
        drift = abs(frame.header.ts - time.time())
        check("post reconnect timestamp is sane", drift < 2.0, f"{drift*1000:.0f} ms from now")

    # --- shutdown while reconnecting -----------------------------------------
    node.terminate(); node.wait(timeout=10)
    await asyncio.sleep(1.5)
    t0 = time.time()
    await asyncio.wait_for(src.stop(), timeout=10)
    check("stops promptly even while reconnecting", time.time() - t0 < 5, f"{time.time()-t0:.1f}s")

    failed = [r for r in results if not r[1]]
    print(f"\n==== {len(results)-len(failed)}/{len(results)} passed ====")
    for n, _, dtl in failed:
        print(f"  FAILED: {n}  {dtl}")


asyncio.run(main())
