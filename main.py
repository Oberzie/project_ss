"""Gesture Control — управление компьютером жестами руки через веб-камеру.

Запуск:  python main.py            (обычный режим)
         python main.py --dry-run  (жесты распознаются, но ничего не нажимается)
         python main.py --check    (проверка установки без камеры)

Клавиши в окне:  ПРОБЕЛ — вкл/выкл управление,  H — подсказка,  Q / Esc — выход.
"""

import argparse
import os
import sys
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(APP_DIR, "models", "hand_landmarker.task")
WINDOW = "Gesture Control"

# Pinch (thumb + index) controls volume continuously; these tune how it feels.
PINCH_ENGAGE_FRAMES = 5      # pinch must be held this many frames before it acts
PINCH_UPDATE_EVERY_S = 0.15  # don't touch the volume more often than this
PINCH_MIN_CHANGE = 0.03      # ignore changes smaller than 3%


def parse_args():
    p = argparse.ArgumentParser(description="Gesture Control")
    p.add_argument("--camera", type=int, default=0, help="номер камеры (0, 1, ...)")
    p.add_argument("--dry-run", action="store_true", help="ничего не нажимать, только показывать")
    p.add_argument("--no-mirror", action="store_true", help="не отражать картинку")
    p.add_argument("--check", action="store_true", help="проверить установку и выйти")
    return p.parse_args()


ARGS = parse_args()
if ARGS.dry_run:
    os.environ["GESTURE_DRY_RUN"] = "1"

import cv2  # noqa: E402  (imported after env setup on purpose)

import actions  # noqa: E402
import gestures  # noqa: E402

if ARGS.dry_run:
    actions.DRY_RUN = True

YOUTUBE_URL = "https://www.youtube.com/watch?v=9HZxWNoyTJY"

# Which gesture triggers which action: (function name in actions.py, its arguments).
GESTURE_ACTIONS = {
    gestures.OPEN_PALM: ("play_pause", {}),
    gestures.FIST: ("mute", {}),
    gestures.THUMB_UP: ("volume_up", {}),
    gestures.THUMB_DOWN: ("volume_down", {}),
    gestures.VICTORY: ("next_slide", {}),
    gestures.POINT: ("prev_slide", {}),
    gestures.MIDDLE_FINGER: ("open_url", {"url": YOUTUBE_URL}),
}

# Extra pause (seconds) for actions that should not repeat quickly.
ACTION_COOLDOWNS = {"open_url": 5.0}  # don't open a new tab on every gesture

# On-screen names that differ from actions.ACTION_LABELS.
SCREEN_LABELS = {"open_url": "YouTube"}

# On-screen text must be ASCII: OpenCV cannot draw Cyrillic.
GESTURE_LABELS = {
    gestures.OPEN_PALM: "Open palm",
    gestures.FIST: "Fist",
    gestures.THUMB_UP: "Thumb up",
    gestures.THUMB_DOWN: "Thumb down",
    gestures.VICTORY: "Victory (V)",
    gestures.POINT: "Point",
    gestures.PINCH: "Pinch",
    gestures.MIDDLE_FINGER: "Middle finger",
}

HELP_LINES = [
    "Open palm  -> Play / Pause",
    "Fist       -> Mute",
    "Thumb up   -> Volume +10%",
    "Thumb down -> Volume -10%",
    "V (2 fing) -> Next slide",
    "Point      -> Prev slide",
    "Pinch      -> Volume level",
    "Middle     -> YouTube",
    "",
    "SPACE on/off  H help  Q quit",
]

GREEN, RED, WHITE, YELLOW, BLACK = (80, 200, 80), (60, 60, 230), (255, 255, 255), (0, 215, 255), (0, 0, 0)
FONT = cv2.FONT_HERSHEY_SIMPLEX


def label(img, text, org, scale=0.6, color=WHITE, thick=1):
    """Text with a dark box behind it so it is readable on any background."""
    (w, h), base = cv2.getTextSize(text, FONT, scale, thick)
    x, y = org
    cv2.rectangle(img, (x - 4, y - h - 6), (x + w + 4, y + base + 2), BLACK, -1)
    cv2.putText(img, text, (x, y), FONT, scale, color, thick, cv2.LINE_AA)


def bar(img, x, y, w, h, value, color):
    """Horizontal progress bar, value in [0, 1]."""
    value = max(0.0, min(1.0, value))
    cv2.rectangle(img, (x, y), (x + w, y + h), WHITE, 1)
    cv2.rectangle(img, (x + 1, y + 1), (x + 1 + int((w - 2) * value), y + h - 1), color, -1)


def run_action(name, **kwargs):
    """Call actions.<name>() and return a short label for the screen."""
    func = getattr(actions, name)
    func(**kwargs)
    return SCREEN_LABELS.get(name) or actions.ACTION_LABELS.get(name, name)


class PinchVolume:
    """Turns the pinch distance into a volume level, gently and without spam."""

    def __init__(self):
        self.frames = 0
        self.last_set_at = 0.0
        self.last_level = None

    def reset(self):
        self.frames = 0
        self.last_level = None

    def update(self, level, now):
        """Returns the level that was applied, or None if nothing changed."""
        self.frames += 1
        if self.frames < PINCH_ENGAGE_FRAMES or now - self.last_set_at < PINCH_UPDATE_EVERY_S:
            return None
        if self.last_level is not None and abs(level - self.last_level) < PINCH_MIN_CHANGE:
            return None
        if not actions.set_volume(level):
            # No pycaw: move the volume with key presses instead (1 press = 2%).
            if self.last_level is None:
                self.last_level = level
                return None
            steps = round((level - self.last_level) / 0.02)
            if steps > 0:
                actions.volume_up(steps=steps)
            elif steps < 0:
                actions.volume_down(steps=-steps)
            else:
                return None
        self.last_level = level
        self.last_set_at = now
        return level


def open_camera(index):
    """DirectShow opens much faster on Windows; fall back to the default backend."""
    if sys.platform == "win32":
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if cap.isOpened():
            return cap
        cap.release()
    return cv2.VideoCapture(index)


def check_install():
    print("Python", sys.version.split()[0])
    print("OpenCV", cv2.__version__)
    import mediapipe
    print("MediaPipe", mediapipe.__version__)
    print("pycaw (точная громкость):", "да" if actions.HAS_PYCAW else "нет, будет через клавиши")
    gestures.ensure_model(MODEL_PATH)
    tracker = gestures.HandTracker(MODEL_PATH)
    tracker.close()
    print("Всё готово к запуску.")


def main():
    if ARGS.check:
        check_install()
        return

    print("Загрузка модели руки...")
    tracker = gestures.HandTracker(MODEL_PATH)
    cap = open_camera(ARGS.camera)
    if not cap.isOpened():
        print(f"Не удалось открыть камеру {ARGS.camera}. Закрой другие программы с камерой "
              f"(Zoom, Discord, браузер) или попробуй: python main.py --camera 1")
        tracker.close()
        sys.exit(1)

    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    stabilizer = gestures.GestureStabilizer(hold_frames=6, cooldown_s=1.0)
    pinch = PinchVolume()
    enabled = True
    show_help = True
    last_action, last_action_at = "", 0.0
    last_run = {}  # action name -> time it last ran (for ACTION_COOLDOWNS)
    fps, fps_t, fps_n = 0.0, time.monotonic(), 0
    print("Окно камеры открыто. ПРОБЕЛ — вкл/выкл, H — подсказка, Q — выход.")

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("Камера перестала отдавать кадры.")
                break
            if not ARGS.no_mirror:
                frame = cv2.flip(frame, 1)
            now = time.monotonic()

            lm = tracker.process(frame, int(now * 1000))
            gesture = gestures.classify(lm, aspect=tracker.aspect) if lm is not None else None
            if lm is not None:
                tracker.draw(frame, lm)

            if enabled and gesture == gestures.PINCH:
                level = gestures.pinch_level(lm, aspect=tracker.aspect)
                applied = pinch.update(level, now)
                if applied is not None:
                    last_action, last_action_at = f"Volume {round(applied * 100)}%", now
            else:
                pinch.reset()

            fired = stabilizer.update(gesture, now)
            if enabled and fired in GESTURE_ACTIONS:
                name, kwargs = GESTURE_ACTIONS[fired]
                if now - last_run.get(name, float("-inf")) >= ACTION_COOLDOWNS.get(name, 0.0):
                    last_run[name] = now
                    last_action, last_action_at = run_action(name, **kwargs), now

            # ---------- overlay ----------
            h, w = frame.shape[:2]
            label(frame, "ON" if enabled else "PAUSED (space)", (12, 28), 0.7,
                  GREEN if enabled else RED, 2)
            shown = stabilizer.current or gesture
            if shown:
                label(frame, GESTURE_LABELS.get(shown, shown), (12, 62), 0.7, YELLOW, 2)
                if shown != gestures.PINCH:
                    bar(frame, 12, 72, 160, 10, stabilizer.progress, YELLOW)
            if gesture == gestures.PINCH and lm is not None:
                lvl = gestures.pinch_level(lm, aspect=tracker.aspect)
                label(frame, f"Volume {round(lvl * 100)}%", (12, 108), 0.6)
                bar(frame, 12, 118, 160, 12, lvl, GREEN)
            if last_action and now - last_action_at < 2.0:
                label(frame, last_action, (12, h - 20), 0.9, GREEN, 2)
            if show_help:
                for i, line in enumerate(HELP_LINES):
                    if line:
                        label(frame, line, (w - 300, 28 + i * 24), 0.5)
            fps_n += 1
            if now - fps_t >= 1.0:
                fps, fps_t, fps_n = fps_n / (now - fps_t), now, 0
            label(frame, f"{fps:.0f} FPS", (w - 90, h - 14), 0.5)

            cv2.imshow(WINDOW, frame)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if key == ord(" "):
                enabled = not enabled
                pinch.reset()
            if key == ord("h"):
                show_help = not show_help
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break  # window closed with the X button
    finally:
        cap.release()
        tracker.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
