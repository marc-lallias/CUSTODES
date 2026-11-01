"""Send voxels to the dashboard.

Run this while the dashboard is open and toggle "Voxels" on — you'll see cubes
appear. It connects to the web server as a Socket.IO client and emits
``voxel_update`` events shaped like::

    {"voxels": {"i,j,k": value, ...}}

where (i, j, k) is a cube index in the scene's grid and value drives its colour
(0..1: blue -> red). Cubes not refreshed within VOXEL_RESET_AFTER seconds fade
out on the server automatically, so this loop just keeps sending what's "on".

Usage
-----
    pip install "python-socketio[client]"
    python send_voxels.py                      # localhost:5000, moving demo blob
    python send_voxels.py --url http://host:5000
    python send_voxels.py --once               # send one frame and exit

The cube indices here are just made up so you can see something. Swap the body
of ``frame()`` for your detector's real (i, j, k) -> value output. Use the same
CELL_M and scene as the server so the indices line up (the grid is built from
the loaded scene's box; a fresh server with the demo scene has a 40x40x16-ish
grid, so small indices near the middle are safe).
"""

from __future__ import annotations

import argparse
import math
import time

import socketio


def frame(t: float) -> dict[str, float]:
    """Return {"i,j,k": value} for this moment. Demo: a little 3x3x3 blob that
    slides around and pulses. Replace with your detector output."""
    voxels: dict[str, float] = {}

    # centre of the grid-ish; the demo scene grid is roughly 40 wide, so aim
    # near the middle and let it wander a few cells.
    cx = 20 + int(6 * math.cos(t))
    cy = 20 + int(6 * math.sin(t))
    cz = 6

    for di in range(-1, 2):
        for dj in range(-1, 2):
            for dk in range(-1, 2):
                i, j, k = cx + di, cy + dj, cz + dk
                # value: high in the centre of the blob, lower at edges, pulsing
                d = (di * di + dj * dj + dk * dk) ** 0.5
                value = max(0.0, (1.0 - d / 2.0)) * (0.6 + 0.4 * math.sin(t * 2))
                if value > 0.05:
                    voxels[f"{i},{j},{k}"] = round(value, 3)
    return voxels


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:5000", help="dashboard URL")
    ap.add_argument("--hz", type=float, default=5.0, help="frames per second")
    ap.add_argument("--once", action="store_true", help="send one frame and exit")
    args = ap.parse_args()

    sio = socketio.Client()
    sio.connect(args.url)
    print(f"connected to {args.url} — toggle 'Voxels' on in the dashboard")

    try:
        if args.once:
            sio.emit("voxel_update", {"voxels": frame(0.0)})
            print("sent one frame")
            time.sleep(0.5)
            return

        t = 0.0
        dt = 1.0 / max(args.hz, 0.5)
        while True:
            voxels = frame(t)
            sio.emit("voxel_update", {"voxels": voxels})
            print(f"\rt={t:6.1f}  sent {len(voxels):3d} voxels", end="", flush=True)
            t += dt
            time.sleep(dt)
    except KeyboardInterrupt:
        print("\nstopping — clearing voxels")
        sio.emit("clear_voxels")
        time.sleep(0.3)
    finally:
        sio.disconnect()


if __name__ == "__main__":
    main()
