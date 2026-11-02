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

from frustum_overlap import FrustumOverlap, palette_legend
from models import LayerSpec, LayerState
from scene_source import SceneSource
from voxel_grid import CELL_M, VoxelGrid
from voxel_store import VoxelStore

# Layer colours live here because colour is a rendering decision. They match
# the swatches in the sidebar so the controls double as a live legend.
FRUSTUM_COLOR = [255, 170, 60]
CAMERA_COLOR = [240, 80, 80]


class PyDeckMap:
    """Builds deck.gl layer specs from a scene.

    Two cube layers, both on the scene's CELL_M voxel grid:

    * **voxels**   — the live-detection store (a dumb VoxelStore owned by the
      web server). The detection server pushes cube values into it; it draws
      them and resets stale ones to 0.
    * **overlap**  — which cubes of that same grid are seen by 2+ cameras,
      recomputed per scene, coloured by camera count.
    """

    def __init__(
        self,
        scene: SceneSource,
        overlap_config: dict[str, Any] | None = None,
        camera_dome_m: float = 18.0,
        cell_m: float = CELL_M,
        detection_store: VoxelStore | None = None,
    ):
        self.scene = scene
        self.overlap_config = overlap_config or {}
        self.camera_dome_m = camera_dome_m
        self.cell_m = cell_m

        # The voxel grid is the scene's box chopped into CELL_M cubes. Built from
        # whatever the scene exposes as its box (see _grid_for_scene).
        self.grid = self._grid_for_scene(scene, cell_m)

        # Live-detection store, shared from the web server so it outlives scene
        # reloads. Check `is None`, not truthiness (an empty store is falsy).
        if detection_store is not None:
            self.detection_store = detection_store
            self.detection_store.set_grid(self.grid)  # point it at this scene's grid
        else:
            self.detection_store = VoxelStore(grid=self.grid, layer_id="voxels")

        # Overlap is recomputed per scene (build() runs on every toggle).
        self._overlap_built = False
        self._overlap_spec: LayerSpec | None = None
        self._overlap_meta: dict[str, Any] = {}

    @staticmethod
    def _grid_for_scene(scene: SceneSource, cell_m: float) -> VoxelGrid:
        """Build the cube grid from the scene's box.

        A JsonSceneSource carries ``scene_dict`` (center/size/coords); use it. A
        scene without one falls back to a box centred on the scene centre.
        """
        scene_dict = getattr(scene, "scene_dict", None)
        if scene_dict:
            return VoxelGrid(scene_dict, cell_m=cell_m)
        # Fallback: no explicit box. Put a default-sized box at the origin so the
        # grid still has somewhere to live (used by the demo scene).
        c = scene.center()
        origin_lat = getattr(scene, "_lat", c["latitude"])
        origin_lng = getattr(scene, "_lng", c["longitude"])
        fake = {
            "center": [0.0, 0.0, 40.0],
            "size": [400.0, 400.0, 160.0],
            "coords": {"origin": [origin_lat, origin_lng, 0.0]},
        }
        return VoxelGrid(fake, cell_m=cell_m)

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
        """Return specs only for the categories that are switched on.

        Note ``voxels`` is deliberately absent: the live-detection layer is
        push-driven (server -> client via ``dynamic_layer``), so it lives in the
        browser's dynamic bucket, not the toggle-path base layers. Building it
        here too would hand deck.gl two layers with the same id. The socket
        layer decides when to push it (see socket_events._broadcast_voxels), and
        the toggle only gates whether that push happens.
        """
        builders = {
            # First, so the watched area is drawn under everything else.
            "scene": self._scene_area,
            "frustums": self._frustums,
            "overlap": self._overlap,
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

    def voxels_layer_spec(self) -> dict[str, Any] | None:
        """The live-detection voxels as a plain layer-spec dict, for the push
        channel. None when the store is empty."""
        if self.detection_store.is_empty():
            return None
        return self.detection_store.to_layer_spec()

    def voxels_meta(self) -> dict[str, Any]:
        """Cell size + live count for the detection-voxels sidebar panel."""
        return {
            "cell_m": self.grid.cell,
            "count": len(self.detection_store),
        }

    # -- per-category rendering ------------------------------------------
    # Each method picks a deck.gl layer type and props. Accessors that read
    # per-record fields (getPath, getElevation, ...) are wired in
    # deck_layers.js; props here override or supplement them.

    def _scene_area(self):
        """The watched box: a shaded footprint plus the box edges above it.

        This is the answer to "where is this system looking?", and it is drawn
        before any camera so the cameras read as being *inside* something.
        Nothing here writes to the depth buffer — see the note on the edges
        below; a scene outline that hides the scene is worse than no outline.
        """
        areas = self.scene.scene_areas() or []
        if not areas:
            return []

        ground = [
            {
                "polygon": a["polygon"],
                "color": (a.get("color") or [255, 176, 46]) + [30],
                "line_color": (a.get("color") or [255, 176, 46]) + [230],
                "scene_id": a.get("scene_id"),
                "name": a.get("name"),
            }
            for a in areas
        ]
        # The box above the footprint, drawn as edges rather than a solid.
        # A translucent extruded polygon writes to the depth buffer, so from
        # any viewpoint outside the box its near wall silently swallowed the
        # cameras, frustums and voxels inside it. Lines don't, and 5 paths per
        # scene cost nothing.
        edges: list[dict[str, Any]] = []
        for area in areas:
            ring = area["polygon"]
            top = float(area.get("height", 0.0))
            base = float(area.get("base", 0.0))
            if top <= base or len(ring) < 3:
                continue
            colour = (area.get("color") or [255, 176, 46]) + [110]
            edges.append(
                {
                    "path": [[lng, lat, top] for lng, lat in ring],
                    "color": colour,
                    "scene_id": area.get("scene_id"),
                }
            )
            for lng, lat in ring[:-1]:      # ring is closed; skip the repeat
                edges.append(
                    {
                        "path": [[lng, lat, base], [lng, lat, top]],
                        "color": colour,
                        "scene_id": area.get("scene_id"),
                    }
                )

        return [
            LayerSpec(
                id="scene-area",
                deck_type="PolygonLayer",
                data=ground,
                props={
                    "filled": True,
                    "stroked": True,
                    "extruded": False,
                    "lineWidthUnits": "pixels",
                    "getLineWidth": 2,
                    "lineWidthMinPixels": 2,
                    "pickable": True,
                    # Translucent: draw it, but don't let it hide what's inside.
                    "parameters": {"depthWriteEnabled": False},
                },
            ),
            LayerSpec(
                id="scene-box",
                deck_type="PathLayer",
                data=edges,
                props={
                    "widthUnits": "pixels",
                    "getWidth": 1.5,
                    "widthMinPixels": 1,
                    "opacity": 0.9,
                    "parameters": {"depthWriteEnabled": False},
                },
            ),
        ]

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
                    # A translucent hull that writes depth hides the cameras and
                    # voxels behind it, which is never what you want from a
                    # see-through surface.
                    "parameters": {"depthWriteEnabled": False},
                    # getFillColor comes from d.color (rgba) via LAYER_ACCESSORS
                },
            ))
        return layers

    # -- overlap ----------------------------------------------------------
    def _ensure_overlap(self) -> None:
        """Compute the overlap cubes once per scene: which grid cubes are seen
        by min_count+ cameras. Cheap on repeat calls (runs once)."""
        if self._overlap_built:
            return
        self._overlap_built = True

        volumes = self.scene.frustum_volumes() or []
        if not volumes:
            self._overlap_meta = {"available": False}
            self._overlap_spec = None
            return

        cfg = self.overlap_config
        analysis = FrustumOverlap(
            volumes,
            self.grid,
            min_count=cfg.get("min_count", 2),
            max_count=cfg.get("max_count", 4),
            max_cubes=cfg.get("max_cubes", 60_000),
        )
        cubes = analysis.voxels()

        if not cubes:
            self._overlap_spec = None
            self._overlap_meta = {
                "available": True,
                "computed": True,
                "cell_m": self.grid.cell,
                "voxels": 0,
                "min_count": analysis.min_count,
                "max_count": analysis.max_count,
                "legend": analysis.legend(),
            }
            return

        # Draw the cubes edge-to-edge. If the analysis coarsened the grid
        # (large scene), each drawn block is cell*step wide, so size the square
        # column to that — otherwise coarsened blocks wouldn't touch.
        block = self.grid.cell * getattr(analysis, "step", 1)
        radius = block / 1.41421356
        self._overlap_spec = LayerSpec(
            id="overlap",
            deck_type="ColumnLayer",
            data=cubes,
            props={
                "diskResolution": 4,
                "angle": 45,
                "radius": radius,
                "extruded": True,
                "elevationScale": 1.0,
                "material": False,
                "pickable": True,
            },
        )
        self._overlap_meta = {
            "available": True,
            "computed": True,
            "cell_m": self.grid.cell,
            "voxels": len(cubes),
            "cells": getattr(analysis, "cells_covered", len(cubes)),
            "min_count": analysis.min_count,
            "max_count": analysis.max_count,
            "legend": analysis.legend(),
        }

    def _overlap(self) -> LayerSpec | None:
        """The overlap cubes: grid cells seen by min_count+ cameras."""
        self._ensure_overlap()
        return self._overlap_spec

    def overlap_meta(self) -> dict[str, Any]:
        """Legend info for the sidebar, WITHOUT forcing the computation.

        The colour key only depends on the configured counts, so it can be shown
        for a layer nobody has switched on yet. The cube count can't — it is
        filled in once the layer is actually built. This matters: the snapshot
        is rebuilt on every hub update, and paying for an analysis of a layer
        that is switched off, several times a minute, was most of the cost.
        """
        if self._overlap_built:
            return self._overlap_meta or {"available": False}
        cfg = self.overlap_config
        min_count = cfg.get("min_count", 2)
        max_count = cfg.get("max_count", 4)
        return {
            "available": True,
            "computed": False,
            "cell_m": self.grid.cell,
            "min_count": min_count,
            "max_count": max_count,
            "legend": palette_legend(min_count, max_count),
        }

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
                    # The pin is a marker, not geometry: it should be findable
                    # from anywhere, including from outside the scene box or
                    # behind a frustum hull. The dome keeps normal depth, so
                    # the 3D reading up close is unchanged.
                    "parameters": {"depthCompare": "always"},
                    # getFillColor comes from each record's "color" — no constant
                    # here, or every camera would look identical again.
                    # id/name ride along for picking -> focus / video preview.
                },
            ),
        ]
