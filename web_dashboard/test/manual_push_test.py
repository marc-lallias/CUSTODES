#!/usr/bin/env python3
"""Manual test for the server -> client push (the live sphere).

Connects to a *running* dashboard as a Socket.IO client, starts the sphere,
collects a few pushed frames, prints them, stops the sphere, and reports
PASS/FAIL. No browser required.

Usage
-----
    # 1) In one terminal, start the server:
    python app.py

    # 2) In another terminal:
    pip install "python-socketio[client]"
    python tests/manual_push_test.py                 # defaults to localhost:5000
    python tests/manual_push_test.py --url http://127.0.0.1:5000 --frames 15

Exit code is 0 on success, 1 on failure (handy for scripting/CI).
"""

from __future__ import annotations

import argparse
import sys
import threading
import time

try:
    import socketio  # from: pip install "python-socketio[client]"
except ImportError:
    print("Missing dependency. Run:  pip install \"python-socketio[client]\"")
    sys.exit(1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5000", help="dashboard URL")
    parser.add_argument("--frames", type=int, default=10, help="frames to collect before passing")
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds to wait for frames")
    args = parser.parse_args()

    sio = socketio.Client(logger=False, engineio_logger=False)
    received: list[dict] = []
    done = threading.Event()

    @sio.event
    def connect():
        print(f"connected to {args.url}")
        print("→ emitting start_sphere")
        sio.emit("start_sphere")

    @sio.on("dynamic_layer")
    def on_dynamic_layer(spec):
        # Each push is a LayerSpec dict for the sphere.
        record = (spec.get("data") or [{}])[0]
        pos = record.get("position")
        received.append(spec)
        print(f"  frame {len(received):2d}: id={spec.get('id')!r:16} "
              f"type={spec.get('deck_type'):16} position={pos}")
        if len(received) >= args.frames:
            done.set()

    @sio.on("sphere_state")
    def on_sphere_state(msg):
        print(f"  sphere_state: running={msg.get('running')}")

    @sio.on("snapshot")
    def on_snapshot(snap):
        layer_ids = [l.get("id") for l in snap.get("layers", [])]
        print(f"  snapshot received (layers={layer_ids}, sphere_running={snap.get('sphere_running')})")

    try:
        sio.connect(args.url)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: could not connect to {args.url}: {exc}")
        print("Is the server running?  python app.py")
        return 1

    ok = done.wait(timeout=args.timeout)

    print("→ emitting stop_sphere")
    sio.emit("stop_sphere")
    time.sleep(0.3)  # let the stop + remove_dynamic_layer flush
    sio.disconnect()

    print("-" * 56)
    if ok:
        first = received[0]["data"][0]["position"]
        last = received[-1]["data"][0]["position"]
        moved = first != last
        print(f"received {len(received)} frames; first={first} last={last}")
        print(f"position changed over time: {moved}")
        print("PASS" if moved else "FAIL: sphere did not move")
        return 0 if moved else 1

    print(f"FAIL: only received {len(received)} frame(s) in {args.timeout}s "
          f"(expected {args.frames})")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
