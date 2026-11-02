"""Server -> client push.

The toggles elsewhere are *client -> server* (the browser asks to show/hide a
layer). This module is the other direction: Python computes something and
*pushes* it to every connected browser, with no request from the client.

``SpherePusher`` runs a background loop that computes a position and emits a
``dynamic_layer`` event carrying a ``LayerSpec`` for a sphere. The browser
keeps "dynamic" (pushed) layers separate from the toggle layers and merges
them, so a live update never disturbs your toggles or the camera.

This is the seam where your own computation lives: replace the body of the
loop (marked below) with a call into ``scene.py`` and emit whatever geometry
it produces — a sphere, a path, a point cloud, anything ``deck_layers.js``
can build.
"""

from __future__ import annotations

import math

from models import LayerSpec
from scene_source import SceneSource


class SpherePusher:
    def __init__(self, socketio, scene: SceneSource, layer_id: str = "probe_sphere", hz: float = 10.0):
        self.socketio = socketio
        self.scene = scene
        self.layer_id = layer_id
        self.interval = 1.0 / max(hz, 0.5)
        self._running = False

    def set_scene(self, scene: SceneSource) -> None:
        """Update the scene reference (e.g. after JSON import)."""
        self.scene = scene

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        """Begin pushing frames. Safe to call when already running."""
        if self._running:
            return
        self._running = True
        # start_background_task cooperates with the chosen async mode (threading
        # here). Do NOT use a bare threading.Thread + time.sleep with eventlet.
        self.socketio.start_background_task(self._loop)

    def stop(self) -> None:
        """Stop pushing and tell clients to drop the sphere layer."""
        self._running = False
        self.socketio.emit("remove_dynamic_layer", {"id": self.layer_id})

    def _loop(self) -> None:
        t = 0.0

        while self._running:
            # Re-read every frame rather than once before the loop: set_scene()
            # can swap the scene underneath a running pusher, and a cached
            # centre would leave the sphere orbiting wherever the *previous*
            # scene used to be.
            center = self.scene.center()
            lat0, lng0 = center["latitude"], center["longitude"]

            # ============================================================
            # YOUR COMPUTATION GOES HERE.
            # Anything you can compute in Python — typically via scene.py —
            # becomes a record below. This demo just orbits a point around the
            # scene centre and bobs its altitude, but you might do e.g.:
            #
            #     x, y, z = self.scene.probe(t)          # your method
            #     lng, lat, alt = your_local_to_lnglat(x, y, z)
            #
            radius_m = 70.0
            lng = lng0 + (radius_m / 111_320.0 / math.cos(math.radians(lat0))) * math.cos(t)
            lat = lat0 + (radius_m / 111_320.0) * math.sin(t)
            alt = 30.0 + 12.0 * math.sin(t * 2.0)
            # ============================================================

            spec = LayerSpec(
                id=self.layer_id,
                deck_type="SimpleMeshLayer",   # a real 3D sphere (mesh-layers)
                data=[{"position": [lng, lat, alt], "radius": 10, "color": [255, 90, 200]}],
                # props={"sizeScale": 1},
                props={
                    "sizeScale": 1,
                    "transitions": {"getPosition": {"duration": 120, "type": "interpolation"}},
                },
            ).to_dict()

            # No `broadcast=` kwarg here: a plain socketio.emit() from a
            # background task already goes to all connected clients.
            self.socketio.emit("dynamic_layer", spec)

            t += self.interval
            self.socketio.sleep(self.interval)
