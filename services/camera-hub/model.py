"""Scenes and the cameras inside them.

A SCENE is a cube of observed space anchored to a GPS position. Its serialised
form is exactly the descriptor format used across the project:

    {
      "center": [0.0, 0.0, 2000.0],
      "size": 4000.0,
      "coords": {"mode": "gps", "origin": [47.9, 1.9, 100.0]}
    }

  coords.origin  [lat, lon, alt] of the local world frame's origin.
                 World axes are x=East, y=North, z=Up, in metres.
  center         centre of the cube in that world frame
  size           edge length of the cube (cubes only for now, not boxes)

A CAMERA lives inside a scene. It has a position in the scene's world frame,
an orientation, and a field of view, which is what lets the map draw a proper
FOV wedge instead of a bare line.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from geo import enu_to_latlon, latlon_to_enu

# Past this tilt the ground footprint is badly foreshortened, so the map adds a
# ring to say "this one is looking up" alongside the wedge.
STEEP_ELEVATION_DEG = 72.0
# Within this of vertical the bearing carries no information at all: the wedge
# is dropped and only the ring is drawn.
VERTICAL_ELEVATION_DEG = 88.0
# Floor on the drawn wedge length, as a fraction of the range, so a steeply
# tilted camera still shows which way it faces.
MIN_CONE_FRACTION = 0.22


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _norm(v: Iterable[float]) -> tuple[float, float, float]:
    x, y, z = (float(c) for c in v)
    n = math.sqrt(x * x + y * y + z * z)
    return (0.0, 0.0, 1.0) if n < 1e-12 else (x / n, y / n, z / n)


def _first(data: dict[str, Any], *names: str) -> Any:
    """First of these keys that carries a value. Lets one reader accept both the
    project's spellings (azimuth, elevation, fov_degrees, distance) and the
    hub's own (azimuth_deg, elevation_deg, range_m)."""
    for name in names:
        if data.get(name) is not None:
            return data[name]
    return None


def _read_gps(data: dict[str, Any], default: Any = (0.0, 0.0, 0.0)):
    """Where a camera is, from any of the spellings in use.

    Accepts, in order of preference:
        gps_camera_position  [lat, lon, alt]   (the project's camera files)
        gps                  [lat, lon, alt]
        camera_position      [lat, lon, alt]   (same as gps_camera_position)
        lat / lon / alt      as separate keys
    """
    for key in ("gps_camera_position", "gps", "camera_position"):
        if data.get(key) is not None:
            return _triple(data[key])
    if data.get("lat") is not None and data.get("lon") is not None:
        return (float(data["lat"]), float(data["lon"]), float(data.get("alt") or 0.0))
    return default


def _rect_border(per_edge: int) -> list[tuple[float, float]]:
    """Perimeter of the image rectangle in normalised [-1, 1] coordinates.

    Sampled rather than four corners only: the corners alone are right for a
    flat plane, but sampling keeps the outline honest if the projection is ever
    changed for a curved surface, and costs nothing at this size.
    """
    n = max(per_edge, 1)
    edge = [i / n for i in range(n)]
    pts: list[tuple[float, float]] = []
    pts += [(-1 + 2 * t, -1.0) for t in edge]
    pts += [(1.0, -1 + 2 * t) for t in edge]
    pts += [(1 - 2 * t, 1.0) for t in edge]
    pts += [(-1.0, 1 - 2 * t) for t in edge]
    return pts


def _convex_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Monotone chain. Returns the hull counter-clockwise, without repeating
    the first point."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _triple(v: Any, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    try:
        out = [float(c) for c in list(v)[:3]]
    except (TypeError, ValueError):
        return default
    out += [0.0] * (3 - len(out))
    return (out[0], out[1], out[2])


# --------------------------------------------------------------------------- #
# camera
# --------------------------------------------------------------------------- #
@dataclass
class CameraSpec:
    """Configuration of one camera inside a scene. Purely declarative: the
    runtime side (frame sources) reads this but never writes it, except when a
    remote node reports that its own pose changed."""

    # camera_id is the operator's label. It only has to be unique inside its
    # scene, so the same name can be reused across scenes ("north", "north").
    # uid is the globally unique key: sources, subscriptions, stream URLs and
    # frame headers all use it, and it survives a rename.
    camera_id: str
    scene_id: str
    uid: str = ""
    name: str = ""
    kind: str = "file"  # "file" (mp4) or "remote" (Raspberry Pi node)

    # source
    url: str | None = None  # remote
    video: str | None = None  # file, a name inside VIDEO_DIR
    fps: float | None = None
    quality: int | None = None

    # WHERE THE CAMERA IS: latitude, longitude, altitude in metres above the
    # ellipsoid. GPS is the stored truth, because that is what a camera actually
    # knows about itself and what survives its scene being moved or resized.
    # The local ENU offset used by the geometry is derived from this and the
    # scene origin, never stored.
    gps: tuple[float, float, float] = (0.0, 0.0, 0.0)
    # Orientation is held as azimuth/elevation. look_at is accepted on input and
    # converted, so there is only ever one source of truth.
    azimuth_deg: float = 0.0  # clockwise from north
    elevation_deg: float = 0.0  # positive is up

    # optics
    fov_degrees: float = 60.0  # horizontal
    width: int = 1280
    height: int = 720
    range_m: float | None = None  # how far to draw the cone; scene sized if None

    enabled: bool = True
    # Set by the hub when a remote node reports its own pose, so the UI can say
    # where the numbers came from.
    pose_source: str = "manual"  # "manual" | "node"
    pose_updated_at: float | None = None

    def __post_init__(self) -> None:
        if not self.uid:
            self.uid = new_id("cam")

    # ------------------------------ geometry ---------------------------- #
    @property
    def forward(self) -> tuple[float, float, float]:
        az = math.radians(self.azimuth_deg)
        el = math.radians(self.elevation_deg)
        return (
            math.cos(el) * math.sin(az),  # east
            math.cos(el) * math.cos(az),  # north
            math.sin(el),  # up
        )

    def basis(self) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
        """(forward, right, up) for the camera, orthonormal, in the scene frame.

        `right` is kept horizontal and perpendicular to the bearing, which stays
        well defined when the camera points straight up — the case that matters
        most here, since these cameras watch the sky.
        """
        az = math.radians(self.azimuth_deg)
        forward = self.forward
        right = (math.cos(az), -math.sin(az), 0.0)
        up = (
            right[1] * forward[2] - right[2] * forward[1],
            right[2] * forward[0] - right[0] * forward[2],
            right[0] * forward[1] - right[1] * forward[0],
        )
        return forward, right, _norm(up)

    def ray(self, sx: float, sy: float) -> tuple[float, float, float]:
        """Direction through a point on the image plane, sx/sy in [-1, 1]."""
        forward, right, up = self.basis()
        th = math.tan(math.radians(self.fov_degrees) * 0.5) * sx
        tv = math.tan(math.radians(self.fov_vertical_deg) * 0.5) * sy
        return _norm((
            forward[0] + right[0] * th + up[0] * tv,
            forward[1] + right[1] * th + up[1] * tv,
            forward[2] + right[2] * th + up[2] * tv,
        ))

    @property
    def fov_vertical_deg(self) -> float:
        half = math.tan(math.radians(self.fov_degrees) * 0.5) * self.height / max(self.width, 1)
        return math.degrees(math.atan(half)) * 2.0

    @property
    def is_steep(self) -> bool:
        return abs(self.elevation_deg) >= STEEP_ELEVATION_DEG

    @property
    def is_vertical(self) -> bool:
        return abs(self.elevation_deg) >= VERTICAL_ELEVATION_DEG

    def look_at_offset(self, distance: float | None = None) -> tuple[float, float, float]:
        """Aim point as an offset from the camera, in metres east/north/up.
        Relative, so it needs no scene."""
        d = distance if distance is not None else (self.range_m or 1000.0)
        f = self.forward
        return (f[0] * d, f[1] * d, f[2] * d)

    def set_look_at_offset(self, offset: Iterable[float]) -> None:
        """Aim at a point given as metres east/north/up FROM THE CAMERA."""
        dx, dy, dz = _triple(offset)
        ground = math.hypot(dx, dy)
        self.azimuth_deg = math.degrees(math.atan2(dx, dy)) % 360.0 if ground > 1e-9 else self.azimuth_deg
        self.elevation_deg = math.degrees(math.atan2(dz, ground)) if (ground > 1e-9 or abs(dz) > 1e-9) else 0.0
        self.range_m = math.sqrt(dx * dx + dy * dy + dz * dz) or None

    # -------------------------------- io -------------------------------- #
    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "camera_id": self.camera_id,
            "scene_id": self.scene_id,
            "name": self.name,
            "kind": self.kind,
            "url": self.url,
            "video": self.video,
            "fps": self.fps,
            "quality": self.quality,
            "gps": list(self.gps),
            "lat": self.gps[0],
            "lon": self.gps[1],
            "alt": self.gps[2],
            "azimuth_deg": self.azimuth_deg,
            "elevation_deg": self.elevation_deg,
            "fov_degrees": self.fov_degrees,
            "width": self.width,
            "height": self.height,
            "range_m": self.range_m,
            "enabled": self.enabled,
            "pose_source": self.pose_source,
            "pose_updated_at": self.pose_updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], scene_id: str) -> CameraSpec:
        spec = cls(
            # camera_id may arrive as a number; it is a label, so keep it text.
            camera_id=str(data.get("camera_id") if data.get("camera_id") is not None else new_id("cam")),
            scene_id=scene_id,
            uid=str(data.get("uid") or ""),
            name=str(data.get("name") or ""),
            kind=str(data.get("kind") or ("remote" if data.get("url") else "file")),
            url=data.get("url") or None,
            video=data.get("video") or None,
            fps=data.get("fps"),
            quality=data.get("quality"),
            gps=_read_gps(data),
            fov_degrees=float(_first(data, "fov_degrees", "fov") or 60.0),
            width=int(data.get("width") or 1280),
            height=int(data.get("height") or 720),
            range_m=data.get("range_m"),
            enabled=bool(data.get("enabled", True)),
            pose_source=str(data.get("pose_source") or "manual"),
            pose_updated_at=data.get("pose_updated_at"),
        )
        if data.get("look_at_offset") is not None:
            spec.set_look_at_offset(data["look_at_offset"])
        else:
            # "azimuth"/"elevation" are the spellings used by the project's own
            # camera files; "_deg" is ours. Both mean the same thing.
            az = _first(data, "azimuth_deg", "azimuth")
            el = _first(data, "elevation_deg", "elevation")
            spec.azimuth_deg = float(az or 0.0) % 360.0
            spec.elevation_deg = float(el or 0.0)
        rng = _first(data, "range_m", "distance")
        if rng is not None:
            spec.range_m = float(rng)
        return spec

    def apply_pose(self, data: dict[str, Any], *, source: str = "node") -> bool:
        """Apply a pose reported by a node. Returns True if anything moved."""
        before = (self.gps, self.azimuth_deg, self.elevation_deg, self.fov_degrees, self.range_m)
        fix = _read_gps(data, default=None)
        if fix is not None:
            self.gps = fix
        if data.get("look_at_offset") is not None:
            self.set_look_at_offset(data["look_at_offset"])
        else:
            az = _first(data, "azimuth_deg", "azimuth")
            el = _first(data, "elevation_deg", "elevation")
            if az is not None:
                self.azimuth_deg = float(az) % 360.0
            if el is not None:
                self.elevation_deg = float(el)
        fov = _first(data, "fov_degrees", "fov")
        if fov is not None:
            self.fov_degrees = float(fov)
        rng = _first(data, "range_m", "distance")
        if rng is not None:
            self.range_m = float(rng) or None
        if data.get("width"):
            self.width = int(data["width"])
        if data.get("height"):
            self.height = int(data["height"])
        changed = before != (self.gps, self.azimuth_deg, self.elevation_deg,
                             self.fov_degrees, self.range_m)
        if changed:
            self.pose_source = source
        return changed


# --------------------------------------------------------------------------- #
# scene
# --------------------------------------------------------------------------- #
@dataclass
class Scene:
    scene_id: str
    name: str = ""
    center: tuple[float, float, float] = (0.0, 0.0, 0.0)
    size: float = 1000.0
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)  # lat, lon, alt
    mode: str = "gps"
    colour: str = "#ffb02e"
    cameras: dict[str, CameraSpec] = field(default_factory=dict)
    created_at: float | None = None

    # ------------------------------ frames ------------------------------ #
    @property
    def lat(self) -> float:
        return self.origin[0]

    @property
    def lon(self) -> float:
        return self.origin[1]

    @property
    def alt(self) -> float:
        return self.origin[2]

    @property
    def bounds(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        h = self.size / 2.0
        return (
            (self.center[0] - h, self.center[1] - h, self.center[2] - h),
            (self.center[0] + h, self.center[1] + h, self.center[2] + h),
        )

    def world_to_latlon(self, world: Iterable[float]) -> tuple[float, float]:
        east, north, _ = _triple(world)
        return enu_to_latlon(self.lat, self.lon, east, north)

    def latlon_to_world(self, lat: float, lon: float, alt: float | None = None) -> tuple[float, float, float]:
        east, north = latlon_to_enu(self.lat, self.lon, lat, lon)
        return (east, north, 0.0 if alt is None else alt - self.alt)

    def ground_polygon(self) -> list[tuple[float, float]]:
        """The cube's footprint, as lat/lon corners. This is the square the
        operator drew on the map."""
        lo, hi = self.bounds
        corners = [(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1]), (lo[0], lo[1])]
        return [self.world_to_latlon((x, y, 0.0)) for x, y in corners]

    # ---------------------------- camera views --------------------------- #
    def camera_latlon(self, spec: CameraSpec) -> tuple[float, float]:
        """Straight out of the camera: GPS is what is stored."""
        return (spec.gps[0], spec.gps[1])

    def camera_enu(self, spec: CameraSpec) -> tuple[float, float, float]:
        """The camera in this scene's local frame, metres east/north/up.

        Derived, never stored. The geometry below works in metres, so the
        conversion happens here, once, against this scene's origin.
        """
        east, north = latlon_to_enu(self.lat, self.lon, spec.gps[0], spec.gps[1])
        return (east, north, spec.gps[2] - self.alt)

    def camera_range(self, spec: CameraSpec) -> float:
        """How far to draw the view cone. An explicit range wins; otherwise
        reach across the scene, which keeps the drawing tied to the volume the
        camera was placed to watch."""
        if spec.range_m:
            return float(spec.range_m)
        return max(self.size * 0.75, 50.0)

    def camera_cone(self, spec: CameraSpec, points: int = 32) -> list[tuple[float, float]]:
        """A wedge on the map showing which way the camera looks.

        Apex on the camera, opening `fov_degrees` wide, centred on the bearing,
        reaching `distance` metres. That is all it is: a direction indicator
        with the right angle, not a claim about exactly which ground the sensor
        resolves.

        Deliberately not foreshortened by elevation. Tilt does shrink the real
        ground footprint, but shrinking the drawing with it makes the wedge
        vanish for exactly the cameras that matter here — the ones watching the
        sky — and a camera you cannot see on the map is worse than one drawn a
        little generously.

        A camera pointing straight up has no bearing to single out, so the
        wedge opens all the way round into a full disc. Same apex, same reach,
        same filled shape as every other camera — it just has no direction. A
        thin outline instead would read as decoration and get missed, which is
        exactly what happened when it was drawn as a ring.
        """
        reach = self.camera_range(spec)
        if reach <= 1.0:
            return []
        e0, n0, _ = self.camera_enu(spec)

        if spec.is_vertical:
            return [
                self.world_to_latlon(
                    (e0 + reach * math.sin(2 * math.pi * i / 48),
                     n0 + reach * math.cos(2 * math.pi * i / 48), 0.0)
                )
                for i in range(49)
            ]

        half = math.radians(spec.fov_degrees) / 2.0
        az = math.radians(spec.azimuth_deg)
        poly = [self.world_to_latlon((e0, n0, 0.0))]
        for i in range(points + 1):
            a = az - half + (2 * half) * i / points
            poly.append(
                self.world_to_latlon((e0 + reach * math.sin(a), n0 + reach * math.cos(a), 0.0))
            )
        poly.append(poly[0])
        return poly

    def camera_axis(self, spec: CameraSpec) -> list[tuple[float, float]]:
        """Centre line of the wedge: the camera, and the point it aims at."""
        e0, n0, _ = self.camera_enu(spec)
        here = self.world_to_latlon((e0, n0, 0.0))
        if spec.is_vertical:
            return [here, here]
        reach = self.camera_range(spec)
        az = math.radians(spec.azimuth_deg)
        return [here, self.world_to_latlon((e0 + reach * math.sin(az), n0 + reach * math.cos(az), 0.0))]

    # ------------------------------- io --------------------------------- #
    def to_descriptor(self) -> dict[str, Any]:
        """The scene in the project's own format, cameras excluded."""
        return {
            "center": list(self.center),
            "size": self.size,
            "coords": {"mode": self.mode, "origin": list(self.origin)},
        }

    def to_dict(self) -> dict[str, Any]:
        d = self.to_descriptor()
        d.update(
            {
                "scene_id": self.scene_id,
                "name": self.name,
                "colour": self.colour,
                "created_at": self.created_at,
                "cameras": {uid: c.to_dict() for uid, c in self.cameras.items()},
            }
        )
        return d

    def to_view(self) -> dict[str, Any]:
        """Everything the map and the API need, geometry already derived."""
        lo, hi = self.bounds
        return {
            "scene_id": self.scene_id,
            "name": self.name,
            "colour": self.colour,
            "descriptor": self.to_descriptor(),
            "center": list(self.center),
            "size": self.size,
            "origin": {"lat": self.lat, "lon": self.lon, "alt": self.alt, "mode": self.mode},
            "bounds": {"lo": list(lo), "hi": list(hi)},
            "ground_polygon": [[lat, lon] for lat, lon in self.ground_polygon()],
            "camera_ids": sorted(self.cameras),
            "created_at": self.created_at,
        }

    def camera_view(self, spec: CameraSpec) -> dict[str, Any]:
        lat, lon, _ = spec.gps
        axis = self.camera_axis(spec)
        cone = self.camera_cone(spec)
        return {
            **spec.to_dict(),
            "lat": lat,
            "lon": lon,
            "alt": spec.gps[2],
            "enu": list(self.camera_enu(spec)),
            "fov_vertical_deg": spec.fov_vertical_deg,
            "range_m": self.camera_range(spec),
            "steep": spec.is_steep,
            "vertical": spec.is_vertical,
            "cone": [[a, b] for a, b in cone],
            "axis": [[a, b] for a, b in axis],
            "aim": {"lat": axis[-1][0], "lon": axis[-1][1]},
            "scene_name": self.name,
            "scene_colour": self.colour,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Scene:
        coords = data.get("coords") or {}
        scene = cls(
            scene_id=str(data.get("scene_id") or new_id("scene")),
            name=str(data.get("name") or ""),
            center=_triple(data.get("center")),
            size=float(data.get("size") or 1000.0),
            origin=_triple(coords.get("origin")),
            mode=str(coords.get("mode") or "gps"),
            colour=str(data.get("colour") or "#ffb02e"),
            created_at=data.get("created_at"),
        )
        cameras = data.get("cameras") or {}
        entries = cameras.values() if isinstance(cameras, dict) else cameras
        for entry in entries:
            spec = CameraSpec.from_dict(entry, scene.scene_id)
            scene.cameras[spec.uid] = spec
        return scene


def scene_from_square(
    lat_a: float,
    lon_a: float,
    lat_b: float,
    lon_b: float,
    *,
    name: str = "",
    altitude: float = 0.0,
    height_m: float | None = None,
    scene_id: str | None = None,
    colour: str = "#ffb02e",
) -> Scene:
    """Build a scene from a rectangle drawn on the map.

    Only cubes are supported downstream, so the drawn rectangle is squared off
    using its longer side, keeping the same centre. The cube sits on the ground
    by default, i.e. its centre is half an edge up.
    """
    lat_c = (lat_a + lat_b) / 2.0
    lon_c = (lon_a + lon_b) / 2.0
    east, north = latlon_to_enu(lat_c, lon_c, lat_a, lon_a)
    size = max(abs(east), abs(north)) * 2.0
    size = max(size, 10.0)
    centre_z = (height_m if height_m is not None else size / 2.0)
    return Scene(
        scene_id=scene_id or new_id("scene"),
        name=name,
        center=(0.0, 0.0, centre_z),
        size=size,
        origin=(lat_c, lon_c, float(altitude)),
        colour=colour,
    )
