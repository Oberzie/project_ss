"""PC actions for the gesture-control app: media keys, volume and slides.

On Windows (sys.platform == "win32") the functions press real keys through
user32.keybd_event (ctypes only, no extra dependencies) and set the master
volume through pycaw, if it is installed.

Anywhere else, or when DRY_RUN is True or the environment variable
GESTURE_DRY_RUN=1 is set, nothing is sent to the OS: every action only
prints and records what it would do.

Every performed (or simulated) action appends its function name to
`history`, so the UI can show the last action with
ACTION_LABELS[history[-1]] or last_action_label().
"""

import ctypes
import importlib.util
import logging
import math
import os
import sys
from typing import Callable

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
DRY_RUN = False          # True = never touch the OS, even on Windows
VERBOSE = True           # print simulated actions in dry-run mode
MAX_HISTORY = 200        # keep at most this many entries in the logs below
MAX_VOLUME_STEPS = 50    # 50 presses x 2% = full 0..100% range

# --------------------------------------------------------------------------
# Windows virtual-key codes and keybd_event flags
# --------------------------------------------------------------------------
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_LEFT = 0x25
VK_RIGHT = 0x27

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

_VK_NAMES = {
    VK_VOLUME_MUTE: "VOLUME_MUTE",
    VK_VOLUME_DOWN: "VOLUME_DOWN",
    VK_VOLUME_UP: "VOLUME_UP",
    VK_MEDIA_NEXT_TRACK: "MEDIA_NEXT_TRACK",
    VK_MEDIA_PREV_TRACK: "MEDIA_PREV_TRACK",
    VK_MEDIA_PLAY_PAUSE: "MEDIA_PLAY_PAUSE",
    VK_LEFT: "LEFT",
    VK_RIGHT: "RIGHT",
}

# --------------------------------------------------------------------------
# Logs
# --------------------------------------------------------------------------
history: list[str] = []        # action names, appended in both modes
dry_run_keys: list[int] = []   # VK codes that would have been pressed

_user32 = None                 # loaded lazily; tests may inject a fake


def is_dry_run() -> bool:
    """True when actions must only be simulated (not Windows, or forced)."""
    env = os.environ.get("GESTURE_DRY_RUN", "").strip().lower()
    return DRY_RUN or env in ("1", "true", "yes", "on") or sys.platform != "win32"


def _trim(items: list) -> None:
    """Drop the oldest entries in place so logs never grow unbounded."""
    extra = len(items) - MAX_HISTORY
    if extra > 0:
        del items[:extra]


def _record(name: str, detail: str, dry: bool) -> None:
    """Remember a performed action and, in dry-run mode, print it."""
    history.append(name)
    _trim(history)
    if dry and VERBOSE:
        print(f"[dry-run] {name}: {detail}")


# --------------------------------------------------------------------------
# Key presses (user32.keybd_event via ctypes)
# --------------------------------------------------------------------------
def _get_user32():
    """Return user32.dll, loading it on first use (exists only on Windows)."""
    global _user32
    if _user32 is None:
        from ctypes import wintypes

        dll = ctypes.WinDLL("user32", use_last_error=True)
        # void keybd_event(BYTE bVk, BYTE bScan, DWORD dwFlags, ULONG_PTR dwExtraInfo)
        dll.keybd_event.argtypes = (
            wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t,
        )
        dll.keybd_event.restype = None
        _user32 = dll
    return _user32


def _press(vk: int, count: int, dry: bool) -> bool:
    """Press and release `vk` `count` times, or just log it in dry-run mode."""
    if dry:
        dry_run_keys.extend([vk] * count)
        _trim(dry_run_keys)
        return True
    try:
        user32 = _get_user32()
        for _ in range(count):
            user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, 0)
            user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
    except Exception as exc:  # never let a key press crash the app
        log.warning("keybd_event failed for VK 0x%02X: %s", vk, exc)
        return False
    return True


def _key_action(name: str, vk: int, count: int = 1) -> bool:
    """Run one key-based action and record it on success."""
    dry = is_dry_run()
    if not _press(vk, count, dry):
        return False
    _record(name, f"would press {_VK_NAMES.get(vk, hex(vk))} x{count}", dry)
    return True


def _volume_keys(name: str, vk: int, steps) -> bool:
    """Press a volume key `steps` times (clamped to 0..MAX_VOLUME_STEPS)."""
    steps = max(0, min(MAX_VOLUME_STEPS, int(steps)))
    if steps == 0:
        return False
    return _key_action(name, vk, steps)


# --------------------------------------------------------------------------
# Public key-based actions
# --------------------------------------------------------------------------
def play_pause() -> bool:
    """Toggle play / pause of the current media player."""
    return _key_action("play_pause", VK_MEDIA_PLAY_PAUSE)


def next_track() -> bool:
    """Skip to the next track."""
    return _key_action("next_track", VK_MEDIA_NEXT_TRACK)


def prev_track() -> bool:
    """Go back to the previous track."""
    return _key_action("prev_track", VK_MEDIA_PREV_TRACK)


def mute() -> bool:
    """Toggle mute of the master volume."""
    return _key_action("mute", VK_VOLUME_MUTE)


def volume_up(steps: int = 5) -> bool:
    """Raise the volume by `steps` key presses (Windows: +2% per press)."""
    return _volume_keys("volume_up", VK_VOLUME_UP, steps)


def volume_down(steps: int = 5) -> bool:
    """Lower the volume by `steps` key presses (Windows: -2% per press)."""
    return _volume_keys("volume_down", VK_VOLUME_DOWN, steps)


def next_slide() -> bool:
    """Next slide / page: Right arrow (PowerPoint, PDF viewers, browsers)."""
    return _key_action("next_slide", VK_RIGHT)


def prev_slide() -> bool:
    """Previous slide / page: Left arrow."""
    return _key_action("prev_slide", VK_LEFT)


SPOTIFY_WEB = "https://open.spotify.com"


def open_spotify() -> bool:
    """Open the Spotify app (spotify: link); the web player if the app is missing."""
    dry = is_dry_run()
    if not dry:
        try:
            os.startfile("spotify:")  # handled by the installed Spotify app
        except (OSError, AttributeError):
            try:
                import webbrowser
                if not webbrowser.open(SPOTIFY_WEB, new=2):
                    return False
            except Exception as exc:
                log.warning("Opening Spotify failed: %s", exc)
                return False
    _record("open_spotify", "would open Spotify", dry)
    return True


TELEGRAM_WEB = "https://web.telegram.org"


def open_telegram() -> bool:
    """Open Telegram Desktop (tg: link); Telegram Web if the app is missing."""
    dry = is_dry_run()
    if not dry:
        try:
            os.startfile("tg://")  # handled by the installed Telegram app
        except (OSError, AttributeError):
            try:
                import webbrowser
                if not webbrowser.open(TELEGRAM_WEB, new=2):
                    return False
            except Exception as exc:
                log.warning("Opening Telegram failed: %s", exc)
                return False
    _record("open_telegram", "would open Telegram", dry)
    return True


def open_url(url: str) -> bool:
    """Open `url` in the default web browser (a new tab if it is already open)."""
    dry = is_dry_run()
    if not dry:
        try:
            import webbrowser

            if not webbrowser.open(url, new=2):
                log.warning("No web browser could open %s", url)
                return False
        except Exception as exc:  # never let the browser crash the app
            log.warning("Opening %s failed: %s", url, exc)
            return False
    _record("open_url", f"would open {url}", dry)
    return True


# --------------------------------------------------------------------------
# Absolute master volume via pycaw (optional)
# --------------------------------------------------------------------------
def _module_available(name: str) -> bool:
    """True if `name` can be imported (without importing it)."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# Only a hint until first use: _get_endpoint() sets it False if pycaw fails.
HAS_PYCAW: bool = (
    sys.platform == "win32"
    and _module_available("pycaw")
    and _module_available("comtypes")
)

_endpoint = None          # cached IAudioEndpointVolume of the default speakers
_pycaw_warned = False     # log the pycaw failure only once


def _disable_pycaw(reason) -> None:
    """Turn pycaw off for the rest of the session and log why (once)."""
    global HAS_PYCAW, _endpoint, _pycaw_warned
    HAS_PYCAW = False
    _endpoint = None
    if not _pycaw_warned:
        _pycaw_warned = True
        log.warning("pycaw disabled, use volume_up/volume_down instead: %r", reason)


def _endpoint_from_speakers(speakers):
    """Get IAudioEndpointVolume from GetSpeakers(), for old and new pycaw."""
    from pycaw.pycaw import IAudioEndpointVolume

    # pycaw >= 20251023: GetSpeakers() returns an AudioDevice wrapper
    # with a ready-made EndpointVolume property.
    try:
        return speakers.EndpointVolume
    except AttributeError:
        pass

    # pycaw <= 20240210: GetSpeakers() returns a raw IMMDevice pointer.
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL

    interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def _get_endpoint():
    """Return the cached master-volume endpoint, creating it on first use.

    COM objects belong to the thread that created them, so call the volume
    functions from one thread (main.py uses its main thread).
    """
    global _endpoint
    if _endpoint is not None:
        return _endpoint
    if not HAS_PYCAW:
        return None
    try:
        try:
            import comtypes
            comtypes.CoInitialize()  # harmless if COM is already initialized
        except Exception:
            pass
        from pycaw.pycaw import AudioUtilities

        speakers = AudioUtilities.GetSpeakers()
        if speakers is None:
            raise RuntimeError("no default audio output device")
        _endpoint = _endpoint_from_speakers(speakers)
    except Exception as exc:
        _disable_pycaw(exc)
        return None
    return _endpoint


def _clamp01(value) -> float | None:
    """Clamp a number to [0, 1]; return None for NaN."""
    value = float(value)
    if math.isnan(value):
        return None
    return max(0.0, min(1.0, value))


def set_volume(level: float) -> bool:
    """Set the master volume to `level` in [0, 1] (clamped).

    Returns True on success, False if pycaw is unavailable or fails
    (the caller should then fall back to volume_up / volume_down).
    """
    level = _clamp01(level)
    if level is None:
        return False
    endpoint = _get_endpoint()
    if endpoint is None:
        return False
    dry = is_dry_run()
    if not dry:
        try:
            endpoint.SetMasterVolumeLevelScalar(level, None)
        except Exception as exc:
            _disable_pycaw(exc)
            return False
    _record("set_volume", f"would set master volume to {level:.0%}", dry)
    return True


def get_volume() -> float | None:
    """Return the master volume in [0, 1], or None if pycaw is unavailable."""
    endpoint = _get_endpoint()
    if endpoint is None:
        return None
    try:
        return _clamp01(endpoint.GetMasterVolumeLevelScalar())
    except Exception as exc:
        _disable_pycaw(exc)
        return None


# --------------------------------------------------------------------------
# Lookup tables for main.py
# --------------------------------------------------------------------------
# No-argument actions that a gesture can trigger by name.
ACTIONS: dict[str, Callable[[], bool]] = {
    "open_spotify": open_spotify,
    "open_telegram": open_telegram,
    "play_pause": play_pause,
    "next_track": next_track,
    "prev_track": prev_track,
    "mute": mute,
    "volume_up": volume_up,
    "volume_down": volume_down,
    "next_slide": next_slide,
    "prev_slide": prev_slide,
}

# Short on-screen labels. ASCII only: cv2.putText cannot draw Cyrillic.
ACTION_LABELS: dict[str, str] = {
    "play_pause": "Play / Pause",
    "next_track": "Next Track",
    "prev_track": "Previous Track",
    "mute": "Mute",
    "volume_up": "Volume Up",
    "volume_down": "Volume Down",
    "next_slide": "Next Slide",
    "prev_slide": "Previous Slide",
    "set_volume": "Set Volume",
    "open_url": "Open Link",
    "open_spotify": "Spotify",
    "open_telegram": "Telegram",
}


def last_action_label(default: str = "") -> str:
    """Label of the most recent action, or `default` if none yet."""
    if not history:
        return default
    return ACTION_LABELS.get(history[-1], history[-1])
