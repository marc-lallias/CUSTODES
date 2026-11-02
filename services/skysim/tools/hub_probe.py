#!/usr/bin/env python3
"""Talk to camera nodes exactly like the hub: check the protocol, save frames.

    python tools/hub_probe.py --scene scenes/scene-1.json --seconds 6 --out output/probe
    python tools/hub_probe.py --url ws://127.0.0.1:6002 --seconds 3

For every camera: hello handshake, 5 x time_sync (clock offset, round trip),
get_config, then frames for N seconds (header checks, decode, fps, latency).
Saves each camera's last frame (+ header) and a 2x2 contact sheet.  With
--truth <truth.jsonl> (truth.log_file of the simulator) it also saves zoomed
crops around every object with a cross at its ground-truth pixel position.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import struct
import time
from pathlib import Path

import cv2
import numpy as np
from websockets.asyncio.client import connect

LEN = struct.Struct(">I")
HEADER_KEYS = ("camera_id", "seq", "ts", "ts_source", "width", "height", "channels", "format", "extra",
               "payload_bytes", "frame_bytes")


async def probe(url: str, seconds: float, fps: float, quality: int) -> dict:
    res = {"url": url, "frames": [], "problems": []}
    async with connect(url, max_size=2 ** 23, open_timeout=10) as ws:
        hello = json.loads(await ws.recv())
        res["hello"] = hello
        if hello.get("op") != "hello" or hello.get("role") != "camera_node":
            res["problems"].append(f"unexpected first message {hello.get('op')}")
        await ws.send(json.dumps({"op": "hello", "role": "hub", "fps": fps, "quality": quality}))
        offsets, rtts = [], []
        pending_bin = []
        got_hello2 = got_cfg = False
        for _ in range(5):
            t1 = time.time()
            await ws.send(json.dumps({"op": "time_sync", "t1": t1}))
            while True:
                m = await ws.recv()
                if isinstance(m, bytes):
                    pending_bin.append((time.time(), m))
                    continue
                d = json.loads(m)
                if d.get("op") == "hello":
                    got_hello2 = True
                    continue
                if d.get("op") == "time_sync_reply":
                    t4 = time.time()
                    offsets.append(((d["t2"] - d["t1"]) + (d["t3"] - t4)) / 2)
                    rtts.append((t4 - d["t1"]) - (d["t3"] - d["t2"]))
                    break
        await ws.send(json.dumps({"op": "get_config"}))
        await ws.send(json.dumps({"op": "ping", "t": time.time()}))
        end = time.time() + seconds
        while time.time() < end:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=max(0.05, end - time.time()))
            except asyncio.TimeoutError:
                break
            if isinstance(m, bytes):
                pending_bin.append((time.time(), m))
                continue
            d = json.loads(m)
            if d.get("op") == "config":
                res["config"] = {k: v for k, v in d.items() if k != "op"}
                got_cfg = True
            elif d.get("op") == "pong":
                res["pong"] = d
            elif d.get("op") == "hello":
                got_hello2 = True
        if not got_hello2:
            res["problems"].append("no hello reply")
        if not got_cfg:
            res["problems"].append("no config reply")
    offset = statistics.median(offsets) if offsets else 0.0
    res["clock_offset_s"], res["rtt_ms"] = offset, 1000 * statistics.median(rtts) if rtts else None
    for t_recv, m in pending_bin:
        n = LEN.unpack(m[:4])[0]
        h = json.loads(m[4:4 + n])
        payload = m[4 + n:]
        missing = [k for k in HEADER_KEYS if k not in h]
        if missing:
            res["problems"].append(f"header missing {missing}")
        if h.get("payload_bytes") != len(payload):
            res["problems"].append("payload_bytes mismatch")
        res["frames"].append({"header": h, "payload": payload, "latency_ms": 1000 * (t_recv - (h["ts"] - offset))})
    return res


def decode(h: dict, payload: bytes) -> np.ndarray:
    if h["format"] == "raw":
        return np.frombuffer(payload, np.uint8).reshape(h["height"], h["width"], h["channels"])
    return cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)


def load_truth(path: Path) -> dict:
    out = {}
    if path and path.exists():
        for line in path.read_text().splitlines():
            try:
                r = json.loads(line)
                out[(r["camera_id"], r["seq"])] = r
            except (json.JSONDecodeError, KeyError):
                pass
    return out


def label(img, text, org, scale=0.8, color=(255, 255, 255)):
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (25, 25, 25), 4, cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


def zoom_strip(img, truth_rec, cam, scale=10, half=12):
    tiles = []
    for o in truth_rec.get("objects", []):
        if not o.get("in_image"):
            continue
        u, v = o["u"], o["v"]
        x0, y0 = int(np.floor(u)) - half, int(np.floor(v)) - half
        pad = cv2.copyMakeBorder(img, 64, 64, 64, 64, cv2.BORDER_CONSTANT, value=(0, 0, 0))
        crop = pad[y0 + 64:y0 + 64 + 2 * half, x0 + 64:x0 + 64 + 2 * half]
        big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        cx, cy = (u - x0) * scale, (v - y0) * scale
        p = (int(round(cx * 16)), int(round(cy * 16)))
        cv2.line(big, (p[0] - 30 * 16, p[1]), (p[0] - 8 * 16, p[1]), (0, 0, 255), 1, cv2.LINE_AA, shift=4)
        cv2.line(big, (p[0] + 8 * 16, p[1]), (p[0] + 30 * 16, p[1]), (0, 0, 255), 1, cv2.LINE_AA, shift=4)
        cv2.line(big, (p[0], p[1] - 30 * 16), (p[0], p[1] - 8 * 16), (0, 0, 255), 1, cv2.LINE_AA, shift=4)
        cv2.line(big, (p[0], p[1] + 8 * 16), (p[0], p[1] + 30 * 16), (0, 0, 255), 1, cv2.LINE_AA, shift=4)
        label(big, f"{cam} {o['id']}", (6, 22), 0.55)
        label(big, f"u {u:.2f} v {v:.2f}", (6, 2 * half * scale - 26), 0.5)
        label(big, f"{o['diameter_px']:.2f} px, {o['depth']:.0f} m" + (" hidden" if o.get("occluded") else ""),
              (6, 2 * half * scale - 8), 0.5)
        tiles.append(big)
    return tiles


def main():
    ap = argparse.ArgumentParser(description="hub-like probe for camera nodes")
    ap.add_argument("--scene", help="scene JSON: probe every camera url in it")
    ap.add_argument("--url", action="append", default=[], help="ws://host:port (repeatable)")
    ap.add_argument("--host", default=None, help="replace the host of the scene urls")
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--fps", type=float, default=10.0, help="fps the probe asks for in its hello")
    ap.add_argument("--quality", type=int, default=80)
    ap.add_argument("--out", default="output/probe")
    ap.add_argument("--truth", default=None, help="truth JSONL written by the simulator")
    args = ap.parse_args()
    urls = list(args.url)
    if args.scene:
        sc = json.loads(Path(args.scene).read_text())
        for c in sorted((sc.get("cameras") or {}).values(), key=lambda c: c.get("camera_id", "")):
            if c.get("enabled", True) and c.get("url"):
                u = c["url"]
                if args.host:
                    u = f"ws://{args.host}:{u.rsplit(':', 1)[1]}"
                urls.append(u)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    async def run_all():
        return await asyncio.gather(*(probe(u, args.seconds, args.fps, args.quality) for u in urls),
                                    return_exceptions=True)

    results = asyncio.run(run_all())
    truth = load_truth(Path(args.truth)) if args.truth else {}
    sheet_tiles, zooms = [], []
    for url, res in zip(urls, results):
        if isinstance(res, Exception):
            print(f"{url}: FAILED {res!r}")
            continue
        hello, fr = res["hello"], res["frames"]
        cid = hello.get("camera_id")
        cfg = res.get("config", {})
        if fr:
            ts = [f["header"]["ts"] for f in fr]
            per = [b - a for a, b in zip(ts, ts[1:])]
            fps_meas = 1.0 / statistics.median(per) if per else float("nan")
            lat = statistics.median(f["latency_ms"] for f in fr)
            seqs = [f["header"]["seq"] for f in fr]
            gaps = sum(1 for a, b in zip(seqs, seqs[1:]) if b != a + 1)
            size = statistics.median(len(f["payload"]) for f in fr) / 1024
        else:
            fps_meas = lat = size = float("nan")
            gaps = 0
        print(f"{cid:5} {url:22} {len(fr):3d} frames  {fps_meas:5.2f} fps  latency {lat:6.1f} ms  "
              f"{size:6.1f} KiB  seq gaps {gaps}  clock offset {res['clock_offset_s'] * 1000:+.2f} ms  "
              f"rtt {res['rtt_ms']:.2f} ms")
        print(f"      reports gps {cfg.get('gps_camera_position')} az {cfg.get('azimuth')} "
              f"el {cfg.get('elevation')} fov {cfg.get('fov_degrees')} distance {cfg.get('distance')} "
              f"{cfg.get('width')}x{cfg.get('height')}")
        for p in sorted(set(res["problems"])):
            print(f"      PROBLEM: {p}")
        if not fr:
            continue
        last = fr[-1]
        h = last["header"]
        img = decode(h, last["payload"])
        (out / f"{cid}_header.json").write_text(json.dumps(h, indent=2))
        cv2.imwrite(str(out / f"{cid}_frame.png"), img)
        rec = truth.get((cid, h["seq"]))
        small = cv2.resize(img, (640, 360), interpolation=cv2.INTER_AREA)
        if rec:
            s = 640 / img.shape[1]
            for o in rec["objects"]:
                if o.get("in_image"):
                    cv2.circle(small, (int(o["u"] * s), int(o["v"] * s)), 9, (60, 60, 255), 1, cv2.LINE_AA)
                    label(small, o["id"], (int(o["u"] * s) + 11, int(o["v"] * s) - 6), 0.45, (60, 60, 255))
            zooms += zoom_strip(img, rec, cid)
        label(small, f"{cid}  ws :{url.rsplit(':', 1)[1]}  seq {h['seq']}", (10, 26), 0.65)
        sheet_tiles.append(small)
    if sheet_tiles:
        while len(sheet_tiles) % 2:
            sheet_tiles.append(np.zeros_like(sheet_tiles[0]))
        rows = [cv2.hconcat(sheet_tiles[i:i + 2]) for i in range(0, len(sheet_tiles), 2)]
        cv2.imwrite(str(out / "contact_sheet.jpg"), cv2.vconcat(rows), [cv2.IMWRITE_JPEG_QUALITY, 90])
    if zooms:
        per_row = 6
        while len(zooms) % per_row:
            zooms.append(np.zeros_like(zooms[0]))
        rows = [cv2.hconcat(zooms[i:i + per_row]) for i in range(0, len(zooms), per_row)]
        cv2.imwrite(str(out / "object_zoom.png"), cv2.vconcat(rows))
    print(f"saved to {out}/")


if __name__ == "__main__":
    main()
