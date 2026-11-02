"""What each camera has seen change lately.

This is the C++ of ray_voxel.cpp, in a form a live service can afford.

For every pair of consecutive frames of every camera, the C++ does three things:

    1. a pixel "changed" if it differs from the previous frame by more than a
       small threshold (2 grey levels; here `threshold: auto` keeps that at
       1.5 x the camera's own noise, which is what 2 is on the C++'s frames);
    2. each changed pixel casts a ray through the voxel grid;
    3. every voxel on that ray gets the pixel's change ADDED to it.

All cameras, all frames, one grid. Nothing is decided per pixel or per frame:
faint changes pile up where rays keep crossing, and that is why it finds far
planes that a detector deciding frame by frame misses.

Its cost is the catch. At threshold 2 about a third of all pixels "change" in
every frame from sensor noise alone: 276,000 rays per camera per frame on a
1280x720 stream, 1.2 s per frame in C++.

The same sum can be taken the other way round. Step 3 says a voxel's value is
the sum of the changes of all pixels whose rays pass through it, which are the
pixels inside the voxel's FOOTPRINT in the image. So:

    * each camera keeps one image, `seen`: per pixel, its changes added up
      over the last `memory_s` seconds ("lately", where the C++ has "ever");
    * a voxel's value from that camera is the sum of `seen` over the voxel's
      footprint, read off a summed-area table in four look-ups.

The per-frame work is then a few image operations whatever the noise, and
voxels are only evaluated where it matters: along the rays of each camera's
strongest spots (detect.py). tests/test_evidence.py checks the numbers against
a literal transcription of the C++ loop.

Two things the C++ leaves to the eye of whoever looks at the grid:

  the fog        Noise makes every pixel add a little all the time, so every
                 voxel has a base level. `usual` keeps each pixel's long-run
                 contribution; what counts is the EXCESS of `seen` over it,
                 measured against how much that fog fluctuates (per camera,
                 measured every tick). `sigma` is how many times that
                 fluctuation a spot, or a voxel's footprint, must exceed.

  flashes        `cap` limits what one frame may add (and teach the reference)
                 to that many times the camera's noise. The C++ has no such
                 limit: there, one bright flash paints a ray as heavily as a
                 plane does in ten frames. `cap: 0` switches it off.

  the reference  `background_alpha: 1` subtracts the previous frame, exactly
                 as the C++. At 15 fps a plane 4 km away moves less than half
                 a pixel between frames, so that difference is a sliver of its
                 contrast. Below 1, the reference is a running average of the
                 last ~1/alpha frames and the plane shows all of it. On the
                 sky simulator (6 m aircraft, 3.6-3.9 km) the evidence at the
                 true voxel is about 4 sigma against the previous frame and
                 12 sigma with alpha 0.1. The price: a camera needs 3/alpha
                 frames after a (re)start to learn its background ("warming").
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

MIN_NOISE = 0.5          # grey levels: an 8-bit image cannot be quieter than this
FOG_MEMORY_S = 10.0      # `usual` averages each pixel's contribution over about this long
LEARN_FRAMES = 10        # frames a camera watches before it is believed
TILE = 8                 # at most one ray per TILE x TILE pixels: the tile's strongest spot
AUTO_THRESHOLD = 1.5     # `threshold: auto` = this many times the camera's noise. The C++'s 2 grey
                         # levels is 1.5 x the noise of the frames it was tuned on (1.33).
MIN_WINDOW = 4           # `seen` always holds at least this many frames, whatever the frame rate


@dataclass
class Motion:
    """The spots of one camera that stand out this tick. Each becomes a ray."""
    u: Any = None              # pixel column of each spot, full-image pixels
    v: Any = None              # pixel row
    weight: Any = None         # how far it stands above the fog, in sigmas
    count: int = 0
    note: str = ""             # "" | "first" | "gap" | "flood" | "warming": why there are none


class MotionDetector:
    """One per camera. Holds the camera's share of the C++ accumulation."""

    def __init__(self, xp, threshold: float | str = "auto", sigma: float = 6.0, background_alpha: float = 0.1,
                 memory_s: float = 0.3, cap: float = 5.0, pool: int = 1, max_rays: int = 16,
                 max_fraction: float = 0.25, reset_after_s: float = 2.0) -> None:
        self.xp = xp
        self.auto = isinstance(threshold, str)          # "auto": follow the camera's noise
        self.threshold = 0.0 if self.auto else float(threshold)
        self.sigma = float(sigma)
        self.alpha = float(background_alpha)
        self.memory_s = float(memory_s)
        self.cap = float(cap)
        self.pool = self.block = max(1, int(pool))
        self.max_rays = int(max_rays)
        self.max_fraction = float(max_fraction)
        self.reset_after_s = float(reset_after_s)
        self.reference = None           # what a new frame is compared with
        self.seen = None                # per pixel: its changes of the last `memory_s` seconds, added up
        self.usual = None               # per pixel: what it usually adds per frame (the fog)
        self.gain = 0.0                 # how many frames `seen` holds right now
        self.frames = 0                 # frames compared since the last (re)start
        self.last_ts: float | None = None
        self.noise = 0.0                # measured sigma of the difference image, grey levels
        self.last_threshold = self.threshold
        self.warming = 0                # frames still to watch before this camera is believed
        self.best = 0.0                 # strongest spot this tick, in sigmas: what a quiet camera falls short of
        self.shape = (0, 0)             # height, width of the frames
        self.spread = 1.0               # how much a sum over the fog fluctuates, per unit of fog
        self.floor = 1.0                # the least fog a pixel is credited with, grey levels
        self._recent: deque = deque()   # (time, what that frame added), newest last
        self._excess = self._table = self._usual_np = None      # this tick's numbers, on the CPU
        self._usual_age = 0

    @property
    def ready(self) -> bool:
        return self.seen is not None and self.warming == 0

    # -- every frame ---------------------------------------------------------
    def update(self, image, ts: float) -> Motion:
        """Feed the next grayscale frame (height x width, 0..255)."""
        xp = self.xp
        frame = xp.pixels(image)
        if self.reference is None or self.reference.shape != frame.shape:
            return self._restart(frame, ts, "first")
        dt = ts - self.last_ts
        if dt > self.reset_after_s:         # the old frame is the weather by now, not motion
            return self._restart(frame, ts, "gap")
        dt = max(dt, 1e-3)
        self.last_ts = ts

        # 1) how much did each pixel change? (every 5th pixel is plenty to judge the camera as a whole)
        delta = frame - self.reference
        diff = xp.abs(delta)
        sample = diff[::5, ::5]
        if self.frames and xp.count_nonzero(sample > 5.0 * max(self.noise, MIN_NOISE)) \
                > self.max_fraction * sample.shape[0] * sample.shape[1]:
            return self._restart(frame, ts, "flood")    # the CAMERA changed (exposure, a bump), not the sky
        measured = 1.2533 * float(sample.mean())         # sigma of Gaussian noise = 1.2533 x mean |difference|
        self.noise = measured if self.noise == 0.0 else self.noise + 0.1 * (measured - self.noise)
        # No single frame may teach the reference, or add to the sums, more than
        # `cap` times the camera's noise. A one-frame flash then cannot pass for
        # an object (it would otherwise also leave an after-image in a running
        # average for a dozen frames), and a slow object is not absorbed into
        # its own background. While warming, the reference learns freely.
        cap = self.cap * max(self.noise, MIN_NOISE) if self.cap > 0 else math.inf
        if self.alpha >= 1.0:
            self.reference = frame
        elif self.warming > 0 or math.isinf(cap):
            self.reference = self.reference + self.alpha * delta
        else:
            self.reference = self.reference + self.alpha * xp.clip(delta, -cap, cap)

        # 2) the C++: a pixel counts if it changed by more than the threshold,
        #    and what counts is ADDED UP. Kept per pixel, for the last `memory_s` seconds.
        threshold = AUTO_THRESHOLD * max(self.noise, MIN_NOISE) if self.auto else self.threshold
        self.last_threshold = threshold
        changed = xp.where(diff > threshold, diff, 0.0)
        if not math.isinf(cap):
            changed = xp.clip(changed, 0.0, cap)
        if self.pool > 1:
            changed = xp.block_sum(changed, self.pool)
        if self.seen is None:
            self.seen, self.usual = changed * 0.0, changed * 0.0
        self.seen = self.seen + changed
        self.frames += 1
        if math.isinf(self.memory_s):       # the C++: never forget
            self.gain += 1.0
        else:                               # live: what was added more than `memory_s` ago is taken out again
            self._recent.append((ts, changed))
            while len(self._recent) > MIN_WINDOW and ts - self._recent[0][0] >= self.memory_s:
                self.seen = self.seen - self._recent.popleft()[1]
            self.gain = float(len(self._recent))
        rate = max(min(dt / FOG_MEMORY_S, 1.0), 1.0 / self.frames)
        self.usual = self.usual + rate * (changed - self.usual)
        self._excess = self._table = None

        if self.warming > 0:                # still learning the background and the fog
            self.warming -= 1
            return Motion(note="warming")
        u, v, weight = self._strongest()
        if len(u) == 0:
            return Motion()
        return Motion(u=xp.reals(u), v=xp.reals(v), weight=xp.reals(weight), count=len(u))

    def _restart(self, frame, ts: float, note: str) -> Motion:
        self.reference = frame
        self.shape = (int(frame.shape[0]), int(frame.shape[1]))
        self.seen = self.usual = None
        self.gain, self.frames, self.last_ts = 0.0, 0, ts
        self._recent = deque()
        self.best = 0.0
        self._excess = self._table = self._usual_np = None
        # a running average needs about 3/alpha frames to forget what was in its first frame
        self.warming = max(LEARN_FRAMES, math.ceil(3.0 / self.alpha) if self.alpha < 1.0 else 0)
        return Motion(note=note)

    # -- this tick's numbers, on the CPU ---------------------------------------
    def _prepare(self) -> None:
        """The excess of `seen` over the fog, and how much the fog fluctuates."""
        if self._excess is not None:
            return
        xp = self.xp
        self._excess = xp.numpy(self.seen - self.gain * self.usual)
        if self._usual_np is None or self.frames - self._usual_age >= 15:    # the fog map moves slowly
            self._usual_np = xp.numpy(self.usual).astype(np.float64)
            self._usual_table = _summed_area(self._usual_np)
            self._usual_3 = _tile_sums(self._usual_np, 3, every=2)
            tile = max(2, TILE // self.pool)
            self._usual_tile = _tile_sums(self._usual_np, tile) / (tile * tile)
            self._usual_age = self.frames
        # Measured on 3x3 boxes: the variance of a sum over the fog, per unit of fog.
        # (0.455 is the median of a squared Gaussian: the median ignores the few boxes with an object in them.)
        excess_3 = _tile_sums(self._excess, 3, every=2)
        # (`floor` keeps a pixel that never adds anything from counting as perfectly quiet.)
        self.floor = 0.5 * self.last_threshold
        self.spread = max(float(np.median(excess_3 * excess_3 / (self.gain * self._usual_3 + 9.0 * self.floor)))
                          / 0.455, 1e-6)

    def _strongest(self):
        """Up to `max_rays` spots, one per tile, standing more than `sigma` above the fog.

        A spot must stand out twice: as its strongest pixel, and as the 3x3 pixels
        around it. Either test alone is fooled by one kind of noise. A few
        thresholded values at ONE pixel are nothing like Gaussian (in white noise,
        a chance run of changes at a pixel looks like "6 sigma" a few times per
        frame); a 3x3 sum is close to Gaussian there. JPEG noise is the opposite:
        a whole 8x8 block flickers together, faint in each pixel but large in a
        sum. An object is both: strong where it is, and present around it.
        """
        self._prepare()
        tile = max(2, TILE // self.pool)
        excess, usual = self._excess, self._usual_np
        peak = _tiles(excess, tile).max(axis=3).max(axis=1)
        score = (peak / np.sqrt(self.spread * (self.gain * self._usual_tile + self.floor))).ravel()
        self.best = float(score.max()) if score.size else 0.0
        chosen = np.flatnonzero(score > self.sigma)
        chosen = chosen[np.argsort(-score[chosen], kind="stable")][:4 * self.max_rays]
        u, v, weight = [], [], []
        examined = 0.0
        for row, col in zip(*np.unravel_index(chosen, peak.shape)):
            patch = excess[row * tile:(row + 1) * tile, col * tile:(col + 1) * tile]
            dr, dc = np.unravel_index(int(np.argmax(patch)), patch.shape)
            r, c = row * tile + dr, col * tile + dc
            around = (slice(max(r - 1, 0), r + 2), slice(max(c - 1, 0), c + 2))
            pixel = float(excess[r, c]) / math.sqrt(self.spread * (self.gain * float(usual[r, c]) + self.floor))
            box = float(excess[around].sum()) / math.sqrt(
                self.spread * (self.gain * float(usual[around].sum()) + 9.0 * self.floor))
            examined = max(examined, min(pixel, box))
            if pixel > self.sigma and box > self.sigma:
                u.append((c + 0.5) * self.pool)
                v.append((r + 0.5) * self.pool)
                weight.append(min(pixel, box))
                if len(u) == self.max_rays:
                    break
        if len(chosen):                     # some tile stood out as a pixel: the spot's strength is its weaker test
            self.best = examined
        return np.array(u), np.array(v), np.array(weight, dtype=np.float64)

    def score(self, centres: np.ndarray, camera, cell: float, min_range: float = 0.0,
              limit: float = math.inf):
        """What this camera has piled up on each voxel.

        `centres` is (n, 3) voxel centres in scene metres. Returns four arrays:
          in_view   the voxel is in this camera's picture and within its rays' reach
          excess    how far the voxel's value stands above this camera's fog
          spread    how much that fog fluctuates over the voxel's footprint (one sigma)
          value     the value itself: what the C++ grid would hold from this camera
        """
        self._prepare()
        if self._table is None:
            self._table = _summed_area(self._excess)
        height, width = self.shape
        rows, cols = self._excess.shape
        offset = centres - camera.position
        depth = offset @ camera.forward
        distance = np.maximum(np.linalg.norm(offset, axis=1), 1e-9)
        in_view = (depth > 1.0) & (distance >= min_range) & (distance <= limit)
        depth = np.where(in_view, depth, 1.0)
        focal = camera.focal_px(width)
        u = (width / 2.0 + focal * (offset @ camera.right) / depth) / self.pool
        v = (height / 2.0 - focal * (offset @ camera.up) / depth) / self.pool
        in_view &= (u >= 0) & (u < cols) & (v >= 0) & (v < rows)
        # The footprint. Seen from the camera, a cube of side `cell` covers an area of
        # cell^2 (|dx| + |dy| + |dz|) for a unit line of sight (dx, dy, dz); in the image
        # that is a patch of the same area, taken here as a square, at least three pixels wide
        # (the same 3x3 a spot is judged on; smaller sums are too few values to trust).
        shadow = cell * cell * np.abs(offset).sum(axis=1) / distance
        side = np.sqrt(shadow) * focal / depth / np.sqrt(np.clip(depth / distance, 0.2, 1.0)) / self.pool
        half = np.maximum(side, max(3.0 / self.pool, 2.0)) / 2.0
        u0 = np.clip(np.floor(u - half + 0.5), 0, cols - 1).astype(np.int64)
        u1 = np.clip(np.maximum(np.floor(u + half + 0.5), u0 + 1), 1, cols).astype(np.int64)
        v0 = np.clip(np.floor(v - half + 0.5), 0, rows - 1).astype(np.int64)
        v1 = np.clip(np.maximum(np.floor(v + half + 0.5), v0 + 1), 1, rows).astype(np.int64)

        def box(table):
            return table[v1, u1] - table[v0, u1] - table[v1, u0] + table[v0, u0]

        excess = box(self._table)
        fog = self.gain * box(self._usual_table)
        return in_view, excess, np.sqrt(self.spread * (fog + (u1 - u0) * (v1 - v0) * self.floor)), excess + fog


def _tiles(image: np.ndarray, size: int) -> np.ndarray:
    """The image cut into size x size tiles: shape (rows, size, cols, size). Ragged edges trimmed."""
    rows, cols = image.shape[0] // size, image.shape[1] // size
    return image[:rows * size, :cols * size].reshape(rows, size, cols, size)


def _tile_sums(image: np.ndarray, size: int, every: int = 1) -> np.ndarray:
    """The sum of each size x size tile; `every` = 2 looks at every other tile only."""
    return _tiles(image, size)[::every].sum(axis=3).sum(axis=1)[:, ::every]


def _summed_area(image: np.ndarray) -> np.ndarray:
    """table[r, c] = sum of image[:r, :c]. Any box sum is then four look-ups."""
    table = np.zeros((image.shape[0] + 1, image.shape[1] + 1), dtype=np.float64)
    np.cumsum(image, axis=0, dtype=np.float64, out=table[1:, 1:])
    np.cumsum(table[1:, 1:], axis=1, out=table[1:, 1:])
    return table
