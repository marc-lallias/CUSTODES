#!/usr/bin/env python3
"""Regenerate the pictures in docs/ from a real run (development helper).

Needs the dev requirements plus playwright (for the stand-in dashboard page).
    python tools/make_screenshots.py
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.demo import score, stack  # noqa: E402
from tools.synth import demo_scene  # noqa: E402

DOCS = ROOT / "docs"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"


def text_to_png(text: str, png: Path) -> None:
    """A terminal-style picture of some text."""
    from PIL import Image, ImageDraw, ImageFont

    lines = [line[:150] for line in text.splitlines()]
    font = ImageFont.truetype(FONT, 13)
    image = Image.new("RGB", (max(len(l) for l in lines) * 8 + 24, len(lines) * 17 + 24), "#11161c")
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        colour = "#7ee787" if ("PASSED" in line or " passed" in line) else \
                 "#ff7b72" if ("FAILED" in line or "ERROR" in line) else "#d0d7de"
        draw.text((12, 12 + 17 * n), line, font=font, fill=colour)
    image.save(png)


async def live(seconds: float) -> dict:
    """Simulated hub -> service -> stand-in dashboard; photograph the dashboard page."""
    from playwright.async_api import async_playwright

    scene = demo_scene(cameras=4, sparkles=2)
    debug = DOCS / "_debug"
    async with stack(scene, {"debug": {"enabled": True, "dump_dir": str(debug)}}) as s:
        await asyncio.sleep(seconds)
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page(viewport={"width": 1520, "height": 660})
            await page.goto(s.dash.url)
            await page.wait_for_timeout(1500)
            await page.screenshot(path=str(DOCS / "dashboard_standin.png"))
            await browser.close()
        results = list(s.collector.results)
        report = {"score": score(results, scene, 10.0), "status": s.service.status(),
                  "dashboard": {"voxel_update_messages": len(s.dash.updates), "bad_keys": s.dash.bad,
                                "detector_info": bool(s.dash.info)}}
    shutil.copyfile(debug / "latest.npz", DOCS / "sample_snapshot.npz")
    shutil.rmtree(debug)
    (DOCS / "demo_run.json").write_text(json.dumps(report, indent=1))
    return report


def main() -> None:
    DOCS.mkdir(exist_ok=True)
    report = asyncio.run(live(14.0))
    print(json.dumps({k: report[k] for k in ("score", "dashboard")}))
    sc = report["status"]["scenes"][0]
    print({k: sc[k] for k in ("ticks", "ms_per_tick", "latency_ms", "rays")})
    snap = str(DOCS / "sample_snapshot.npz")
    for name, extra in (("viewer_default", ["--show", "rays,hits,tolerance"]),
                        ("viewer_all_layers", ["--show", "all"]),
                        ("viewer_closeup", ["--show", "all", "--focus"])):
        subprocess.run([sys.executable, str(ROOT / "viewer" / "debug_viewer.py"), "--file", snap,
                        "--screenshot", str(DOCS / f"{name}.png"), *extra], check=True,
                       capture_output=True)
    if (DOCS / "test_results.txt").exists():
        text_to_png((DOCS / "test_results.txt").read_text(), DOCS / "test_results.png")
    if (DOCS / "consumer_output.txt").exists():
        text_to_png("$ python consumer.py --url ws://127.0.0.1:<port> --all --duration 3 --save-dir ...   "
                    "(your consumer.py, unmodified, against the simulated hub)\n\n"
                    + (DOCS / "consumer_output.txt").read_text(), DOCS / "consumer_output.png")


if __name__ == "__main__":
    main()
