"""A recorded scenario on disk, and how to tell whether it is still the right one.

One folder per scenario (recording.dir, output/recordings/<scenario>/):

  <camera>.avi           the video: Motion JPEG, every image exactly as the live
                         renderer encoded it.  VLC, mpv, ffplay and OpenCV open it,
                         and playing it to the hub costs no decoding
  <camera>.truth.jsonl   where every object is in every image (the truth.log_file records)
  objects.jsonl          where every object is in the world at every instant
  recording.json         what was recorded, written last: a folder without it is unfinished

A video is reused as long as its `content` (content_of) is that of the scenario:
same objects, seed, world, cameras, image settings, duration, scene file and
drawing code.  Anything else in the config only matters while playing.

No VTK, OpenCV or SciPy here: the player imports this module.
"""
from __future__ import annotations

import bisect
import hashlib
import itertools
import json
import os
import struct
from array import array
from pathlib import Path
from urllib.parse import quote

FORMAT = 1
CODECS = {"jpeg": b"MJPG", "png": b"MPNG"}
MAX_AVI_BYTES = 0xFFFF0000            # AVI offsets are 32-bit
# A change in one of these can change the images, so it makes older videos obsolete.
DRAWING_CODE = ("camera_model.py", "geodesy.py", "objects.py", "postproc.py", "renderer.py", "scene.py",
                "textures.py", "world.py")


class NoVideo(RuntimeError):
    """The video could not be generated."""


def folder_of(run) -> Path:
    """Where the video of a scenario (scenarios.Run) lives."""
    return Path(run.cfg["recording"]["dir"]) / run.name


# --------------------------------------------------------------------------- #
# is the video still the right one?
# --------------------------------------------------------------------------- #
def content_of(cfg: dict, scene) -> dict:
    """Everything that shows in the images.  Same content, same video."""
    if cfg["seed"] is None:
        raise ValueError("mode recorded: a video needs a fixed seed, not seed: null")
    cameras = {}
    for c in scene.cameras:
        s = c.settings
        if s["format"] not in CODECS:
            raise ValueError(f"mode recorded: a video holds {' or '.join(CODECS)} images, camera {c.camera_id} has "
                             f"cameras.format: {s['format']}")
        if not float(s["fps"]) > 0:
            raise ValueError(f"mode recorded: cameras.fps must be > 0, camera {c.camera_id} has {s['fps']}")
        cameras[c.camera_id] = {
            "uid": c.uid, "size": [c.width, c.height], "focal_px": round(c.cam.f, 6), "range_m": c.range_m,
            "true_gps": [round(c.true_lat, 9), round(c.true_lon, 9), round(c.true_alt, 4)],
            "true_az_el_roll": [round(v, 6) for v in (c.true_azimuth, c.true_elevation, c.true_roll)],
            "fps": s["fps"], "synchronized": s["synchronized"], "format": s["format"],
            "jpeg_quality": s["jpeg_quality"] if s["format"] == "jpeg" else None}
    world = dict(cfg["world"])
    if world.get("ground_image") and Path(world["ground_image"]).exists():
        world["ground_image_sha256"] = _sha256(Path(world["ground_image"]))
    content = {
        "format": FORMAT, "drawing_code": _sha256(*(Path(__file__).with_name(n) for n in DRAWING_CODE)),
        "duration_s": cfg["recording"]["duration_s"], "seed": cfg["seed"],
        "scene": {"origin": [scene.frame.lat0, scene.frame.lon0, scene.frame.h0], "size": scene.roi_size,
                  "center": scene.roi_center.tolist(), "colour": scene.colour},
        "cameras": cameras, "objects": cfg["objects"], "image": cfg["image"], "world": world}
    return json.loads(json.dumps(content))              # as it reads back from recording.json


def _sha256(*files: Path) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def differences(old, new, where: str = "") -> list[str]:
    """["objects.count: 3 -> 5", ...]"""
    if isinstance(old, dict) and isinstance(new, dict):
        return [d for k in sorted(old.keys() | new.keys())
                for d in differences(old.get(k), new.get(k), f"{where}.{k}" if where else k)]
    if old == new:
        return []
    a, b = (s if len(s) <= 48 else s[:45] + "..." for s in (str(old), str(new)))
    return [f"{where}: {a} -> {b}"]


def why_generate(folder: Path, content: dict) -> list[str]:
    """Why the video in `folder` cannot be played for `content`; empty if it can."""
    if not (folder / "recording.json").exists():
        return ["there is no video yet"]
    try:
        with Recording(folder) as recording:
            return differences(recording.content, content)
    except (OSError, ValueError, LookupError, TypeError, struct.error) as exc:
        return [f"the existing video cannot be read ({exc})"]


# --------------------------------------------------------------------------- #
# reading
# --------------------------------------------------------------------------- #
class Recording:
    """A finished recording, open for reading.  What is played is read from disk when it is due,
    so a long recording takes no more memory than a short one."""

    def __init__(self, folder: Path):
        meta = json.loads((folder / "recording.json").read_text(encoding="utf-8"))
        self.content: dict = meta["content"]
        self.duration = float(meta["duration_s"])
        self.objects: list = meta["objects"]
        self.zone = meta["zone"]
        self.landmarks: list = meta["landmarks"]
        self.tracks: dict[str, Track] = {}
        self._states = _Lines(folder / "objects.jsonl")
        try:
            self._times = array("d", (json.loads(line)["t"] for line in self._states))
            for camera_id, t in meta["cameras"].items():
                self.tracks[camera_id] = Track(folder, t)
        except BaseException:
            self.close()
            raise

    def objects_at(self, position: float) -> list:
        """The objects of the viewer's state message, `position` seconds into the video."""
        i = max(0, bisect.bisect_right(self._times, position + 1e-6) - 1)
        return json.loads(self._states[i])["objects"]

    def close(self) -> None:
        self._states.close()
        for t in self.tracks.values():
            t.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class Track:
    """One camera: its images and what is in them.  Image i was taken (i + phase) / fps into the video."""

    def __init__(self, folder: Path, meta: dict):
        self.fps, self.phase = float(meta["fps"]), float(meta["phase"])
        self._truth = _Lines(folder / meta["truth"])
        self._video = open(folder / meta["video"], "rb")
        try:
            self.index = read_avi_index(self._video.fileno())
            if not len(self.index) == len(self._truth) == meta["frames"]:
                raise ValueError(f"{meta['video']}: {len(self.index)} images and {len(self._truth)} truth records "
                                 f"instead of {meta['frames']}")
        except BaseException:
            self.close()
            raise

    def __len__(self) -> int:
        return len(self.index)

    def time_of(self, i: int) -> float:
        return (i + self.phase) / self.fps

    def image(self, i: int) -> bytes:
        offset, size = self.index[i]
        return os.pread(self._video.fileno(), size, offset)

    def truth(self, i: int) -> dict:
        return json.loads(self._truth[i])

    def close(self) -> None:
        self._truth.close()
        self._video.close()


class _Lines:
    """The lines of a file, read when they are asked for."""

    def __init__(self, path: Path):
        self.f = open(path, "rb")
        self.ends = array("Q", itertools.accumulate(len(line) for line in self.f))

    def __len__(self) -> int:
        return len(self.ends)

    def __getitem__(self, i: int) -> bytes:
        end, start = self.ends[i], self.ends[i - 1] if i else 0
        return os.pread(self.f.fileno(), end - start, start)

    def close(self) -> None:
        self.f.close()


# --------------------------------------------------------------------------- #
# writing (used by recorder.py)
# --------------------------------------------------------------------------- #
class TrackWriter:
    def __init__(self, folder: Path, camera_id: str, width: int, height: int, fps: float, phase: float, fmt: str):
        name = quote(camera_id, safe="")
        self.meta = {"video": f"{name}.avi", "truth": f"{name}.truth.jsonl", "fps": fps, "phase": phase}
        self.avi = AviWriter(folder / self.meta["video"], width, height, fps, CODECS[fmt])
        self.truth = open(folder / self.meta["truth"], "w", encoding="utf-8")

    def add_truth(self, record: dict) -> None:
        self.truth.write(json.dumps(record, separators=(",", ":")) + "\n")

    def close(self) -> dict:
        self.avi.close()
        self.truth.close()
        return {**self.meta, "frames": len(self.avi.index)}


class AviWriter:
    """A video whose frames are the given JPEG / PNG images, untouched, with an index at the end."""

    def __init__(self, path: Path, width: int, height: int, fps: float, codec: bytes = b"MJPG"):
        self.path, self.width, self.height, self.fps, self.codec = path, width, height, fps, codec
        self.index: list[tuple[int, int]] = []           # (offset from "movi", size) of every image
        self.f = open(path, "wb")
        self.f.write(self._header())                     # again by close(), with the totals
        self.movi = self.f.tell() - 4

    def add(self, image: bytes) -> None:
        offset = self.f.tell() - self.movi
        if offset + len(image) > MAX_AVI_BYTES:
            raise ValueError(f"{self.path.name} would exceed 4 GB: lower recording.duration_s, cameras.fps or "
                             f"cameras.jpeg_quality")
        self.f.write(_chunk(b"00dc", image))
        self.index.append((offset, len(image)))

    def close(self) -> None:
        if self.f.closed:
            return
        self.end = self.f.tell()
        self.f.write(_chunk(b"idx1", b"".join(struct.pack("<4sIII", b"00dc", 0x10, *i) for i in self.index)))
        size = self.f.tell()
        self.f.seek(0)
        self.f.write(self._header(size - 8, self.end - self.movi))
        self.f.flush()
        os.fsync(self.f.fileno())          # really on the disk before recording.json says that it is complete
        os.posix_fadvise(self.f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)        # so it need not stay in memory
        self.f.close()

    def _header(self, riff_size: int = 0, movi_size: int = 0) -> bytes:
        n, biggest = len(self.index), max((size for _, size in self.index), default=0)
        w, h = self.width, self.height
        main = struct.pack("<14I", round(1e6 / self.fps), int(biggest * self.fps), 0, 0x10, n, 0, 1, biggest, w, h,
                           0, 0, 0, 0)
        stream = struct.pack("<4s4sIHHIIIIIIiI4h", b"vids", self.codec, 0, 0, 0, 0, 1000, round(self.fps * 1000), 0,
                             n, biggest, -1, 0, 0, 0, w, h)
        image = struct.pack("<IiiHH4sIiiII", 40, w, h, 1, 24, self.codec, w * h * 3, 0, 0, 0, 0)
        stream_list = _chunk(b"LIST", b"strl" + _chunk(b"strh", stream) + _chunk(b"strf", image))
        return (b"RIFF" + struct.pack("<I", riff_size) + b"AVI "
                + _chunk(b"LIST", b"hdrl" + _chunk(b"avih", main) + stream_list)
                + b"LIST" + struct.pack("<I", movi_size) + b"movi")


def _chunk(kind: bytes, data: bytes) -> bytes:
    return kind + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)


def read_avi_index(fd: int) -> list[tuple[int, int]]:
    """(offset in the file, size) of every image of an AVI."""
    kind, _, form = struct.unpack("<4sI4s", os.pread(fd, 12, 0).ljust(12, b"\0"))
    if kind != b"RIFF" or form != b"AVI ":
        raise ValueError("not an AVI file")
    at, movi = 12, None
    while len(head := os.pread(fd, 12, at)) == 12:
        kind, size, form = struct.unpack("<4sI4s", head)
        if kind == b"LIST" and form == b"movi":
            movi = at + 8
        elif kind == b"idx1" and movi is not None:
            return [(movi + offset + 8, n) for _, _, offset, n in
                    struct.iter_unpack("<4sIII", os.pread(fd, size, at + 8))]
        at += 8 + size + size % 2
    raise ValueError("the AVI has no index: it was not finished")
