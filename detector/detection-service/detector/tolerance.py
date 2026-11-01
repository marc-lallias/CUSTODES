"""What a voxel size forgives.

An object is found where rays from different cameras pass through the SAME
voxel. If a camera's position or aim is slightly wrong, its ray is shifted
sideways; as long as the shift is small next to the voxel, it still passes
through the right one. So the voxel size is the tolerance knob:

    bigger voxels  -> sloppier calibration still works, positions get coarser
    smaller voxels -> sharper positions, calibration has to be that much better

The same budget is spent by three things, and they add up:

    position   the camera is not exactly where the hub says        metres
    angle      it does not point exactly where the hub says        degrees, grows with range
    time       two cameras' frames are not from the same instant   the object moved meanwhile

The figure shown everywhere is HALF A VOXEL: every camera's ray off by
voxel/2 where it passes the object. It is a working limit, not a cliff.
Measured with single-pixel objects, the worst case (tools/tolerance_sweep.py,
docs/tolerance_sweep.png), share of objects still found:

    every ray off by        1/4 voxel   1/2 voxel   1 voxel   2 voxels
    2 cameras, both agree      98%         88%        58%       36%
    4 cameras, 3 agree        100%         92%        41%       11%     (the default)
    3 cameras, all agree       89%         52%        13%        3%

The curve is the same at every voxel size, so doubling the voxel doubles what
is forgiven. Note the last row: insisting that ALL cameras agree
(min_agreement: 1.0) halves the tolerance.

Run `python -m detector.tolerance --voxel 10 --range 2000` for a quick table.
"""
from __future__ import annotations

import math

# Fraction of a voxel a ray may be displaced by. See the module docstring.
TOLERANCE_FRACTION = 0.5


def position_tolerance_m(voxel_size: float) -> float:
    """How far off a camera position may be."""
    return TOLERANCE_FRACTION * voxel_size


def angle_tolerance_deg(voxel_size: float, range_m: float) -> float:
    """How far off a camera's aim may be, for an object `range_m` away."""
    if range_m <= 0:
        return 90.0
    return math.degrees(math.atan2(TOLERANCE_FRACTION * voxel_size, range_m))


def max_speed_mps(voxel_size: float, sync_tolerance_s: float) -> float:
    """Fastest object that two frames `sync_tolerance_s` apart still agree on."""
    if sync_tolerance_s <= 0:
        return math.inf
    return TOLERANCE_FRACTION * voxel_size / sync_tolerance_s


def pixel_angle_rad(fov_deg: float, width: int) -> float:
    """Angle one pixel covers at the middle of the image."""
    return 2.0 * math.tan(math.radians(fov_deg) / 2.0) / max(1, width)


def auto_ray_block(voxel_size: float, range_m: float, fov_deg: float, width: int,
                   max_block: int = 8) -> int:
    """Largest tile (pixels) whose footprint at `range_m` still fits in a voxel.

    No point casting rays finer than the voxels they land in. With 10 m voxels
    and a 640 px, 90 degree camera reaching 2 km, a pixel is already 6 m wide
    out there, so this returns 1. With 40 m voxels it returns 6: 36x fewer rays.
    """
    footprint = max(range_m, 1.0) * pixel_angle_rad(fov_deg, width)
    return int(min(max_block, max(1, math.floor(voxel_size / footprint))))


def useful_range_m(voxel_size: float, fov_deg: float, width: int, block: int = 1) -> float:
    """Beyond this distance one ray's footprint is wider than a voxel, so rays
    from two cameras can straddle the object's voxel without sharing it."""
    return voxel_size / (pixel_angle_rad(fov_deg, width) * max(1, block))


def voxel_size_for(position_error_m: float = 0.0, angle_error_deg: float = 0.0,
                   range_m: float = 0.0, speed_mps: float = 0.0,
                   sync_tolerance_s: float = 0.0) -> float:
    """The other way round: the smallest voxel that forgives these errors."""
    shift = (position_error_m
             + range_m * math.tan(math.radians(angle_error_deg))
             + speed_mps * sync_tolerance_s)
    return shift / TOLERANCE_FRACTION


def describe(voxel_size: float, sync_tolerance_s: float, cameras: list[dict]) -> dict:
    """Everything the dashboard and the viewer show about tolerance.

    `cameras` is a list of {camera_id, name, range_m, fov_deg, width, block}.
    The headline angle is the tightest one, i.e. the camera that sees furthest.
    """
    per_camera = []
    for cam in cameras:
        angle = angle_tolerance_deg(voxel_size, cam["range_m"])
        pixel_deg = math.degrees(pixel_angle_rad(cam["fov_deg"], cam["width"]))
        per_camera.append({
            "camera_id": cam["camera_id"],
            "name": cam.get("name", cam["camera_id"]),
            "range_m": round(cam["range_m"], 1),
            "angle_deg": round(angle, 4),
            "pixels": round(angle / pixel_deg, 2) if pixel_deg else None,
            "ray_block": cam.get("block", 1),
            "useful_range_m": round(useful_range_m(voxel_size, cam["fov_deg"], cam["width"],
                                                   cam.get("block", 1)), 1),
        })
    tightest = min(per_camera, key=lambda c: c["angle_deg"], default=None)
    out = {
        "voxel_size_m": voxel_size,
        "position_m": round(position_tolerance_m(voxel_size), 3),
        "angle_deg": tightest["angle_deg"] if tightest else None,
        "angle_at_range_m": tightest["range_m"] if tightest else None,
        "sync_s": sync_tolerance_s,
        "max_speed_mps": round(max_speed_mps(voxel_size, sync_tolerance_s), 1),
        "cameras": per_camera,
    }
    out["summary"] = summary(out)
    return out


def summary(tol: dict) -> str:
    """One line a human can read on the dashboard."""
    text = f"{tol['voxel_size_m']:g} m voxels tolerate: camera position ±{tol['position_m']:g} m"
    if tol.get("angle_deg") is not None:
        text += f", aim ±{tol['angle_deg']:.2f}° at {tol['angle_at_range_m']:g} m"
    if math.isfinite(tol["max_speed_mps"]):
        text += f", objects up to {tol['max_speed_mps']:g} m/s at {tol['sync_s'] * 1000:g} ms sync"
    return text


def _main() -> None:
    import argparse

    p = argparse.ArgumentParser(description="What does a voxel size tolerate?")
    p.add_argument("--voxel", type=float, nargs="+", default=[5, 10, 20, 40])
    p.add_argument("--range", type=float, default=2000.0, help="distance to the object, metres")
    p.add_argument("--sync", type=float, default=0.1, help="sync tolerance, seconds")
    p.add_argument("--fov", type=float, default=90.0)
    p.add_argument("--width", type=int, default=640)
    args = p.parse_args()
    print(f"object {args.range:g} m away, {args.width} px / {args.fov:g}° camera, "
          f"{args.sync * 1000:g} ms sync tolerance")
    print(f"{'voxel':>7} {'position':>10} {'aim':>9} {'aim':>8} {'max speed':>10} {'ray tile':>9}")
    pixel_deg = math.degrees(pixel_angle_rad(args.fov, args.width))
    for voxel in args.voxel:
        angle = angle_tolerance_deg(voxel, args.range)
        print(f"{voxel:>5g} m {position_tolerance_m(voxel):>7g} m  {angle:>7.3f}° "
              f"{angle / pixel_deg:>6.1f}px {max_speed_mps(voxel, args.sync):>7g} m/s "
              f"{auto_ray_block(voxel, args.range, args.fov, args.width):>6d} px")


if __name__ == "__main__":
    _main()
