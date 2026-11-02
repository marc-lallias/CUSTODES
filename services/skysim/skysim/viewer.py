"""Web viewer (aiohttp): the scene from outside, every camera, ground truth.

  /                          the viewer page
  /ws                        overview frames (same framing as the cameras) + state
  /api/scene                 static description: cameras (reported + true pose), ROI, landmarks
  /api/state                 live ground truth: objects ENU + GPS, which camera sees what, where
  /api/overview.jpg          one overview image; query: mode, camera, object, az, el, dist, fov, target=x,y,z
  /camera/<id>.jpg           one full-resolution frame, exactly as the hub gets it
  /camera/<id>.mjpg          full-resolution MJPEG stream
  /camera/<id>/preview.mjpg  small MJPEG stream with ground-truth rings
  POST /api/respawn          new random objects
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from aiohttp import WSMsgType, web

log = logging.getLogger("skysim.viewer")
WEB_DIR = Path(__file__).parent / "web"
CID = "{cid:[A-Za-z0-9_.\\-]+?}"


def _rt(request):
    engine = request.app["engine"]
    rt = engine.by_id.get(request.match_info["cid"])
    if rt is None:
        raise web.HTTPNotFound(text=f"no camera {request.match_info['cid']!r}; cameras: "
                                    f"{', '.join(engine.by_id)}")
    return rt


async def index(request):
    return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


async def api_scene(request):
    return web.json_response(request.app["engine"].scene_message())


async def api_state(request):
    return web.json_response(request.app["engine"].state_message())


async def api_respawn(request):
    request.app["engine"].command("respawn")
    return web.json_response({"ok": True})


async def overview_jpg(request):
    q = request.query
    view = {}
    for key in ("mode", "camera", "object"):
        if key in q:
            view[key] = q[key]
    for key in ("az", "el", "dist", "fov"):
        if key in q:
            view[key] = float(q[key])
    for key in ("frustums", "trails", "sight", "labels"):
        if key in q:
            view[key] = q[key] not in ("0", "false", "no")
    if "target" in q:
        view["target"] = [float(x) for x in q["target"].split(",")]
    data = await asyncio.wait_for(request.app["engine"].overview_snapshot(view), 30)
    return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "no-cache"})


async def camera_jpg(request):
    rt = _rt(request)
    data = await asyncio.wait_for(request.app["engine"].camera_snapshot(rt), 30)
    return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "no-cache"})


async def _mjpeg(request, registry):
    resp = web.StreamResponse(headers={
        "Content-Type": "multipart/x-mixed-replace; boundary=frame",
        "Cache-Control": "no-cache, no-store, private", "Pragma": "no-cache"})
    await resp.prepare(request)
    q: asyncio.Queue = asyncio.Queue(maxsize=1)
    registry.add(q)
    try:
        while True:
            jpg = await q.get()
            await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg)
                             + jpg + b"\r\n")
    except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
        pass
    finally:
        registry.discard(q)
    return resp


async def camera_mjpeg(request):
    return await _mjpeg(request, _rt(request).full_queues)


async def camera_preview(request):
    return await _mjpeg(request, _rt(request).preview_queues)


async def ws_handler(request):
    engine = request.app["engine"]
    ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=1 << 22)
    await ws.prepare(request)
    q: asyncio.Queue = asyncio.Queue(maxsize=2)
    engine.ov_rt.clients.add(q)

    async def frames():
        while True:
            await ws.send_bytes(await q.get())

    async def states():
        while True:
            await ws.send_str(json.dumps(engine.state_message()))
            await asyncio.sleep(0.25)

    tasks = []
    try:
        await ws.send_str(json.dumps(engine.scene_message()))
        tasks = [asyncio.create_task(frames()), asyncio.create_task(states())]
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(m.data)
            except json.JSONDecodeError:
                continue
            op = data.get("op") if isinstance(data, dict) else None
            if op == "view" and isinstance(data.get("view"), dict):
                engine.command("view", view=data["view"])
            elif op == "respawn":
                engine.command("respawn")
            elif op == "scene":
                await ws.send_str(json.dumps(engine.scene_message()))
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        for t in tasks:
            t.cancel()
        engine.ov_rt.clients.discard(q)
    return ws


def make_app(engine) -> web.Application:
    app = web.Application()
    app["engine"] = engine
    r = app.router
    r.add_get("/", index)
    r.add_static("/static/", WEB_DIR, show_index=False)
    r.add_get("/ws", ws_handler)
    r.add_get("/api/scene", api_scene)
    r.add_get("/api/state", api_state)
    r.add_post("/api/respawn", api_respawn)
    r.add_get("/api/overview.jpg", overview_jpg)
    r.add_get(f"/camera/{CID}.jpg", camera_jpg)
    r.add_get(f"/camera/{CID}.mjpg", camera_mjpeg)
    r.add_get(f"/camera/{CID}/preview.mjpg", camera_preview)
    return app
