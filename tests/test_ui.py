"""Tests for the camera overlay (ui.py). Skipped without OpenCV / Pillow."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import numpy as np
    import ui
    HAVE_DEPS = True
except ImportError:
    HAVE_DEPS = False


@unittest.skipUnless(HAVE_DEPS, "needs numpy, opencv and pillow")
class OverlayTest(unittest.TestCase):
    def setUp(self):
        self.ov = ui.Overlay()

    def frame(self, w=1280, h=720, value=100):
        return np.full((h, w, 3), value, np.uint8)

    def test_every_state_renders(self):
        rows = [("Кулак", "Выключить / включить звук"), ("Щипок", "Громкость плавно")]
        states = [
            ui.UiState(),
            ui.UiState(gesture="Кулак", progress=0.5),
            ui.UiState(gesture="Щипок", volume=0.3, toast="Громкость 30%", toast_age=0.1),
            ui.UiState(show_help=True, help_rows=rows, toast="Пауза / продолжить", toast_age=1.6),
            ui.UiState(enabled=False),
        ]
        for size in ((1280, 720), (640, 480), (320, 240)):
            for st in states:
                with self.subTest(size=size, st=st):
                    f = self.frame(*size)
                    out = self.ov.render(f, st)
                    self.assertIs(out, f)
                    self.assertEqual(f.shape, (size[1], size[0], 3))

    def test_overlay_changes_pixels_and_pause_dims(self):
        f = self.frame()
        self.ov.render(f, ui.UiState())
        self.assertTrue((f != 100).any())
        p = self.frame()
        self.ov.render(p, ui.UiState(enabled=False))
        self.assertLess(int(p[360, 200, 0]), 100)  # dimmed area away from the labels

    def test_toast_fades_out(self):
        early, late = self.frame(), self.frame()
        self.ov.render(early, ui.UiState(toast="Привет", toast_age=0.1))
        self.ov.render(late, ui.UiState(toast="Привет", toast_age=5.0))
        clean = self.frame()
        self.ov.render(clean, ui.UiState())
        self.assertTrue((early != clean).any())
        self.assertTrue((late == clean).all())

    def test_pill_is_cached_bgra(self):
        a = self.ov.pill("Кулак", 20)
        self.assertIs(a, self.ov.pill("Кулак", 20))
        self.assertEqual(a.shape[2], 4)
        self.assertEqual(a.dtype, np.uint8)

    def test_blit_clips_at_edges(self):
        f = self.frame(100, 50)
        sprite = np.full((30, 40, 4), 255, np.uint8)
        for x, y in ((-20, -10), (80, 40), (500, 500), (-100, -100)):
            self.ov.blit(f, sprite, x, y)  # must not raise
        self.assertTrue((f[0, 0] == 255).all())

    def test_draw_hand_accepts_points_and_tuples(self):
        pts = [(0.3 + i * 0.01, 0.5 - i * 0.01) for i in range(21)]
        f = self.frame()
        self.ov.draw_hand(f, pts)
        self.ov.draw_hand(f, None)
        self.assertTrue((f != 100).any())


    def test_fit_to_window_without_window_keeps_frame(self):
        f = self.frame(640, 480)
        self.assertIs(ui.fit_to_window(f, "no such window"), f)


@unittest.skipUnless(HAVE_DEPS, "needs numpy, opencv and pillow")
class HotkeysTest(unittest.TestCase):
    def test_waitkey_fallback(self):
        hk = ui.Hotkeys()
        hk._user32 = None  # behave like a non-Windows system
        self.assertEqual(hk.poll(ord("h"), now=1.0), {"h"})
        self.assertEqual(hk.poll(ord("Q"), now=2.0), {"q"})
        self.assertEqual(hk.poll(27, now=3.0), {"esc"})
        self.assertEqual(hk.poll(-1, now=4.0), set())

    def test_key_and_char_of_one_press_count_once(self):
        class FakeUser32:
            def GetForegroundWindow(self):
                return 42
            def GetAsyncKeyState(self, vk):
                return -32768 if vk == 0x48 else 0
        hk = ui.Hotkeys()
        hk._user32, hk.hwnd = FakeUser32(), 42
        self.assertEqual(hk.poll(-1, now=10.0), {"h"})       # physical key
        self.assertEqual(hk.poll(ord("h"), now=10.05), set())  # its character, next frame
        self.assertEqual(hk.poll(ord("h"), now=11.0), {"h"})   # a later, separate press

    def test_physical_keys_any_layout(self):
        class FakeUser32:
            def __init__(self):
                self.down, self.front, self.tapped = set(), 42, set()
            def GetForegroundWindow(self):
                return self.front
            def GetAsyncKeyState(self, vk):
                value = (-32768 if vk in self.down else 0) | (1 if vk in self.tapped else 0)
                self.tapped.discard(vk)
                return value
        hk = ui.Hotkeys()
        hk._user32, hk.hwnd = FakeUser32(), 42
        hk._user32.down = {0x48}           # physical H, whatever letter the layout types
        self.assertEqual(hk.poll(-1, now=1.0), {"h"})
        self.assertEqual(hk.poll(-1, now=2.0), set())  # still held: no repeat
        hk._user32.down = set()
        hk.poll(-1, now=3.0)
        hk._user32.down = {0x48}
        hk._user32.front = 7                  # another window in front: ignored
        self.assertEqual(hk.poll(-1, now=4.0), set())

    def test_very_short_tap_is_not_missed(self):
        class FakeUser32:
            tapped = set()
            def GetForegroundWindow(self):
                return 42
            def GetAsyncKeyState(self, vk):
                value = 1 if vk in self.tapped else 0
                self.tapped.discard(vk)
                return value
        hk = ui.Hotkeys()
        hk._user32, hk.hwnd = FakeUser32(), 42
        hk._user32.tapped = {0x53}  # S pressed and released between two frames
        self.assertEqual(hk.poll(-1, now=1.0), {"s"})
        self.assertEqual(hk.poll(-1, now=2.0), set())


if __name__ == "__main__":
    unittest.main()
