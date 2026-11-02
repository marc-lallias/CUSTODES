"""Exercise the OSM tile path against a local tile server, and hammer the
renderer from several threads at once to prove VTK survives it.

Ported to the renderer that goes through vendor/map_manager.Basemap.
"""
import io
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image, ImageDraw

PORT = 8899
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["OSM_TILE_URL"] = f"http://127.0.0.1:{PORT}/{{z}}/{{x}}/{{y}}.png"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # services/camera-hub

served = {"count": 0, "agents": set(), "paths": []}
lock = threading.Lock()
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


class TileHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            served["count"] += 1
            served["agents"].add(self.headers.get("User-Agent", ""))
            served["paths"].append(self.path)
        img = Image.new("RGB", (256, 256), (40 + (len(self.path) * 17) % 180, 90, 140))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, 255, 255], outline=(255, 255, 255), width=2)
        d.text((12, 118), self.path, fill=(255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        body = buf.getvalue()
        time.sleep(0.03)
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), TileHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    from geo import CameraConfig
    from mapview import MapRenderer

    class FakeCam:
        def __init__(self, cfg):
            self.config = cfg
            self.camera_id = cfg.camera_id

    cams = [
        FakeCam(CameraConfig.from_dict(f"cam_{i}", {
            "center": [0.0, 0.0, 1500.0],
            "size": 3000.0,
            "coords": {"mode": "gps", "origin": [47.9 + 0.004 * i, 1.9 + 0.005 * i, 100.0]},
        }))
        for i in range(3)
    ]

    cache = Path("/tmp/tiles_test_cache")
    if cache.exists():
        shutil.rmtree(cache)

    print("--- fetch and stitch ---")
    r = MapRenderer(cache)
    png = r.render(cams, width=800, height=560, view="3d", ttl=0)
    check("render produced a PNG", len(png) > 5000, f"{len(png)} bytes")
    check("backend is pyvista", r.last_backend == "pyvista", f"{r.last_backend} err={r.last_error}")
    check("tiles were fetched", served["count"] > 0, f"{served['count']} tiles")
    check("no tile errors", r.tiles.last_error is None, str(r.tiles.last_error))
    agent = next(iter(served["agents"]), "")
    check("identifies itself to the tile server", "camera-hub" in agent, agent[:48])

    print("\n--- cache ---")
    before = served["count"]
    r2 = MapRenderer(cache)
    png2 = r2.render(cams, width=800, height=560, view="top", ttl=0)
    check("second render succeeded", len(png2) > 5000, f"{len(png2)} bytes")
    check("cache served it with no network hits", served["count"] == before,
          f"{served['count'] - before} extra requests")

    print("\n--- concurrency: 8 renders from 8 threads ---")
    r3 = MapRenderer(cache)
    errors = []

    def one(i):
        try:
            return r3.render(cams, width=520, height=360, view="top" if i % 2 else "3d", ttl=0)
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            return b""

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=8) as pool:
        outs = list(pool.map(one, range(8)))
    check("no thread raised", not errors, "; ".join(errors[:2]))
    check("all 8 produced an image", all(len(o) > 3000 for o in outs),
          f"sizes {[len(o) for o in outs]}")
    valid = 0
    for o in outs:
        try:
            Image.open(io.BytesIO(o)).convert("RGB").load()
            valid += 1
        except Exception:
            pass
    check("all 8 decode as valid PNGs", valid == 8, f"{valid}/8 in {time.time() - t0:.1f}s")

    print("\n--- offline mode ---")
    empty = Path("/tmp/tiles_offline_cache")
    if empty.exists():
        shutil.rmtree(empty)
    before = served["count"]
    r4 = MapRenderer(empty, offline=True)
    png4 = r4.render(cams, width=600, height=420, view="3d", ttl=0)
    check("offline still renders", len(png4) > 3000, f"{len(png4)} bytes")
    check("offline made no requests", served["count"] == before,
          f"{served['count'] - before} requests")

    server.shutdown()
    print(f"\n==== {sum(results)}/{len(results)} passed ====")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
