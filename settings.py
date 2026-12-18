"""User settings for Gesture Control, stored in settings.json next to this file.

settings.json is not tracked by git, so updates from GitHub never overwrite
the user's choices. Anything missing or invalid falls back to DEFAULTS.
Only the standard library is used, so the settings window starts fast.
"""

import copy
import json
import os
from urllib.parse import urlparse

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")

DEFAULT_URL = "https://www.youtube.com/watch?v=9HZxWNoyTJY"

# Gestures that can be bound to an action, in the order shown in the window.
# (Pinch is not here: it controls the volume continuously, see "pinch_volume".)
GESTURE_ORDER = [
    "OPEN_PALM", "FIST", "THUMB_UP", "THUMB_DOWN", "VICTORY", "POINT", "MIDDLE_FINGER", "PINKY",
    "RING_FINGER",
]

GESTURE_NAMES = {  # for the settings window
    "OPEN_PALM": "Открытая ладонь",
    "FIST": "Кулак",
    "THUMB_UP": "Большой палец вверх",
    "THUMB_DOWN": "Большой палец вниз",
    "VICTORY": "Два пальца (V)",
    "POINT": "Указательный палец",
    "MIDDLE_FINGER": "Средний палец",
    "PINKY": "Мизинец",
    "RING_FINGER": "Безымянный палец",
}

GESTURE_SCREEN = {  # ASCII names for the camera window (OpenCV can't draw Cyrillic)
    "OPEN_PALM": "Open palm",
    "FIST": "Fist",
    "THUMB_UP": "Thumb up",
    "THUMB_DOWN": "Thumb down",
    "VICTORY": "V (2 fing)",
    "POINT": "Point",
    "MIDDLE_FINGER": "Middle",
    "PINKY": "Pinky",
    "RING_FINGER": "Ring",
}

# Action id -> name in the settings window. "none" means the gesture does nothing.
ACTION_NAMES = {
    "none": "— ничего —",
    "play_pause": "Пауза / продолжить",
    "next_track": "Следующий трек",
    "prev_track": "Предыдущий трек",
    "mute": "Выключить / включить звук",
    "volume_up": "Громкость +10%",
    "volume_down": "Громкость −10%",
    "next_slide": "Следующий слайд (→)",
    "prev_slide": "Предыдущий слайд (←)",
    "open_url": "Открыть видео YouTube",
    "open_spotify": "Открыть Spotify",
    "open_telegram": "Открыть Telegram",
}

ACTION_SCREEN = {  # ASCII names for the camera window
    "play_pause": "Play / Pause",
    "next_track": "Next track",
    "prev_track": "Prev track",
    "mute": "Mute",
    "volume_up": "Volume +10%",
    "volume_down": "Volume -10%",
    "next_slide": "Next slide",
    "prev_slide": "Prev slide",
    "open_url": "YouTube",
    "open_spotify": "Spotify",
    "open_telegram": "Telegram",
}

DEFAULTS = {
    "gestures": {
        "OPEN_PALM": {"action": "play_pause", "url": ""},
        "FIST": {"action": "mute", "url": ""},
        "THUMB_UP": {"action": "volume_up", "url": ""},
        "THUMB_DOWN": {"action": "volume_down", "url": ""},
        "VICTORY": {"action": "next_slide", "url": ""},
        "POINT": {"action": "prev_slide", "url": ""},
        "MIDDLE_FINGER": {"action": "open_url", "url": DEFAULT_URL},
        "PINKY": {"action": "open_spotify", "url": ""},
        "RING_FINGER": {"action": "open_telegram", "url": ""},
    },
    "pinch_volume": True,  # pinch (thumb + index) sets the volume
    "camera": 0,           # camera number: 0, 1, ...
    "mirror": True,        # flip the picture like a mirror
    "hold_frames": 6,      # frames a gesture must be held (~30 per second)
    "cooldown_s": 1.0,     # pause between two gestures, seconds
}

LIMITS = {"camera": (0, 9), "hold_frames": (3, 20), "cooldown_s": (0.3, 5.0)}


def is_valid_url(url) -> bool:
    """True for http(s) links with a host, e.g. https://youtu.be/abc."""
    if not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be",
}


def is_youtube_url(url) -> bool:
    """True only for links to YouTube (youtube.com or youtu.be)."""
    if not is_valid_url(url):
        return False
    host = urlparse(url.strip()).hostname or ""
    return host.lower() in YOUTUBE_HOSTS


def _clamp(value, key, cast):
    lo, hi = LIMITS[key]
    try:
        value = cast(value)
    except (TypeError, ValueError):
        return DEFAULTS[key]
    if value != value:  # NaN
        return DEFAULTS[key]
    return max(lo, min(hi, value))


def normalize(data) -> dict:
    """Merge `data` over DEFAULTS, dropping anything unknown or invalid."""
    result = copy.deepcopy(DEFAULTS)
    if not isinstance(data, dict):
        return result
    gestures = data.get("gestures")
    if isinstance(gestures, dict):
        for name in GESTURE_ORDER:
            entry = gestures.get(name)
            if not isinstance(entry, dict):
                continue
            action = entry.get("action")
            if action in ACTION_NAMES:
                result["gestures"][name]["action"] = action
            url = entry.get("url")
            if isinstance(url, str):
                result["gestures"][name]["url"] = url.strip()
    for key in ("pinch_volume", "mirror"):
        if isinstance(data.get(key), bool):
            result[key] = data[key]
    if "camera" in data and not isinstance(data["camera"], bool):
        result["camera"] = _clamp(data["camera"], "camera", int)
    if "hold_frames" in data and not isinstance(data["hold_frames"], bool):
        result["hold_frames"] = _clamp(data["hold_frames"], "hold_frames", int)
    if "cooldown_s" in data and not isinstance(data["cooldown_s"], bool):
        result["cooldown_s"] = round(_clamp(data["cooldown_s"], "cooldown_s", float), 2)
    return result


def load_settings(path: str = SETTINGS_PATH) -> dict:
    """Read settings.json; a missing or broken file gives the defaults."""
    try:
        with open(path, encoding="utf-8") as f:
            return normalize(json.load(f))
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULTS)


def save_settings(data: dict, path: str = SETTINGS_PATH) -> dict:
    """Validate and write settings atomically. Returns what was saved."""
    clean = normalize(data)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)  # readers never see a half-written file
    return clean


def bad_urls(data: dict) -> list:
    """Gestures set to "open_url" whose link is not a YouTube link."""
    return [
        name for name in GESTURE_ORDER
        if data["gestures"][name]["action"] == "open_url"
        and not is_youtube_url(data["gestures"][name]["url"])
    ]


def bindings(data: dict) -> dict:
    """gesture -> (action id, kwargs) for every gesture that does something.

    "open_url" without a YouTube link is left out, so it can never open anything else.
    """
    result = {}
    for name in GESTURE_ORDER:
        entry = data["gestures"][name]
        action = entry["action"]
        if action == "none":
            continue
        if action == "open_url":
            if not is_youtube_url(entry["url"]):
                continue
            result[name] = (action, {"url": entry["url"].strip()})
        else:
            result[name] = (action, {})
    return result


def screen_label(action: str, kwargs: dict) -> str:
    """Short ASCII label for the camera window."""
    return ACTION_SCREEN.get(action, action)
