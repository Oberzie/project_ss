"""Tests for the settings window. Skipped where tkinter or a display is missing."""

import os
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    HAVE_TK = True
except Exception:  # no tkinter or no display
    HAVE_TK = False


def load_gui():
    loader = SourceFileLoader("settings_gui", os.path.join(ROOT, "settings_gui.pyw"))
    module = module_from_spec(spec_from_loader("settings_gui", loader))
    loader.exec_module(module)
    return module


@unittest.skipUnless(HAVE_TK, "tkinter with a display is required")
class SettingsWindowTest(unittest.TestCase):
    def setUp(self):
        self.gui = load_gui()
        self.errors = []
        self.gui.messagebox.showerror = lambda title, text: self.errors.append(text)
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "settings.json")
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = self.gui.SettingsWindow(self.root, path=self.path)

    def tearDown(self):
        self.root.destroy()
        self.dir.cleanup()

    def set_row(self, gesture, action, url=None):
        action_var, url_var, _entry = self.win.rows[gesture]
        action_var.set(self.gui.config.ACTION_NAMES[action])
        if url is not None:
            url_var.set(url)
        self.win.sync_row(gesture)

    def test_shows_defaults(self):
        self.assertEqual(self.win.collect(), self.gui.config.DEFAULTS)

    def test_save_writes_file(self):
        self.set_row("FIST", "next_track")
        self.assertTrue(self.win.save())
        saved = self.gui.config.load_settings(self.path)
        self.assertEqual(saved["gestures"]["FIST"]["action"], "next_track")

    def test_link_gets_https_prefix(self):
        self.set_row("POINT", "open_url", "youtu.be/abc123")
        self.assertTrue(self.win.save())
        saved = self.gui.config.load_settings(self.path)
        self.assertEqual(saved["gestures"]["POINT"]["url"], "https://youtu.be/abc123")

    def test_non_youtube_link_is_not_saved(self):
        self.set_row("POINT", "open_url", "https://example.com/page")
        self.assertFalse(self.win.save())
        self.assertTrue(self.errors)
        self.assertFalse(os.path.exists(self.path))

    def test_bad_link_is_not_saved(self):
        self.set_row("POINT", "open_url", "not a link")
        self.assertFalse(self.win.save())
        self.assertTrue(self.errors)
        self.assertFalse(os.path.exists(self.path))

    def test_link_box_enabled_only_for_open_url(self):
        self.set_row("FIST", "mute")
        self.assertEqual(str(self.win.rows["FIST"][2].cget("state")), "disabled")
        self.set_row("FIST", "open_url")
        self.assertEqual(str(self.win.rows["FIST"][2].cget("state")), "normal")

    def test_reset_restores_defaults_without_saving(self):
        self.set_row("FIST", "none")
        self.win.reset()
        self.assertEqual(self.win.collect(), self.gui.config.DEFAULTS)
        self.assertFalse(os.path.exists(self.path))

    def test_hold_time_text(self):
        self.win.hold_var.set(15)
        self.win.update_texts()
        self.assertEqual(self.win.hold_text.get(), "0,5 с")


if __name__ == "__main__":
    unittest.main()
