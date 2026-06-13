# Toolset to generate basique test set

"""
generate_test_data.py
=====================

Produces a synthetic capture you can feed straight into sky_object_finder.py
to test the pipeline without needing Unreal Engine.

What it makes
-------------
  ./sim_data/
      metadata.json          one JSON entry per (camera, frame)
      cam0.mp4 ... camN.mp4  one video per camera (for --mode video)
      images/cam0_00000.png, cam0_00001.png, ...
                             one image per frame    (for --mode image)

The scene: a bright dot flies along a straight line through the sky at
roughly z=2000, viewed by 4 ground cameras placed on a ring of radius 1500.
All cameras share a synchronised clock so timestamps are exactly
frame_index / fps -- this is what synthetic UE data gives you for free.

Usage
-----
    python generate_test_data.py
    python generate_test_data.py --cameras 6 --frames 60 --out my_scene
"""

from __future__ import annotations

import argparse

from sky_object_finder import generate_synthetic_scene


def main():
    # TODO: Only keep parameters that are actually used by generate_synthetic_scene
    # --directory, --cameras_number, --spot-number, --squar-side
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="./sim_data",
                    help="Output directory (default: ./sim_data)")
    ap.add_argument("--cameras", type=int, default=4,
                    help="Number of cameras on the ground ring")
    ap.add_argument("--frames", type=int, default=40,
                    help="Number of frames per camera")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--fov", type=float, default=90.0,
                    help="Horizontal FOV in degrees")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--no-images", action="store_true",
                    help="Skip per-frame PNGs (only write videos)")
    ap.add_argument("--no-video", action="store_true",
                    help="Skip MP4s (only write per-frame PNGs)")
    args = ap.parse_args()

    generate_synthetic_scene(
        out_dir=args.out,
        n_cameras=args.cameras,
        n_frames=args.frames,
        width=args.width,
        height=args.height,
        fov_deg=args.fov,
        fps=args.fps,
        write_images=not args.no_images,
        write_video=not args.no_video,
    )
    print()
    print(f"Done. Test data is in: {args.out}")
    print(f"Next: run sky_object_finder.py against it. Example:")
    print(f"  python sky_object_finder.py "
          f"--metadata {args.out}/metadata.json --data-dir {args.out} "
          f"--grid-center 0 0 2000 --grid-size 200 --voxel-size 10 "
          f"--motion-threshold 20")


if __name__ == "__main__":
    main()
