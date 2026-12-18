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
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(APP_DIR, "models", "hand_landmarker.task")
ICON_PATH = os.path.join(APP_DIR, "assets", "icon.ico")
WINDOW = "Gesture Control"

# Pinch (thumb + index) controls volume continuously; these tune how it feels.
PINCH_ENGAGE_FRAMES = 5      # pinch must be held this many frames before it acts
PINCH_UPDATE_EVERY_S = 0.15  # don't touch the volume more often than this
PINCH_MIN_CHANGE = 0.03      # ignore changes smaller than 3%

ACTION_COOLDOWNS = {"open_url": 5.0, "open_spotify": 5.0, "open_telegram": 5.0}  # extra pause for apps and links
SETTINGS_CHECK_EVERY_S = 1.0          # how often to look for a changed settings.json
WINDOW_HEIGHT = 680                   # initial window height; width follows the camera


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
import ui  # noqa: E402

if ARGS.dry_run:
    actions.DRY_RUN = True

GESTURE_NAMES = dict(config.GESTURE_NAMES, PINCH="Щипок")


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
        self.help_rows = [(config.GESTURE_NAMES[g], config.ACTION_NAMES[self.bindings[g][0]])
                          for g in config.GESTURE_ORDER if g in self.bindings]
        if self.data["pinch_volume"]:
            self.help_rows.append(("Щипок", "Громкость плавно"))

    def changed(self, now):
        """Reload if settings.json changed since the last look. True if it did."""
        if now - self.checked_at < SETTINGS_CHECK_EVERY_S:
            return False
        self.checked_at = now
        if self._file_mtime() == self.mtime:
            return False
        self.load()
        return True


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


def run_action(name, **kwargs):
    """Call actions.<name>() and return the text for the on-screen toast."""
    getattr(actions, name)(**kwargs)
    if name == "open_url":
        return "Открываю YouTube"
    if name == "open_spotify":
        return "Открываю Spotify"
    if name == "open_telegram":
        return "Открываю Telegram"
    return config.ACTION_NAMES.get(name, name)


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
    """DirectShow opens much faster on Windows; fall back to the default backend.

    The camera keeps its own default mode: forcing HD/MJPG made some webcams
    hang when the window was closed.
    """
    if sys.platform == "win32":
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if cap.isOpened():
            return cap
        cap.release()
    return cv2.VideoCapture(index)


def release_camera(cap, timeout=2.0):
    """Release the camera without ever hanging the exit (some drivers block)."""
    worker = threading.Thread(target=cap.release, daemon=True)
    worker.start()
    worker.join(timeout)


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

    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
    window_sized = False
    overlay = ui.Overlay()
    stabilizer = gestures.GestureStabilizer(hold_frames=conf.data["hold_frames"],
                                            cooldown_s=conf.data["cooldown_s"])
    pinch = PinchVolume()
    enabled = True
    show_help = False
    toast, toast_at = None, 0.0
    last_run = {}  # gesture -> time its action last ran (for ACTION_COOLDOWNS)
    hotkeys = ui.Hotkeys()
    icon_tries = 0  # the window may need a few frames before it can be found
    print("Окно камеры открыто. ПРОБЕЛ — вкл/выкл, S — настройки, H — подсказка, Q — выход.")

    def notify(text):
        nonlocal toast, toast_at
        toast, toast_at = text, time.monotonic()

    try:
        while True:
            now = time.monotonic()
            if conf.changed(now):  # settings window saved new settings
                stabilizer.hold_frames = conf.data["hold_frames"]
                stabilizer.cooldown_s = conf.data["cooldown_s"]
                stabilizer.reset()
                pinch.reset()
                last_run.clear()
                notify("Настройки применены")
                if conf.camera != camera_index:
                    new_cap = open_camera(conf.camera)
                    if new_cap.isOpened():
                        release_camera(cap)
                        cap, camera_index = new_cap, conf.camera
                    else:
                        new_cap.release()
                        notify(f"Камера {conf.camera} не найдена")

            ok, frame = cap.read()
            if not ok:
                print("Камера перестала отдавать кадры.")
                break
            if conf.mirror:
                frame = cv2.flip(frame, 1)
            if not window_sized:  # window shape follows the camera (4:3 or 16:9)
                fh, fw = frame.shape[:2]
                cv2.resizeWindow(WINDOW, int(WINDOW_HEIGHT * fw / fh), WINDOW_HEIGHT)
                window_sized = True

            lm = tracker.process(frame, int(now * 1000))
            gesture = gestures.classify(lm, aspect=tracker.aspect) if lm is not None else None
            pinching = gesture == gestures.PINCH and conf.data["pinch_volume"]

            volume = None
            if pinching:
                volume = gestures.pinch_level(lm, aspect=tracker.aspect)
                if enabled and pinch.update(volume, now) is not None:
                    notify(f"Громкость {round(volume * 100)}%")
            else:
                pinch.reset()

            fired = stabilizer.update(gesture, now)
            if enabled and fired in conf.bindings:
                name, kwargs = conf.bindings[fired]
                # the extra pause is per gesture, so two different links don't block each other
                if now - last_run.get(fired, float("-inf")) >= ACTION_COOLDOWNS.get(name, 0.0):
                    last_run[fired] = now
                    notify(run_action(name, **kwargs))

            # ---------- draw ----------
            frame = ui.fit_to_window(frame, WINDOW)  # sharp text at the window's size
            shown = stabilizer.current or gesture
            if shown == gestures.PINCH and not conf.data["pinch_volume"]:
                shown = None
            overlay.draw_hand(frame, lm, active=enabled)
            overlay.render(frame, ui.UiState(
                enabled=enabled,
                gesture=GESTURE_NAMES.get(shown) if shown else None,
                progress=None if shown in (None, gestures.PINCH) else stabilizer.progress,
                toast=toast,
                toast_age=time.monotonic() - toast_at,
                volume=volume,
                show_help=show_help,
                help_rows=conf.help_rows,
            ))

            cv2.imshow(WINDOW, frame)
            if hotkeys.hwnd is None and 0 <= icon_tries < 60:
                hotkeys.hwnd = ui.find_own_window(WINDOW)
                icon_tries = -1 if ui.set_window_icon(hotkeys.hwnd, ICON_PATH) else icon_tries + 1
            keys = hotkeys.poll(cv2.waitKey(1))
            if keys & {"q", "esc"}:
                break
            if "space" in keys:
                enabled = not enabled
                pinch.reset()
                stabilizer.reset()
            if "h" in keys:
                show_help = not show_help
            if "s" in keys and open_settings_window():
                notify("Открываю настройки")
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break  # window closed with the X button
    finally:
        cv2.destroyAllWindows()  # the window disappears at once
        release_camera(cap)
        tracker.close()


if __name__ == "__main__":
    main()
