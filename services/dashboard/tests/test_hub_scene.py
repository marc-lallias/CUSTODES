"""HUB_SCENE: the hub scene the dashboard puts on the map by itself (HubImport).

    python3 services/dashboard/tests/test_hub_scene.py      (or: python -m pytest <this file>)
Offline, no hub needed.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # services/dashboard

from hub_source import HubImport  # noqa: E402

STATE = {"scenes": [{"scene_id": "s1", "name": "North approach"},
                    {"scene_id": "s2", "name": "simu-11"}], "cameras": []}


def test_selects_by_name_or_id():
    h = HubImport(preferred="simu-11"); h.ingest(STATE)
    assert h.selected == "s2"
    h = HubImport(preferred="s1"); h.ingest(STATE)
    assert h.selected == "s1"


def test_empty_means_all_scenes():
    h = HubImport(); h.ingest(STATE)
    assert h.selected is None


def test_waits_for_the_scene_to_appear():
    h = HubImport(preferred="simu-11")
    h.ingest({"scenes": [], "cameras": []})
    assert h.selected is None
    h.ingest(STATE)
    assert h.selected == "s2"


def test_a_choice_in_the_ui_wins():
    h = HubImport(preferred="simu-11"); h.ingest(STATE)
    h.select(None)                      # someone picked "all scenes"
    h.ingest(STATE)
    assert h.selected is None


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print(f"PASS  {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1; print(f"FAIL  {name}  {type(exc).__name__}: {exc}")
    sys.exit(1 if failed else 0)
