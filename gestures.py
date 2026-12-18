"""Hand-gesture recognition for the gesture-control app.

This module turns MediaPipe hand landmarks into discrete gestures.

* Pure-Python part (no third-party imports): ``fingers_up``, ``classify``,
  ``pinch_level`` and ``GestureStabilizer``. These work on any sequence of
  21 points, where each point has ``.x``/``.y`` attributes or is an
  ``(x, y)`` / ``(x, y, z)`` tuple.
* Camera part: ``HandTracker`` wraps the MediaPipe Tasks ``HandLandmarker``.
  ``cv2`` and ``mediapipe`` are imported lazily inside it, so the rest of the
  module can be imported (and unit-tested) without them.

Landmark indices (MediaPipe hand model)::

    0 wrist
    1-4   thumb  (CMC, MCP, IP, TIP)
    5-8   index  (MCP, PIP, DIP, TIP)
    9-12  middle (MCP, PIP, DIP, TIP)
    13-16 ring   (MCP, PIP, DIP, TIP)
    17-20 pinky  (MCP, PIP, DIP, TIP)

All rules are distance based and normalised by the hand size
(distance wrist -> middle-finger MCP), so they do not depend on hand
rotation, on left/right hand or on whether the image is mirrored.
"""

from __future__ import annotations

import math
import os
import tempfile
import urllib.request
from collections import namedtuple

# --------------------------------------------------------------------------
# Public constants
# --------------------------------------------------------------------------

OPEN_PALM = "OPEN_PALM"
FIST = "FIST"
THUMB_UP = "THUMB_UP"
THUMB_DOWN = "THUMB_DOWN"
VICTORY = "VICTORY"
POINT = "POINT"
PINCH = "PINCH"
MIDDLE_FINGER = "MIDDLE_FINGER"
PINKY = "PINKY"
RING_FINGER = "RING_FINGER"

MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)
MIN_MODEL_BYTES = 100 * 1024  # a smaller file is treated as broken/incomplete

# Landmark indices used below.
WRIST = 0
THUMB_MCP, THUMB_IP, THUMB_TIP = 2, 3, 4
INDEX_MCP, INDEX_TIP = 5, 8
MIDDLE_MCP = 9
RING_MCP = 13
PINKY_MCP = 17
# (PIP, TIP) pairs of the four long fingers: index, middle, ring, pinky.
FINGER_JOINTS = ((6, 8), (10, 12), (14, 16), (18, 20))
PALM_POINTS = (WRIST, INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)

# Bone connections of the hand skeleton (same set as MediaPipe's
# HandLandmarksConnections.HAND_CONNECTIONS); used for drawing.
HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),            # thumb
    (0, 5), (5, 6), (6, 7), (7, 8),            # index
    (5, 9), (9, 10), (10, 11), (11, 12),       # middle
    (9, 13), (13, 14), (14, 15), (15, 16),     # ring
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),  # pinky + palm edge
)

# --------------------------------------------------------------------------
# Tunable thresholds (all in units of "hand size" = |wrist - middle MCP|)
# --------------------------------------------------------------------------

# A long finger is extended if its tip is farther from the wrist than its PIP
# joint by at least this much. Typical values: extended ~ +0.35..0.5,
# curled into a fist ~ -0.3.
FINGER_MARGIN = 0.10
# The thumb is extended if its tip is at least this far from the palm centre
# (mean of wrist and the four MCPs). Open palm ~0.9, thumb across a fist ~0.15.
THUMB_PALM_DIST = 0.50
# THUMB_UP / THUMB_DOWN: the thumb tip must be this far above (or below)
# every one of wrist + four MCPs, and the thumb must point mostly vertically.
THUMB_VERTICAL_MARGIN = 0.15
# "Closed" pinch: thumb tip touching the index tip while the index tip still
# reaches away from the palm (unlike a fist). Keeps PINCH alive at volume 0.
PINCH_CLOSED_DIST = 0.35
# "L" pinch vs pointing: the thumb must be spread away from the index finger
# (angle between them and distance from the index knuckle); a thumb resting
# alongside the index finger still counts as pointing.
L_MIN_ANGLE_DEG = 35.0
L_MIN_DIST = 0.80
INDEX_REACH_MIN = 1.0
# pinch_level(): thumb-index tip distance mapped linearly from MIN..MAX to 0..1.
PINCH_MIN = 0.15
PINCH_MAX = 1.0

# A plain landmark point. It is a tuple *and* has .x/.y/.z attributes.
Point = namedtuple("Point", "x y z")


# --------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------

def _xy(p, aspect: float = 1.0) -> tuple[float, float]:
    """Return (x, y) of a landmark given as an object with .x/.y or a tuple.

    ``aspect`` (frame width / height) rescales x so that distances measured on
    MediaPipe's normalised coordinates are not distorted by a non-square frame.
    """
    if hasattr(p, "x"):
        x, y = p.x, p.y
    else:
        x, y = p[0], p[1]
    return float(x) * aspect, float(y)


def _points(lm, aspect: float = 1.0) -> list[tuple[float, float]]:
    """Convert a 21-landmark sequence into a list of (x, y) tuples."""
    if lm is None or len(lm) < 21:
        raise ValueError("expected a sequence of 21 hand landmarks")
    return [_xy(p, aspect) for p in lm[:21]]


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _hand_size(pts: list[tuple[float, float]]) -> float:
    """Hand size = distance wrist -> middle-finger MCP (never zero)."""
    return max(_dist(pts[WRIST], pts[MIDDLE_MCP]), 1e-6)


def _palm_center(pts: list[tuple[float, float]]) -> tuple[float, float]:
    xs = [pts[i][0] for i in PALM_POINTS]
    ys = [pts[i][1] for i in PALM_POINTS]
    return sum(xs) / len(xs), sum(ys) / len(ys)


# --------------------------------------------------------------------------
# Gesture recognition
# --------------------------------------------------------------------------

def fingers_up(lm, aspect: float = 1.0) -> list[bool]:
    """Return [thumb, index, middle, ring, pinky] extension flags.

    Rotation / mirror / handedness independent:
    * long finger: (|wrist-TIP| - |wrist-PIP|) / size > FINGER_MARGIN
    * thumb: |palm_centre-THUMB_TIP| / size > THUMB_PALM_DIST
    """
    pts = _points(lm, aspect)
    size = _hand_size(pts)
    wrist = pts[WRIST]

    thumb = _dist(pts[THUMB_TIP], _palm_center(pts)) / size > THUMB_PALM_DIST
    result = [thumb]
    for pip, tip in FINGER_JOINTS:
        reach = (_dist(wrist, pts[tip]) - _dist(wrist, pts[pip])) / size
        result.append(reach > FINGER_MARGIN)
    return result


def _thumb_direction(pts: list[tuple[float, float]], size: float) -> str | None:
    """Return 'up', 'down' or None depending on where the thumb points.

    Image y grows downward, so "up" means a smaller y.
    """
    tip = pts[THUMB_TIP]
    dx = tip[0] - pts[THUMB_MCP][0]
    dy = tip[1] - pts[THUMB_MCP][1]
    if abs(dy) <= abs(dx):  # thumb is more horizontal than vertical
        return None
    ref_ys = [pts[i][1] for i in PALM_POINTS]
    margin = THUMB_VERTICAL_MARGIN * size
    if tip[1] < min(ref_ys) - margin:
        return "up"
    if tip[1] > max(ref_ys) + margin:
        return "down"
    return None


def _thumb_spread_from_index(pts, size) -> bool:
    """True when the thumb points away from the index finger (an "L")."""
    import math
    t, tm = pts[THUMB_TIP], pts[THUMB_MCP]
    im, it = pts[INDEX_MCP], pts[INDEX_TIP]
    tv = (t[0] - tm[0], t[1] - tm[1])
    iv = (it[0] - im[0], it[1] - im[1])
    norm = math.hypot(*tv) * math.hypot(*iv)
    if norm == 0:
        return False
    cos = max(-1.0, min(1.0, (tv[0] * iv[0] + tv[1] * iv[1]) / norm))
    angle = math.degrees(math.acos(cos))
    return angle >= L_MIN_ANGLE_DEG and _dist(t, im) / size >= L_MIN_DIST


def classify(lm, aspect: float = 1.0) -> str | None:
    """Classify a hand pose into one of the gesture constants (or None)."""
    if lm is None or len(lm) < 21:
        return None
    pts = _points(lm, aspect)
    size = _hand_size(pts)
    thumb, index, middle, ring, pinky = fingers_up(lm, aspect)

    if thumb and index and middle and ring and pinky:
        return OPEN_PALM
    if index and middle and not ring and not pinky:
        return VICTORY  # thumb may be either way
    if middle and not index and not ring and not pinky:
        return MIDDLE_FINGER  # only the middle finger up; thumb may be either way
    if pinky and not index and not middle and not ring:
        return PINKY  # only the little finger up; thumb may be either way
    if ring and not index and not middle and not pinky:
        return RING_FINGER  # only the ring finger up; thumb may be either way

    if middle or ring or pinky:
        return None  # every remaining gesture needs these three folded

    # Closed pinch: thumb tip touches the index tip and the index still
    # reaches away from the palm (in a fist the index tip is near the palm).
    tips_close = _dist(pts[THUMB_TIP], pts[INDEX_TIP]) / size < PINCH_CLOSED_DIST
    index_reach = _dist(pts[WRIST], pts[INDEX_TIP]) / size
    if tips_close and index_reach > INDEX_REACH_MIN:
        return PINCH

    if index:
        if thumb and _thumb_spread_from_index(pts, size):
            return PINCH  # "L" pose: thumb clearly out to the side
        return POINT  # thumb folded or resting alongside the index finger
    if thumb:
        direction = _thumb_direction(pts, size)
        if direction == "up":
            return THUMB_UP
        if direction == "down":
            return THUMB_DOWN
        return None
    return FIST


def pinch_level(lm, aspect: float = 1.0) -> float:
    """Thumb-index opening in [0, 1] (0 = tips touching, 1 = wide open)."""
    pts = _points(lm, aspect)
    ratio = _dist(pts[THUMB_TIP], pts[INDEX_TIP]) / _hand_size(pts)
    level = (ratio - PINCH_MIN) / (PINCH_MAX - PINCH_MIN)
    return min(1.0, max(0.0, level))


# --------------------------------------------------------------------------
# Debouncing
# --------------------------------------------------------------------------

class GestureStabilizer:
    """Turns a noisy per-frame gesture stream into one-shot events.

    A gesture is returned once, after it has been seen for ``hold_frames``
    consecutive frames and at least ``cooldown_s`` seconds have passed since
    the previous event. Holding it longer does not fire again; the stabilizer
    re-arms only when the gesture changes or the hand disappears (None).
    PINCH is continuous (handled by the caller) and is never returned.
    """

    def __init__(self, hold_frames: int = 6, cooldown_s: float = 1.0):
        self.hold_frames = max(1, int(hold_frames))
        self.cooldown_s = float(cooldown_s)
        self.current: str | None = None  # latest gesture seen (for display)
        self._count = 0                  # consecutive frames of self.current
        self._fired = False              # already fired for this streak?
        self._last_fire: float | None = None

    @property
    def progress(self) -> float:
        """How far the current streak is towards firing (0..1)."""
        return min(1.0, self._count / self.hold_frames)

    def reset(self) -> None:
        """Forget the current streak (the cooldown timer is kept)."""
        self.current = None
        self._count = 0
        self._fired = False

    def update(self, gesture: str | None, now: float) -> str | None:
        """Feed one frame's gesture; return a gesture when it should fire."""
        if gesture != self.current:
            self.current = gesture
            self._count = 0
            self._fired = False

        if gesture is None or gesture == PINCH:
            self._count = 0  # no streak for "no hand" or continuous pinch
            return None

        self._count += 1
        if self._fired or self._count < self.hold_frames:
            return None
        if self._last_fire is not None and now - self._last_fire < self.cooldown_s:
            return None  # still cooling down; fire later if still held
        self._fired = True
        self._last_fire = now
        return gesture


# --------------------------------------------------------------------------
# Model download
# --------------------------------------------------------------------------

def ensure_model(path: str, url: str = MODEL_URL) -> str:
    """Make sure the hand landmarker model exists at ``path``; return the path.

    Downloads it from ``url`` if the file is missing or too small.
    """
    if os.path.isfile(path) and os.path.getsize(path) >= MIN_MODEL_BYTES:
        return path

    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    print(f"Downloading hand model to {path} ...", flush=True)

    fd, tmp_path = tempfile.mkstemp(prefix=".hand_model-", suffix=".part", dir=folder)
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(url, timeout=60) as resp:
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        size = os.path.getsize(tmp_path)
        if size < MIN_MODEL_BYTES:
            raise OSError(f"downloaded file is too small ({size} bytes)")
        os.replace(tmp_path, path)
    except Exception as exc:
        raise RuntimeError(
            f"Could not download the hand model from {url} ({exc}). "
            f"Download it manually and save it as {os.path.abspath(path)}"
        ) from exc
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    print(f"Model saved ({os.path.getsize(path) // 1024} KB).", flush=True)
    return path


# --------------------------------------------------------------------------
# Drawing + MediaPipe wrapper
# --------------------------------------------------------------------------

def draw_hand(frame_bgr, lm, connections=HAND_CONNECTIONS):
    """Draw landmarks (normalised coords) and bones on a BGR frame in place."""
    if lm is None:
        return frame_bgr
    import cv2  # lazy: only needed when drawing

    h, w = frame_bgr.shape[:2]
    pix = [(int(x * w), int(y * h)) for x, y in (_xy(p) for p in lm)]
    for a, b in connections:
        if a < len(pix) and b < len(pix):
            cv2.line(frame_bgr, pix[a], pix[b], (0, 255, 0), 2, cv2.LINE_AA)
    for i, pt in enumerate(pix):
        radius = 6 if i in (THUMB_TIP, INDEX_TIP) else 4
        cv2.circle(frame_bgr, pt, radius, (0, 0, 255), -1, cv2.LINE_AA)
        cv2.circle(frame_bgr, pt, radius, (255, 255, 255), 1, cv2.LINE_AA)
    return frame_bgr


class HandTracker:
    """MediaPipe Tasks HandLandmarker in VIDEO mode (one hand).

    The frame is NOT flipped here; the caller decides about mirroring.
    """

    def __init__(
        self,
        model_path: str = "hand_landmarker.task",
        num_hands: int = 1,
        min_detection_confidence: float = 0.6,
        min_presence_confidence: float = 0.6,
        min_tracking_confidence: float = 0.5,
    ):
        try:
            import cv2
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions, vision
        except ImportError as exc:
            raise ImportError(
                "HandTracker needs mediapipe and OpenCV: "
                "pip install mediapipe opencv-python"
            ) from exc

        self._cv2 = cv2
        self._mp = mp
        ensure_model(model_path)
        # Pass the model as bytes: MediaPipe cannot open model paths that
        # contain non-ASCII characters on Windows (e.g. Cyrillic user names).
        with open(model_path, "rb") as f:
            model_bytes = f.read()

        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_buffer=model_bytes),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=num_hands,
            min_hand_detection_confidence=min_detection_confidence,
            min_hand_presence_confidence=min_presence_confidence,
            min_tracking_confidence=min_tracking_confidence,
        )
        self._detector = vision.HandLandmarker.create_from_options(options)
        self._connections = [
            (c.start, c.end) for c in vision.HandLandmarksConnections.HAND_CONNECTIONS
        ]
        self._last_ts = -1
        self.handedness: str | None = None  # 'Left' / 'Right' of the last hand
        self.aspect = 1.0  # width / height of the last frame (see classify)

    def process(self, frame_bgr, timestamp_ms) -> list[Point] | None:
        """Detect a hand; return 21 ``Point(x, y, z)`` (normalised) or None."""
        # VIDEO mode needs strictly increasing integer timestamps.
        ts = int(timestamp_ms)
        if ts <= self._last_ts:
            ts = self._last_ts + 1
        self._last_ts = ts

        h, w = frame_bgr.shape[:2]
        self.aspect = w / h if h else 1.0
        rgb = self._cv2.cvtColor(frame_bgr, self._cv2.COLOR_BGR2RGB)
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        result = self._detector.detect_for_video(image, ts)

        if not result.hand_landmarks:
            self.handedness = None
            return None
        if result.handedness and result.handedness[0]:
            self.handedness = result.handedness[0][0].category_name
        return [Point(p.x, p.y, p.z) for p in result.hand_landmarks[0]]

    def draw(self, frame_bgr, lm):
        """Draw the hand skeleton on ``frame_bgr`` (in place) and return it."""
        return draw_hand(frame_bgr, lm, self._connections)

    def close(self) -> None:
        """Release the MediaPipe detector."""
        if getattr(self, "_detector", None) is not None:
            self._detector.close()
            self._detector = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
