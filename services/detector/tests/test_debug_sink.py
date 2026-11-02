"""A debug folder the service cannot write to is explained, not just refused."""
import asyncio
from pathlib import Path

import pytest

from detector.outputs.debug_dump import DebugSink


def test_a_writable_folder_opens_cleanly_and_leaves_nothing_behind(tmp_path):
    asyncio.run(DebugSink({"dump_dir": str(tmp_path / "debug")}).open())
    assert list((tmp_path / "debug").iterdir()) == []


def test_an_unwritable_folder_says_who_and_how_to_fix_it(tmp_path, monkeypatch):
    def denied(self, data):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "write_bytes", denied)
    with pytest.raises(PermissionError) as error:
        asyncio.run(DebugSink({"dump_dir": str(tmp_path / "debug")}).open())
    text = str(error.value)
    assert "cannot write to" in text and "Permission denied" in text and "mode" in text and "Fix:" in text
