#A class to manage a scene

def generate_synthetic_scene(out_dir: str,
                             n_cameras: int = 4,
                             n_frames: int = 60,
                             width: int = 640,
                             height: int = 480,
                             fov_deg: float = 90.0,
                             fps: float = 30.0,
                             write_images: bool = True,
                             write_video: bool = True) -> None:
    """
    Creates `n_cameras` recordings of a bright dot moving along a straight
    line high up in the sky, plus a metadata.json. Cameras sit on a wide
    ground ring all pointing up at the path.

    By default writes BOTH per-frame images (e.g. cam0_0000.png ...) and a
    video (cam0.mp4) per camera, so you can test either pipeline mode. The
    metadata entries include both image_file and video_file, plus an explicit
    timestamp in seconds since the recording started.

    Keeping cameras well below the voxel grid (which we'll place at z~2000)
    avoids the "ray entry face" artifact.
    """
    try:
        import cv2
    except ImportError:
        print("ERROR: OpenCV (cv2) is required for synthetic scene generation.",
              file=sys.stderr)
        sys.exit(1)

    os.makedirs(out_dir, exist_ok=True)
    if write_images:
        os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)

    obj_start = np.array([-300, -200, 2100], dtype=np.float32)
    obj_end   = np.array([ 300,  200, 1900], dtype=np.float32)

    target = 0.5 * (obj_start + obj_end)
    cam_positions = []
    cam_yaws = []
    cam_pitches = []
    radius = 1500.0
    for i in range(n_cameras):
        theta = 2.0 * math.pi * i / n_cameras
        cx = radius * math.cos(theta)
        cy = radius * math.sin(theta)
        cz = 0.0
        cam_positions.append([cx, cy, cz])

        d = target - np.array([cx, cy, cz], dtype=np.float32)
        d /= np.linalg.norm(d)
        pitch_deg = math.degrees(math.acos(np.clip(-d[2], -1.0, 1.0)))
        yaw_deg = math.degrees(math.atan2(-d[0], d[1]))
        cam_yaws.append(yaw_deg)
        cam_pitches.append(pitch_deg)

    metadata = []
    for cam_idx in range(n_cameras):
        video_file = f"cam{cam_idx}.mp4"
        full_video_path = os.path.join(out_dir, video_file)
        writer = None
        if write_video:
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(full_video_path, fourcc, fps, (width, height))

        cam_pos = np.array(cam_positions[cam_idx], dtype=np.float32)
        yaw = cam_yaws[cam_idx]
        pitch = cam_pitches[cam_idx]
        roll = 0.0

        R = rotation_matrix_yaw_pitch_roll(yaw, pitch, roll)
        focal = (width * 0.5) / math.tan(math.radians(fov_deg) * 0.5)

        for f_idx in range(n_frames):
            t = f_idx / max(1, n_frames - 1)
            obj_pos = obj_start * (1.0 - t) + obj_end * t

            v_world = obj_pos - cam_pos
            v_cam = R.T @ v_world
            img = np.zeros((height, width, 3), dtype=np.uint8)
            if v_cam[2] < -1e-3:
                u = focal * v_cam[0] / (-v_cam[2]) + 0.5 * width
                v_pix = -focal * v_cam[1] / (-v_cam[2]) + 0.5 * height
                ui = int(round(u))
                vi = int(round(v_pix))
                if 0 <= ui < width and 0 <= vi < height:
                    cv2.circle(img, (ui, vi), 6, (255, 255, 255), -1)

            noise = np.random.randint(0, 3, img.shape, dtype=np.uint8)
            img = cv2.add(img, noise)

            if writer is not None:
                writer.write(img)

            image_file = ""
            if write_images:
                image_file = f"images/cam{cam_idx}_{f_idx:05d}.png"
                cv2.imwrite(os.path.join(out_dir, image_file), img)

            # All cameras start their clocks together at t=0, so cam0 frame 5
            # and cam1 frame 5 share a timestamp -- the natural synchronisation
            # that synthetic UE captures give you for free.
            timestamp = f_idx / fps

            metadata.append({
                "camera_index": cam_idx,
                "frame_index": f_idx,
                "timestamp": timestamp,
                "image_file": image_file,
                "video_file": video_file if write_video else "",
                "camera_position": cam_positions[cam_idx],
                "yaw": yaw,
                "pitch": pitch,
                "roll": roll,
                "fov_degrees": fov_deg,
            })

        if writer is not None:
            writer.release()
            print(f"[Sim] Wrote {full_video_path}")
        if write_images:
            print(f"[Sim] Wrote {n_frames} images for cam{cam_idx}")

    with open(os.path.join(out_dir, "metadata.json"), "w") as f:
        json.dump(metadata, f, indent=2)
    print(f"[Sim] Wrote {os.path.join(out_dir, 'metadata.json')}")
    print(f"[Sim] Object travelled from {obj_start.tolist()} to {obj_end.tolist()}")
