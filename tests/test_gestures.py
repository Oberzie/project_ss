"""Unit tests for gestures.py.

Run from the project root:
    python -m unittest discover -s tests -v
"""

import contextlib
import importlib.util
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
from unittest import mock

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

import gestures  # noqa: E402
from gestures import (  # noqa: E402
    FIST, MIDDLE_FINGER, OPEN_PALM, PINCH, PINKY, POINT, RING_FINGER, THUMB_DOWN, THUMB_UP,
    VICTORY,
    GestureStabilizer, classify, fingers_up, pinch_level,
)

HAS_MEDIAPIPE = importlib.util.find_spec("mediapipe") is not None
HAS_CV2 = importlib.util.find_spec("cv2") is not None


# --------------------------------------------------------------------------
# Synthetic hand geometry
# --------------------------------------------------------------------------
# Hands are built in an "upright" maths frame: wrist at the origin, fingers
# pointing up (+y), hand size |wrist - middle MCP| = 1, thumb on the -x side.
# They are then rotated / mirrored / scaled and converted to image
# coordinates (normalised 0..1, y growing downward), like MediaPipe output.

MCP = {  # finger -> MCP position
    "index": (-0.25, 0.95), "middle": (0.0, 1.0),
    "ring": (0.22, 0.93), "pinky": (0.42, 0.82),
}
BONES = {  # finger -> lengths of proximal, middle, distal phalanx
    "index": (0.42, 0.25, 0.21), "middle": (0.47, 0.29, 0.23),
    "ring": (0.43, 0.27, 0.22), "pinky": (0.33, 0.19, 0.18),
}
FINGER_ORDER = ("index", "middle", "ring", "pinky")
THUMB_CMC = (-0.25, 0.2)
THUMB_BONES = (0.47, 0.32, 0.26)  # metacarpal, proximal, distal


def _add(p, v, k=1.0):
    return (p[0] + k * v[0], p[1] + k * v[1])


def _unit_angle(deg):
    return (math.cos(math.radians(deg)), math.sin(math.radians(deg)))


def _finger(name, state, spread_deg=0.0):
    """Return [MCP, PIP, DIP, TIP] of a long finger ('ext' or 'curl')."""
    mcp = MCP[name]
    base = math.degrees(math.atan2(mcp[1], mcp[0])) + spread_deg
    u = _unit_angle(base)
    l1, l2, l3 = BONES[name]
    if state == "ext":
        pip = _add(mcp, u, l1)
        dip = _add(pip, u, l2)
        tip = _add(dip, u, l3)
    else:  # curled into the palm: seen from the front the phalanges fold back
        pip = _add(mcp, u, 0.35 * l1)
        dip = _add(pip, u, -0.6 * l2)
        tip = _add(dip, u, -0.6 * l3)
    return [mcp, pip, dip, tip]


def _thumb(state):
    """Return [CMC, MCP, IP, TIP]; state is 'fold' or a pointing angle (deg)."""
    if state == "fold":  # lying across the curled fingers
        return [THUMB_CMC, (-0.42, 0.48), (-0.22, 0.72), (0.02, 0.82)]
    pts = [THUMB_CMC]
    for i, length in enumerate(THUMB_BONES):  # slight curve towards fingers
        pts.append(_add(pts[-1], _unit_angle(state - 5 * i), length))
    return pts


def make_hand(thumb="fold", index="curl", middle="curl", ring="curl",
              pinky="curl", spread=None):
    """Build 21 upright landmarks (maths frame) for the given finger states."""
    spread = spread or {}
    pts = [(0.0, 0.0)] + _thumb(thumb)
    for name, state in zip(FINGER_ORDER, (index, middle, ring, pinky)):
        pts += _finger(name, state, spread.get(name, 0.0))
    assert len(pts) == 21
    return pts


def closed_pinch_hand():
    """Thumb tip touching the index tip; middle/ring/pinky curled."""
    pts = make_hand()
    pts[1:5] = [THUMB_CMC, (-0.50, 0.50), (-0.58, 0.80), (-0.52, 1.08)]
    pts[5:9] = [MCP["index"], (-0.30, 1.20), (-0.40, 1.22), (-0.47, 1.12)]
    return pts


def to_image(pts, rotate=0.0, mirror=False, scale=0.2, center=(0.5, 0.5),
             aspect=1.0, kind="tuple3"):
    """Rotate (deg, CCW), mirror, scale and convert to image coordinates.

    ``aspect`` = frame width / height: x is divided by it, as MediaPipe
    normalises x by the width and y by the height.
    kind: 'tuple2', 'tuple3' or 'obj' (objects with .x/.y/.z).
    """
    c, s = math.cos(math.radians(rotate)), math.sin(math.radians(rotate))
    out = []
    for x, y in pts:
        x, y = x * c - y * s, x * s + y * c
        if mirror:
            x = -x
        xi = center[0] + x * scale / aspect
        yi = center[1] - y * scale
        if kind == "tuple2":
            out.append((xi, yi))
        elif kind == "obj":
            out.append(types.SimpleNamespace(x=xi, y=yi, z=0.0))
        else:
            out.append((xi, yi, 0.0))
    return out


# Upright poses for each gesture.
POSES = {
    OPEN_PALM: make_hand(120, "ext", "ext", "ext", "ext",
                         spread={"index": 6, "pinky": -8}),
    FIST: make_hand(),
    VICTORY: make_hand("fold", "ext", "ext", spread={"index": 8, "middle": -6}),
    POINT: make_hand("fold", "ext"),
    PINCH: make_hand(160, "ext"),           # "L" pose
    MIDDLE_FINGER: make_hand("fold", "curl", "ext"),
    PINKY: make_hand("fold", "curl", "curl", "curl", "ext"),
    RING_FINGER: make_hand("fold", "curl", "curl", "ext", "curl"),
    THUMB_UP: make_hand(95),                # fist, thumb straight up
    THUMB_DOWN: None,                       # built below (wrist on top)
}
THUMB_SIDEWAYS = make_hand(170)            # fist, thumb pointing sideways


def img(gesture_or_pts, **kw):
    pts = POSES[gesture_or_pts] if isinstance(gesture_or_pts, str) else gesture_or_pts
    return to_image(pts, **kw)


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------

class FingersUpTest(unittest.TestCase):
    def test_open_palm_all_up(self):
        self.assertEqual(fingers_up(img(OPEN_PALM)), [True] * 5)

    def test_fist_all_down(self):
        self.assertEqual(fingers_up(img(FIST)), [False] * 5)

    def test_point_and_victory(self):
        self.assertEqual(fingers_up(img(POINT)), [False, True, False, False, False])
        self.assertEqual(fingers_up(img(VICTORY)), [False, True, True, False, False])

    def test_point_formats(self):
        for kind in ("tuple2", "tuple3", "obj"):
            with self.subTest(kind=kind):
                self.assertEqual(fingers_up(img(PINCH, kind=kind)),
                                 [True, True, False, False, False])

    def test_wrong_length_raises(self):
        with self.assertRaises(ValueError):
            fingers_up([(0.0, 0.0)] * 5)


class ClassifyUprightTest(unittest.TestCase):
    def test_each_gesture_upright(self):
        for gesture in (OPEN_PALM, FIST, VICTORY, POINT, PINCH, THUMB_UP, MIDDLE_FINGER, PINKY, RING_FINGER):
            with self.subTest(gesture=gesture):
                self.assertEqual(classify(img(gesture)), gesture)

    def test_victory_with_thumb_out(self):
        hand = make_hand(130, "ext", "ext", spread={"index": 8, "middle": -6})
        self.assertEqual(classify(img(hand)), VICTORY)

    def test_closed_pinch_is_pinch(self):
        lm = img(closed_pinch_hand())
        self.assertEqual(classify(lm), PINCH)
        self.assertEqual(pinch_level(lm), 0.0)

    def test_thumb_up_and_down(self):
        # Fist with thumb sideways, forearm horizontal: rotate so thumb is up.
        self.assertEqual(classify(img(THUMB_SIDEWAYS, rotate=-90)), THUMB_UP)
        self.assertEqual(classify(img(THUMB_SIDEWAYS, rotate=90)), THUMB_DOWN)
        self.assertEqual(classify(img(THUMB_UP, rotate=180)), THUMB_DOWN)
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                self.assertEqual(classify(img(THUMB_SIDEWAYS, rotate=-90, mirror=mirror)),
                                 THUMB_UP)
                self.assertEqual(classify(img(THUMB_SIDEWAYS, rotate=90, mirror=mirror)),
                                 THUMB_DOWN)

    def test_ambiguous_poses_return_none(self):
        # Upright fist with thumb sideways: neither clearly up nor down.
        self.assertIsNone(classify(img(THUMB_SIDEWAYS)))
        # Three fingers up.
        self.assertIsNone(classify(img(make_hand("fold", "ext", "ext", "ext"))))
        # Pinky and index up ("rock" sign) is not a gesture.
        self.assertIsNone(classify(img(make_hand("fold", "ext", pinky="ext"))))
        # Only the pinky up is now its own gesture.
        self.assertEqual(classify(img(make_hand("fold", pinky="ext"))), PINKY)

    def test_middle_finger_with_thumb_out(self):
        self.assertEqual(classify(img(make_hand(130, "curl", "ext"))), MIDDLE_FINGER)

    def test_middle_finger_is_not_victory_or_point(self):
        self.assertEqual(classify(img(POSES[VICTORY])), VICTORY)
        self.assertEqual(classify(img(POSES[POINT])), POINT)
        self.assertEqual(classify(img(POSES[MIDDLE_FINGER])), MIDDLE_FINGER)

    def test_point_with_thumb_resting_alongside(self):
        # a relaxed thumb next to the index finger must not turn pointing into a pinch
        for angle in (95, 105, 115, 125, 135):
            for kw in ({}, {"rotate": 25}, {"mirror": True}, {"aspect": 16 / 9}):
                with self.subTest(angle=angle, **kw):
                    self.assertEqual(classify(img(make_hand(angle, "ext"), **kw),
                                              aspect=kw.get("aspect", 1.0)), POINT)

    def test_l_pose_is_still_pinch(self):
        for kw in ({}, {"rotate": 30}, {"mirror": True}):
            with self.subTest(**kw):
                self.assertEqual(classify(img(make_hand(160, "ext"), **kw)), PINCH)

    def test_pinky_with_thumb_out(self):
        self.assertEqual(classify(img(make_hand(130, "curl", "curl", "curl", "ext"))), PINKY)

    def test_bad_input_returns_none(self):
        self.assertIsNone(classify(None))
        self.assertIsNone(classify([(0.5, 0.5)] * 3))


class ClassifyRobustnessTest(unittest.TestCase):
    """Rotation, mirroring, scale and non-square frames must not matter."""

    GESTURES = (OPEN_PALM, FIST, VICTORY, POINT, PINCH, MIDDLE_FINGER, PINKY, RING_FINGER)

    def test_rotation_and_mirror(self):
        for gesture in self.GESTURES:
            for angle in (0, 30, 45, 90, -90, 135, 180):
                for mirror in (False, True):
                    with self.subTest(gesture=gesture, angle=angle, mirror=mirror):
                        lm = img(gesture, rotate=angle, mirror=mirror)
                        self.assertEqual(classify(lm), gesture)

    def test_closed_pinch_rotated_mirrored(self):
        for angle in (90, -90, 180):
            with self.subTest(angle=angle):
                lm = img(closed_pinch_hand(), rotate=angle, mirror=True)
                self.assertEqual(classify(lm), PINCH)

    def test_scale_invariance(self):
        for gesture in self.GESTURES + (THUMB_UP,):
            for scale in (0.05, 0.4):
                with self.subTest(gesture=gesture, scale=scale):
                    self.assertEqual(classify(img(gesture, scale=scale)), gesture)

    def test_wide_frame_with_aspect(self):
        aspect = 16 / 9
        for gesture in self.GESTURES:
            for angle in (0, 90, 45):
                with self.subTest(gesture=gesture, angle=angle):
                    lm = img(gesture, rotate=angle, mirror=True, aspect=aspect)
                    self.assertEqual(classify(lm, aspect=aspect), gesture)


class PinchLevelTest(unittest.TestCase):
    def _with_gap(self, gap):
        """L-pose with the thumb tip placed `gap` hand sizes from the index tip."""
        pts = list(POSES[PINCH])
        tip = pts[8]
        pts[4] = (tip[0] - gap, tip[1])
        return img(pts)

    def test_monotonic_and_clamped(self):
        gaps = [i * 0.05 for i in range(31)]  # 0 .. 1.5 hand sizes
        levels = [pinch_level(self._with_gap(g)) for g in gaps]
        for a, b in zip(levels, levels[1:]):
            self.assertLessEqual(a, b + 1e-9)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in levels))
        self.assertEqual(levels[0], 0.0)     # touching
        self.assertEqual(levels[2], 0.0)     # 0.10 < 0.15
        self.assertEqual(levels[-1], 1.0)    # 1.5 > 1.0

    def test_linear_mapping(self):
        self.assertAlmostEqual(pinch_level(self._with_gap(0.575)), 0.5, places=6)
        self.assertAlmostEqual(pinch_level(self._with_gap(1.0)), 1.0, places=6)


class StabilizerTest(unittest.TestCase):
    def test_fires_once_after_hold_frames(self):
        st = GestureStabilizer(hold_frames=6, cooldown_s=1.0)
        out = [st.update(FIST, 10 + i * 0.03) for i in range(30)]
        self.assertEqual(out[:5], [None] * 5)
        self.assertEqual(out[5], FIST)
        self.assertEqual(out[6:], [None] * 24)  # held: never refires

    def test_progress_and_current(self):
        st = GestureStabilizer(hold_frames=4)
        self.assertEqual(st.progress, 0.0)
        self.assertIsNone(st.current)
        for i in range(1, 7):
            st.update(VICTORY, i * 0.03)
            self.assertAlmostEqual(st.progress, min(1.0, i / 4))
            self.assertEqual(st.current, VICTORY)
        st.update(None, 1.0)
        self.assertEqual(st.progress, 0.0)
        self.assertIsNone(st.current)

    def test_rearms_after_change(self):
        st = GestureStabilizer(hold_frames=3, cooldown_s=1.0)
        fired = [st.update(FIST, 0.1 * i) for i in range(3)]
        self.assertEqual(fired[-1], FIST)
        st.update(None, 1.0)  # hand disappears
        fired = [st.update(FIST, 2.0 + 0.1 * i) for i in range(3)]
        self.assertEqual(fired, [None, None, FIST])

    def test_cooldown(self):
        st = GestureStabilizer(hold_frames=2, cooldown_s=1.0)
        self.assertEqual([st.update(FIST, t) for t in (0.0, 0.1)], [None, FIST])
        # A new gesture held during the cooldown does not fire yet ...
        times = [0.2 + 0.1 * i for i in range(15)]  # 0.2 .. 1.6
        out = [st.update(OPEN_PALM, t) for t in times]
        fired_at = [t for t, g in zip(times, out) if g is not None]
        # ... but fires exactly once, as soon as the cooldown has passed.
        self.assertEqual(len(fired_at), 1)
        self.assertGreaterEqual(fired_at[0], 1.1 - 1e-9)
        self.assertLess(fired_at[0], 1.2)
        self.assertEqual(out[times.index(fired_at[0])], OPEN_PALM)

    def test_never_returns_pinch(self):
        st = GestureStabilizer(hold_frames=2, cooldown_s=0.0)
        out = [st.update(PINCH, i) for i in range(20)]
        self.assertEqual(out, [None] * 20)
        self.assertEqual(st.progress, 0.0)

    def test_pinch_resets_streak(self):
        st = GestureStabilizer(hold_frames=4, cooldown_s=0.0)
        seq = [FIST] * 3 + [PINCH] + [FIST] * 4
        out = [st.update(g, i) for i, g in enumerate(seq)]
        self.assertEqual(out, [None] * 7 + [FIST])

    def test_flicker_does_not_fire(self):
        st = GestureStabilizer(hold_frames=3, cooldown_s=0.0)
        seq = [FIST, POINT] * 10
        self.assertEqual([st.update(g, i) for i, g in enumerate(seq)], [None] * 20)

    def test_hold_one_frame_and_reset(self):
        st = GestureStabilizer(hold_frames=1, cooldown_s=0.0)
        self.assertEqual(st.update(THUMB_UP, 0.0), THUMB_UP)
        self.assertIsNone(st.update(THUMB_UP, 0.1))
        st.reset()
        self.assertEqual(st.progress, 0.0)
        self.assertEqual(st.update(THUMB_UP, 0.2), THUMB_UP)


class LazyImportTest(unittest.TestCase):
    """The pure-Python part must work without cv2 / mediapipe."""

    def _run(self, code):
        proc = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_DIR,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_import_does_not_load_heavy_modules(self):
        out = self._run("import sys, gestures\n"
                        "print('mediapipe' in sys.modules, 'cv2' in sys.modules)")
        self.assertEqual(out.split(), ["False", "False"])

    def test_works_with_mediapipe_blocked(self):
        hand = json.dumps(img(FIST))
        code = (
            "import sys\n"
            "sys.modules['mediapipe'] = None\n"   # makes 'import mediapipe' fail
            "sys.modules['cv2'] = None\n"
            "import gestures\n"
            f"lm = {hand}\n"
            "print(gestures.classify(lm))\n"
            "print(gestures.GestureStabilizer(hold_frames=1).update('FIST', 0.0))\n"
            "try:\n"
            "    gestures.HandTracker('missing.task')\n"
            "except ImportError:\n"
            "    print('ImportError')\n"
        )
        self.assertEqual(self._run(code).split(), ["FIST", "FIST", "ImportError"])


class EnsureModelTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "models", "hand_landmarker.task")

    def tearDown(self):
        self.tmp.cleanup()

    def _quiet(self, func, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return func(*args)

    def test_downloads_when_missing(self):
        payload = b"m" * (150 * 1024)
        with mock.patch.object(gestures.urllib.request, "urlopen",
                               return_value=io.BytesIO(payload)) as urlopen:
            self.assertEqual(self._quiet(gestures.ensure_model, self.path), self.path)
        urlopen.assert_called_once()
        self.assertEqual(urlopen.call_args[0][0], gestures.MODEL_URL)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), payload)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["hand_landmarker.task"])

    def test_existing_model_is_kept(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as f:
            f.write(b"x" * (200 * 1024))
        with mock.patch.object(gestures.urllib.request, "urlopen") as urlopen:
            self._quiet(gestures.ensure_model, self.path)
        urlopen.assert_not_called()

    def test_tiny_file_is_redownloaded(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as f:
            f.write(b"<html>error</html>")
        with mock.patch.object(gestures.urllib.request, "urlopen",
                               return_value=io.BytesIO(b"m" * (120 * 1024))):
            self._quiet(gestures.ensure_model, self.path)
        self.assertEqual(os.path.getsize(self.path), 120 * 1024)

    def test_failure_raises_runtime_error_with_url(self):
        err = urllib.error.URLError("no network")
        with mock.patch.object(gestures.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as ctx:
                self._quiet(gestures.ensure_model, self.path)
        self.assertIn(gestures.MODEL_URL, str(ctx.exception))
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(os.listdir(os.path.dirname(self.path)), [])  # no temp left

    def test_truncated_download_fails(self):
        with mock.patch.object(gestures.urllib.request, "urlopen",
                               return_value=io.BytesIO(b"short")):
            with self.assertRaises(RuntimeError):
                self._quiet(gestures.ensure_model, self.path)
        self.assertFalse(os.path.exists(self.path))


@unittest.skipUnless(HAS_MEDIAPIPE, "mediapipe not installed")
class MediaPipeApiTest(unittest.TestCase):
    """Check the Tasks API names used by HandTracker exist in this version."""

    def test_tasks_api_names(self):
        import mediapipe as mp
        import numpy as np
        from mediapipe.tasks.python import BaseOptions, vision

        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_buffer=b"not-a-model"),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=0.6,
            min_hand_presence_confidence=0.6,
            min_tracking_confidence=0.5,
        )
        self.assertEqual(options.running_mode, vision.RunningMode.VIDEO)
        self.assertTrue(callable(vision.HandLandmarker.create_from_options))
        self.assertTrue(callable(vision.HandLandmarker.detect_for_video))
        image = mp.Image(image_format=mp.ImageFormat.SRGB,
                         data=np.zeros((8, 8, 3), dtype=np.uint8))
        self.assertEqual((image.width, image.height), (8, 8))

    def test_connections_match(self):
        from mediapipe.tasks.python import vision
        mp_conn = {(c.start, c.end) for c in vision.HandLandmarksConnections.HAND_CONNECTIONS}
        self.assertEqual(mp_conn, set(gestures.HAND_CONNECTIONS))


@unittest.skipUnless(HAS_MEDIAPIPE and HAS_CV2, "mediapipe / cv2 not installed")
class HandTrackerLogicTest(unittest.TestCase):
    """HandTracker.process/draw with a fake detector (the real model cannot
    be downloaded in the test environment)."""

    class FakeDetector:
        def __init__(self, hand):
            self.hand = hand
            self.timestamps = []
            self.closed = False

        def detect_for_video(self, image, ts):
            self.timestamps.append(ts)
            if self.hand is None:
                return types.SimpleNamespace(hand_landmarks=[], handedness=[])
            return types.SimpleNamespace(
                hand_landmarks=[self.hand],
                handedness=[[types.SimpleNamespace(category_name="Right")]])

        def close(self):
            self.closed = True

    def _tracker(self, hand):
        import cv2
        import mediapipe as mp
        tracker = gestures.HandTracker.__new__(gestures.HandTracker)
        tracker._cv2, tracker._mp = cv2, mp
        tracker._detector = self.FakeDetector(hand)
        tracker._connections = list(gestures.HAND_CONNECTIONS)
        tracker._last_ts = -1
        tracker.handedness, tracker.aspect = None, 1.0
        return tracker

    def test_process_and_timestamps(self):
        import numpy as np
        hand = img(OPEN_PALM, kind="obj")
        tracker = self._tracker(hand)
        detector = tracker._detector
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        for ts in (100, 100, 50, 200.7):
            lm = tracker.process(frame, ts)
        self.assertEqual(detector.timestamps, [100, 101, 102, 200])
        self.assertEqual(len(lm), 21)
        self.assertEqual((lm[8].x, lm[8].y), (hand[8].x, hand[8].y))
        self.assertEqual(lm[8][:2], (hand[8].x, hand[8].y))  # tuple access too
        self.assertEqual(tracker.handedness, "Right")
        self.assertAlmostEqual(tracker.aspect, 640 / 480)
        tracker.close()
        tracker.close()  # second close is harmless
        self.assertTrue(detector.closed)

    def test_process_no_hand(self):
        import numpy as np
        tracker = self._tracker(None)
        self.assertIsNone(tracker.process(np.zeros((10, 10, 3), np.uint8), 1))
        self.assertIsNone(tracker.handedness)

    def test_draw(self):
        import numpy as np
        tracker = self._tracker(None)
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        self.assertIs(tracker.draw(frame, None), frame)
        self.assertEqual(int(frame.sum()), 0)
        tracker.draw(frame, img(OPEN_PALM))
        self.assertGreater(int(frame.sum()), 0)


if __name__ == "__main__":
    unittest.main()
