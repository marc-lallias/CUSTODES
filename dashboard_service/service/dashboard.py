"""The dashboard's brain.

``Dashboard`` is deliberately thin: it owns the current ``LayerState``, asks
the ``PyDeckMap`` to build layers, and produces the two payloads the browser
needs — a full ``snapshot`` (on connect) and the active layer list (after a
toggle). It knows nothing about Flask or sockets, which keeps it trivial to
test and reuse.
"""

from __future__ import annotations

from typing import Any

from models import LayerState
from py_deck_map import PyDeckMap
from scene_source import SceneSource


class Dashboard:
    def __init__(
        self,
        pydeck_map: PyDeckMap,
        state: LayerState | None = None,
        client_config: dict[str, Any] | None = None,
        map_options: dict[str, Any] | None = None,
    ):
        self.map = pydeck_map
        self.state = state or LayerState()
        # Browser-side settings handed to the client on connect (GeoServer WMS,
        # terrain DEM, ...). Kept here so app.py owns config and Dashboard stays
        # the single source of the snapshot.
        self.client_config = client_config or {}
        # How to build a PyDeckMap for a *new* scene. Without this, set_scene
        # would quietly construct a default map and drop every option the app
        # configured at startup.
        self.map_options = map_options or {}
        # What the sidebar shows as "currently on the map". Kept here because
        # the map itself only knows geometry, not where it came from.
        self.scene_info: dict[str, Any] = {"label": "Demo scene", "source": "demo"}

    def set_scene(self, scene: SceneSource, label: str | None = None,
                  source: str | None = None) -> None:
        """Replace the underlying scene (hub selection, or a file import)."""
        self.map = PyDeckMap(scene, **self.map_options)
        if label or source:
            self.scene_info = {"label": label or self.scene_info["label"],
                               "source": source or self.scene_info["source"]}

    def toggle(self, name: str, visible: bool) -> list[dict[str, Any]]:
        """Flip one category and return the new set of visible layers."""
        self.state.set(name, visible)
        return self.active_layers()

    def active_layers(self) -> list[dict[str, Any]]:
        """The currently visible layers, as plain dicts ready for the socket."""
        return [spec.to_dict() for spec in self.map.build(self.state)]

    def snapshot(self) -> dict[str, Any]:
        """Everything a freshly connected client needs to render the scene."""
        return {
            "state": self.state.to_dict(),
            # Which scene is on the map, and who put it there.
            "scene_info": self.scene_info,
            "layers": self.active_layers(),
            "view": self.map.view_state(),
            "center": self.map.scene.center(),
            "config": self.client_config,
            # The camera list drives the sidebar rows and the video previews.
            "cameras": self.cameras(),
            # Resolution + palette of the overlap analysis, so the sidebar
            # legend always describes what was actually computed.
            "overlap": self.map.overlap_meta(),
            # Grid cell size, live cell count, and colour ramp for the
            # detection-voxels panel.
            "voxels": self.map.voxels_meta(),
        }

    def cameras(self) -> list[dict[str, Any]]:
        """Camera list (id, name, position). Used by the future video panel."""
        return self.map.scene.cameras()
