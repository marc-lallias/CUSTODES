#!/usr/bin/env python3
"""Pixel-accuracy check of the simulator's rendering against the ideal pinhole model.

For every camera of the scene, rendered from its TRUE pose with the very same
code the simulator uses (Rig.set_camera / render_bgr / depth_window):

  markers  white spheres at known ENU points spread over the whole image,
           2-5 km away; the centroid of each rendered sphere is compared with
           PinholeCamera.project()                           -> pixel error
  depth    depth buffer at each marker vs its true distance   -> metres
  sky      a test sky with a dot every 10 deg of azimuth / elevation, mapped
           exactly like the real sky grid, on that camera's own sky dome;
           dot centroids vs the projection of the true az/el directions

It also prints how far simplified GPS -> metres conversions would put each
camera, compared with the exact WGS84 conversion the simulator uses.

    python tools/check_accuracy.py [--config config/sim_config.yaml] [--save output/accuracy]
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("VTK_DEFAULT_OPENGL_WINDOW", "vtkEGLRenderWindow")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from skysim.config import load_config  # noqa: E402
from skysim.geodesy import WGS84_A, WGS84_E2, bearing_elevation_to_vector  # noqa: E402
from skysim.renderer import Rig, _make_texture  # noqa: E402
from skysim.scene import load_scene  # noqa: E402
from skysim.textures import SKY_EL_MAX, SKY_EL_MIN  # noqa: E402
from skysim.world import FAR_CLIP, NEAR_CLIP, make_sky_dome  # noqa: E402


def make_rig(W, H):
    import pyvista as pv
    import vtk
    pv.global_theme.multi_samples = 0
    pl = pv.Plotter(off_screen=True, window_size=[W, H], lighting="none")
    pl.set_background((0, 0, 0))
    return types.SimpleNamespace(W=W, H=H, pl=pl, rw=pl.render_window, vcam=pl.renderer.GetActiveCamera(),
                                 _rgb=vtk.vtkUnsignedCharArray(), _z=vtk.vtkFloatArray())


def blobs(gray: np.ndarray, thresh: float):
    """Intensity-weighted centroids (pixel-edge convention) of bright blobs."""
    n, lab, stats, _ = cv2.connectedComponentsWithStats((gray > thresh).astype(np.uint8), connectivity=8)
    out = []
    for k in range(1, n):
        x, y, w, h, area = stats[k]
        m = lab[y:y + h, x:x + w] == k
        g = gray[y:y + h, x:x + w].astype(np.float64) * m
        s = g.sum()
        ys, xs = np.mgrid[y:y + h, x:x + w]
        out.append(((g * (xs + 0.5)).sum() / s, (g * (ys + 0.5)).sum() / s, int(area)))
    return out


def match(expected, found, max_d=6.0):
    errs = []
    for (u, v) in expected:
        if not found:
            errs.append(None)
            continue
        d = [math.hypot(fx - u, fy - v) for fx, fy, _ in found]
        j = int(np.argmin(d))
        errs.append((found[j][0] - u, found[j][1] - v) if d[j] <= max_d else None)
    return errs


def summarize(errs):
    e = np.array([math.hypot(*x) for x in errs if x is not None])
    missing = sum(1 for x in errs if x is None)
    if not len(e):
        return "no match", missing
    return f"max {e.max():.3f} px  rms {math.sqrt((e ** 2).mean()):.3f} px  (n={len(e)})", missing


def marker_test(sim, rig, save_dir):
    import pyvista as pv
    cam = sim.cam
    W, H = cam.width, cam.height
    fr = [0.05, 0.27, 0.5, 0.73, 0.95]
    dists = [2000.0, 3000.0, 4000.0, 5000.0]
    pts, radii, exp = [], [], []
    k = 0
    for fy in fr:
        for fx in fr:
            u, v = fx * W, fy * H
            ray = cam.pixel_ray(np.array([u]), np.array([v]))[0]
            dist = dists[k % len(dists)]
            k += 1
            p = cam.position + ray * dist
            r = 7.0 * dist / cam.f                      # ~14 px wide
            pts.append(p)
            radii.append(r)
            exp.append((u, v))
    rig.pl.clear_actors()
    mesh = pv.merge([pv.Sphere(radius=r, center=p, theta_resolution=48, phi_resolution=48)
                     for p, r in zip(pts, radii)])
    rig.pl.add_mesh(mesh, color="white", lighting=False)
    Rig.set_camera(rig, cam.position, cam.forward, cam.up, cam.vfov_deg, NEAR_CLIP, FAR_CLIP)
    img = Rig.render_bgr(rig)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    uu, vv, zz = cam.project(np.array(pts))
    exp = list(zip(uu, vv))
    errs = match(exp, blobs(gray, 100))
    derr = []
    for (u, v), p, r, z in zip(exp, pts, radii, zz):
        cx, cy = int(math.floor(u)), int(math.floor(v))
        zb = float(Rig.depth_window(rig, cx, cy, cx + 1, cy + 1, NEAR_CLIP, FAR_CLIP)[0, 0])
        ray = (p - cam.position) / np.linalg.norm(p - cam.position)
        z_surface = (np.linalg.norm(p - cam.position) - r) * float(ray @ cam.forward)
        derr.append(zb - z_surface)
    if save_dir:
        cv2.imwrite(str(save_dir / f"markers_{sim.camera_id}.png"), img)
    return errs, derr


def sky_test_texture(ppd: float):
    W, H = int(round(360 * ppd)), int(round((SKY_EL_MAX - SKY_EL_MIN) * ppd))
    img = np.zeros((H, W), np.float32)
    sig = 1.3
    R = int(math.ceil(4 * sig))
    dots = [(az, el) for az in range(0, 360, 10) for el in range(-20, 90, 10)]
    for az, el in dots:
        X, Y = az * ppd, (SKY_EL_MAX - el) * ppd
        for Xs in (X, X + W) if az == 0 else (X,):
            i0, i1 = max(0, int(Xs) - R), min(W, int(Xs) + R + 1)
            j0, j1 = max(0, int(Y) - R), min(H, int(Y) + R + 1)
            if i0 >= i1 or j0 >= j1:
                continue
            jj, ii = np.mgrid[j0:j1, i0:i1]
            g = np.exp(-(((ii + 0.5) - Xs) ** 2 + ((jj + 0.5) - Y) ** 2) / (2 * sig * sig))
            img[j0:j1, i0:i1] = np.maximum(img[j0:j1, i0:i1], g)
    rgb = np.repeat((img * 255).astype(np.uint8)[..., None], 3, axis=2)
    return rgb, dots


def sky_test(sim, scene, rig, tex, dots, save_dir):
    cam = sim.cam
    rig.pl.clear_actors()
    basis = scene.frame.basis_at(sim.true_lat, sim.true_lon)
    rig.pl.add_mesh(make_sky_dome(cam.position, basis), texture=tex, lighting=False)
    Rig.set_camera(rig, cam.position, cam.forward, cam.up, cam.vfov_deg, NEAR_CLIP, FAR_CLIP)
    img = Rig.render_bgr(rig)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    dirs = np.array([bearing_elevation_to_vector(az, el) for az, el in dots]) @ basis
    u, v, z = cam.project(cam.position + dirs * 1.0e5)
    margin = 8
    ok = (z > 0) & (u > margin) & (u < cam.width - margin) & (v > margin) & (v < cam.height - margin)
    exp = [(a, b) for a, b, k in zip(u, v, ok) if k]
    errs = match(exp, blobs(gray, 40))
    if save_dir:
        vis = img.copy()
        for (a, b), e in zip(exp, errs):
            c = (0, 255, 0) if e is not None else (0, 0, 255)
            cv2.drawMarker(vis, (int(round(a * 8)), int(round(b * 8))), c, cv2.MARKER_CROSS, 18 * 8, 1,
                           cv2.LINE_AA)
        cv2.imwrite(str(save_dir / f"sky_{sim.camera_id}.png"), vis)
    return errs


def conversion_table(scene):
    lat0, lon0 = scene.frame.lat0, scene.frame.lon0
    s = math.sin(math.radians(lat0))
    N = WGS84_A / math.sqrt(1 - WGS84_E2 * s * s)
    M = WGS84_A * (1 - WGS84_E2) / (1 - WGS84_E2 * s * s) ** 1.5
    print("\nGPS -> local metres: exact WGS84 (used here) vs simplified formulas")
    print(f"{'camera':8}{'exact E':>11}{'exact N':>11}{'exact U':>9}   {'sphere R=6371km dE,dN':>24}   "
          f"{'local radii dE,dN':>20}")
    for c in scene.cameras:
        e = c.nominal_position
        dlat, dlon = math.radians(c.lat - lat0), math.radians(c.lon - lon0)
        sph = (6371000.0 * math.cos(math.radians(lat0)) * dlon, 6371000.0 * dlat)
        loc = (N * math.cos(math.radians(lat0)) * dlon, M * dlat)
        print(f"{c.camera_id:8}{e[0]:11.2f}{e[1]:11.2f}{e[2]:9.2f}   "
              f"{sph[0] - e[0]:+11.2f},{sph[1] - e[1]:+8.2f} m   {loc[0] - e[0]:+9.2f},{loc[1] - e[1]:+7.2f} m")
    print("(U: cameras sit below the origin's tangent plane because the Earth curves away)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default="config/sim_config.yaml")
    ap.add_argument("--scene", default=None)
    ap.add_argument("--save", default=None, help="directory for debug images")
    args = ap.parse_args()
    cfg_path = Path(args.config) if Path(args.config).exists() else None
    cfg = load_config(cfg_path)
    scene_path = Path(args.scene or cfg["scene"])
    if not scene_path.exists() and cfg_path is not None:
        scene_path = cfg_path.parent / scene_path
    scene = load_scene(scene_path, cfg)
    save_dir = Path(args.save) if args.save else None
    if save_dir:
        save_dir.mkdir(parents=True, exist_ok=True)
    rgb, dots = sky_test_texture(float(cfg["world"]["sky_px_per_deg"]))
    rigs, texes = {}, {}
    print(f"{'camera':8}{'hfov':>7}{'vfov':>7}   {'sphere markers vs project()':<44}{'depth err (m)':<16}"
          f"{'sky grid vs true az/el'}")
    worst = 0.0
    for sim in scene.cameras:
        key = (sim.cam.width, sim.cam.height)
        if key not in rigs:
            rigs[key] = make_rig(*key)
            texes[key] = _make_texture(rgb)
        rig = rigs[key]
        errs, derr = marker_test(sim, rig, save_dir)
        s1, miss1 = summarize(errs)
        serr = sky_test(sim, scene, rig, texes[key], dots, save_dir)
        s2, miss2 = summarize(serr)
        worst = max([worst] + [math.hypot(*e) for e in errs + serr if e is not None])
        dd = np.abs(np.array(derr))
        print(f"{sim.camera_id:8}{sim.cam.hfov_deg:7.2f}{sim.cam.vfov_deg:7.2f}   {s1:<44}"
              f"{'max %.2f' % dd.max():<16}{s2}" + (f"  [{miss1 + miss2} unmatched]" if miss1 + miss2 else ""))
    conversion_table(scene)
    print(f"\nworst pixel error: {worst:.3f} px -> {'PASS' if worst < 0.25 else 'CHECK'} (limit 0.25 px)")


if __name__ == "__main__":
    main()
