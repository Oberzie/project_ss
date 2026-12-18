"""Tests for settings.py (load / save / validation)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import settings as config  # noqa: E402


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "settings.json")

    def tearDown(self):
        self.dir.cleanup()

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def test_missing_file_gives_defaults(self):
        self.assertEqual(config.load_settings(self.path), config.DEFAULTS)

    def test_broken_json_gives_defaults(self):
        self.write("{not json")
        self.assertEqual(config.load_settings(self.path), config.DEFAULTS)

    def test_defaults_are_not_shared(self):
        conf = config.load_settings(self.path)
        conf["gestures"]["FIST"]["action"] = "none"
        self.assertEqual(config.DEFAULTS["gestures"]["FIST"]["action"], "mute")

    def test_save_and_load_round_trip(self):
        conf = config.load_settings(self.path)
        conf["gestures"]["FIST"] = {"action": "open_url", "url": "https://youtu.be/xyz"}
        conf["camera"], conf["mirror"], conf["pinch_volume"] = 1, False, False
        conf["hold_frames"], conf["cooldown_s"] = 10, 2.5
        config.save_settings(conf, self.path)
        self.assertEqual(config.load_settings(self.path), conf)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_cyrillic_is_kept_readable(self):
        conf = config.load_settings(self.path)
        conf["gestures"]["POINT"] = {"action": "open_url", "url": "https://ru.wikipedia.org/wiki/Жест"}
        config.save_settings(conf, self.path)
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("Жест", f.read())

    def test_unknown_values_are_dropped(self):
        self.write({
            "gestures": {"FIST": {"action": "format_disk"}, "NOSE": {"action": "mute"},
                         "POINT": "oops"},
            "camera": "abc", "hold_frames": 999, "cooldown_s": -4, "mirror": "yes",
            "extra": 1,
        })
        conf = config.load_settings(self.path)
        self.assertEqual(conf["gestures"]["FIST"]["action"], "mute")
        self.assertNotIn("NOSE", conf["gestures"])
        self.assertEqual(conf["gestures"]["POINT"], config.DEFAULTS["gestures"]["POINT"])
        self.assertEqual(conf["camera"], 0)
        self.assertEqual(conf["hold_frames"], 20)
        self.assertEqual(conf["cooldown_s"], 0.3)
        self.assertTrue(conf["mirror"])
        self.assertNotIn("extra", conf)

    def test_booleans_are_not_numbers(self):
        self.write({"camera": True, "hold_frames": False})
        conf = config.load_settings(self.path)
        self.assertEqual(conf["camera"], 0)
        self.assertEqual(conf["hold_frames"], 6)

    def test_url_validation(self):
        good = ["https://youtu.be/abc", "http://example.com", " https://x.org/a?b=1 "]
        bad = ["", "youtube.com", "ftp://x.org", "https://", "javascript:alert(1)", None, 5]
        for url in good:
            self.assertTrue(config.is_valid_url(url), url)
        for url in bad:
            self.assertFalse(config.is_valid_url(url), url)

    def test_only_youtube_links(self):
        yes = ["https://www.youtube.com/watch?v=abc", "https://youtu.be/abc?si=1",
               "http://m.youtube.com/watch?v=a", "https://music.youtube.com/watch?v=a",
               "https://YouTube.com/shorts/x"]
        no = ["https://example.com", "https://youtube.com.evil.org/x", "https://notyoutube.com/x",
              "https://evil.org/youtube.com", "youtube.com/watch?v=a", ""]
        for url in yes:
            self.assertTrue(config.is_youtube_url(url), url)
        for url in no:
            self.assertFalse(config.is_youtube_url(url), url)

    def test_non_youtube_link_is_never_bound(self):
        conf = config.load_settings(self.path)
        conf["gestures"]["VICTORY"] = {"action": "open_url", "url": "https://example.com"}
        self.assertNotIn("VICTORY", config.bindings(conf))
        self.assertEqual(config.bad_urls(conf), ["VICTORY"])

    def test_bindings_skip_none_and_bad_links(self):
        conf = config.load_settings(self.path)
        conf["gestures"]["FIST"]["action"] = "none"
        conf["gestures"]["POINT"] = {"action": "open_url", "url": "not a link"}
        b = config.bindings(conf)
        self.assertNotIn("FIST", b)
        self.assertNotIn("POINT", b)
        self.assertEqual(b["OPEN_PALM"], ("play_pause", {}))
        self.assertEqual(b["MIDDLE_FINGER"], ("open_url", {"url": config.DEFAULT_URL}))
        self.assertEqual(config.bad_urls(conf), ["POINT"])

    def test_every_action_has_names(self):
        for action in config.ACTION_NAMES:
            if action != "none":
                self.assertIn(action, config.ACTION_SCREEN)
                self.assertTrue(config.ACTION_SCREEN[action].isascii())
        for g in config.GESTURE_ORDER:
            self.assertIn(g, config.GESTURE_NAMES)
            self.assertTrue(config.GESTURE_SCREEN[g].isascii())

    def test_actions_exist_in_actions_module(self):
        import actions
        for action in config.ACTION_NAMES:
            if action != "none":
                self.assertTrue(callable(getattr(actions, action, None)), action)

    def test_gesture_ids_match_gestures_module(self):
        import gestures
        for g in config.GESTURE_ORDER:
            self.assertEqual(getattr(gestures, g), g)

    def test_screen_label(self):
        self.assertEqual(config.screen_label("open_url", {"url": "https://youtu.be/x"}), "YouTube")
        self.assertEqual(config.screen_label("open_url", {"url": "https://www.youtube.com/watch?v=x"}), "YouTube")
        self.assertEqual(config.screen_label("mute", {}), "Mute")


if __name__ == "__main__":
    unittest.main()
