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
    ):
        self.map = pydeck_map
        self.state = state or LayerState()
        # Browser-side settings handed to the client on connect (GeoServer WMS,
        # terrain DEM, ...). Kept here so app.py owns config and Dashboard stays
        # the single source of the snapshot.
        self.client_config = client_config or {}

    def set_scene(self, scene: SceneSource) -> None:
        """Replace the underlying scene (used by JSON import)."""
        self.map = PyDeckMap(scene)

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
            "layers": self.active_layers(),
            "view": self.map.view_state(),
            "center": self.map.scene.center(),
            "config": self.client_config,
            # Sent now so the UI can build a camera list immediately; the video
            # panel will consume this without any backend change.
            "cameras": self.cameras(),
        }

    def cameras(self) -> list[dict[str, Any]]:
        """Camera list (id, name, position). Used by the future video panel."""
        return self.map.scene.cameras()
