#!/usr/bin/env python3
"""
yolo_ws_viewer.py
=================
Watch the Raspberry Pi camera node in a browser AND (optionally) save every
delivered frame with its exact capture time and full pixel fidelity.

    Pi node   ->  ws://<pi>:8000    binary frames: [4-byte len][JSON header][payload]
    this app  <-  stashes newest frame; worker thread decodes/saves/previews
    browser   ->  http://localhost:5000   (lossy preview, for human eyes)
    disk      ->  --save DIR             (pristine bytes, byte-exact + dated)

Why this version survives a slow link
-------------------------------------
Lossless (png/raw) frames are big. Over a constrained link the socket can clog,
and the earlier version died with "keepalive ping timeout". This version:
  * does NOT send its own keepalive pings (that outbound ping was what timed out
    when a big frame was mid-flight); the node still pings us and we answer it,
  * keeps the socket thread trivial -- it only splits header+payload and stashes
    the newest; ALL decoding/saving happens in a separate worker thread, so the
    event loop is always free to answer the node's ping instantly.
Pair it with a low node fps (you only want the newest frame anyway): the Pi puts
far fewer big frames on the wire, so nothing backs up.

Requirements met
----------------
* DATE: each frame carries the node header `ts` (true sensor exposure instant).
  Shown on the preview, and written to the sidecar for saved frames.
* RAW PIXELS: png/raw payloads are saved to disk VERBATIM (byte-identical to what
  the Pi produced) -- no decode/re-encode, so nothing is altered. Overlays are
  drawn only on the throwaway browser preview.

Install:  pip install ultralytics opencv-python numpy websockets flask

Watch:    python yolo_ws_viewer.py --node ws://192.168.1.42:8000 --model yolo11n.pt
Capture:  python yolo_ws_viewer.py --node ws://192.168.1.42:8000 --save ./frames --no-yolo
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import struct
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
import websockets
from flask import Flask, Response
from ultralytics import YOLO

_LEN = struct.Struct(">I")  # must match pack_frame() in pi_camera_node.py

# newest frame off the socket, kept as (raw payload bytes, header dict).
# We store the UNDECODED payload so the socket thread stays cheap.
_raw_lock = threading.Lock()
_latest: "tuple[bytes, dict] | None" = None

# newest annotated preview JPEG for the browser
_out_lock = threading.Lock()
_preview: "bytes | None" = None
_preview_id = 0

_state = {"camera": "?", "backend": "?", "format": "?", "net_fps": 0.0, "proc_fps": 0.0}
# receive counters, read by the stats printer and the preview label
_rx = {"frames": 0, "bytes": 0, "last_arrival": None, "last_seq": None}
_warned_lossy = False


def unpack_frame(msg: bytes):
    hlen = _LEN.unpack_from(msg, 0)[0]
    return json.loads(msg[4 : 4 + hlen]), msg[4 + hlen :]


def decode(header: dict, payload: bytes) -> "np.ndarray | None":
    """Payload -> BGR ndarray, honouring the node's format. Used for the preview."""
    fmt = header.get("format", "jpeg")
    if fmt == "raw":
        h, w = header["height"], header["width"]
        c = header.get("channels", 3)
        arr = np.frombuffer(payload, np.uint8)
        if arr.size != h * w * c:
            return None
        return arr.reshape(h, w, c)
    return cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_COLOR)


def ts_parts(header: dict):
    """(epoch_or_None, human_string, filename_safe_string)."""
    ts = header.get("ts")
    if not ts:
        return None, "no-timestamp", "no-ts"
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    ms = dt.microsecond // 1000
    return ts, dt.strftime("%Y-%m-%d %H:%M:%S.") + f"{ms:03d}Z", dt.strftime("%Y%m%dT%H%M%S") + f"_{ms:03d}Z"


async def receiver(node_url: str) -> None:
    """Read the socket; stash ONLY the newest (payload, header). No decode here."""
    global _latest
    last = time.monotonic()
    while True:
        try:
            # ping_interval=None -> we never send our own keepalive ping (that was
            # the one that timed out under load). max_queue=1 -> the library won't
            # hoard a backlog. Generous open_timeout for reconnecting over a slow link.
            async with websockets.connect(
                node_url, max_size=2 ** 26, max_queue=1,
                ping_interval=None, open_timeout=30, close_timeout=5,
            ) as ws:
                print(f"[ok] connected to {node_url}")
                async for msg in ws:
                    if isinstance(msg, str):
                        try:
                            info = json.loads(msg)
                            if info.get("op") == "hello":
                                _state["camera"] = info.get("camera_id", "?")
                                _state["backend"] = info.get("backend", "?")
                                _state["format"] = info.get("format", "?")
                                print(f"[ok] camera '{_state['camera']}' backend "
                                      f"'{_state['backend']}' format '{_state['format']}'")
                        except json.JSONDecodeError:
                            pass
                        continue

                    header, payload = unpack_frame(msg)  # cheap: header parse + slice
                    now = time.monotonic()
                    _state["net_fps"] = round(1.0 / max(now - last, 1e-6), 1)
                    last = now
                    _rx["frames"] += 1
                    _rx["bytes"] += len(msg)
                    _rx["last_arrival"] = now
                    _rx["last_seq"] = header.get("seq")
                    with _raw_lock:
                        _latest = (payload, header)  # overwrite -> old frame dropped
        except Exception as exc:
            print(f"[..] connection lost ({exc}); retrying in 2s")
            await asyncio.sleep(2)


def worker(model, conf, imgsz, device, save_dir: "Path | None") -> None:
    """Process each NEW frame exactly once: save it (if --save) and build a
    preview. If nothing new arrives, the preview is re-stamped STALE once a
    second (in red) so a frozen stream is obvious instead of looking live."""
    global _preview, _preview_id, _warned_lossy
    predict_kw = {"conf": conf, "imgsz": imgsz, "verbose": False}
    if device:
        predict_kw["device"] = device
    manifest = (save_dir / "manifest.jsonl") if save_dir else None
    last_item = None
    last_frame_done = None     # monotonic time the previous NEW frame finished
    last_clean = None          # last preview image without the label
    last_label = ""
    last_stale_draw = 0.0

    def publish(img, label, color):
        global _preview, _preview_id
        out = img.copy()
        cv2.putText(out, label, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(out, label, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", out, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if ok:
            with _out_lock:
                _preview = buf.tobytes()
                _preview_id += 1

    while True:
        with _raw_lock:
            item = _latest

        # ---- nothing new: flag staleness once a second, otherwise just wait --
        if item is None or item is last_item:
            now = time.monotonic()
            arr = _rx["last_arrival"]
            if last_clean is not None and arr is not None and now - arr > 2 and now - last_stale_draw > 1:
                last_stale_draw = now
                publish(last_clean, f"STALE {now - arr:.0f}s - no new frame  | {last_label}", (0, 0, 255))
            time.sleep(0.01)
            continue
        last_item = item

        payload, header = item
        seq = header.get("seq")
        fmt = header.get("format", "jpeg")
        _, ts_human, ts_file = ts_parts(header)

        # ---- save the PRISTINE frame straight from the wire payload ----------
        if save_dir is not None:
            if fmt == "jpeg" and not _warned_lossy:
                _warned_lossy = True
                print("[warn] node is sending JPEG (lossy) -- saved frames are NOT raw "
                      "pixels. Restart the node with --format png (or raw).")
            base = f"{_state['camera']}_{(seq if seq is not None else 0):08d}_{ts_file}"
            try:
                if fmt == "raw":
                    h, w = header["height"], header["width"]
                    c = header.get("channels", 3)
                    np.save(save_dir / f"{base}.npy",
                            np.frombuffer(payload, np.uint8).reshape(h, w, c))
                    saved = base + ".npy"
                else:  # png / jpeg: write encoded bytes verbatim -> identical to source
                    ext = ".png" if fmt == "png" else ".jpg"
                    (save_dir / f"{base}{ext}").write_bytes(payload)
                    saved = base + ext
                if manifest:
                    with manifest.open("a") as mf:
                        mf.write(json.dumps({
                            "seq": seq, "ts": header.get("ts"), "ts_utc": ts_human,
                            "ts_source": header.get("ts_source"), "ts_error": header.get("ts_error"),
                            "width": header.get("width"), "height": header.get("height"),
                            "format_on_wire": fmt,
                            "clock": header.get("extra", {}).get("clock"),
                            "file": saved,
                        }) + "\n")
            except Exception as exc:
                print(f"[warn] could not save frame {seq}: {exc}")

        # ---- preview (overlays live here, never on saved data) ---------------
        frame = decode(header, payload)
        if frame is None:
            print(f"[warn] could not decode frame {seq} ({fmt}, {len(payload)} bytes)")
            continue
        clean = frame.copy() if model is None else model(frame, **predict_kw)[0].plot()

        now = time.monotonic()
        if last_frame_done is not None:
            _state["proc_fps"] = round(1.0 / max(now - last_frame_done, 1e-6), 1)
        last_frame_done = now
        last_clean = clean
        last_label = (f"{_state['camera']}  {ts_human}  seq {seq}  [{fmt}]  "
                      f"real {_state['proc_fps']} fps")
        publish(clean, last_label, (0, 255, 0))




def stats_printer() -> None:
    """Every 2 s: how many frames and MB actually arrived. The truth, in the terminal."""
    prev_f, prev_b = 0, 0
    while True:
        time.sleep(2)
        f, b = _rx["frames"], _rx["bytes"]
        df, db = f - prev_f, b - prev_b
        prev_f, prev_b = f, b
        arr = _rx["last_arrival"]
        age = f"{time.monotonic() - arr:.1f}s ago" if arr else "never"
        print(f"[rx] {df / 2:.1f} fps  {db / 2 / 1e6:.2f} MB/s  "
              f"({db * 8 / 2 / 1e6:.1f} Mbit/s)  last seq {_rx['last_seq']}, {age}")


# --------------------------------------------------------------------------- #
app = Flask(__name__)

_PAGE = """<!doctype html>
<html>
<head>
  <meta charset="utf-8"><title>YOLO - Pi stream</title>
  <style>
    body { margin:0; background:#111; color:#eee; font-family:system-ui,sans-serif;
           display:flex; flex-direction:column; align-items:center; gap:10px; padding:16px; }
    h1 { font-size:16px; font-weight:600; margin:4px 0; }
    img { max-width:100%; height:auto; border:1px solid #333; border-radius:6px; background:#000; }
    p  { font-size:12px; color:#888; margin:0; }
  </style>
</head>
<body>
  <h1>Live preview (lossy) - saved frames are lossless</h1>
  <img src="/stream" alt="waiting for frames...">
  <p>Timestamp shown is the camera's true capture time. Boxes/text are preview-only.</p>
</body>
</html>"""


@app.route("/")
def index() -> str:
    return _PAGE


@app.route("/stream")
def stream() -> Response:
    def gen():
        last_id = -1
        while True:
            with _out_lock:
                frame = _preview
                fid = _preview_id
            if frame is None or fid == last_id:
                time.sleep(0.005)
                continue
            last_id = fid
            head = (b"--frame\r\nContent-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n")
            yield head + frame + b"\r\n"

    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")


def main() -> None:
    ap = argparse.ArgumentParser(description="Browser preview + pristine dated capture from the Pi node")
    ap.add_argument("--node", default=os.environ.get("NODE_URL", "ws://raspberrypi.local:8000"))
    ap.add_argument("--model", default=os.environ.get("MODEL", "yolo11n.pt"))
    ap.add_argument("--no-yolo", action="store_true", help="skip inference (preview = frame + timestamp only)")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--imgsz", type=int, default=416, help="inference size; lower = faster")
    ap.add_argument("--device", default=os.environ.get("DEVICE", ""), help="'' = CPU, '0' = GPU")
    ap.add_argument("--save", default="", help="directory for pristine, dated frames (off if empty)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5000)
    args = ap.parse_args()

    logging.getLogger("werkzeug").setLevel(logging.ERROR)

    save_dir = None
    if args.save:
        save_dir = Path(args.save).expanduser()
        save_dir.mkdir(parents=True, exist_ok=True)
        print(f"[ok] saving pristine frames + manifest.jsonl to {save_dir}")

    model = None
    if not args.no_yolo:
        print(f"[..] loading model {args.model} (imgsz={args.imgsz}, device={args.device or 'cpu'})")
        model = YOLO(args.model)

    threading.Thread(target=lambda: asyncio.run(receiver(args.node)), daemon=True).start()
    threading.Thread(target=worker, args=(model, args.conf, args.imgsz, args.device, save_dir),
                     daemon=True).start()
    threading.Thread(target=stats_printer, daemon=True).start()

    print(f"[ok] open http://localhost:{args.port}")
    app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()