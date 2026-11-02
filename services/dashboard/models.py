"""Shared data structures used across the dashboard.

These two tiny dataclasses are the common vocabulary between the Python
backend and the browser:

- ``LayerState`` answers *"which categories are switched on?"*
- ``LayerSpec`` answers *"how should one category be drawn on the map?"*

Keeping them here (rather than buried inside the dashboard or the map)
means every module imports the same definitions and the WebSocket payloads
stay easy to reason about.
"""

from dataclasses import asdict, dataclass, field
from typing import Any

# The toggleable categories. Add a new one here (e.g. "trajectories") and it
# automatically flows through LayerState, the socket handlers, and the sidebar
# wiring as long as you also add a matching toggle in the HTML.
LAYER_NAMES = ("scene", "frustums", "overlap", "voxels", "rays", "cameras")


@dataclass
class LayerState:
    """Which layer categories are currently visible.

    Defaults are chosen so the first paint is informative but not cluttered:
    the scene's own footprint, frustums and cameras on; rays off (toggling rays
    on is a nice demonstration that updates are live) and overlap off, since it
    carries a real computation and reads best once you know what you're looking
    for.

    ``voxels`` is the *live detection* layer, streamed from the detection server
    into the shared VoxelStore. It starts on so a running detector shows up
    immediately; when no detections are flowing the store is empty and the layer
    simply draws nothing, so leaving it on costs nothing.
    """

    scene: bool = True
    frustums: bool = True
    overlap: bool = False
    voxels: bool = True
    rays: bool = False
    cameras: bool = True

    def set(self, name: str, visible: bool) -> None:
        if name not in LAYER_NAMES:
            raise ValueError(f"Unknown layer: {name!r}")
        setattr(self, name, bool(visible))

    def is_visible(self, name: str) -> bool:
        return bool(getattr(self, name))

    def to_dict(self) -> dict[str, bool]:
        return {name: bool(getattr(self, name)) for name in LAYER_NAMES}


@dataclass
class LayerSpec:
    """A framework-agnostic description of a single deck.gl layer.

    The backend never ships deck.gl objects over the wire. Instead it sends
    one of these per visible category: an id, the deck.gl layer *type* to
    instantiate, the ``data`` records, and a bag of deck.gl ``props``. The
    browser's ``deck_layers.js`` turns this into a real deck.gl layer.

    This indirection is what keeps the contract small and readable, and it
    means the Python side only has to know deck.gl's vocabulary, not its API.
    """

    id: str
    deck_type: str               # e.g. "PathLayer", "ColumnLayer", "LineLayer"
    data: list[dict[str, Any]]
    props: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LayerSpec":
        """Build from the plain-dict shape VoxelStore.to_layer_spec() returns."""
        return cls(
            id=d["id"],
            deck_type=d["deck_type"],
            data=d.get("data", []),
            props=d.get("props", {}),
        )
