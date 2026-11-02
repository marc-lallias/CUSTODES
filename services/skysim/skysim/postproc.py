"""Image post-processing, done in worker threads (OpenCV releases the GIL).

Order of operations for every camera frame, as a real sensor would do it:

  1. rendered frame (VTK, no anti-aliasing)
  2. sub-pixel objects: objects too small to be rendered as a mesh are drawn
     as a pixel-integrated Gaussian whose total coverage equals the object's
     projected area in pixels, centred on the exact projected position
     (erf integration, so a centre at u = 612.37 really lands at 612.37)
  3. lens blur (Gaussian PSF, `image.blur_sigma_px`)
  4. brightness flicker (global gain, `image.brightness_flicker`)
  5. sensor noise (Gaussian, `image.noise_sigma`) + salt & pepper
  6. encode (jpeg / png / raw BGR) exactly like pi_camera_node
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass

import cv2
import numpy as np

_SQRT2 = math.sqrt(2.0)

try:  # scipy's vectorised erf; math.erf fallback
    from scipy.special import erf as _erf
except Exception:  # pragma: no cover
    _erf = np.vectorize(math.erf)


@dataclass
class Splat:
    oid: str
    u: float                 # exact projected centre, pixel-edge convention
    v: float
    depth: float             # metres along the optical axis
    diameter_px: float
    area_px: float           # projected silhouette area in pixels^2
    bgr: tuple               # colour 0..255
    x0: int = 0              # z-buffer visibility window (image coords, top-left)
    y0: int = 0
    visible: np.ndarray | None = None   # float 0..1 per pixel of the window


def splat_radius(diameter_px: float) -> int:
    sigma = max(0.35, diameter_px / 4.0)
    return int(math.ceil(3.5 * sigma + 1.5))


def draw_splat(img: np.ndarray, s: Splat) -> None:
    """Blend a pixel-integrated Gaussian of total coverage `area_px` into img (in place)."""
    H, W = img.shape[:2]
    sigma = max(0.35, s.diameter_px / 4.0)   # a disk of radius r has 1-D variance r^2 / 4
    R = splat_radius(s.diameter_px)
    cx, cy = int(math.floor(s.u)), int(math.floor(s.v))
    x0, x1 = max(0, cx - R), min(W, cx + R + 1)
    y0, y1 = max(0, cy - R), min(H, cy + R + 1)
    if x0 >= x1 or y0 >= y1:
        return
    xs = np.arange(x0, x1 + 1, dtype=np.float64)
    ys = np.arange(y0, y1 + 1, dtype=np.float64)
    gx = np.diff(0.5 * _erf((xs - s.u) / (_SQRT2 * sigma)))
    gy = np.diff(0.5 * _erf((ys - s.v) / (_SQRT2 * sigma)))
    cov = np.clip(s.area_px * np.outer(gy, gx), 0.0, 1.0)
    if s.visible is not None:
        vis = np.ones_like(cov)
        vy0, vx0 = y0 - s.y0, x0 - s.x0
        vh, vw = s.visible.shape
        ya, yb = max(0, vy0), min(vh, vy0 + cov.shape[0])
        xa, xb = max(0, vx0), min(vw, vx0 + cov.shape[1])
        if ya < yb and xa < xb:
            vis[ya - vy0:yb - vy0, xa - vx0:xb - vx0] = s.visible[ya:yb, xa:xb]
        cov *= vis
    if not np.any(cov > 1e-4):
        return
    patch = img[y0:y1, x0:x1].astype(np.float32)
    col = np.asarray(s.bgr, dtype=np.float32)
    c = cov[..., None].astype(np.float32)
    patch = patch * (1.0 - c) + col * c
    img[y0:y1, x0:x1] = np.clip(patch + 0.5, 0, 255).astype(np.uint8)


class NoiseBank:
    """Pre-computed Gaussian noise, re-used at a random offset each frame.

    Stored as two uint8 planes (positive part, negative part) so that adding
    it is two saturating OpenCV ops (~1 ms for 1280x720 instead of ~15 ms).
    """

    PAD = 48

    def __init__(self, width: int, height: int, sigma: float, seed: int, n: int = 4):
        self.key = (width, height, round(float(sigma), 4))
        self.width, self.height = width, height
        rng = np.random.default_rng(seed)
        self.pos, self.neg = [], []
        for _ in range(n):
            z = np.rint(rng.normal(0.0, sigma, size=(height + self.PAD, width + self.PAD, 3)))
            self.pos.append(np.clip(z, 0, 255).astype(np.uint8))
            self.neg.append(np.clip(-z, 0, 255).astype(np.uint8))

    def apply(self, img: np.ndarray, rng) -> np.ndarray:
        k = int(rng.integers(len(self.pos)))
        dy, dx = (int(v) for v in rng.integers(0, self.PAD, size=2))
        H, W = self.height, self.width
        out = cv2.add(img, self.pos[k][dy:dy + H, dx:dx + W])
        cv2.subtract(out, self.neg[k][dy:dy + H, dx:dx + W], dst=out)
        return out


class NoiseBanks:
    def __init__(self, seed: int):
        self._banks: dict = {}
        self._lock = threading.Lock()
        self._seed = seed

    def get(self, width: int, height: int, sigma: float) -> NoiseBank:
        key = (width, height, round(float(sigma), 4))
        with self._lock:
            bank = self._banks.get(key)
            if bank is None:
                bank = NoiseBank(width, height, sigma, self._seed + len(self._banks))
                self._banks[key] = bank
            return bank


def apply_sensor(img: np.ndarray, image_cfg: dict, banks: NoiseBanks, rng) -> np.ndarray:
    """Blur, flicker, noise.  img: BGR uint8, returns a new array."""
    blur = float(image_cfg.get("blur_sigma_px") or 0.0)
    if blur > 0.05:
        img = cv2.GaussianBlur(img, (0, 0), blur)
    flicker = float(image_cfg.get("brightness_flicker") or 0.0)
    if flicker > 0:
        gain = max(0.0, 1.0 + flicker * float(rng.normal()))
        img = cv2.convertScaleAbs(img, alpha=gain)
    sigma = float(image_cfg.get("noise_sigma") or 0.0)
    if sigma > 0.05:
        img = banks.get(img.shape[1], img.shape[0], sigma).apply(img, rng)
    sp = float(image_cfg.get("salt_pepper") or 0.0)
    if sp > 0:
        H, W = img.shape[:2]
        n = int(rng.binomial(H * W, min(sp, 0.5)))
        if n:
            ys = rng.integers(0, H, n)
            xs = rng.integers(0, W, n)
            vals = np.where(rng.uniform(size=n) < 0.5, 0, 255).astype(np.uint8)
            img[ys, xs] = vals[:, None]
    return img


def encode(img: np.ndarray, fmt: str, quality: int) -> bytes | None:
    """Same encoders and options as pi_camera_node.py."""
    if fmt == "raw":
        return img.tobytes()
    if fmt == "png":
        ok, buf = cv2.imencode(".png", img)
    else:
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    return bytes(buf) if ok else None


def jpeg(img: np.ndarray, quality: int = 80) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    return bytes(buf) if ok else b""


def hex_bgr(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return b, g, r


def make_preview(img: np.ndarray, width: int, truth: list[dict] | None, quality: int = 72) -> bytes:
    """Downscaled frame for the web viewer, with optional truth rings.

    truth: [{"id", "u", "v", "color", "in_image", "occluded"}] in full-res pixels.
    """
    H, W = img.shape[:2]
    scale = width / float(W)
    if scale < 1.0:
        small = cv2.resize(img, (width, int(round(H * scale))), interpolation=cv2.INTER_AREA)
    else:
        small, scale = img.copy(), 1.0
    if truth:
        for o in truth:
            if not o.get("in_image"):
                continue
            x, y = o["u"] * scale, o["v"] * scale
            col = hex_bgr(o["color"])
            r = max(7.0, 0.5 * o.get("diameter_px", 0.0) * scale + 5.0)
            p = (int(round(x * 16)), int(round(y * 16)))
            thick = 1 if o.get("occluded") else 2
            cv2.circle(small, p, int(round(r * 16)), (20, 20, 20), thick + 2, cv2.LINE_AA, shift=4)
            cv2.circle(small, p, int(round(r * 16)), col, thick, cv2.LINE_AA, shift=4)
            label = o["id"] + (" hidden" if o.get("occluded") else "")
            org = (int(x + r + 3), int(y - r + 2))
            cv2.putText(small, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.42, (20, 20, 20), 3, cv2.LINE_AA)
            cv2.putText(small, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.42, col, 1, cv2.LINE_AA)
    return jpeg(small, quality)
