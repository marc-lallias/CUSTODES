#!/usr/bin/env python3
"""Manual test for the camera-hub import.

Talks to a *running* hub the way the dashboard does — connect, ``list``, build a
``HubSceneSource`` — and prints what came back: the scene box, every camera with
its pose and stream state, and the frustum/overlap geometry the map would draw.
No dashboard and no browser required, so a failure here is the hub or the
translation, never the UI.

Usage
-----
    # 1) The hub must be running (camera_service).
    # 2) From the dashboard's service folder:
    pip install websockets
    python test/hub_import_test.py                       # ws://localhost:8765
    python test/hub_import_test.py --url ws://192.168.1.10:8765
    python test/hub_import_test.py --watch 60            # follow changes for 60s

Exit code is 0 when at least one placeable camera was imported, 1 otherwise.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub_client import HubClient          # noqa: E402
from hub_source import HubSceneSource     # noqa: E402
from py_deck_map import PyDeckMap         # noqa: E402


def report(state: dict, http_base: str) -> HubSceneSource:
    scene = HubSceneSource(state.get("scenes"), state.get("cameras"), http_base=http_base)

    box = scene.scene_dict or {}
    origin = (box.get("coords") or {}).get("origin")
    print(f"\nscene box   center {box.get('center')}  size {box.get('size')}  origin {origin}")
    print(f"map centre  {scene.center()}")

    for cam in scene.cameras():
        lon, lat, alt = cam["position"]
        print(
            f"  {str(cam['name']):<14} {cam['id']:<14} {str(cam.get('kind')):<7} "
            f"{lat:.5f},{lon:.5f} alt {alt:.0f}m  "
            f"scene={cam.get('scene')}  state={cam.get('stream_state')}"
            + ("" if cam.get("enabled", True) else "  [disabled]")
        )
        print(f"                 live {cam.get('hub_stream_url')}"
              + (f"   clip {cam['video']}" if cam.get("video") else ""))

    if scene.skipped:
        print(f"  skipped (no position): {', '.join(scene.skipped)}")

    # The same geometry the map would draw, so a silent geometry failure shows.
    pydeck_map = PyDeckMap(scene)
    overlap = pydeck_map.overlap_meta()
    print(
        f"\ngeometry    {len(scene.frustums())} frustum records, "
        f"{len(scene.frustum_volumes())} volumes, "
        f"grid {pydeck_map.grid.nx}x{pydeck_map.grid.ny}x{pydeck_map.grid.nz} "
        f"@ {pydeck_map.grid.cell:.0f} m, "
        f"overlap {overlap.get('voxels', 0)} cube(s)"
    )
    return scene


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("HUB_WS_URL", "ws://localhost:8765"))
    parser.add_argument("--http", default=os.environ.get("HUB_HTTP_URL", "http://localhost:8080"))
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds to wait for the first list")
    parser.add_argument("--watch", type=float, default=0.0, help="keep following changes for N seconds")
    args = parser.parse_args()

    first = threading.Event()
    imported: list[HubSceneSource] = []

    def on_state(state: dict) -> None:
        imported.append(report(state, args.http))
        first.set()

    client = HubClient(args.url, on_state)
    if not client.available:
        print("Missing dependency. Run:  pip install websockets")
        return 1

    print(f"connecting to {args.url} ...")
    client.start()
    ok = first.wait(args.timeout)
    if args.watch and ok:
        print(f"\nwatching for changes for {args.watch:.0f}s (add or move a camera in the hub) ...")
        time.sleep(args.watch)
    client.stop()

    if not ok:
        print(f"\nFAIL: no reply within {args.timeout:.0f}s — {client.status()}")
        return 1
    cameras = imported[-1].cameras()
    print(f"\n{'PASS' if cameras else 'FAIL'}: imported {len(cameras)} camera(s) "
          f"in {len(imported[-1].hub_scenes)} scene(s)")
    return 0 if cameras else 1


if __name__ == "__main__":
    sys.exit(main())
