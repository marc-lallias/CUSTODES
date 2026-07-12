"""Turns scene geometry into deck.gl layers.

This is the dashboard's stand-in for your existing ``PyDeckMap`` (from
map_manager.py). Its single job is the *rendering* decision: given the raw
geometry from a ``SceneSource``, which deck.gl layer type and styling should
each category use?

Why ``LayerSpec`` instead of ``pydeck.Deck.to_html()``?
-------------------------------------------------------
``to_html()`` produces a whole page and is perfect for a one-shot export, but
it cannot be patched in place. For a dashboard that toggles layers many times
per session we want to update *only* the layers and never disturb the camera.
So this class emits small per-layer descriptions; the browser instantiates
the deck.gl layers and calls ``setProps({layers})``. The view state is owned
by the base map and is never reset by a toggle.

INTEGRATION POINT
-----------------
If you already build ``pydeck.Layer`` objects, you have two clean options:

  1. Keep them. Read ``layer.to_json()`` for each and forward that JSON; then
     do the equivalent conversion in deck_layers.js. (Most faithful to PyDeck.)
  2. Port the per-category styling into the ``_frustums`` / ``_voxels`` /
     ``_rays`` / ``_cameras`` methods below. (Simplest; recommended.)

Either way, the rest of the app only sees ``LayerSpec`` objects.
"""

from __future__ import annotations

from models import LayerSpec, LayerState
from scene_source import SceneSource

# Layer colours live here because colour is a rendering decision. They match
# the swatches in the sidebar so the controls double as a live legend.
FRUSTUM_COLOR = [255, 170, 60]
CAMERA_COLOR = [240, 80, 80]


class PyDeckMap:
    """Builds deck.gl layer specs from a scene."""

    def __init__(self, scene: SceneSource):
        self.scene = scene

    def view_state(self) -> dict[str, float]:
        """Initial camera. The base map owns it after first paint."""
        center = self.scene.center()
        return {
            "longitude": center["longitude"],
            "latitude": center["latitude"],
            "zoom": 16.5,
            "pitch": 55,
            "bearing": 20,
        }

    def build(self, state: LayerState) -> list[LayerSpec]:
        """Return specs only for the categories that are switched on."""
        builders = {
            "frustums": self._frustums,
            "voxels": self._voxels,
            "rays": self._rays,
            "cameras": self._cameras,
        }
        specs: list[LayerSpec] = []
        for name, build in builders.items():
            if state.is_visible(name):
                res = build()
                if isinstance(res, list):
                    specs.extend(res)
                elif res:
                    specs.append(res)
        # Drop anything that turned out empty so the client isn't handed noise.
        return [spec for spec in specs if getattr(spec, "data", None)]

    # -- per-category rendering ------------------------------------------
    # Each method picks a deck.gl layer type and props. Accessors that read
    # per-record fields (getPath, getElevation, ...) are wired in
    # deck_layers.js; props here override or supplement them.

    def _frustums(self):
        """Returns list of LayerSpecs: PathLayer (edges) + PolygonLayer (translucent filled far faces)."""
        all_data = self.scene.frustums() or []
        path_data = [d for d in all_data if "path" in d]
        poly_data = [d for d in all_data if "polygon" in d]

        layers = []
        if path_data:
            layers.append(LayerSpec(
                id="frustums-edges",
                deck_type="PathLayer",
                data=path_data,
                props={
                    "widthUnits": "pixels",
                    "getWidth": 2,
                    "widthMinPixels": 1.5,
                    "jointRounded": True,
                    "capRounded": True,
                    "opacity": 0.9,
                },
            ))
        if poly_data:
            layers.append(LayerSpec(
                id="frustums-fill",
                deck_type="PolygonLayer",
                data=poly_data,
                props={
                    "stroked": False,
                    "filled": True,
                    "extruded": False,
                    "opacity": 0.22,
                    # getFillColor comes from d.color (rgba) via LAYER_ACCESSORS
                },
            ))
        return layers

    def _voxels(self) -> LayerSpec:
        return LayerSpec(
            id="voxels",
            deck_type="ColumnLayer",
            data=self.scene.voxels(),
            props={
                # diskResolution 4 + 45deg => square columns that read as voxels.
                "diskResolution": 4,
                "angle": 45,
                "radius": 7,
                "extruded": True,
                "opacity": 0.85,
                # getFillColor + getElevation come from the per-record accessors.
            },
        )

    def _rays(self) -> LayerSpec:
        return LayerSpec(
            id="rays",
            deck_type="LineLayer",
            data=self.scene.rays(),
            props={
                "widthUnits": "pixels",
                "getWidth": 1.5,
                "widthMinPixels": 1,
                # getColor comes from each record's "color".
            },
        )

    def _cameras(self) -> LayerSpec:
        return LayerSpec(
            id="cameras",
            deck_type="ScatterplotLayer",
            data=self.scene.cameras(),
            props={
                "getFillColor": CAMERA_COLOR,
                "radiusUnits": "pixels",
                "getRadius": 6,
                "radiusMinPixels": 4,
                "stroked": True,
                "getLineColor": [255, 255, 255],
                "lineWidthMinPixels": 1,
                # Each record keeps id/name, which the future video panel reuses
                # (e.g. via deck.gl picking -> open that camera's clip).
            },
        )
