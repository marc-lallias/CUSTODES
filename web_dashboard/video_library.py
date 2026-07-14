"""Per-camera video clips.

The browser cannot read a folder off the server, so this does it for them: list
the clips in ``VIDEO_FOLDER`` (``video_source/`` by default), work out which one
belongs to which camera, and hand the mapping to the UI. ``app.py`` exposes it
at ``/api/videos`` and serves the files from ``/videos/<name>``.

Matching, in order of preference
--------------------------------
1. The file stem *is* the camera id            ``3.mp4``          -> camera "3"
2. A conventional prefix                       ``camera_3.mp4``   -> camera "3"
                                               ``cam-3.webm``     -> camera "3"
3. The stem contains the id as a whole token   ``site_3_north.mp4``
4. Nothing matched anywhere, and the file and camera counts are equal: pair
   them up in sorted order as a last resort.

Rule 4 is a guess, so it only fires when nothing else did, and the response
flags it (``"by_order"``) — the UI says so rather than pretending it knows.

Names are matched case-insensitively. Only the extensions browsers can actually
play are listed; mp4 (H.264) and webm are the safe bets.
"""

from __future__ import annotations

import os
import re
from typing import Any

# Extensions a <video> tag has a fair chance with. mkv/avi are listed because
# people do drop them in, but most browsers will refuse them.
VIDEO_EXTENSIONS = (".mp4", ".webm", ".ogv", ".ogg", ".mov", ".m4v", ".mkv", ".avi")
RELIABLE_EXTENSIONS = (".mp4", ".webm", ".ogv", ".ogg")


class VideoLibrary:
    """Read-only view of a folder of clips."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)

    @property
    def exists(self) -> bool:
        return os.path.isdir(self.root)

    def list(self) -> list[str]:
        """Clip filenames, relative to the folder, sorted. Recurses one level
        so ``video_source/2024-05-01/cam_3.mp4`` works too."""
        if not self.exists:
            return []
        found: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            # Don't wander into hidden folders or descend forever.
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            depth = os.path.relpath(dirpath, self.root).count(os.sep)
            if os.path.relpath(dirpath, self.root) == ".":
                depth = -1
            if depth >= 1:
                dirnames[:] = []
            for name in filenames:
                if name.startswith("."):
                    continue
                if name.lower().endswith(VIDEO_EXTENSIONS):
                    rel = os.path.relpath(os.path.join(dirpath, name), self.root)
                    found.append(rel.replace(os.sep, "/"))
        return sorted(found)

    @staticmethod
    def _stem(rel_path: str) -> str:
        return os.path.splitext(os.path.basename(rel_path))[0].lower()

    def _match_one(self, cam_id: str, files: list[str]) -> str | None:
        cid = str(cam_id).lower()
        if not cid:
            return None

        for rel in files:                                   # 1. exact stem
            if self._stem(rel) == cid:
                return rel
        for rel in files:                                   # 2. known prefixes
            stem = self._stem(rel)
            if stem in (f"camera_{cid}", f"camera-{cid}", f"cam_{cid}", f"cam-{cid}", f"camera{cid}", f"cam{cid}"):
                return rel
        pattern = re.compile(rf"(?:^|[^0-9a-z]){re.escape(cid)}(?:[^0-9a-z]|$)")
        for rel in files:                                   # 3. id as a token
            if pattern.search(self._stem(rel)):
                return rel
        return None

    def map_cameras(self, cameras: list[dict[str, Any]]) -> dict[str, Any]:
        """Camera id -> clip info, plus how confident we are about it."""
        files = self.list()
        mapping: dict[str, Any] = {}
        used: set[str] = set()

        for cam in cameras:
            cam_id = str(cam.get("id", ""))
            rel = self._match_one(cam_id, [f for f in files if f not in used])
            if rel:
                used.add(rel)
                mapping[cam_id] = {"file": rel, "by_order": False}

        # Last resort: nothing matched by name and the counts line up exactly.
        if not mapping and cameras and len(files) == len(cameras):
            for cam, rel in zip(cameras, files):
                mapping[str(cam.get("id", ""))] = {"file": rel, "by_order": True}

        return mapping

    def describe(self, cameras: list[dict[str, Any]]) -> dict[str, Any]:
        """The whole payload for /api/videos."""
        files = self.list()
        mapping = self.map_cameras(cameras)
        unplayable = sorted(
            {
                os.path.splitext(f)[1].lower()
                for f in files
                if not f.lower().endswith(RELIABLE_EXTENSIONS)
            }
        )
        return {
            "folder": os.path.basename(self.root) or self.root,
            "path": self.root,
            "exists": self.exists,
            "files": files,
            "mapping": mapping,
            "unplayable_types": unplayable,
        }
