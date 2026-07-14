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

from typing import Any

from frustum_overlap import DEFAULT_PALETTE, FrustumOverlap
from models import LayerSpec, LayerState
from scene_source import SceneSource

# Layer colours live here because colour is a rendering decision. They match
# the swatches in the sidebar so the controls double as a live legend.
FRUSTUM_COLOR = [255, 170, 60]
CAMERA_COLOR = [240, 80, 80]


class PyDeckMap:
    """Builds deck.gl layer specs from a scene."""

    def __init__(
        self,
        scene: SceneSource,
        overlap_config: dict[str, Any] | None = None,
        camera_dome_m: float = 18.0,
    ):
        self.scene = scene
        self.overlap_config = overlap_config or {}
        self.camera_dome_m = camera_dome_m
        # The overlap grid is the only layer with real work behind it, and
        # build() runs on every toggle. Cache it — the cache dies with the
        # instance, and Dashboard makes a new instance per scene, so it can
        # never serve stale geometry.
        self._overlap_cache: LayerSpec | None = None
        self._overlap_meta: dict[str, Any] = {}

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
            "overlap": self._overlap,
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
        """PathLayer (edges) + PolygonLayer (translucent faces)."""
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

    # -- overlap ----------------------------------------------------------
    def _overlap(self) -> LayerSpec | None:
        """Coverage map: how many frustums see each cell of the scene.

        Drawn with ColumnLayer rather than PolygonLayer on purpose. A column is
        genuinely extruded geometry, so it survives frustums that point steeply
        up; PolygonLayer triangulates in 2D and near-vertical faces vanish.
        """
        if self._overlap_cache is not None:
            return self._overlap_cache

        volumes = self.scene.frustum_volumes() or []
        if not volumes:
            self._overlap_meta = {"available": False}
            return None

        cfg = self.overlap_config
        analysis = FrustumOverlap(
            volumes,
            self.scene.center(),
            cell_m=cfg.get("cell_m", 0.0),
            min_count=cfg.get("min_count", 1),
            max_count=cfg.get("max_count", 4),
            max_voxels=cfg.get("max_voxels", 90_000),
            z_min=cfg.get("z_min", 0.0),
            z_max=cfg.get("z_max"),
        )
        voxels = analysis.voxels()
        cell = getattr(analysis, "cell_used", cfg.get("cell_m") or 0.0)

        self._overlap_meta = {
            "available": True,
            "cell_m": cell,
            "voxels": len(voxels),
            "min_count": analysis.min_count,
            "legend": analysis.legend(),
        }
        if not voxels:
            return None

        # diskResolution 4 + 45° turns a "column" into a square box. The
        # circumradius of a square of side `cell` is cell/sqrt(2); shaving 10%
        # off leaves a hairline gap so individual cells stay legible instead of
        # fusing into one opaque brick.
        self._overlap_cache = LayerSpec(
            id="overlap",
            deck_type="ColumnLayer",
            data=voxels,
            props={
                "diskResolution": 4,
                "angle": 45,
                "radius": max(cell * 0.7071 * 0.9, 0.5),
                "extruded": True,
                "elevationScale": 0.9,
                "material": False,   # unlit: this is a data field, not an object
                "pickable": True,
                # getFillColor + getElevation come from the per-record accessors.
            },
        )
        return self._overlap_cache

    def overlap_meta(self) -> dict[str, Any]:
        """Resolution / legend info for the sidebar. Forces the computation."""
        self._overlap()
        return self._overlap_meta or {"available": False}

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

    # -- cameras ----------------------------------------------------------
    def _cameras(self):
        """Two layers per camera, because one can't be visible at every zoom.

        A dome sized in *metres* is the honest 3D object, but it shrinks to
        nothing on a 7 km scene. A marker sized in *pixels* never disappears
        but tells you nothing about the site. Drawing both gives a hardware
        installation up close and a legible pin from orbit — and the flat
        marker is billboarded, so it always faces you.

        Both carry each camera's own colour, matching its frustum and its row
        in the sidebar.
        """
        cams = self.scene.cameras() or []
        if not cams:
            return []

        dome_data = [{**c, "radius": self.camera_dome_m} for c in cams]

        return [
            LayerSpec(
                id="cameras-dome",
                deck_type="SimpleMeshLayer",
                data=dome_data,
                props={
                    "mesh": "dome",     # resolved to real geometry in deck_layers.js
                    "sizeScale": 1,
                    "pickable": True,
                },
            ),
            LayerSpec(
                id="cameras",
                deck_type="ScatterplotLayer",
                data=cams,
                props={
                    "radiusUnits": "pixels",
                    "getRadius": 7,
                    "radiusMinPixels": 5,
                    "radiusMaxPixels": 9,
                    "billboard": True,      # always faces the viewer
                    "stroked": True,
                    "getLineColor": [255, 255, 255],
                    "lineWidthUnits": "pixels",
                    "getLineWidth": 2,
                    "lineWidthMinPixels": 1.5,
                    "opacity": 1.0,
                    "pickable": True,
                    # getFillColor comes from each record's "color" — no constant
                    # here, or every camera would look identical again.
                    # id/name ride along for picking -> focus / video preview.
                },
            ),
        ]
