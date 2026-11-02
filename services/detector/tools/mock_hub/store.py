"""Stand-in for the hub's store.py, which was not part of what was shared.

hub_ws.py in this folder is the REAL hub code, copied byte for byte. It needs
a `store` and a `registry` module; this file and registry.py provide just
enough of them, backed by the synthetic sky in tools/synth.py, for that real
websocket server to run. Scene and camera JSON follow INTEGRATION.md.
"""
from __future__ import annotations

from dataclasses import dataclass

from tools.synth import SynthCamera, SynthScene


class StoreError(Exception):
    pass


@dataclass
class CameraSpec:
    uid: str
    camera_id: str          # the label, unique within its scene
    scene_id: str
    synth: SynthCamera


class Scene:
    def __init__(self, synth: SynthScene) -> None:
        self.synth = synth
        self.scene_id = synth.scene_id
        self.name = synth.name
        self.cameras = {c.uid: CameraSpec(c.uid, c.name, synth.scene_id, c) for c in synth.cameras}

    def to_view(self) -> dict:
        view = self.synth.scene_view()
        view["camera_ids"] = list(self.cameras)
        return view

    def to_descriptor(self) -> dict:
        return self.synth.descriptor()


class SceneStore:
    def __init__(self, scenes: list[SynthScene]) -> None:
        self.scenes = {s.scene_id: Scene(s) for s in scenes}

    def all_scenes(self) -> list[Scene]:
        return list(self.scenes.values())

    def all_cameras(self) -> list[tuple[Scene, CameraSpec]]:
        return [(scene, spec) for scene in self.scenes.values() for spec in scene.cameras.values()]

    def _matches(self, key: str) -> list[tuple[Scene, CameraSpec]]:
        exact = [m for m in self.all_cameras() if m[1].uid == key]
        return exact or [m for m in self.all_cameras() if m[1].camera_id == key]

    def find_camera(self, key: str):
        matches = self._matches(key)
        return matches[0] if len(matches) == 1 else None

    def camera(self, key: str) -> tuple[Scene, CameraSpec]:
        matches = self._matches(key)
        if not matches:
            raise StoreError(f"unknown camera {key!r}")
        if len(matches) > 1:
            raise StoreError(f"camera label {key!r} is ambiguous: "
                             + ", ".join(spec.uid for _, spec in matches))
        return matches[0]

    def scene(self, scene_id: str) -> Scene:
        try:
            return self.scenes[scene_id]
        except KeyError:
            raise StoreError(f"unknown scene {scene_id!r}") from None

    def remove_camera(self, key: str) -> CameraSpec:
        scene, spec = self.camera(key)
        del scene.cameras[spec.uid]
        return spec

    def delete_scene(self, scene_id: str) -> list[str]:
        scene = self.scene(scene_id)
        del self.scenes[scene_id]
        return list(scene.cameras)

    def add_camera(self, scene_id: str, payload: dict):
        raise StoreError("the simulated hub cannot add cameras")

    def create_scene(self, data: dict):
        raise StoreError("the simulated hub cannot create scenes")

    def import_descriptors(self, force: bool = False) -> dict:
        return {"imported": 0}

    def save(self) -> None:
        pass
