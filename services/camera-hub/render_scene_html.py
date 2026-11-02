#!/usr/bin/env python3
"""Export the fleet scene as a standalone interactive HTML page.

Run as a SUBPROCESS, never in the service process. PyVista's HTML export goes
through trame, which spins up a server and (via nest_asyncio) patches the
running event loop. The hub's websocket API lives on that loop, so patching it
in place would put the thing this service exists for at risk for the sake of a
convenience view. A separate interpreter costs a second and keeps the loop
untouched.

    python render_scene_html.py <descriptors.json> <out.html> [width] [height]

where descriptors.json is {"cameras": [{"camera_id": ..., "config": {...}}, ...],
"raster": "/path/to/basemap.png", "zoom": 14}
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: render_scene_html.py <descriptors.json> <out.html> [w] [h]", file=sys.stderr)
        return 2

    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_path = Path(sys.argv[2])
    width = int(sys.argv[3]) if len(sys.argv) > 3 else 1100
    height = int(sys.argv[4]) if len(sys.argv) > 4 else 800

    import numpy as np
    import pyvista as pv

    pv.OFF_SCREEN = True

    from mapview import hex_for
    from scene_model import Scene, build_scene
    from vendor.map_manager import Basemap
    from vendor.visualize import Visualizer

    entries = spec["cameras"]
    scenes = [(e["camera_id"], build_scene(e["config"], e["camera_id"])) for e in entries]
    if not scenes:
        print("no cameras", file=sys.stderr)
        return 1

    coords = scenes[0][1].coords
    xs, ys, zs = [], [], []
    for _, scene in scenes:
        lo, hi = scene.bounds
        for x in (float(lo[0]), float(hi[0])):
            for y in (float(lo[1]), float(hi[1])):
                lat, lon, _ = scene.coords.from_world([x, y, float(lo[2])])
                w = coords.to_world(lat, lon)
                xs.append(float(w[0]))
                ys.append(float(w[1]))
        zs += [float(lo[2]), float(hi[2])]

    centre = np.array([(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2])
    size = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 100.0)
    fleet = Scene(center=centre, size=size, coords=coords)
    for _, scene in scenes:
        for camera in getattr(scene, "cameras", []):
            fleet.add_camera(camera)

    basemap = None
    raster = spec.get("raster")
    if raster and Path(raster).exists():
        basemap = Basemap(
            fleet, offline=True, raster_path=raster, zoom=int(spec.get("zoom", 14)),
            z=float(fleet.bounds[0][2]),
        )

    visualizer = Visualizer(fleet, basemap=basemap, off_screen=True, window_size=(width, height))
    try:
        visualizer.plotter.set_background("#0d1117")
        if basemap is not None:
            try:
                visualizer.add_basemap(lighting=False)
            except Exception as exc:
                print(f"basemap skipped: {exc}", file=sys.stderr)

        for index, (camera_id, scene) in enumerate(scenes):
            colour = hex_for(camera_id, index)
            lo, hi = scene.bounds
            box = pv.Box(
                bounds=(float(lo[0]), float(hi[0]), float(lo[1]), float(hi[1]), float(lo[2]), float(hi[2]))
            )
            visualizer.plotter.add_mesh(box, color=colour, opacity=0.06)
            visualizer.plotter.add_mesh(box.extract_all_edges(), color=colour, line_width=2)
            for camera in getattr(scene, "cameras", []):
                visualizer.plotter.add_mesh(
                    pv.Sphere(radius=max(scene.size * 0.012, 1.0), center=np.asarray(camera.position, float)),
                    color=colour,
                )
                try:
                    visualizer.plot_frustum(camera, color=colour, opacity=0.16)
                except Exception:
                    pass

        visualizer.reset_camera(azimuth=30, elevation=20)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        visualizer.to_html(str(out_path))
    finally:
        visualizer.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
