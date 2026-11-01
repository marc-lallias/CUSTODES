"""Procedural textures so you can tell where things are.

Ground  (seen from above: north up, east right)
    farmland-like patchwork, 500 m / 1 km grid, bold N-S and E-W axes through
    the scene origin with km labels, a compass (N E S W), the scene box
    footprint (dashed, scene colour) and every camera site with its id.
    Optionally an orthophoto you provide replaces the patchwork.

Sky  (equirectangular, azimuth 0..360 left->right, elevation 90 at the top)
    blue gradient, sun disk, and a celestial-style grid: elevation circles
    every 10 deg, azimuth lines every 10 deg, compass words at the horizon and
    elevation labels.  The sky sphere is centred on EACH camera and aligned
    with that camera's own local level, so the grid is the exact azimuth /
    elevation seen from that camera: a camera set to az 222 / el 35 has the
    grid point 222 / 35 exactly in the middle of its image.
"""
from __future__ import annotations

import logging
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger("skysim.textures")

SKY_EL_MIN = -30.0   # elevation range covered by the sky texture
SKY_EL_MAX = 90.0

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
]


def font(size: int):
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


# --------------------------------------------------------------------------- #
# ground
# --------------------------------------------------------------------------- #
FIELD_COLORS = [(196, 184, 122), (168, 172, 96), (126, 150, 78), (104, 132, 70),
                (150, 128, 92), (182, 170, 110), (140, 160, 90), (120, 112, 80),
                (210, 196, 140), (92, 118, 64)]


def _fields(size: int, half: float, rng) -> np.ndarray:
    from scipy.spatial import cKDTree

    low = max(256, size // 4)
    n_seeds = int((2 * half / 380.0) ** 2)
    seeds = rng.uniform(0, low, size=(n_seeds, 2))
    yy, xx = np.mgrid[0:low, 0:low]
    # anisotropic distance -> elongated fields like real farmland
    stretch = np.array([1.0, 1.6])
    tree = cKDTree(seeds * stretch)
    _, idx = tree.query(np.stack([xx.ravel(), yy.ravel()], axis=1) * stretch, workers=-1)
    palette = np.array(FIELD_COLORS, dtype=np.float32)
    cell_col = palette[rng.integers(len(palette), size=n_seeds)]
    cell_col *= rng.uniform(0.92, 1.06, size=(n_seeds, 1))
    img = cell_col[idx].reshape(low, low, 3)
    img = img * 0.7 + img.reshape(-1, 3).mean(axis=0) * 0.3     # calmer patchwork
    img = cv2.resize(img, (size, size), interpolation=cv2.INTER_NEAREST)
    noise = rng.normal(0, 4.0, size=(size // 2, size // 2, 1)).astype(np.float32)
    img += cv2.resize(noise, (size, size), interpolation=cv2.INTER_LINEAR)[..., None]
    return np.clip(img, 0, 255).astype(np.uint8)


def _orthophoto(size, half, frame, ground_h, path, bounds) -> np.ndarray | None:
    """Warp a lat/lon-referenced image (bounds = [south, west, north, east]) onto the texture."""
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        log.warning("cannot read ground_image %s", path)
        return None
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    s, w, n, e = (float(v) for v in bounds)
    g = 257
    xs = np.linspace(-half, half, g)
    ys = np.linspace(half, -half, g)          # row 0 = north
    X, Y = np.meshgrid(xs, ys)
    Z = frame.surface_z(X, Y, ground_h)
    lat, lon, _ = frame.enu_to_geodetic(np.stack([X, Y, Z], axis=-1))
    map_x = ((lon - w) / (e - w) * img.shape[1]).astype(np.float32)
    map_y = ((n - lat) / (n - s) * img.shape[0]).astype(np.float32)
    map_x = cv2.resize(map_x, (size, size), interpolation=cv2.INTER_LINEAR)
    map_y = cv2.resize(map_y, (size, size), interpolation=cv2.INTER_LINEAR)
    out = cv2.remap(img, map_x - 0.5, map_y - 0.5, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                    borderValue=(0, 0, 0))
    inside = cv2.remap(np.full(img.shape[:2], 255, np.uint8), map_x - 0.5, map_y - 0.5,
                       cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return out, inside > 0


def ground_texture(scene, cfg: dict, rng):
    """Returns (plain RGB image, same with the camera sites, half_size_m).
    Row 0 = north edge, column 0 = west edge.  The cameras get the plain one:
    a camera 2 m above its own site marker would see nothing else."""
    w = cfg["world"]
    size = int(w["ground_texture_px"])
    half = float(w["ground_half_size_m"])
    mpp = 2 * half / size  # metres per pixel
    base = _fields(size, half, rng)
    if w.get("ground_image") and w.get("ground_image_bounds"):
        res = _orthophoto(size, half, scene.frame, float(w["ground_altitude_m"]),
                          w["ground_image"], w["ground_image_bounds"])
        if res is not None:
            photo, inside = res
            base[inside] = photo[inside]

    def px(x, y):  # scene ENU metres -> texture pixel
        return (x + half) / mpp, (half - y) / mpp

    over = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    lw = max(1, int(round(size / 4096)))

    # grid: 500 m thin, 1 km stronger
    step = 500.0
    k_max = int(half // step)
    for k in range(-k_max, k_max + 1):
        v = k * step
        major = (k % 2 == 0)
        col = (255, 255, 255, 110 if major else 55)
        width = (2 if major else 1) * lw
        x0, _ = px(v, 0)
        d.line([(x0, 0), (x0, size)], fill=col, width=width)
        _, y0 = px(0, v)
        d.line([(0, y0), (size, y0)], fill=col, width=width)

    # axes through the origin
    ox, oy = px(0, 0)
    d.line([(ox, 0), (ox, size)], fill=(255, 255, 255, 210), width=4 * lw)
    d.line([(0, oy), (size, oy)], fill=(255, 255, 255, 210), width=4 * lw)

    # km labels along the axes
    f_lab = font(max(14, int(170 / mpp)))
    for k in range(-int(half // 1000), int(half // 1000) + 1):
        if k == 0:
            continue
        x, y = px(k * 1000.0, 0)
        d.text((x + 6 * lw, y + 6 * lw), f"{abs(k)} km {'E' if k > 0 else 'W'}",
               font=f_lab, fill=(255, 255, 255, 235), stroke_width=2, stroke_fill=(40, 40, 30, 200))
        x, y = px(0, k * 1000.0)
        d.text((x + 6 * lw, y + 6 * lw), f"{abs(k)} km {'N' if k > 0 else 'S'}",
               font=f_lab, fill=(255, 255, 255, 235), stroke_width=2, stroke_fill=(40, 40, 30, 200))

    # compass letters + north arrow at the origin
    f_big = font(max(24, int(420 / mpp)))
    for letter, (dx, dy) in {"N": (0, 1), "E": (1, 0), "S": (0, -1), "W": (-1, 0)}.items():
        x, y = px(dx * 700.0, dy * 700.0)
        d.text((x, y), letter, font=f_big, anchor="mm",
               fill=(255, 255, 255, 250) if letter != "N" else (230, 57, 70, 255),
               stroke_width=3, stroke_fill=(30, 30, 30, 220))
    ax, ay = px(0, 0)
    tip = px(0, 480.0)
    left = px(-120.0, 60.0)
    right = px(120.0, 60.0)
    d.polygon([tip, left, (ax, ay), right], fill=(230, 57, 70, 240), outline=(255, 255, 255, 255))

    # scene box footprint (dashed, scene colour)
    lo, hi = scene.roi_bounds()
    col = hex_rgb(scene.colour) + (235,)
    corners = [px(lo[0], lo[1]), px(hi[0], lo[1]), px(hi[0], hi[1]), px(lo[0], hi[1])]
    dash = 150.0 / mpp
    for a, b in zip(corners, corners[1:] + corners[:1]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(L / dash))
        for i in range(0, n, 2):
            t0, t1 = i / n, min(1.0, (i + 1) / n)
            d.line([(a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0),
                    (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)], fill=col, width=4 * lw)

    img = Image.fromarray(base, "RGB").convert("RGBA")
    img.alpha_composite(over)
    plain = np.asarray(img.convert("RGB"))
    over = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)

    # camera sites (nominal GPS position) with a pointing arrow
    f_cam = font(max(16, int(260 / mpp)))
    for c in scene.cameras:
        x, y = px(*c.nominal_position[:2])
        r = 40.0 / mpp
        ccol = hex_rgb(c.color)
        d.ellipse([x - r, y - r, x + r, y + r], outline=ccol + (255,), width=3 * lw)
        d.ellipse([x - r / 3, y - r / 3, x + r / 3, y + r / 3], fill=(255, 255, 255, 255))
        az = math.radians(c.azimuth)
        L = 320.0 / mpp
        d.line([(x, y), (x + L * math.sin(az), y - L * math.cos(az))], fill=ccol + (255,), width=5 * lw)
        d.text((x + 1.6 * r, y - 1.6 * r), c.camera_id, font=f_cam, anchor="lb",
               fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(20, 20, 20, 230))

    img.alpha_composite(over)
    return plain, np.asarray(img.convert("RGB")), half


# --------------------------------------------------------------------------- #
# sky
# --------------------------------------------------------------------------- #
def _stretched_text(canvas: Image.Image, text: str, fnt, center_xy, stretch: float,
                    fill=(255, 255, 255, 235)):
    """Draw text centred at center_xy, pre-stretched horizontally by `stretch`
    so it looks undistorted once wrapped on the sphere (1 / cos(elevation))."""
    x0, y0, x1, y1 = fnt.getbbox(text, stroke_width=2)
    tw, th = x1 - x0 + 4, y1 - y0 + 4
    tile = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(tile).text((2 - x0, 2 - y0), text, font=fnt, fill=fill,
                              stroke_width=2, stroke_fill=(20, 40, 70, 160))
    if abs(stretch - 1.0) > 0.02:
        tile = tile.resize((max(1, int(round(tw * stretch))), th), Image.LANCZOS)
    cx, cy = center_xy
    W = canvas.width
    for shift in (0, -W, W):  # wrap around the 0/360 seam
        pos = (int(round(cx - tile.width / 2 + shift)), int(round(cy - tile.height / 2)))
        if -tile.width < pos[0] < W:
            canvas.alpha_composite(tile, dest=(max(0, pos[0]), pos[1]),
                                   source=(max(0, -pos[0]), 0))


def sky_texture(cfg: dict) -> np.ndarray:
    w = cfg["world"]
    ppd = float(w["sky_px_per_deg"])
    W = int(round(360 * ppd))
    H = int(round((SKY_EL_MAX - SKY_EL_MIN) * ppd))

    el = SKY_EL_MAX - (np.arange(H) + 0.5) / ppd          # elevation of each row (deg)
    az = (np.arange(W) + 0.5) / ppd                        # azimuth of each column (deg)

    zen = np.array([63, 118, 196], np.float32)
    hor = np.array([214, 228, 240], np.float32)
    haze_top = np.array([150, 156, 140], np.float32)
    haze_bot = np.array([110, 116, 98], np.float32)
    col = np.empty((H, 3), np.float32)
    up = el >= 0
    t = (np.clip(el[up], 0, 90) / 90.0) ** 0.55
    col[up] = hor * (1 - t[:, None]) + zen * t[:, None]
    t2 = np.clip(-el[~up] / 30.0, 0, 1)
    col[~up] = haze_top * (1 - t2[:, None]) + haze_bot * t2[:, None]
    img = np.repeat(col[:, None, :], W, axis=1)

    # sun: disk + glow (angular distance computed on the sphere)
    saz, sel = math.radians(float(w["sun_azimuth_deg"])), math.radians(float(w["sun_elevation_deg"]))
    s_vec = np.array([math.cos(sel) * math.sin(saz), math.cos(sel) * math.cos(saz), math.sin(sel)])
    AZ, EL = np.meshgrid(np.radians(az), np.radians(el))
    dots = (np.cos(EL) * np.sin(AZ) * s_vec[0] + np.cos(EL) * np.cos(AZ) * s_vec[1] + np.sin(EL) * s_vec[2])
    ang = np.degrees(np.arccos(np.clip(dots, -1, 1)))
    glow = np.exp(-(ang / 7.0) ** 2) * 0.55 + np.exp(-(ang / 25.0) ** 2) * 0.12
    sun_col = np.array([255, 250, 232], np.float32)
    img = img * (1 - glow[..., None]) + sun_col * glow[..., None]
    disk = np.clip((0.75 - ang) / 0.08, 0, 1)             # 1.5 deg disk, soft edge
    img = img * (1 - disk[..., None]) + sun_col * disk[..., None]
    img[EL < 0] = np.repeat(col[:, None, :], W, axis=1)[EL < 0]  # no sun below the horizon
    del AZ, EL, dots, ang, glow, disk

    canvas = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    if w.get("sky_grid", True):
        over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(over)

        def y_of(e):
            return (SKY_EL_MAX - e) * ppd

        # elevation circles
        for e in range(-20, 90, 10):
            width = 3 if e == 0 else 2
            alpha = 200 if e == 0 else 110
            d.line([(0, y_of(e)), (W, y_of(e))], fill=(255, 255, 255, alpha), width=width)
        # azimuth lines, stop short of the zenith where they converge
        for a in range(0, 360, 10):
            x = a * ppd
            cardinal = a % 90 == 0
            major = a % 30 == 0
            top = 80 if major else 60
            alpha = 170 if cardinal else (120 if major else 70)
            width = 3 if cardinal else 2
            d.line([(x, y_of(top)), (x, y_of(-10))], fill=(255, 255, 255, alpha), width=width)
            if a == 0:   # the 0/360 seam: draw the north line on both edges
                d.line([(W, y_of(top)), (W, y_of(-10))], fill=(255, 255, 255, alpha), width=width)
        canvas.alpha_composite(over)

        f_small = font(max(10, int(1.25 * ppd)))
        f_card = font(max(14, int(2.4 * ppd)))
        f_el = font(max(10, int(1.1 * ppd)))
        names = {0: "N", 45: "NE", 90: "E", 135: "SE", 180: "S", 225: "SW", 270: "W", 315: "NW"}
        for a in range(0, 360, 10):
            e = 1.6
            _stretched_text(canvas, f"{a}\u00b0", f_small, (a * ppd, y_of(e)), 1 / math.cos(math.radians(e)))
        for a, name in names.items():
            e = 5.5
            _stretched_text(canvas, name, f_card, (a * ppd, y_of(e)), 1 / math.cos(math.radians(e)),
                            fill=(255, 255, 255, 250) if name != "N" else (255, 90, 100, 255))
        for a in range(0, 360, 30):
            for e in range(10, 90, 10):
                if e >= 80:
                    continue
                stretch = 1 / math.cos(math.radians(e))
                _stretched_text(canvas, f"{e}\u00b0", f_el,
                                ((a + 1.9 * stretch) * ppd, y_of(e + 0.9)), stretch,
                                fill=(255, 255, 255, 200))
        # azimuth reminders higher up so a camera looking at 40 deg still sees them
        for a in range(0, 360, 30):
            for e in (25, 45, 65):
                stretch = 1 / math.cos(math.radians(e))
                _stretched_text(canvas, f"az {a}\u00b0", f_el, ((a + 3.8 * stretch) * ppd, y_of(e - 5)),
                                stretch, fill=(255, 255, 255, 170))
    return np.asarray(canvas.convert("RGB"))
