#!/usr/bin/env python3
"""A stand-in for the dashboard. NOT the real one.

It is a Socket.IO server that accepts what the dashboard's send_voxels.py
sends (`voxel_update`, `clear_voxels`), keeps cubes on a grid built with the
dashboard's own voxel_grid.py, and fades them when they stop being refreshed.
That is all that is known of the real dashboard, and all this imitates.

It also listens for the two extra events the detector can emit
(`detector_info`, `detection_update`) and serves one page that draws what
arrived, so there is something to look at and to copy from:

    python tools/mock_dashboard.py            # http://127.0.0.1:5000
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import socketio  # noqa: E402
from aiohttp import web  # noqa: E402

from detector.voxel_grid import CELL_M, VoxelGrid  # noqa: E402

VOXEL_RESET_AFTER = 2.0     # seconds; the real dashboard has its own value


class MockDashboard:
    def __init__(self, descriptor: dict | None = None, cell_m: float = CELL_M,
                 host: str = "127.0.0.1", port: int = 5000) -> None:
        self.grid = VoxelGrid(descriptor or {}, cell_m=cell_m)
        self.host, self.port = host, port
        self.sio = socketio.AsyncServer(async_mode="aiohttp", cors_allowed_origins="*")
        self.app = web.Application()
        self.sio.attach(self.app)
        self.app.router.add_get("/", self._page)
        self.app.router.add_get("/state", self._state)
        self.voxels: dict[str, tuple[float, float]] = {}    # key -> (value, when it arrived)
        self.updates: list[dict] = []       # every voxel_update payload, newest last
        self.info: dict | None = None       # last detector_info
        self.detections: dict | None = None  # last detection_update
        self.clients = 0
        self.clears = 0
        self.bad = 0                        # keys or values the real dashboard could not draw
        self._runner: web.AppRunner | None = None

        @self.sio.event
        async def connect(sid, environ, auth=None):
            self.clients += 1

        @self.sio.event
        async def disconnect(sid, *reason):
            self.clients -= 1

        @self.sio.on("voxel_update")
        async def voxel_update(sid, data):
            self._on_voxels(data)

        @self.sio.on("clear_voxels")
        async def clear_voxels(sid, data=None):
            self.voxels.clear()
            self.clears += 1

        @self.sio.on("detector_info")
        async def detector_info(sid, data):
            self.info = data

        @self.sio.on("detection_update")
        async def detection_update(sid, data):
            self.detections = data

    @property
    def url(self) -> str:
        return f"http://{'127.0.0.1' if self.host == '0.0.0.0' else self.host}:{self.port}"

    async def start(self) -> None:
        self._runner = web.AppRunner(self.app)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # -- events ------------------------------------------------------------
    def _on_voxels(self, data) -> None:
        voxels = data.get("voxels") if isinstance(data, dict) else None
        if not isinstance(voxels, dict):
            self.bad += 1
            return
        now = time.time()
        for key, value in voxels.items():
            try:
                ok = self.grid.in_bounds(VoxelGrid.unkey(key)) and 0.0 <= float(value) <= 1.0
            except (ValueError, TypeError):
                ok = False
            if ok:
                self.voxels[key] = (float(value), now)
            else:
                self.bad += 1
        self.updates.append(data)
        del self.updates[:-2000]

    def state(self) -> dict:
        now = time.time()
        for key in [k for k, (_, when) in self.voxels.items() if now - when > VOXEL_RESET_AFTER]:
            del self.voxels[key]
        g = self.grid
        return {
            "grid": {"x0": g.x0, "y0": g.y0, "z0": g.z0, "nx": g.nx, "ny": g.ny, "nz": g.nz,
                     "cell": g.cell},
            "cubes": [[*VoxelGrid.unkey(key), value, round(now - when, 2)]
                      for key, (value, when) in self.voxels.items()],
            "reset_after": VOXEL_RESET_AFTER,
            "updates": len(self.updates),
            "bad": self.bad,
            "clients": self.clients,
            "info": self.info,
            "detections": self.detections,
        }

    async def _state(self, request):
        return web.json_response(self.state())

    async def _page(self, request):
        return web.Response(text=PAGE, content_type="text/html")


PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Stand-in dashboard</title>
<style>
 body{margin:0;background:#0f1720;color:#dbe4ee;font:14px/1.45 system-ui,sans-serif}
 header{padding:10px 16px;background:#8a3d12;color:#fff;font-weight:600}
 main{display:flex;gap:16px;padding:16px;align-items:flex-start}
 canvas{background:#16212e;border:1px solid #2b3a4d;border-radius:6px;display:block}
 .cap{color:#8fa3b8;margin-top:4px}
 aside{width:400px}
 h3{margin:16px 0 6px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#8fa3b8}
 h3:first-child{margin-top:0}
 .big{font-size:28px;font-weight:700;color:#fff}
 table{border-collapse:collapse;width:100%}
 td,th{padding:2px 8px 2px 0;vertical-align:top;text-align:left;font-weight:400}
 th{color:#8fa3b8}
 td.k{color:#8fa3b8;white-space:nowrap}
 .warn{color:#ffb02e}
 .bar{height:10px;border-radius:5px;background:linear-gradient(90deg,rgb(0,60,255),rgb(255,60,0));margin:4px 0}
</style></head><body>
<header>STAND-IN DASHBOARD &mdash; a test receiver, not the real dashboard. It draws what arrives on the Socket.IO events.</header>
<main>
 <div><canvas id="top" width="520" height="520"></canvas><div class="cap">top view &mdash; east &rarr;, north &uarr;</div></div>
 <div><canvas id="side" width="520" height="520"></canvas><div class="cap">side view &mdash; east &rarr;, up &uarr;</div></div>
 <aside id="panel"></aside>
</main>
<script>
const colour = v => `rgb(${Math.round(255*v)},60,${Math.round(255*(1-v))})`;
function draw(s){
  const g = s.grid, c = g.cell, info = s.info;
  const views = [["top", g.nx, g.ny, q => [q[0], q[1]]], ["side", g.nx, g.nz, q => [q[0], q[2]]]];
  for (const [id, nu, nv, pick] of views){
    const cv = document.getElementById(id), ctx = cv.getContext("2d");
    const m = 14, scale = Math.min((cv.width-2*m)/nu, (cv.height-2*m)/nv);
    const ox = (cv.width-nu*scale)/2, oy = (cv.height-nv*scale)/2;
    const X = u => ox+u*scale, Y = v => oy+(nv-v)*scale;
    ctx.clearRect(0,0,cv.width,cv.height); ctx.font = "12px system-ui";
    ctx.strokeStyle = "#3d5269"; ctx.strokeRect(ox, oy, nu*scale, nv*scale);
    if (id === "side" && info && info.floor_m > 0){
      const f = info.floor_m/c; ctx.fillStyle = "rgba(255,176,46,.14)"; ctx.fillRect(X(0), Y(f), nu*scale, f*scale);
      ctx.fillStyle = "#ffb02e"; ctx.fillText("floor: nothing below "+info.floor_m+" m is looked at", X(0)+6, Y(f)-5);
    }
    if (info) for (const cam of info.cameras){
      const p = cam.position, q = [(p[0]-g.x0)/c, (p[1]-g.y0)/c, (p[2]-g.z0)/c], [u,v] = pick(q);
      ctx.fillStyle = "#7fd1ff"; ctx.beginPath(); ctx.arc(X(u), Y(v), 4, 0, 6.3); ctx.fill();
      ctx.fillText(cam.name, Math.min(X(u)+7, cv.width-80), Math.max(Y(v)-7, 12));
    }
    for (const q of s.cubes){
      const [u,v] = pick(q), size = Math.max(scale, 4);
      ctx.globalAlpha = Math.max(.2, 1 - q[4]/s.reset_after); ctx.fillStyle = colour(q[3]);
      ctx.fillRect(X(u)-(size-scale)/2, Y(v+1)-(size-scale)/2, size, size);
    }
    ctx.globalAlpha = 1;
    if (s.detections) for (const d of s.detections.detections){
      const q = [(d.position[0]-g.x0)/c, (d.position[1]-g.y0)/c, (d.position[2]-g.z0)/c], [u,v] = pick(q);
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(X(u), Y(v), 11, 0, 6.3); ctx.stroke(); ctx.lineWidth = 1;
    }
    if (info){   // one detector voxel and its tolerance, to scale
      const vs = info.voxel_size_m/c*scale, tol = info.tolerance.position_m/c*scale, bx = X(0)+10, by = Y(nv)+12;
      ctx.strokeStyle = "#fff"; ctx.strokeRect(bx, by, Math.max(vs,2), Math.max(vs,2));
      ctx.fillStyle = "#dbe4ee"; ctx.fillText("1 voxel = "+info.voxel_size_m+" m  (tolerance \u00b1"+info.tolerance.position_m+" m)", bx+Math.max(vs,2)+8, by+10);
    }
  }
  let h = `<h3>Received</h3><table>
    <tr><td class=k>voxel_update messages</td><td>${s.updates}</td></tr>
    <tr><td class=k>cubes lit now</td><td>${s.cubes.length}</td></tr>
    <tr><td class=k>keys outside the grid</td><td>${s.bad}</td></tr>
    <tr><td class=k>dashboard grid</td><td>${g.nx} &times; ${g.ny} &times; ${g.nz} cubes of ${c} m</td></tr></table>
    <div class=bar></div><div class=cap>cube colour = value 0 &rarr; 1 (share of cameras that agree)</div>`;
  if (info){
    const t = info.tolerance;
    h += `<h3>Voxel size &amp; tolerance <span style="text-transform:none;letter-spacing:0">(detector_info)</span></h3>
      <div class=big>${info.voxel_size_m} m voxels</div>
      <table><tr><td class=k>camera position</td><td>&plusmn;${t.position_m} m</td></tr>
      <tr><td class=k>camera aim</td><td>&plusmn;${t.angle_deg.toFixed(2)}&deg; at ${t.angle_at_range_m} m</td></tr>
      <tr><td class=k>object speed</td><td>up to ${t.max_speed_mps} m/s at ${t.sync_s*1000} ms sync</td></tr>
      <tr><td class=k>hit threshold</td><td>${info.hit_threshold} cameras, ${info.confirm_ticks} ticks in a row</td></tr>
      <tr><td class=k>backend</td><td>${info.backend}</td></tr></table>
      <h3>Per camera</h3><table><tr><th>camera</th><th>reach</th><th>aim tolerance</th><th>in pixels</th></tr>` +
      t.cameras.map(k => `<tr><td>${k.name}</td><td>${k.range_m} m</td><td>&plusmn;${k.angle_deg.toFixed(2)}&deg;</td><td>&plusmn;${k.pixels} px</td></tr>`).join("") + `</table>`;
  } else h += `<h3>Voxel size &amp; tolerance</h3><p class=warn>no detector_info received</p>`;
  if (s.detections && s.detections.detections.length){
    h += `<h3>Objects <span style="text-transform:none;letter-spacing:0">(detection_update)</span></h3><table><tr><th>east</th><th>north</th><th>up</th><th>cameras</th><th>seen</th></tr>` +
      s.detections.detections.map(d => `<tr><td>${d.position[0].toFixed(0)} m</td><td>${d.position[1].toFixed(0)} m</td><td>${d.position[2].toFixed(0)} m</td><td>${d.hits}</td><td>${d.seen} ticks</td></tr>`).join("") + `</table>`;
  }
  document.getElementById("panel").innerHTML = h;
}
async function tick(){ try { draw(await (await fetch("/state")).json()); } catch (e) {} }
setInterval(tick, 500); tick();
</script></body></html>
"""


async def _main(args) -> None:
    descriptor = None
    if args.demo_scene:
        from tools.synth import demo_scene
        descriptor = demo_scene().descriptor()
    dash = MockDashboard(descriptor, host=args.host, port=args.port, cell_m=args.cell)
    await dash.start()
    print(f"stand-in dashboard on http://{args.host}:{args.port}")
    try:
        await asyncio.Event().wait()
    finally:
        await dash.stop()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Stand-in dashboard (test receiver)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--cell", type=float, default=CELL_M)
    p.add_argument("--demo-scene", action="store_true", help="use the simulated hub's scene box")
    try:
        asyncio.run(_main(p.parse_args()))
    except KeyboardInterrupt:
        pass
