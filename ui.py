"""Minimal camera-window overlay: translucent pills, smooth fonts, Cyrillic text.

OpenCV can only draw rough ASCII text, so every text element is rendered once
with Pillow (anti-aliased, 3x supersampled), cached, and alpha-blended onto the
frame. Only the small regions that change are blended, so it stays fast.
"""

import os
import sys
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---- palette (RGB) ----
ACCENT = (20, 184, 166)       # teal, matches the app icon
PAUSED = (245, 158, 11)       # amber
TEXT = (245, 245, 247)
MUTED = (170, 172, 180)
GLASS = (16, 17, 22)          # pill background
GLASS_ALPHA = 178             # 0..255

SS = 3  # supersampling factor for smooth edges

# 21-point hand skeleton (MediaPipe layout)
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
]
FINGERTIPS = (4, 8, 12, 16, 20)

_FONT_CANDIDATES = {
    "regular": [
        r"C:\Windows\Fonts\segoeui.ttf",
        "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "semibold": [
        r"C:\Windows\Fonts\seguisb.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
}


def _bgr(rgb):
    return (rgb[2], rgb[1], rgb[0])


@dataclass
class UiState:
    """Everything the overlay needs to draw one frame."""
    enabled: bool = True
    gesture: str | None = None        # label of the gesture being held
    progress: float | None = None     # 0..1 hold progress, None = no bar
    toast: str | None = None          # last action, shown briefly
    toast_age: float = 0.0            # seconds since the toast appeared
    volume: float | None = None       # 0..1 while pinching, else None
    show_help: bool = False
    help_rows: list = field(default_factory=list)  # [(gesture, action), ...]


class Overlay:
    TOAST_SECONDS = 1.8
    FADE_SECONDS = 0.45

    def __init__(self):
        self._fonts = {}
        self._cache = {}

    # ---------------- fonts and cached sprites ----------------
    def font(self, weight, px):
        key = (weight, px)
        if key not in self._fonts:
            font = None
            for path in _FONT_CANDIDATES[weight]:
                if os.path.exists(path):
                    try:
                        font = ImageFont.truetype(path, px)
                        break
                    except OSError:
                        continue
            self._fonts[key] = font or ImageFont.load_default(px)
        return self._fonts[key]

    def pill(self, text, px, color=TEXT, weight="semibold", dot=None, pad=None, alpha=GLASS_ALPHA):
        """Rounded translucent label (BGRA uint8), cached by its look."""
        key = ("pill", text, px, color, weight, dot, pad, alpha)
        if key in self._cache:
            return self._cache[key]
        f = self.font(weight, px * SS)
        pad_x, pad_y = pad or (int(px * 0.9), int(px * 0.55))
        pad_x, pad_y = pad_x * SS, pad_y * SS
        left, top, right, bottom = f.getbbox(text)
        tw, th = right - left, f.getbbox("Ag")[3] - f.getbbox("Ag")[1]
        dot_w = int(px * 0.5 * SS) if dot else 0
        gap = int(px * 0.55 * SS) if dot else 0
        w, h = tw + dot_w + gap + 2 * pad_x, th + 2 * pad_y
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=GLASS + (alpha,))
        x = pad_x
        if dot:
            cy = h // 2
            d.ellipse((x, cy - dot_w // 2, x + dot_w, cy + dot_w // 2), fill=dot + (255,))
            x += dot_w + gap
        ascent_top = f.getbbox("Ag")[1]
        d.text((x - left, pad_y - ascent_top), text, font=f, fill=color + (255,))
        sprite = self._to_bgra(img)
        self._cache[key] = sprite
        return sprite

    def help_card(self, rows, px):
        """Rounded card listing gesture -> action (BGRA uint8), cached."""
        key = ("help", tuple(rows), px)
        if key in self._cache:
            return self._cache[key]
        title_f = self.font("semibold", int(px * 1.15) * SS)
        name_f = self.font("regular", px * SS)
        act_f = self.font("semibold", px * SS)
        pad, row_h = int(px * 1.1) * SS, int(px * 1.75) * SS
        name_w = max((name_f.getlength(g) for g, _ in rows), default=0)
        act_w = max((act_f.getlength(a) for _, a in rows), default=0)
        col_gap = int(px * 1.4) * SS
        w = int(pad * 2 + name_w + col_gap + act_w)
        title_h = int(px * 2.3) * SS
        footer_h = int(px * 1.9) * SS
        h = pad * 2 + title_h + row_h * len(rows) + footer_h
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=int(px * 1.1) * SS, fill=GLASS + (205,))
        d.text((pad, pad), "Жесты", font=title_f, fill=TEXT + (255,))
        y = pad + title_h
        for gesture, action in rows:
            d.text((pad, y), gesture, font=name_f, fill=MUTED + (255,))
            d.text((pad + name_w + col_gap, y), action, font=act_f, fill=TEXT + (255,))
            y += row_h
        d.line((pad, y + footer_h * 0.25, w - pad, y + footer_h * 0.25), fill=(255, 255, 255, 40), width=SS)
        d.text((pad, y + footer_h * 0.45), "S — настройки     H — скрыть", font=name_f, fill=MUTED + (255,))
        sprite = self._to_bgra(img)
        self._cache[key] = sprite
        return sprite

    @staticmethod
    def _to_bgra(img):
        small = img.resize((max(1, img.width // SS), max(1, img.height // SS)), Image.LANCZOS)
        arr = np.asarray(small, dtype=np.uint8)
        return np.ascontiguousarray(arr[:, :, [2, 1, 0, 3]])

    # ---------------- blending ----------------
    @staticmethod
    def blit(frame, sprite, x, y, alpha=1.0):
        """Alpha-blend a BGRA sprite onto a BGR frame at (x, y), clipped."""
        fh, fw = frame.shape[:2]
        sh, sw = sprite.shape[:2]
        x0, y0, x1, y1 = max(0, x), max(0, y), min(fw, x + sw), min(fh, y + sh)
        if x0 >= x1 or y0 >= y1:
            return
        part = sprite[y0 - y:y1 - y, x0 - x:x1 - x]
        a = part[:, :, 3:4].astype(np.uint16)
        if alpha < 1.0:
            a = (a * max(0.0, alpha)).astype(np.uint16)
        dst = frame[y0:y1, x0:x1].astype(np.uint16)
        frame[y0:y1, x0:x1] = ((part[:, :, :3] * a + dst * (255 - a)) // 255).astype(np.uint8)

    # ---------------- hand ----------------
    @staticmethod
    def _xy(p):
        return (p.x, p.y) if hasattr(p, "x") else (p[0], p[1])

    def draw_hand(self, frame, lm, active=True):
        """Thin skeleton with accent fingertips."""
        if lm is None:
            return
        h, w = frame.shape[:2]
        s = h / 720
        pts = [(int(x * w), int(y * h)) for x, y in (self._xy(p) for p in lm)]
        line = (235, 235, 235)
        tip = _bgr(ACCENT if active else PAUSED)
        thick = max(1, round(2 * s))
        for a, b in HAND_CONNECTIONS:
            cv2.line(frame, pts[a], pts[b], line, thick, cv2.LINE_AA)
        for i, p in enumerate(pts):
            if i in FINGERTIPS:
                cv2.circle(frame, p, max(3, round(7 * s)), (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(frame, p, max(2, round(5 * s)), tip, -1, cv2.LINE_AA)
            else:
                cv2.circle(frame, p, max(2, round(3 * s)), line, -1, cv2.LINE_AA)

    # ---------------- whole overlay ----------------
    def render(self, frame, st: UiState):
        h, w = frame.shape[:2]
        s = max(0.7, h / 720)
        m = int(20 * s)  # margin

        if not st.enabled:  # dim the picture while paused
            cv2.convertScaleAbs(frame, frame, alpha=0.55)

        # status, top-left
        if st.enabled:
            status = self.pill("Активно", int(17 * s), dot=ACCENT)
        else:
            status = self.pill("Пауза", int(17 * s), dot=PAUSED)
        self.blit(frame, status, m, m)

        # help card (H), top-right
        if st.show_help and st.help_rows:
            card = self.help_card(st.help_rows, int(16 * s))
            self.blit(frame, card, w - card.shape[1] - m, m)

        # paused hint, center
        if not st.enabled:
            hint = self.pill("Нажми пробел, чтобы продолжить", int(22 * s), color=TEXT)
            self.blit(frame, hint, (w - hint.shape[1]) // 2, (h - hint.shape[0]) // 2)

        # current gesture + hold progress, bottom-center
        y_bottom = h - m
        if st.gesture and st.enabled:
            g = self.pill(st.gesture, int(20 * s))
            gx, gy = (w - g.shape[1]) // 2, y_bottom - g.shape[0]
            self.blit(frame, g, gx, gy)
            if st.progress is not None:
                inset = g.shape[0] // 2
                x0, x1, y = gx + inset, gx + g.shape[1] - inset, gy + g.shape[0] - max(3, int(5 * s))
                thick = max(2, int(3 * s))
                cv2.line(frame, (x0, y), (x1, y), (90, 90, 96), thick, cv2.LINE_AA)
                xe = x0 + int((x1 - x0) * max(0.0, min(1.0, st.progress)))
                if xe > x0:
                    cv2.line(frame, (x0, y), (xe, y), _bgr(ACCENT), thick, cv2.LINE_AA)
            y_bottom = gy - int(12 * s)

        # action toast, above the gesture pill, fades out
        if st.toast and st.toast_age < self.TOAST_SECONDS:
            fade = min(1.0, (self.TOAST_SECONDS - st.toast_age) / self.FADE_SECONDS)
            t = self.pill(st.toast, int(26 * s), color=ACCENT)
            self.blit(frame, t, (w - t.shape[1]) // 2, y_bottom - t.shape[0], alpha=fade)

        # pinch volume, slim vertical bar on the right
        if st.volume is not None and st.enabled:
            bar_h, bar_w = int(240 * s), max(6, int(10 * s))
            bx, by = w - m - bar_w // 2 - int(8 * s), (h - bar_h) // 2
            cv2.line(frame, (bx, by), (bx, by + bar_h), (60, 60, 66), bar_w, cv2.LINE_AA)
            level = max(0.0, min(1.0, st.volume))
            top = by + int(bar_h * (1 - level))
            cv2.line(frame, (bx, by + bar_h), (bx, top), _bgr(ACCENT), bar_w, cv2.LINE_AA)
            v = self.pill(f"{round(level * 100)}%", int(16 * s))
            self.blit(frame, v, bx - v.shape[1] // 2, by + bar_h + int(14 * s))

        # keyboard hint, bottom-left (hidden while the help card is open)
        if not st.show_help:
            k = self.pill("H  жесты   ·   S  настройки   ·   Пробел  пауза", int(13 * s),
                          color=MUTED, weight="regular", alpha=120)
            self.blit(frame, k, m, h - m - k.shape[0])
        return frame


# ---------------- Windows helpers (best effort, never block) ----------------
HIGHGUI_CLASS = "Main HighGUI class"  # top-level window class of cv2.namedWindow on Windows


def find_own_window(title):
    """HWND of *our* OpenCV window: right class, title and process id.

    Matching only the title is not enough: the console of run.bat can have the
    same title, and messaging another process's window can hang.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []
    pid = os.getpid()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def check(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return True
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        if buf.value != HIGHGUI_CLASS:
            return True
        user32.GetWindowTextW(hwnd, buf, 256)
        if buf.value == title:
            found.append(hwnd)
            return False
        return True

    try:
        user32.EnumWindows(check, 0)
    except Exception:
        return None
    return found[0] if found else None


def set_window_icon(hwnd, icon_path):
    """Give our window the app icon. Returns True when done."""
    if sys.platform != "win32" or not hwnd or not os.path.exists(icon_path):
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                      ctypes.c_int, ctypes.c_int, wintypes.UINT)
        user32.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                               wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                               ctypes.POINTER(ctypes.c_size_t))
        IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON, SMTO_ABORTIFHUNG = 1, 0x10, 0x0080, 0x0002
        result = ctypes.c_size_t()
        for kind, size in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
            icon = user32.LoadImageW(None, icon_path, IMAGE_ICON, size, size, LR_LOADFROMFILE)
            if icon:
                user32.SendMessageTimeoutW(hwnd, WM_SETICON, kind, icon, SMTO_ABORTIFHUNG, 200,
                                           ctypes.byref(result))
        return True
    except Exception:
        return False


class Hotkeys:
    """Window shortcuts that work with any keyboard layout (Russian too).

    On Windows the physical keys are read with GetAsyncKeyState, but only while
    our window is in front; elsewhere the characters from cv2.waitKey are used.
    """

    VK = {"h": 0x48, "s": 0x53, "q": 0x51, "space": 0x20, "esc": 0x1B}
    CHARS = {ord("h"): "h", ord("H"): "h", ord("s"): "s", ord("S"): "s", ord("q"): "q",
             ord("Q"): "q", ord(" "): "space", 27: "esc"}

    def __init__(self):
        self.hwnd = None
        self._down = {name: False for name in self.VK}
        self._last = {}  # key name -> time it was last reported
        self._user32 = None
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                self._user32 = ctypes.windll.user32
                self._user32.GetForegroundWindow.restype = wintypes.HWND
                self._user32.GetAsyncKeyState.restype = ctypes.c_short
            except Exception:
                self._user32 = None

    DEBOUNCE_S = 0.3  # one press can arrive both as a key and as a character

    def poll(self, waitkey_code, now=None):
        """Names of keys pressed since the last call ({"h", "space", ...}).

        Physical keys (any layout) and characters from cv2.waitKey are merged;
        the same key is reported at most once per DEBOUNCE_S.
        """
        import time
        now = time.monotonic() if now is None else now
        candidates = set()
        char = self.CHARS.get(waitkey_code & 0xFF) if waitkey_code is not None and waitkey_code >= 0 else None
        if char:
            candidates.add(char)
        if self._user32 is not None and self.hwnd:
            in_front = self._user32.GetForegroundWindow() == self.hwnd
            for name, vk in self.VK.items():
                state = self._user32.GetAsyncKeyState(vk)  # always read: clears the "tapped" bit
                down = bool(state & 0x8000)
                tapped = bool(state & 0x0001)  # pressed and released between two frames
                if in_front and (tapped or (down and not self._down[name])):
                    candidates.add(name)
                self._down[name] = down
        pressed = {n for n in candidates if now - self._last.get(n, float("-inf")) >= self.DEBOUNCE_S}
        for n in pressed:
            self._last[n] = now
        return pressed


def fit_to_window(frame, window):
    """Resize the frame to the window's picture area, so text is drawn sharp
    at screen resolution instead of being stretched by the window."""
    try:
        _x, _y, ww, wh = cv2.getWindowImageRect(window)
    except cv2.error:
        return frame
    fh, fw = frame.shape[:2]
    if ww <= 0 or wh <= 0:
        return frame
    scale = min(ww / fw, wh / fh)
    if abs(scale - 1.0) < 0.02:
        return frame
    size = (max(1, int(fw * scale)), max(1, int(fh * scale)))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    return cv2.resize(frame, size, interpolation=interp)
