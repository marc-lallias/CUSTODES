"""North must end up at the top of a top-down render.

VTK's texture coordinate origin is the bottom left, while the tile mosaic's
first row is the northern edge. Get that wrong and the geometry is right while
the map underneath is mirrored, which is the kind of thing nobody notices until
a camera appears on the wrong side of a river.

Ported to the renderer that goes through vendor/map_manager.Basemap.
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # services/camera-hub

from geo import CameraConfig  # noqa: E402
from mapview import MapRenderer  # noqa: E402


class FakeCam:
    def __init__(self, cfg):
        self.config = cfg
        self.camera_id = cfg.camera_id


def main() -> int:
    cache = Path("/tmp/orient_cache")
    if cache.exists():
        import shutil

        shutil.rmtree(cache)
    renderer = MapRenderer(cache, offline=True)

    # probe raster: top half red (north), bottom half blue (south)
    probe = np.zeros((256, 256, 3), dtype=np.uint8)
    probe[:128] = (220, 30, 30)
    probe[128:] = (30, 30, 220)
    probe_path = cache / "probe.png"
    probe_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(probe).save(probe_path)

    # feed that raster to the renderer instead of any tile fetch
    renderer._prepare_raster = lambda bbox, pixels: (probe_path, 14, 4)

    cfg = CameraConfig.from_dict(
        "probe_cam",
        {
            "center": [0.0, 0.0, 500.0],
            "size": 1000.0,
            "coords": {"mode": "gps", "origin": [47.9, 1.9, 0.0]},
        },
    )
    png = renderer.render([FakeCam(cfg)], width=600, height=600, view="top", ttl=0)
    img = np.asarray(Image.open(__import__("io").BytesIO(png)).convert("RGB"))

    # sample well inside the plane, away from the annotation box and the edges
    h, w = img.shape[:2]
    north_band = img[int(h * 0.30) : int(h * 0.40), int(w * 0.42) : int(w * 0.58)]
    south_band = img[int(h * 0.60) : int(h * 0.70), int(w * 0.42) : int(w * 0.58)]

    north_red = float(north_band[..., 0].mean() - north_band[..., 2].mean())
    south_blue = float(south_band[..., 2].mean() - south_band[..., 0].mean())

    print(f"north band  R-B = {north_red:+.1f}   (want strongly positive)")
    print(f"south band  B-R = {south_blue:+.1f}   (want strongly positive)")
    print(f"backend={renderer.last_backend} err={renderer.last_error}")

    ok = north_red > 40 and south_blue > 40
    if ok:
        print("\nPASS  north is at the top, the basemap is not mirrored")
        return 0
    print("\nFAIL  the basemap is flipped: north is not at the top")
    Image.fromarray(img).save("/tmp/orient_result.png")
    print("      wrote /tmp/orient_result.png")
    return 1


if __name__ == "__main__":
    sys.exit(main())
