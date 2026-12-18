"""Gesture Control — управление компьютером жестами руки через веб-камеру.

Запуск:  python main.py            (обычный режим)
         python main.py --dry-run  (жесты распознаются, но ничего не нажимается)
         python main.py --check    (проверка установки без камеры)

Клавиши в окне:  ПРОБЕЛ — вкл/выкл управление,  S — настройки,  H — подсказка,
                 Q / Esc — выход.

Что делает каждый жест, задаётся в окне настроек (settings_gui.pyw) и хранится
в settings.json. Изменения применяются на лету, без перезапуска.
"""

import argparse
import os
import subprocess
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
    p.add_argument("--camera", type=int, default=None, help="номер камеры (0, 1, ...), иначе из настроек")
    p.add_argument("--dry-run", action="store_true", help="ничего не нажимать, только показывать")
    p.add_argument("--no-mirror", action="store_true", help="не отражать картинку (иначе из настроек)")
    p.add_argument("--check", action="store_true", help="проверить установку и выйти")
    return p.parse_args()


ARGS = parse_args()
if ARGS.dry_run:
    os.environ["GESTURE_DRY_RUN"] = "1"

import cv2  # noqa: E402  (imported after env setup on purpose)

import actions  # noqa: E402
import gestures  # noqa: E402
import settings as config  # noqa: E402

if ARGS.dry_run:
    actions.DRY_RUN = True

# Extra pause (seconds) for actions that should not repeat quickly.
ACTION_COOLDOWNS = {"open_url": 5.0}  # don't open a new tab on every gesture
SETTINGS_CHECK_EVERY_S = 1.0          # how often to look for a changed settings.json

# On-screen text must be ASCII: OpenCV cannot draw Cyrillic.
GESTURE_LABELS = dict(config.GESTURE_SCREEN, PINCH="Pinch")
GESTURE_LABELS["VICTORY"] = "Victory (V)"
GESTURE_LABELS["MIDDLE_FINGER"] = "Middle finger"


class Settings:
    """settings.json, reloaded automatically when the file changes."""

    def __init__(self, path=config.SETTINGS_PATH):
        self.path = path
        self.mtime = None
        self.checked_at = 0.0
        self.load()

    def _file_mtime(self):
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return None

    def load(self):
        self.mtime = self._file_mtime()
        self.data = config.load_settings(self.path)
        self.bindings = config.bindings(self.data)
        self.camera = ARGS.camera if ARGS.camera is not None else self.data["camera"]
        self.mirror = False if ARGS.no_mirror else self.data["mirror"]
        self.help_lines = help_lines(self.data, self.bindings)

    def changed(self, now):
        """Reload if settings.json changed since the last look. True if it did."""
        if now - self.checked_at < SETTINGS_CHECK_EVERY_S:
            return False
        self.checked_at = now
        if self._file_mtime() == self.mtime:
            return False
        self.load()
        return True


def help_lines(data, bound):
    lines = [f"{config.GESTURE_SCREEN[g]:<11}-> {config.screen_label(*bound[g])}"
             for g in config.GESTURE_ORDER if g in bound]
    if data["pinch_volume"]:
        lines.append(f"{'Pinch':<11}-> Volume level")
    return lines + ["", "SPACE on/off  S settings", "H help  Q quit"]


def open_settings_window():
    """Start settings_gui.pyw as a separate process (no console window)."""
    gui = os.path.join(APP_DIR, "settings_gui.pyw")
    exe = sys.executable
    pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if sys.platform == "win32" and os.path.exists(pythonw):
        exe = pythonw
    try:
        subprocess.Popen([exe, gui], cwd=APP_DIR)
        return True
    except OSError as exc:
        print("Не удалось открыть настройки:", exc)
        return False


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
    getattr(actions, name)(**kwargs)
    return config.screen_label(name, kwargs)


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

    conf = Settings()
    print("Загрузка модели руки...")
    tracker = gestures.HandTracker(MODEL_PATH)
    camera_index = conf.camera
    cap = open_camera(camera_index)
    if not cap.isOpened():
        print(f"Не удалось открыть камеру {camera_index}. Закрой другие программы с камерой "
              f"(Zoom, Discord, браузер) или выбери другой номер камеры в настройках.")
        tracker.close()
        sys.exit(1)

    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    stabilizer = gestures.GestureStabilizer(hold_frames=conf.data["hold_frames"],
                                            cooldown_s=conf.data["cooldown_s"])
    pinch = PinchVolume()
    enabled = True
    show_help = True
    last_action, last_action_at = "", 0.0
    last_run = {}  # gesture -> time its action last ran (for ACTION_COOLDOWNS)
    fps, fps_t, fps_n = 0.0, time.monotonic(), 0
    print("Окно камеры открыто. ПРОБЕЛ — вкл/выкл, S — настройки, H — подсказка, Q — выход.")

    try:
        while True:
            now = time.monotonic()
            if conf.changed(now):  # settings window saved new settings
                stabilizer.hold_frames = conf.data["hold_frames"]
                stabilizer.cooldown_s = conf.data["cooldown_s"]
                stabilizer.reset()
                pinch.reset()
                last_run.clear()
                last_action, last_action_at = "Settings applied", now
                if conf.camera != camera_index:
                    new_cap = open_camera(conf.camera)
                    if new_cap.isOpened():
                        cap.release()
                        cap, camera_index = new_cap, conf.camera
                    else:
                        new_cap.release()
                        last_action = f"Camera {conf.camera} not found"

            ok, frame = cap.read()
            if not ok:
                print("Камера перестала отдавать кадры.")
                break
            if conf.mirror:
                frame = cv2.flip(frame, 1)

            lm = tracker.process(frame, int(now * 1000))
            gesture = gestures.classify(lm, aspect=tracker.aspect) if lm is not None else None
            if lm is not None:
                tracker.draw(frame, lm)

            if enabled and gesture == gestures.PINCH and conf.data["pinch_volume"]:
                level = gestures.pinch_level(lm, aspect=tracker.aspect)
                applied = pinch.update(level, now)
                if applied is not None:
                    last_action, last_action_at = f"Volume {round(applied * 100)}%", now
            else:
                pinch.reset()

            fired = stabilizer.update(gesture, now)
            if enabled and fired in conf.bindings:
                name, kwargs = conf.bindings[fired]
                # the extra pause is per gesture, so two different links don't block each other
                if now - last_run.get(fired, float("-inf")) >= ACTION_COOLDOWNS.get(name, 0.0):
                    last_run[fired] = now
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
            if gesture == gestures.PINCH and lm is not None and conf.data["pinch_volume"]:
                lvl = gestures.pinch_level(lm, aspect=tracker.aspect)
                label(frame, f"Volume {round(lvl * 100)}%", (12, 108), 0.6)
                bar(frame, 12, 118, 160, 12, lvl, GREEN)
            if last_action and now - last_action_at < 2.0:
                label(frame, last_action, (12, h - 20), 0.9, GREEN, 2)
            if show_help:
                for i, line in enumerate(conf.help_lines):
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
            if key == ord("s"):
                if open_settings_window():
                    last_action, last_action_at = "Settings opened", now
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break  # window closed with the X button
    finally:
        cap.release()
        tracker.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
