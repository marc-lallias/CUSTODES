"""Scenes and cameras as the camera hub reports them.

The hub (``camera_service``) owns the real scene descriptors and camera poses.
This module turns its wire shapes into the ones the dashboard already speaks, so
hub data goes through exactly the same geometry as a hand-written scene.json —
see ``scene_json_source.JsonSceneSource``, which this subclasses rather than
reimplements.

The hub shapes are documented in its INTEGRATION.md; the two that matter:

    scene   {"scene_id", "name", "colour",
             "descriptor": {"center", "size", "coords"},
             "origin": {"lat", "lon", "alt"}, "bounds": {"lo", "hi"}, ...}

    camera  {"uid", "camera_id", "scene_id", "gps": [lat, lon, alt],
             "azimuth_deg", "elevation_deg", "fov_degrees", "range_m",
             "width", "height", "kind", "video", "stream": {...}, ...}

``gps`` is authoritative for where a camera is and ``range_m`` for how far its
coverage reaches. Everything the hub *derives* (``enu``, ``cone``, ``axis``) is
deliberately ignored: the dashboard recomputes it with its own frustum maths, so
the wireframe, the translucent hull and the overlap analysis can never disagree
with each other.

Identity
--------
A camera's ``uid`` (``cam_05d57122``) is the stable key and becomes the
dashboard's camera ``id``; its ``camera_id`` is only a label, unique inside one
scene, and becomes the display name. Two scenes may both hold a ``north_east``.

Disabled cameras are imported like any other: the hub still knows their pose,
and quietly dropping coverage is a worse surprise than drawing a frustum for a
camera that happens to be switched off. Each record carries ``enabled`` so the
UI can say so.
"""

from __future__ import annotations

import math
from typing import Any

from scene_json_source import JsonSceneSource

# Metres per degree of latitude — the same flat-earth constant the rest of the
# dashboard uses (voxel_grid.py, scene_json_source.py). Fine at scene scale.
_M_PER_DEG_LAT = 111_320.0

# Fallbacks for a camera the hub reports without them.
DEFAULT_RANGE_M = 2000.0
DEFAULT_FOV_DEG = 90.0
DEFAULT_WIDTH = 1280.0
DEFAULT_HEIGHT = 720.0

# Box used when the hub has cameras but no scene to anchor them to.
_ORPHAN_BOX_M = 4000.0

# Where the browser fetches a camera's picture. These are the dashboard's OWN
# routes (app.py registers them and proxies each one to the hub), so a video
# card is same-origin: no CORS, no mixed content, and the hub's REST port never
# has to be reachable from the browser — only from this service. The direct hub
# URLs ride along on each record as ``hub_stream_url`` / ``hub_snapshot_url``.
STREAM_PATH = "/api/cameras/{uid}/stream.mjpg"
SNAPSHOT_PATH = "/api/cameras/{uid}/snapshot.jpg"


def _rgb(colour: str | None, default: tuple[int, int, int] = (255, 176, 46)) -> list[int]:
    """``"#ffb02e"`` -> ``[255, 176, 46]``. Anything unparseable gets the default."""
    text = (colour or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) == 6:
        try:
            return [int(text[i : i + 2], 16) for i in (0, 2, 4)]
        except ValueError:
            pass
    return list(default)


def _num(value: Any, default: float) -> float:
    """A float, treating null/absent/unparseable as the default.

    The hub sends explicit ``null`` for "not configured" (``fps``, ``quality``),
    so ``or default`` is not enough on its own — ``0.0`` is a legitimate azimuth.
    """
    if value is None:
        return float(default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def scene_origin(scene: dict[str, Any]) -> list[float]:
    """A scene's GPS anchor as ``[lat, lon, alt]``.

    Prefers the split-out ``origin`` object, falls back to the descriptor the
    scene was built from.
    """
    origin = scene.get("origin")
    if isinstance(origin, dict) and origin.get("lat") is not None:
        return [_num(origin.get("lat"), 0.0), _num(origin.get("lon"), 0.0), _num(origin.get("alt"), 0.0)]
    coords = (scene.get("descriptor") or {}).get("coords") or {}
    raw = coords.get("origin") if isinstance(coords, dict) else None
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        return [_num(raw[0], 0.0), _num(raw[1], 0.0), _num(raw[2] if len(raw) > 2 else 0.0, 0.0)]
    return [0.0, 0.0, 0.0]


def scene_bounds(scene: dict[str, Any]) -> tuple[list[float], list[float]]:
    """A scene's watched box as ``(lo, hi)`` in its own local metres."""
    bounds = scene.get("bounds")
    if isinstance(bounds, dict) and bounds.get("lo") and bounds.get("hi"):
        lo = [_num(v, 0.0) for v in bounds["lo"]]
        hi = [_num(v, 0.0) for v in bounds["hi"]]
        if len(lo) == 3 and len(hi) == 3:
            return lo, hi

    # No bounds: rebuild them from centre + size (a cube, or [sx, sy, sz]).
    descriptor = scene.get("descriptor") or {}
    center = scene.get("center") or descriptor.get("center") or [0.0, 0.0, 0.0]
    raw_size = scene.get("size", descriptor.get("size", _ORPHAN_BOX_M))
    if isinstance(raw_size, (list, tuple)):
        size = [_num(v, _ORPHAN_BOX_M) for v in raw_size]
    else:
        size = [_num(raw_size, _ORPHAN_BOX_M)] * 3
    cx, cy, cz = (_num(v, 0.0) for v in center)
    return (
        [cx - size[0] / 2.0, cy - size[1] / 2.0, cz - size[2] / 2.0],
        [cx + size[0] / 2.0, cy + size[1] / 2.0, cz + size[2] / 2.0],
    )


def merge_scene_boxes(scenes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """One scene.json-shaped box covering every hub scene.

    The dashboard draws a single voxel grid, so several hub scenes have to be
    reduced to one box. The first scene's origin becomes the shared local frame
    and the others are folded into it by their GPS offset. With the usual single
    scene this reproduces that scene's own box exactly.

    Returns ``None`` when there are no scenes; the caller then anchors on the
    cameras instead.
    """
    if not scenes:
        return None

    origin = scene_origin(scenes[0])
    lat0, lon0, alt0 = origin
    m_per_deg_lon = _M_PER_DEG_LAT * math.cos(math.radians(lat0)) or _M_PER_DEG_LAT

    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for scene in scenes:
        s_lat, s_lon, s_alt = scene_origin(scene)
        # This scene's origin, expressed in the shared frame.
        offset = (
            (s_lon - lon0) * m_per_deg_lon,
            (s_lat - lat0) * _M_PER_DEG_LAT,
            s_alt - alt0,
        )
        s_lo, s_hi = scene_bounds(scene)
        for axis in range(3):
            lo[axis] = min(lo[axis], s_lo[axis] + offset[axis])
            hi[axis] = max(hi[axis], s_hi[axis] + offset[axis])

    return {
        "name": scenes[0].get("name") or scenes[0].get("scene_id"),
        "center": [(lo[axis] + hi[axis]) / 2.0 for axis in range(3)],
        "size": [max(hi[axis] - lo[axis], 1.0) for axis in range(3)],
        "coords": {"mode": "gps", "origin": origin},
    }


def camera_to_dict(camera: dict[str, Any]) -> dict[str, Any] | None:
    """A hub camera in the dashboard's camera-JSON shape.

    ``None`` when the camera has no usable position — a camera the hub knows
    about but cannot place is not something the map can draw.
    """
    gps = camera.get("gps")
    if not (isinstance(gps, (list, tuple)) and len(gps) >= 2 and gps[0] is not None):
        # Same numbers, split out. Present on every camera the hub can place.
        if camera.get("lat") is None or camera.get("lon") is None:
            return None
        gps = [camera["lat"], camera["lon"], camera.get("alt")]

    return {
        # uid, not camera_id: stable, and unique across scenes.
        "camera_id": camera.get("uid") or camera.get("camera_id"),
        "gps_camera_position": [
            _num(gps[0], 0.0),
            _num(gps[1], 0.0),
            _num(gps[2] if len(gps) > 2 else 0.0, 0.0),
        ],
        "azimuth": _num(camera.get("azimuth_deg"), 0.0),
        "elevation": _num(camera.get("elevation_deg"), 0.0),
        "fov_degrees": _num(camera.get("fov_degrees"), DEFAULT_FOV_DEG),
        # range_m is how far the hub says this camera sees; that is the frustum.
        "distance": _num(camera.get("range_m"), DEFAULT_RANGE_M),
        "width": _num(camera.get("width"), DEFAULT_WIDTH),
        "height": _num(camera.get("height"), DEFAULT_HEIGHT),
    }


class HubSceneSource(JsonSceneSource):
    """A ``SceneSource`` built from one hub ``list`` reply.

    Construct it with the ``scenes`` and ``cameras`` arrays straight off the
    wire (websocket ``{"op": "cameras"}`` reply, or ``GET /api/state``).
    Geometry, overlap and the voxel grid are inherited unchanged from
    ``JsonSceneSource``; only the naming and the per-camera extras are ours.
    """

    def __init__(
        self,
        scenes: list[dict[str, Any]] | None,
        cameras: list[dict[str, Any]] | None,
        http_base: str | None = None,
    ):
        self.hub_scenes = list(scenes or [])
        self.hub_cameras = list(cameras or [])
        self.http_base = (http_base or "").rstrip("/")

        converted: list[dict[str, Any]] = []
        self.skipped: list[str] = []
        for camera in self.hub_cameras:
            as_json = camera_to_dict(camera)
            if as_json is None:
                self.skipped.append(str(camera.get("uid") or camera.get("camera_id") or "?"))
                continue
            converted.append(as_json)

        super().__init__(merge_scene_boxes(self.hub_scenes), converted)

        # Cameras but no scene: give the voxel grid a box that actually contains
        # the coverage, instead of letting PyDeckMap fall back to its 400 m
        # default around the map centre.
        if not self.scene_dict and self._cam_records:
            self.scene_dict = self._orphan_box(converted)

        scene_names = {s.get("scene_id"): s.get("name") for s in self.hub_scenes}
        self._extra: dict[str, dict[str, Any]] = {}
        for camera in self.hub_cameras:
            uid = camera.get("uid") or camera.get("camera_id")
            if uid is None:
                continue
            stream = camera.get("stream") or {}
            self._extra[str(uid)] = {
                # The label is what an operator recognises; the uid is the key.
                "name": camera.get("camera_id") or camera.get("name") or str(uid),
                "uid": str(uid),
                "scene_id": camera.get("scene_id"),
                "scene": camera.get("scene_name") or scene_names.get(camera.get("scene_id")),
                "kind": camera.get("kind"),
                "video": camera.get("video"),
                "enabled": bool(camera.get("enabled", True)),
                "stream_state": stream.get("state"),
                "stream_fps": stream.get("fps"),
                # What the video cards point an <img> at: this service's own
                # proxy of the hub's MJPEG. See STREAM_PATH above.
                "stream_url": STREAM_PATH.format(uid=uid),
                "snapshot_url": SNAPSHOT_PATH.format(uid=uid),
                # The hub's endpoints themselves, for anything outside the
                # browser (curl, VLC, another service).
                "hub_stream_url": self._hub_url(f"/api/cameras/{uid}/stream.mjpg"),
                "hub_snapshot_url": self._hub_url(f"/api/cameras/{uid}/snapshot.jpg"),
            }

    def _orphan_box(self, converted: list[dict[str, Any]]) -> dict[str, Any]:
        """A box around the cameras, padded by the furthest one's range."""
        locals_xy = [
            self._gps_to_local(cam["lat"], cam["lon"], cam["alt"]) for cam in self._cam_records
        ]
        reach = max((c.get("distance", DEFAULT_RANGE_M) for c in converted), default=DEFAULT_RANGE_M)
        lo = [min(p[axis] for p in locals_xy) - reach for axis in range(3)]
        hi = [max(p[axis] for p in locals_xy) + reach for axis in range(3)]
        lo[2] = 0.0  # the grid never goes below ground anyway
        return {
            "center": [(lo[axis] + hi[axis]) / 2.0 for axis in range(3)],
            "size": [max(hi[axis] - lo[axis], 1.0) for axis in range(3)],
            "coords": {"mode": "gps", "origin": list(self.origin)},
        }

    def _hub_url(self, path: str) -> str | None:
        return f"{self.http_base}{path}" if self.http_base else None

    def cameras(self) -> list[dict[str, Any]]:
        """The base record (id/name/position/colour) plus the hub's own detail.

        ``id``, ``position`` and ``color`` are computed here and always win, so
        an extra field can never quietly move a camera or repaint it.
        """
        out: list[dict[str, Any]] = []
        for record in super().cameras():
            extra = self._extra.get(str(record["id"]), {})
            out.append({**extra, **record, "name": extra.get("name") or record["name"]})
        return out

    def scene_areas(self) -> list[dict[str, Any]]:
        """Each hub scene's watched box as a ground footprint — see ``SceneSource``.

        The hub already publishes ``ground_polygon`` as ``[lat, lon]`` corners
        for exactly this purpose; we only flip them into deck.gl's
        ``[lng, lat]`` order and pick up the box height from ``bounds``.
        """
        areas: list[dict[str, Any]] = []
        for scene in self.hub_scenes:
            ring = [
                [_num(point[1], 0.0), _num(point[0], 0.0)]
                for point in (scene.get("ground_polygon") or [])
                if isinstance(point, (list, tuple)) and len(point) >= 2
            ]
            if len(ring) < 3:
                ring = self._footprint_from_bounds(scene)
            if len(ring) < 3:
                continue
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            lo, hi = scene_bounds(scene)
            areas.append(
                {
                    "scene_id": scene.get("scene_id"),
                    "name": scene.get("name") or scene.get("scene_id"),
                    "polygon": ring,
                    "base": max(lo[2], 0.0),
                    "height": hi[2],
                    "color": _rgb(scene.get("colour")),
                }
            )
        return areas

    def _footprint_from_bounds(self, scene: dict[str, Any]) -> list[list[float]]:
        """Fallback footprint for a scene the hub reported without a polygon."""
        lo, hi = scene_bounds(scene)
        lat0, lon0, _ = scene_origin(scene)
        m_per_deg_lon = _M_PER_DEG_LAT * math.cos(math.radians(lat0)) or _M_PER_DEG_LAT
        corners = [(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1])]
        return [[lon0 + x / m_per_deg_lon, lat0 + y / _M_PER_DEG_LAT] for x, y in corners]

    def describe(self) -> dict[str, Any]:
        """A one-line-per-thing summary, for logs and ``/api/hub``."""
        return {
            "scenes": [
                {
                    "scene_id": s.get("scene_id"),
                    "name": s.get("name"),
                    "cameras": len(s.get("camera_ids") or []),
                }
                for s in self.hub_scenes
            ],
            "cameras": [
                {
                    "id": c["id"],
                    "name": c.get("name"),
                    "scene": c.get("scene"),
                    "kind": c.get("kind"),
                    "state": c.get("stream_state"),
                }
                for c in self.cameras()
            ],
            "skipped": list(self.skipped),
        }


def scene_summaries(
    scenes: list[dict[str, Any]] | None, cameras: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    """One short row per scene, for the "Import scene" picker in the sidebar.

    Everything a person needs to recognise a scene before loading it: what it's
    called, how big the watched box is, where on Earth it sits, how many cameras
    it has and how many of those are actually streaming.
    """
    cameras = cameras or []
    rows: list[dict[str, Any]] = []
    for scene in scenes or []:
        scene_id = scene.get("scene_id")
        mine = [c for c in cameras if c.get("scene_id") == scene_id]
        live = sum(1 for c in mine if ((c.get("stream") or {}).get("state")) == "live")
        lo, hi = scene_bounds(scene)
        lat, lon, _alt = scene_origin(scene)
        rows.append(
            {
                "scene_id": scene_id,
                "name": scene.get("name") or scene_id,
                "colour": scene.get("colour"),
                "color": _rgb(scene.get("colour")),
                "cameras": len(mine),
                "live": live,
                "size_m": max(hi[0] - lo[0], hi[1] - lo[1]),
                "origin": {"lat": lat, "lon": lon},
            }
        )
    return rows


class HubImport:
    """What the dashboard has taken from the hub, and which scene is on the map.

    The hub client hands every fresh ``list`` reply to :meth:`ingest`; the UI
    asks for :meth:`summaries` to fill the scene picker and calls
    :meth:`select` when someone chooses one. Both paths end in the same place —
    a ``HubSceneSource`` built from either one scene or all of them — so what a
    hub update draws and what a click draws can't diverge.

    ``suspended`` is set when a human loads a scene from files instead: the hub
    then stops overwriting the map behind their back, until they pick a hub
    scene again.
    """

    def __init__(self, http_base: str | None = None, preferred: str | None = None):
        self.http_base = http_base
        # HUB_SCENE: a scene id or name to put on the map by itself, as if picked,
        # until someone picks in the UI. Without it, the map shows every scene and
        # the detection grid follows the first one.
        self.preferred = (preferred or "").strip() or None
        self.picked_by_user = False
        self.scenes: list[dict[str, Any]] = []
        self.cameras: list[dict[str, Any]] = []
        self.selected: str | None = None      # None = every scene at once
        self.suspended = False
        self.updated_at: float | None = None
        self.client = None                    # set by app.py, for status only

    # -- state in ----------------------------------------------------------
    def ingest(self, state: dict[str, Any], now: float | None = None) -> None:
        """Store a fresh ``list`` reply. Keeps the current selection if it survived."""
        self.scenes = list(state.get("scenes") or [])
        self.cameras = list(state.get("cameras") or [])
        self.updated_at = now
        if self.selected and self.selected not in {s.get("scene_id") for s in self.scenes}:
            self.selected = None              # the chosen scene is gone: show all
        if self.selected is None and self.preferred and not self.picked_by_user:
            for scene in self.scenes:
                if self.preferred in (scene.get("scene_id"), scene.get("name")):
                    self.selected = scene.get("scene_id")
                    break

    def select(self, scene_id: str | None, by_user: bool = True) -> None:
        """Choose one scene by id, or ``None`` for all of them."""
        self.selected = scene_id or None
        self.picked_by_user = self.picked_by_user or by_user
        self.suspended = False                # a hub scene is on the map again

    # -- state out ---------------------------------------------------------
    def is_empty(self) -> bool:
        return not self.scenes and not self.cameras

    def build(self) -> HubSceneSource:
        """The ``SceneSource`` for the current selection."""
        if self.selected:
            scenes = [s for s in self.scenes if s.get("scene_id") == self.selected]
            cameras = [c for c in self.cameras if c.get("scene_id") == self.selected]
        else:
            scenes, cameras = self.scenes, self.cameras
        return HubSceneSource(scenes, cameras, http_base=self.http_base)

    def summaries(self) -> list[dict[str, Any]]:
        return scene_summaries(self.scenes, self.cameras)

    def label(self) -> str:
        """What to call the current selection in the sidebar."""
        if self.selected:
            for scene in self.scenes:
                if scene.get("scene_id") == self.selected:
                    return scene.get("name") or self.selected
            return self.selected
        if len(self.scenes) == 1:
            return self.scenes[0].get("name") or "One scene"
        return f"All scenes ({len(self.scenes)})"

    def info(self) -> dict[str, Any]:
        """What the sidebar needs to draw the scene picker."""
        status = self.client.status() if self.client is not None else {}
        return {
            "connected": bool(status.get("connected")),
            "url": status.get("url"),
            "last_error": status.get("last_error"),
            "updated_at": self.updated_at,
            "selected": self.selected,
            "suspended": self.suspended,
            "scenes": self.summaries(),
        }
