"""The single config file."""
from pathlib import Path

import pytest

from detector.config import Config, ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]


def write(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return path


def test_the_shipped_file_is_the_defaults(monkeypatch):
    monkeypatch.delenv("HUB_URL", raising=False)
    monkeypatch.delenv("DASHBOARD_URL", raising=False)
    shipped, defaults = load_config(ROOT / "config.yaml"), Config.from_dict({})
    assert (shipped.voxel_size, shipped.hit_threshold, shipped.floor_voxels) == (10.0, 2, 2)
    assert shipped.debug.enabled is False and shipped.backend == "numpy"
    assert shipped.outputs[0]["type"] == "dashboard" and shipped.outputs[0]["url"] == "http://localhost:5000"
    shipped.outputs = defaults.outputs
    assert shipped.to_dict() == defaults.to_dict()


def test_environment_variables_fill_in_addresses(tmp_path, monkeypatch):
    path = write(tmp_path, "hub:\n  url: ${HUB_URL:-ws://localhost:8765}\n")
    monkeypatch.delenv("HUB_URL", raising=False)
    assert load_config(path).hub.url == "ws://localhost:8765"
    monkeypatch.setenv("HUB_URL", "ws://hub:8765")
    assert load_config(path).hub.url == "ws://hub:8765"
    monkeypatch.delenv("NOPE", raising=False)
    with pytest.raises(ConfigError, match="NOPE is not set"):
        load_config(write(tmp_path, "hub:\n  url: ${NOPE}\n"))


@pytest.mark.parametrize("text,message", [
    ("voxel_sise: 5\n", "did you mean 'voxel_size'"),
    ("motion:\n  treshold: 3\n", "motion: unknown key 'treshold' .did you mean 'threshold'"),
    ("hit_threshold: two\n", "hit_threshold should be int"),
    ("voxel_size: 0\n", "voxel_size must be positive"),
    ("backend: cupy\n", "backend must be"),
    ("realtime:\n  max_wait_s: 0.6\n", "must be shorter than"),
    ("hub:\n  url: http://hub:8765\n", "ws://"),
    ("outputs:\n  - url: http://x\n", "needs a 'type'"),
    ("- a\n- b\n", "mapping"),
])
def test_mistakes_are_named(tmp_path, text, message):
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, text))


def test_whole_numbers_are_fine_where_metres_are_wanted(tmp_path):
    cfg = load_config(write(tmp_path, "voxel_size: 20\nmotion:\n  ray_block: 4\n"))
    assert cfg.voxel_size == 20.0 and isinstance(cfg.voxel_size, float) and cfg.motion.ray_block == 4
    assert cfg.min_cameras() == cfg.hit_threshold and cfg.realtime.wait_s() == cfg.realtime.sync_tolerance_s


def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "nope.yaml")
