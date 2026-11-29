"""The configuration authority: which scenes exist, and which cameras sit in
them. Everything here is declarative and persisted; nothing here decodes video.

State lives in one file (``STATE_DIR/scenes.json``) so a restart restores the
whole layout — scenes, camera poses, node addresses and all.

Descriptor files dropped in ``CAMERAS_DIR`` are imported once on first start,
each becoming a scene with a single camera, which keeps the older
camera_x.json + source_mp4/camera_x.mp4 arrangement working.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Iterable

from geo import enu_to_latlon
from model import CameraSpec, Scene, new_id, scene_from_square

log = logging.getLogger("store")

VIDEO_SUFFIXES = (".mp4", ".mkv", ".mov", ".avi", ".webm")

# Distinct, readable against the dark map, and stable per scene index.
SCENE_COLOURS = [
    "#ffb02e",
    "#4dd0e1",
    "#9ee34f",
    "#ee5a85",
    "#ad8bf2",
    "#fcd94d",
    "#5ec8a0",
    "#f2884b",
]


class StoreError(Exception):
    """Rejected operation, surfaced to the caller as a 4xx."""


class SceneStore:
    def __init__(self, state_file: Path, cameras_dir: Path, video_dir: Path) -> None:
        self.state_file = Path(state_file)
        self.cameras_dir = Path(cameras_dir)
        self.video_dir = Path(video_dir)
        self.scenes: dict[str, Scene] = {}
        # Which descriptor files have already been turned into scenes, keyed by
        # their name in CAMERAS_DIR. Recorded rather than inferred: matching on
        # scene names breaks the moment a file carries its own "name", and a
        # multi-camera file names its cameras nothing like the file. Persisted,
        # so a restart does not import everything a second time.
        self.imported: dict[str, dict[str, Any]] = {}
        self._dirty = False

    # ------------------------------ lookup ------------------------------ #
    def scene(self, scene_id: str) -> Scene:
        scene = self.scenes.get(scene_id)
        if scene is None:
            raise StoreError(f"unknown scene {scene_id!r}")
        return scene

    def all_scenes(self) -> list[Scene]:
        return sorted(self.scenes.values(), key=lambda s: (s.created_at or 0, s.scene_id))

    def camera(self, key: str) -> tuple[Scene, CameraSpec]:
        """Resolve a camera by uid, or by label when that is unambiguous.

        Labels only have to be unique inside a scene, so the same name can exist
        in several scenes. Resolving an ambiguous label raises rather than
        guessing: silently picking one would send a consumer the wrong feed.
        """
        for scene in self.scenes.values():
            spec = scene.cameras.get(key)
            if spec is not None:
                return scene, spec
        matches = [
            (scene, spec)
            for scene in self.scenes.values()
            for spec in scene.cameras.values()
            if spec.camera_id == key
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            where = ", ".join(f"{sp.uid} in {sc.name or sc.scene_id}" for sc, sp in matches)
            raise StoreError(
                f"camera name {key!r} exists in {len(matches)} scenes; use the uid: {where}"
            )
        raise StoreError(f"unknown camera {key!r}")

    def find_camera(self, key: str) -> tuple[Scene, CameraSpec] | None:
        try:
            return self.camera(key)
        except StoreError:
            return None

    def label_taken(self, scene: Scene, label: str, *, ignore_uid: str = "") -> bool:
        return any(
            spec.camera_id == label and spec.uid != ignore_uid
            for spec in scene.cameras.values()
        )

    def all_cameras(self) -> list[tuple[Scene, CameraSpec]]:
        out: list[tuple[Scene, CameraSpec]] = []
        for scene in self.all_scenes():
            for spec in sorted(scene.cameras.values(), key=lambda s: s.camera_id):
                out.append((scene, spec))
        return out

    def camera_ids(self) -> list[str]:
        """The globally unique keys, which is what the runtime is keyed by."""
        return sorted(spec.uid for _, spec in self.all_cameras())

    # ------------------------------ scenes ------------------------------ #
    def _next_colour(self) -> str:
        return SCENE_COLOURS[len(self.scenes) % len(SCENE_COLOURS)]

    def create_scene(self, data: dict[str, Any]) -> Scene:
        """Create from either a full descriptor or a drawn rectangle."""
        name = str(data.get("name") or "").strip()
        colour = str(data.get("colour") or self._next_colour())

        if data.get("bounds"):  # drawn on the map: [[latA, lonA], [latB, lonB]]
            (lat_a, lon_a), (lat_b, lon_b) = data["bounds"]
            scene = scene_from_square(
                float(lat_a),
                float(lon_a),
                float(lat_b),
                float(lon_b),
                name=name,
                altitude=float(data.get("altitude") or 0.0),
                height_m=data.get("center_z"),
                colour=colour,
            )
        else:
            if data.get("size") is None or not (data.get("coords") or {}).get("origin"):
                raise StoreError("a scene needs either drawn bounds, or size + coords.origin")
            payload = dict(data)
            payload.setdefault("scene_id", new_id("scene"))
            payload["colour"] = colour
            scene = Scene.from_dict(payload)

        if scene.size <= 0:
            raise StoreError("scene size must be greater than zero")
        if not scene.name:
            scene.name = f"Scene {len(self.scenes) + 1}"
        scene.created_at = time.time()
        self.scenes[scene.scene_id] = scene
        self._dirty = True
        log.info("created scene %s (%s), size %.0f m", scene.scene_id, scene.name, scene.size)
        return scene

    def update_scene(self, scene_id: str, data: dict[str, Any]) -> Scene:
        scene = self.scene(scene_id)
        if "name" in data:
            scene.name = str(data["name"]).strip() or scene.name
        if "colour" in data:
            scene.colour = str(data["colour"])
        if "size" in data and data["size"] is not None:
            size = float(data["size"])
            if size <= 0:
                raise StoreError("scene size must be greater than zero")
            scene.size = size
        if "center" in data and data["center"] is not None:
            scene.center = Scene.from_dict({**scene.to_descriptor(), "center": data["center"]}).center
        if "bounds" in data and data["bounds"]:
            (lat_a, lon_a), (lat_b, lon_b) = data["bounds"]
            redrawn = scene_from_square(
                float(lat_a), float(lon_a), float(lat_b), float(lon_b),
                altitude=scene.alt, height_m=scene.center[2],
            )
            scene.size = redrawn.size
            scene.origin = redrawn.origin
            scene.center = (0.0, 0.0, scene.center[2])
        coords = data.get("coords") or {}
        if coords.get("origin"):
            scene.origin = Scene.from_dict({"coords": coords, "size": scene.size}).origin
        self._dirty = True
        return scene

    def delete_scene(self, scene_id: str) -> list[str]:
        """Removes the scene and everything in it. Returns the camera ids that
        went with it so the runtime can stop their sources."""
        scene = self.scene(scene_id)
        camera_ids = sorted(scene.cameras)
        del self.scenes[scene_id]
        self._dirty = True
        log.info("deleted scene %s with %d camera(s)", scene_id, len(camera_ids))
        return camera_ids

    # ------------------------------ cameras ----------------------------- #
    def add_camera(self, scene_id: str, data: dict[str, Any]) -> CameraSpec:
        scene = self.scene(scene_id)
        camera_id = str(data.get("camera_id") or "").strip() or new_id("cam")
        if self.label_taken(scene, camera_id):
            raise StoreError(
                f"scene {scene.name or scene.scene_id!r} already has a camera called "
                f"{camera_id!r} (the same name in a different scene is fine)"
            )

        payload = dict(data)
        payload["camera_id"] = camera_id
        payload.pop("uid", None)  # always mint a fresh one
        kind = str(payload.get("kind") or ("remote" if payload.get("url") else "file"))
        payload["kind"] = kind

        if kind == "remote":
            if not payload.get("url"):
                raise StoreError("a live camera needs the node's address, e.g. ws://192.168.1.42:8000")
            payload["url"] = normalise_url(str(payload["url"]))
        elif kind == "file":
            video = payload.get("video") or self._guess_video(camera_id)
            if not video:
                raise StoreError(
                    f"no video for {camera_id!r}: put {camera_id}.mp4 in {self.video_dir} "
                    f"or name the file explicitly"
                )
            if not (self.video_dir / video).exists():
                raise StoreError(f"video {video!r} not found in {self.video_dir}")
            payload["video"] = video
        else:
            raise StoreError(f"unknown camera kind {kind!r}")

        spec = CameraSpec.from_dict(payload, scene.scene_id)
        if spec.gps == (0.0, 0.0, 0.0):
            # No position given: put it at the scene's own origin rather than
            # off the coast of Africa, which is where (0, 0) actually is.
            spec.gps = (scene.lat, scene.lon, scene.alt)
        scene.cameras[spec.uid] = spec
        self._dirty = True
        log.info("added camera %s [%s] (%s) to scene %s",
                 spec.camera_id, spec.uid, spec.kind, scene.scene_id)
        return spec

    def update_camera(self, camera_id: str, data: dict[str, Any]) -> tuple[Scene, CameraSpec, bool]:
        """Returns (scene, spec, needs_restart)."""
        scene, spec = self.camera(camera_id)
        restart = False

        if data.get("camera_id") and data["camera_id"] != spec.camera_id:
            label = str(data["camera_id"]).strip()
            if self.label_taken(scene, label, ignore_uid=spec.uid):
                raise StoreError(f"scene already has a camera called {label!r}")
            spec.camera_id = label
        if "name" in data:
            spec.name = str(data["name"])
        # A camera can be moved by GPS directly, or by an east/north offset
        # inside its scene, which is what clicking the map produces. The offset
        # is converted straight to GPS: the local frame is never stored.
        moved = spec.apply_pose(data, source="manual")
        if data.get("enu") is not None:
            east, north, up = [float(v) for v in (list(data["enu"]) + [0, 0, 0])[:3]]
            lat, lon = enu_to_latlon(scene.lat, scene.lon, east, north)
            spec.gps = (lat, lon, scene.alt + up)
            moved = True
        if data.get("range_m") is not None:
            spec.range_m = float(data["range_m"]) or None
        if data.get("width"):
            spec.width = int(data["width"])
        if data.get("height"):
            spec.height = int(data["height"])
        if "enabled" in data:
            spec.enabled = bool(data["enabled"])
            restart = True

        # anything that changes where the frames come from means a restart
        if data.get("url") and normalise_url(str(data["url"])) != spec.url:
            spec.url = normalise_url(str(data["url"]))
            restart = True
        if data.get("video") and data["video"] != spec.video:
            if not (self.video_dir / data["video"]).exists():
                raise StoreError(f"video {data['video']!r} not found in {self.video_dir}")
            spec.video = data["video"]
            restart = True
        if data.get("fps") is not None and data["fps"] != spec.fps:
            spec.fps = float(data["fps"]) or None
            restart = True
        if data.get("quality") is not None and data["quality"] != spec.quality:
            spec.quality = int(data["quality"]) or None
            restart = True

        if moved:
            spec.pose_source = "manual"
            spec.pose_updated_at = time.time()

        self._dirty = True
        return scene, spec, restart

    def move_camera(self, camera_id: str, scene_id: str) -> CameraSpec:
        scene, spec = self.camera(camera_id)
        target = self.scene(scene_id)
        if target.scene_id == scene.scene_id:
            return spec
        if self.label_taken(target, spec.camera_id):
            raise StoreError(
                f"the target scene already has a camera called {spec.camera_id!r}"
            )
        # Nothing to recompute: the camera is stored by GPS, so it stays
        # exactly where it is and the new scene simply derives a different
        # local offset for it.
        del scene.cameras[spec.uid]
        spec.scene_id = target.scene_id
        target.cameras[spec.uid] = spec
        self._dirty = True
        return spec

    def remove_camera(self, camera_id: str) -> CameraSpec:
        scene, spec = self.camera(camera_id)
        del scene.cameras[spec.uid]
        self._dirty = True
        log.info("removed camera %s [%s] from scene %s", spec.camera_id, spec.uid, scene.scene_id)
        return spec

    def apply_node_pose(self, camera_id: str, pose: dict[str, Any]) -> bool:
        """A node reported its own pose. True if something actually changed."""
        _, spec = self.camera(camera_id)
        changed = spec.apply_pose(pose, source="node")
        if changed:
            spec.pose_updated_at = time.time()
            self._dirty = True
        return changed

    # ------------------------------ videos ------------------------------ #
    def _guess_video(self, camera_id: str) -> str | None:
        for suffix in VIDEO_SUFFIXES:
            if (self.video_dir / f"{camera_id}{suffix}").exists():
                return f"{camera_id}{suffix}"
        return None

    def available_videos(self) -> list[str]:
        if not self.video_dir.is_dir():
            return []
        return sorted(
            p.name for p in self.video_dir.iterdir()
            if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES
        )

    def video_path(self, spec: CameraSpec) -> Path:
        return self.video_dir / (spec.video or "")

    # ---------------------------- persistence --------------------------- #
    def to_dict(self) -> dict[str, Any]:
        return {
            "saved_at": time.time(),
            "scenes": {sid: scene.to_dict() for sid, scene in self.scenes.items()},
            "imported": self.imported,
        }

    def save(self, force: bool = False) -> None:
        if not (self._dirty or force):
            return
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
            tmp.replace(self.state_file)
            self._dirty = False
        except OSError as exc:
            log.warning("cannot persist state: %s", exc)

    def load(self) -> bool:
        if not self.state_file.exists():
            return False
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("cannot read state file, starting empty: %s", exc)
            return False
        self.imported = dict(data.get("imported") or {})
        scenes = data.get("scenes") or {}
        entries = scenes.values() if isinstance(scenes, dict) else scenes
        for entry in entries:
            try:
                scene = Scene.from_dict(entry)
                self.scenes[scene.scene_id] = scene
            except Exception as exc:
                log.warning("skipping unreadable scene: %s", exc)
        log.info("restored %d scene(s), %d camera(s)", len(self.scenes), len(self.camera_ids()))
        return True

    # -------------------------- legacy descriptors ---------------------- #
    def import_descriptors(self, force: bool = False) -> dict[str, Any]:
        """Turn descriptor files in CAMERAS_DIR into scenes.

        A file listing its own cameras becomes a scene holding them; one without
        keeps the older meaning, a single camera at the origin looking at the
        centre of the cube. Which files have been imported is remembered in the
        state file, so this is safe to call on every start.

        `force` separates two different intents that must not behave the same:

          False  the automatic import at startup. A file whose scene has been
                 deleted stays deleted — removing it was a decision, and a
                 restart should not quietly undo it.
          True   somebody pressed "Import descriptors". That is a request, so a
                 file whose scene is gone is imported again. Files whose scenes
                 are still here are skipped either way, so pressing the button
                 twice never makes duplicates.
        """
        added, skipped, failed = [], [], {}
        if not self.cameras_dir.is_dir():
            return {"added": added, "skipped": skipped, "failed": failed}

        for path in sorted(self.cameras_dir.iterdir()):
            if not path.is_file():
                continue
            # Files starting with _ are references, not scenes to create, so a
            # template can live in the folder without being imported.
            if path.name.startswith((".", "_")):
                continue
            if path.suffix.lower() != ".json" and not _looks_like_json(path):
                continue
            camera_id = path.stem
            record = self.imported.get(path.name)
            if record is not None:
                scene_still_present = record.get("scene_id") in self.scenes
                if scene_still_present or not force:
                    skipped.append(path.name)
                    continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or "size" not in data:
                    raise ValueError("not a scene descriptor")
                data = {k: v for k, v in data.items() if not k.startswith("_")}
                declared = data.pop("cameras", None)
                if isinstance(declared, dict):
                    # A scene saved by /api/scenes/<id>/export (and read as-is by
                    # skysim) keys its cameras by uid; take them in uid order.
                    declared = [declared[k] for k in sorted(declared)]
                if data.get("scene_id") in self.scenes:
                    # Never let a file replace a scene that is already here.
                    data.pop("scene_id")
                scene = self.create_scene({**data, "name": data.get("name") or camera_id})

                self.imported[path.name] = {
                    "scene_id": scene.scene_id,
                    "imported_at": time.time(),
                }
                if isinstance(declared, list) and declared:
                    # The file lists its own cameras: take them as written.
                    made = []
                    for entry in declared:
                        try:
                            spec = self.add_camera(scene.scene_id, dict(entry))
                            made.append(spec.camera_id)
                        except StoreError as exc:
                            failed[f"{path.name}:{entry.get('camera_id', '?')}"] = str(exc)
                    added.append(f"{scene.name} ({', '.join(made) or 'no cameras'})")
                else:
                    # No camera list: the older one-file-per-camera meaning, a
                    # single camera at the origin looking at the cube's centre.
                    spec_data: dict[str, Any] = {
                        "camera_id": camera_id,
                        "kind": "file",
                        "gps": [scene.lat, scene.lon, scene.alt],
                        "look_at_offset": list(scene.center),
                    }
                    video = self._guess_video(camera_id)
                    if video:
                        spec_data["video"] = video
                        self.add_camera(scene.scene_id, spec_data)
                        added.append(camera_id)
                    else:
                        added.append(f"{camera_id} (scene only, no video)")
            except Exception as exc:
                failed[path.name] = f"{type(exc).__name__}: {exc}"
        if added or failed:
            self._dirty = True
            self.save()
        return {"added": added, "skipped": skipped, "failed": failed}


def _looks_like_json(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(64).lstrip().startswith(b"{")
    except OSError:
        return False


def normalise_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise StoreError("url is required")
    if url.startswith(("ws://", "wss://")):
        return url
    if url.startswith("http://"):
        return "ws://" + url[len("http://"):]
    if url.startswith("https://"):
        return "wss://" + url[len("https://"):]
    return "ws://" + url  # bare host:port, the common case for a Pi
