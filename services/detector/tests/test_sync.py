"""The real-time policy, driven with a made-up clock."""
from detector.hub_source import Frame, FrameSync, decode_gray


def make(tolerance=0.1, max_age=0.5, min_cameras=2, max_wait=0.05, buffer_frames=8):
    return FrameSync(tolerance, max_age, min_cameras, max_wait, buffer_frames)


def push(sync, camera, ts, now=None):
    sync.push(Frame(camera, ts, b"jpeg"), ts + 0.005 if now is None else now)


def simulate(sync, cameras, seconds, step=0.005):
    """cameras: {name: (fps, phase_s, lag_s)}. Returns [(now, FrameSet)]."""
    events = []
    for name, (fps, phase, lag) in cameras.items():
        n = 0
        while n / fps + phase < seconds:
            events.append((n / fps + phase + lag, name, n / fps + phase))
            n += 1
    events.sort()
    taken, now = [], 0.0
    while now < seconds:
        while events and events[0][0] <= now:
            arrival, name, ts = events.pop(0)
            sync.push(Frame(name, ts, b"jpeg"), arrival)
        frames = sync.next_set(now)
        if frames is not None:
            taken.append((now, frames))
        now += step
    return taken


def test_frames_close_in_time_go_together():
    sync = make()
    for camera, ts in (("a", 1.00), ("b", 1.03), ("c", 1.06)):
        push(sync, camera, ts)
    frames = sync.next_set(1.07)
    assert set(frames.frames) == {"a", "b", "c"}
    assert frames.spread_s == 0.06 or abs(frames.spread_s - 0.06) < 1e-9
    assert abs(frames.ts - 1.03) < 1e-9


def test_a_frame_is_used_once():
    sync = make()
    push(sync, "a", 1.0)
    push(sync, "b", 1.0)
    assert sync.next_set(1.01) is not None
    assert sync.next_set(1.02) is None


def test_one_camera_is_not_enough():
    sync = make()
    push(sync, "a", 1.0)
    assert sync.next_set(1.01) is None
    assert "1 camera(s)" in sync.why_waiting()


def test_frames_too_far_apart_are_never_matched():
    sync = make(tolerance=0.1)
    push(sync, "a", 1.0)
    push(sync, "b", 1.3)
    assert sync.next_set(1.31) is None
    assert "300 ms apart" in sync.why_waiting()


def test_stale_frames_are_dropped_unprocessed():
    sync = make(max_age=0.5)
    push(sync, "a", 1.0)
    push(sync, "b", 1.0)
    assert sync.next_set(1.6) is None
    assert sync.stats["a"].stale == 1 and sync.stats["b"].stale == 1


def test_a_backlog_is_skipped_not_worked_through():
    sync = make()
    for n in range(5):                       # five frames each piled up while the CPU was busy
        push(sync, "a", 1.0 + 0.1 * n, now=1.45)
        push(sync, "b", 1.0 + 0.1 * n, now=1.45)
    frames = sync.next_set(1.45)
    assert frames.frames["a"].ts == 1.4 and frames.frames["b"].ts == 1.4     # the newest pair
    assert sync.next_set(1.46) is None                                       # nothing older is revisited
    assert sync.stats["a"].skipped == 4 and sync.stats["a"].used == 1


def test_a_full_buffer_drops_its_oldest_frame():
    sync = make(buffer_frames=3)
    for n in range(5):
        push(sync, "a", 1.0 + 0.01 * n)
    assert sync.stats["a"].overflow == 2


def test_a_ready_set_waits_briefly_for_a_camera_that_is_out_of_step():
    sync = make(max_wait=0.05)
    for camera in "abc":
        push(sync, camera, 0.90)
    assert set(sync.next_set(0.91).frames) == {"a", "b", "c"}
    push(sync, "a", 1.00)
    push(sync, "b", 1.00)
    assert sync.next_set(1.01) is None                 # c is alive and usually takes part: wait
    assert 0.0 < sync.wait_hint(1.02) <= 0.05
    push(sync, "c", 1.04, now=1.045)                   # its shutter fires 40 ms later
    assert set(sync.next_set(1.045).frames) == {"a", "b", "c"}


def test_the_wait_is_bounded():
    sync = make(max_wait=0.05)
    for camera in "abc":
        push(sync, camera, 0.90)
    sync.next_set(0.91)
    push(sync, "a", 1.00)
    push(sync, "b", 1.00)
    assert sync.next_set(1.01) is None
    assert sync.next_set(1.04) is None
    assert set(sync.next_set(1.07).frames) == {"a", "b"}        # patience ran out: go without c


def test_out_of_step_cameras_all_take_part():
    """Three free-running 10 fps cameras, shutters 33 ms apart: every tick has all three."""
    taken = simulate(make(max_wait=0.1), {"a": (10, 0.0, 0.01), "b": (10, 0.033, 0.01),
                                          "c": (10, 0.066, 0.01)}, seconds=3.0)
    assert len(taken) >= 27
    assert all(len(frames.frames) == 3 for _, frames in taken[1:])
    assert all(frames.spread_s <= 0.1 + 1e-9 for _, frames in taken)


def test_a_lagging_camera_does_not_make_the_others_late():
    """c delivers every frame 400 ms late. a and b must carry on in real time."""
    sync = make(max_wait=0.05)
    taken = simulate(sync, {"a": (10, 0.0, 0.01), "b": (10, 0.0, 0.01), "c": (10, 0.0, 0.40)},
                     seconds=4.0)
    assert len(taken) >= 36
    ages = [now - frames.ts for now, frames in taken]
    assert max(ages) <= 0.01 + 0.05 + 0.011            # link delay + one bounded wait + a step
    assert max(ages[-20:]) <= 0.021                    # ...and soon no waiting at all
    assert all("c" not in frames.frames for _, frames in taken[10:])
    assert sync.stats["c"].used <= 2 and sync.stats["c"].unmatched >= 30


def test_decode_gray():
    import io

    import numpy as np
    from PIL import Image

    rgb = np.zeros((360, 640, 3), dtype=np.uint8)
    rgb[100:200, 200:400] = (200, 100, 50)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=90)
    full = decode_gray(buf.getvalue())
    assert full.shape == (360, 640) and full.dtype == np.uint8
    assert abs(int(full[150, 300]) - 124) <= 3          # luma of (200, 100, 50)
    assert decode_gray(buf.getvalue(), reduce=2).shape == (180, 320)
    assert decode_gray(b"not a jpeg") is None
