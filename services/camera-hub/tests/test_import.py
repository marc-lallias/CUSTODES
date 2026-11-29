"""Scene files in CAMERAS_DIR -> hub scenes (SceneStore.import_descriptors).

Runs offline on throw-away folders, never on the real state:
    python3 services/camera-hub/tests/test_import.py      (or: python -m pytest <this file>)

Covers the two shapes of `cameras` the importer accepts (the descriptor list of
infra/cameras/cameras.json, and the uid-keyed object of /api/scenes/<id>/export
that skysim reads), the scene_id collision guard, import-once-per-file-name, and
the committed shared scene infra/cameras/skysim-scene.json.
"""
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

_HUB = Path(__file__).resolve().parents[1]    # services/camera-hub
_ROOT = Path(__file__).resolve().parents[3]   # repository root
sys.path.insert(0, str(_HUB))

from store import SceneStore  # noqa: E402

SHARED = _ROOT / "infra" / "cameras" / "skysim-scene.json"

BASE = {
    "size": 4000.0,
    "center": [0.0, 0.0, 2000.0],
    "coords": {"mode": "gps", "origin": [47.9, 1.9, 100.0]},
}


def _cam(camera_id, port, uid=None):
    c = {
        "camera_id": camera_id, "kind": "remote", "url": f"ws://skysim:{port}",
        "gps": [47.91, 2.19, 0.0], "azimuth_deg": 90.0, "elevation_deg": 30.0, "fov_degrees": 60.0,
    }
    if uid:
        c.update(uid=uid, scene_id="scene_fromfile")
    return c


def _store(files: dict) -> tuple[SceneStore, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="hub-import-"))
    cams = tmp / "cameras"
    cams.mkdir()
    for name, data in files.items():
        (cams / name).write_text(json.dumps(data), encoding="utf-8")
    return SceneStore(tmp / "state" / "scenes.json", cams, cams), tmp


def _only_scene(store):
    assert len(store.scenes) == 1, sorted(store.scenes)
    return next(iter(store.scenes.values()))


def test_cameras_as_list():
    store, tmp = _store({"list.json": {**BASE, "name": "L", "cameras": [_cam("A", 6000), _cam("B", 6001)]}})
    try:
        res = store.import_descriptors()
        assert not res["failed"], res
        scene = _only_scene(store)
        assert sorted(c.camera_id for c in scene.cameras.values()) == ["A", "B"]
    finally:
        shutil.rmtree(tmp)


def test_cameras_as_export_object():
    cams = {"cam_bbbb": _cam("B", 6001, "cam_bbbb"), "cam_aaaa": _cam("A", 6000, "cam_aaaa")}
    store, tmp = _store({"export.json": {**BASE, "name": "E", "scene_id": "scene_fromfile", "cameras": cams}})
    try:
        res = store.import_descriptors()
        assert not res["failed"], res
        scene = _only_scene(store)
        by_id = {c.camera_id: c for c in scene.cameras.values()}
        assert sorted(by_id) == ["A", "B"]
        assert by_id["A"].url == "ws://skysim:6000"
        assert by_id["A"].scene_id == scene.scene_id          # not the file's camera scene_id
        assert not set(scene.cameras) & {"cam_aaaa", "cam_bbbb"}  # uids are minted afresh
        assert (by_id["A"].azimuth_deg, by_id["A"].elevation_deg, by_id["A"].fov_degrees) == (90.0, 30.0, 60.0)
    finally:
        shutil.rmtree(tmp)


def test_existing_scene_id_is_not_replaced():
    doc = {**BASE, "name": "E", "scene_id": "scene_fromfile", "cameras": {"cam_a": _cam("A", 6000, "cam_a")}}
    store, tmp = _store({"one.json": doc})
    try:
        store.import_descriptors()
        first = store.scenes["scene_fromfile"]
        first_cams = dict(first.cameras)
        (tmp / "cameras" / "two.json").write_text(json.dumps(copy.deepcopy(doc)), encoding="utf-8")
        res = store.import_descriptors()
        assert res["skipped"] == ["one.json"], res
        assert len(store.scenes) == 2
        assert store.scenes["scene_fromfile"] is first and first.cameras == first_cams
    finally:
        shutil.rmtree(tmp)


def test_same_file_is_imported_once():
    store, tmp = _store({"s.json": {**BASE, "cameras": [_cam("A", 6000)]}})
    try:
        store.import_descriptors()
        res = store.import_descriptors(force=True)   # scene still present: skipped even when forced
        assert res["added"] == [] and res["skipped"] == ["s.json"], res
        assert len(store.scenes) == 1
    finally:
        shutil.rmtree(tmp)


def test_shared_skysim_scene_file():
    data = json.loads(SHARED.read_text(encoding="utf-8"))
    store, tmp = _store({SHARED.name: data})
    try:
        res = store.import_descriptors()
        assert not res["failed"], res
        scene = _only_scene(store)
        urls = sorted(c.url for c in scene.cameras.values())
        assert urls == [f"ws://skysim:{p}" for p in (6000, 6001, 6002, 6003)], urls
        assert all(c.kind == "remote" for c in scene.cameras.values())
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL  {name}  {type(exc).__name__}: {exc}")
    sys.exit(1 if failed else 0)
