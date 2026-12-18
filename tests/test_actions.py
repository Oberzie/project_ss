"""Tests for actions.py (run on any OS; Windows APIs are faked).

Run: python3 -m unittest tests.test_actions -v
"""

import contextlib
import ctypes
import io
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import actions  # noqa: E402

HAS_PYCAW_AT_IMPORT = actions.HAS_PYCAW  # before any test patches it

# Expected virtual-key code for every no-argument action.
EXPECTED_VK = {
    "play_pause": actions.VK_MEDIA_PLAY_PAUSE,
    "next_track": actions.VK_MEDIA_NEXT_TRACK,
    "prev_track": actions.VK_MEDIA_PREV_TRACK,
    "mute": actions.VK_VOLUME_MUTE,
    "volume_up": actions.VK_VOLUME_UP,
    "volume_down": actions.VK_VOLUME_DOWN,
    "next_slide": actions.VK_RIGHT,
    "prev_slide": actions.VK_LEFT,
}
KEY_DOWN = actions.KEYEVENTF_EXTENDEDKEY                            # 0x0001
KEY_UP = actions.KEYEVENTF_EXTENDEDKEY | actions.KEYEVENTF_KEYUP    # 0x0003


class FakeUser32:
    """Stands in for user32.dll and records keybd_event calls."""

    def __init__(self):
        self.calls = []

    def keybd_event(self, vk, scan, flags, extra):
        self.calls.append((vk, scan, flags, extra))


class FakeEndpoint:
    """Stands in for pycaw's IAudioEndpointVolume."""

    def __init__(self, level=0.5):
        self.level = level
        self.set_calls = []

    def SetMasterVolumeLevelScalar(self, level, context):
        self.set_calls.append((level, context))
        self.level = level

    def GetMasterVolumeLevelScalar(self):
        return self.level


class ActionsTestCase(unittest.TestCase):
    """Saves and restores the module state that tests change."""

    def setUp(self):
        actions.history.clear()
        actions.dry_run_keys.clear()
        patches = [
            mock.patch.object(actions, "DRY_RUN", True),
            mock.patch.object(actions, "VERBOSE", False),
            mock.patch.object(actions, "_user32", None),
            mock.patch.object(actions, "HAS_PYCAW", False),
            mock.patch.object(actions, "_endpoint", None),
            mock.patch.object(actions, "_pycaw_warned", False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(actions.history.clear)
        self.addCleanup(actions.dry_run_keys.clear)

    def use_windows(self, user32=None):
        """Pretend to be on Windows with dry-run off; return the fake user32."""
        for p in (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(actions, "DRY_RUN", False),
            mock.patch.dict(os.environ),
        ):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("GESTURE_DRY_RUN", None)
        fake = user32 or FakeUser32()
        actions._user32 = fake
        return fake


class DryRunTests(ActionsTestCase):
    def test_every_action_records_history(self):
        for name, func in actions.ACTIONS.items():
            self.assertTrue(func(), name)
            self.assertEqual(actions.history[-1], name)
        self.assertEqual(actions.history, list(actions.ACTIONS))

    def test_every_action_simulates_expected_key(self):
        for name, vk in EXPECTED_VK.items():
            actions.dry_run_keys.clear()
            if name in ("volume_up", "volume_down"):
                getattr(actions, name)(steps=1)
            else:
                getattr(actions, name)()
            self.assertEqual(actions.dry_run_keys, [vk], name)

    def test_volume_up_three_steps(self):
        out = io.StringIO()
        with mock.patch.object(actions, "VERBOSE", True), contextlib.redirect_stdout(out):
            self.assertTrue(actions.volume_up(steps=3))
        self.assertEqual(actions.history, ["volume_up"])
        self.assertEqual(actions.dry_run_keys, [actions.VK_VOLUME_UP] * 3)
        self.assertIn("[dry-run] volume_up", out.getvalue())
        self.assertIn("VOLUME_UP x3", out.getvalue())

    def test_volume_down_default_is_five_steps(self):
        actions.volume_down()
        self.assertEqual(actions.dry_run_keys, [actions.VK_VOLUME_DOWN] * 5)

    def test_volume_steps_are_clamped(self):
        self.assertFalse(actions.volume_up(steps=0))
        self.assertFalse(actions.volume_down(steps=-4))
        self.assertEqual(actions.history, [])
        actions.volume_up(steps=1000)
        self.assertEqual(len(actions.dry_run_keys), actions.MAX_VOLUME_STEPS)

    def test_history_is_bounded(self):
        for _ in range(actions.MAX_HISTORY + 10):
            actions.mute()
        self.assertEqual(len(actions.history), actions.MAX_HISTORY)

    def test_dry_run_never_calls_user32(self):
        fake = FakeUser32()
        actions._user32 = fake
        actions.play_pause()
        actions.next_slide()
        self.assertEqual(fake.calls, [])

    def test_env_var_forces_dry_run_on_windows(self):
        fake = self.use_windows()
        os.environ["GESTURE_DRY_RUN"] = "1"
        self.assertTrue(actions.is_dry_run())
        actions.next_track()
        self.assertEqual(fake.calls, [])
        self.assertEqual(actions.dry_run_keys, [actions.VK_MEDIA_NEXT_TRACK])

    def test_non_windows_platform_is_dry_run(self):
        with mock.patch.object(actions, "DRY_RUN", False), \
                mock.patch.object(sys, "platform", "linux"), \
                mock.patch.dict(os.environ):
            os.environ.pop("GESTURE_DRY_RUN", None)
            self.assertTrue(actions.is_dry_run())


class WindowsKeyTests(ActionsTestCase):
    """keybd_event receives the right VK codes and flags on 'win32'."""

    def test_is_not_dry_run(self):
        self.use_windows()
        self.assertFalse(actions.is_dry_run())

    def test_each_action_sends_key_down_and_up(self):
        fake = self.use_windows()
        for name, vk in EXPECTED_VK.items():
            fake.calls.clear()
            if name in ("volume_up", "volume_down"):
                self.assertTrue(getattr(actions, name)(steps=1))
            else:
                self.assertTrue(getattr(actions, name)())
            self.assertEqual(fake.calls, [(vk, 0, KEY_DOWN, 0), (vk, 0, KEY_UP, 0)], name)
        self.assertEqual(actions.history, list(EXPECTED_VK))
        self.assertEqual(actions.dry_run_keys, [])

    def test_volume_up_three_steps_sends_three_presses(self):
        fake = self.use_windows()
        actions.volume_up(steps=3)
        vk = actions.VK_VOLUME_UP
        self.assertEqual(fake.calls, [(vk, 0, KEY_DOWN, 0), (vk, 0, KEY_UP, 0)] * 3)
        self.assertEqual(actions.history, ["volume_up"])

    def test_keybd_event_error_does_not_crash(self):
        broken = FakeUser32()
        broken.keybd_event = mock.Mock(side_effect=OSError("boom"))
        self.use_windows(broken)
        with self.assertLogs(actions.log.name, "WARNING"):
            self.assertFalse(actions.play_pause())
        self.assertEqual(actions.history, [])


def fake_pycaw_modules(speakers, iface_cls=None):
    """sys.modules entries that fake pycaw.pycaw and comtypes."""
    if iface_cls is None:
        iface_cls = type("IAudioEndpointVolume", (), {"_iid_": "IID_IAudioEndpointVolume"})
    pycaw_mod = types.ModuleType("pycaw.pycaw")
    pycaw_mod.AudioUtilities = types.SimpleNamespace(
        GetSpeakers=mock.Mock(return_value=speakers)
    )
    pycaw_mod.IAudioEndpointVolume = iface_cls
    pycaw_pkg = types.ModuleType("pycaw")
    pycaw_pkg.pycaw = pycaw_mod
    comtypes_mod = types.ModuleType("comtypes")
    comtypes_mod.CoInitialize = mock.Mock()
    comtypes_mod.CLSCTX_ALL = 23
    return {"pycaw": pycaw_pkg, "pycaw.pycaw": pycaw_mod, "comtypes": comtypes_mod}


class VolumeTests(ActionsTestCase):
    @unittest.skipIf(sys.platform == "win32", "Linux/macOS only")
    def test_no_pycaw_off_windows(self):
        self.assertFalse(HAS_PYCAW_AT_IMPORT)

    def test_set_volume_without_pycaw_returns_false(self):
        self.assertFalse(actions.set_volume(0.5))
        self.assertFalse(actions.set_volume(7.0))
        self.assertFalse(actions.set_volume(-1.0))
        self.assertIsNone(actions.get_volume())
        self.assertEqual(actions.history, [])

    def test_clamp01(self):
        self.assertEqual(actions._clamp01(1.7), 1.0)
        self.assertEqual(actions._clamp01(-0.2), 0.0)
        self.assertEqual(actions._clamp01(0.25), 0.25)
        self.assertEqual(actions._clamp01(float("inf")), 1.0)
        self.assertIsNone(actions._clamp01(float("nan")))

    def test_set_volume_clamps_with_fake_endpoint(self):
        self.use_windows()
        endpoint = FakeEndpoint()
        actions.HAS_PYCAW = True
        actions._endpoint = endpoint
        self.assertTrue(actions.set_volume(1.7))
        self.assertTrue(actions.set_volume(-0.3))
        self.assertTrue(actions.set_volume(0.42))
        self.assertEqual([c[0] for c in endpoint.set_calls], [1.0, 0.0, 0.42])
        self.assertTrue(all(c[1] is None for c in endpoint.set_calls))
        self.assertAlmostEqual(actions.get_volume(), 0.42)
        self.assertEqual(actions.history, ["set_volume"] * 3)
        self.assertFalse(actions.set_volume(float("nan")))

    def test_set_volume_dry_run_does_not_touch_endpoint(self):
        endpoint = FakeEndpoint()
        actions.HAS_PYCAW = True
        actions._endpoint = endpoint
        self.assertTrue(actions.set_volume(0.8))
        self.assertEqual(endpoint.set_calls, [])
        self.assertEqual(actions.history, ["set_volume"])

    def test_endpoint_new_pycaw_api(self):
        endpoint = FakeEndpoint()
        speakers = types.SimpleNamespace(EndpointVolume=endpoint)  # no Activate
        modules = fake_pycaw_modules(speakers)
        actions.HAS_PYCAW = True
        with mock.patch.dict(sys.modules, modules):
            self.assertIs(actions._get_endpoint(), endpoint)
            self.assertIs(actions._get_endpoint(), endpoint)  # cached
        modules["comtypes"].CoInitialize.assert_called_once()
        modules["pycaw.pycaw"].AudioUtilities.GetSpeakers.assert_called_once()

    def test_endpoint_old_pycaw_api(self):
        class IAudioEndpointVolume(ctypes.Structure):
            _fields_ = [("dummy", ctypes.c_int)]
            _iid_ = "IID_IAudioEndpointVolume"

        class OldSpeakers:  # raw IMMDevice: only Activate, no EndpointVolume
            def __init__(self):
                self.args = None

            def Activate(self, iid, clsctx, params):
                self.args = (iid, clsctx, params)
                return ctypes.c_void_p(0x1234)

        speakers = OldSpeakers()
        actions.HAS_PYCAW = True
        with mock.patch.dict(sys.modules, fake_pycaw_modules(speakers, IAudioEndpointVolume)):
            endpoint = actions._get_endpoint()
        self.assertEqual(speakers.args, ("IID_IAudioEndpointVolume", 23, None))
        self.assertIsInstance(endpoint, ctypes.POINTER(IAudioEndpointVolume))
        self.assertEqual(ctypes.cast(endpoint, ctypes.c_void_p).value, 0x1234)

    def test_pycaw_init_failure_disables_and_logs_once(self):
        modules = fake_pycaw_modules(None)
        modules["pycaw.pycaw"].AudioUtilities.GetSpeakers.side_effect = OSError("no COM")
        actions.HAS_PYCAW = True
        with mock.patch.dict(sys.modules, modules), \
                self.assertLogs(actions.log.name, "WARNING") as logs:
            self.assertFalse(actions.set_volume(0.5))
            self.assertIsNone(actions.get_volume())
            self.assertFalse(actions.set_volume(0.5))
        self.assertFalse(actions.HAS_PYCAW)
        self.assertEqual(len(logs.records), 1)

    def test_pycaw_call_failure_disables(self):
        self.use_windows()
        endpoint = FakeEndpoint()
        endpoint.SetMasterVolumeLevelScalar = mock.Mock(side_effect=OSError("device gone"))
        actions.HAS_PYCAW = True
        actions._endpoint = endpoint
        with self.assertLogs(actions.log.name, "WARNING"):
            self.assertFalse(actions.set_volume(0.5))
        self.assertFalse(actions.HAS_PYCAW)
        self.assertIsNone(actions._endpoint)
        self.assertEqual(actions.history, [])


class LabelTests(ActionsTestCase):
    REQUIRED = (
        "play_pause", "next_track", "prev_track", "mute",
        "volume_up", "volume_down", "next_slide", "prev_slide", "set_volume",
        "open_url", "open_spotify", "open_telegram",
    )

    def test_public_api_exists(self):
        for name in self.REQUIRED + ("get_volume",):
            self.assertTrue(callable(getattr(actions, name, None)), name)
        self.assertIsInstance(actions.HAS_PYCAW, bool)

    def test_labels_cover_every_action(self):
        self.assertEqual(set(actions.ACTION_LABELS), set(self.REQUIRED))
        self.assertEqual(set(actions.ACTIONS) | {"set_volume", "open_url"}, set(self.REQUIRED))
        for name, func in actions.ACTIONS.items():
            self.assertIs(func, getattr(actions, name))

    def test_labels_are_short_ascii(self):
        for name, label in actions.ACTION_LABELS.items():
            self.assertTrue(label.isascii(), name)
            self.assertTrue(label.strip(), name)
            self.assertLessEqual(len(label), 20, name)

    def test_last_action_label(self):
        self.assertEqual(actions.last_action_label("-"), "-")
        actions.next_slide()
        self.assertEqual(actions.last_action_label(), "Next Slide")

class OpenUrlTests(unittest.TestCase):
    def setUp(self):
        self._dry = actions.DRY_RUN
        actions.DRY_RUN = True
        actions.history.clear()

    def tearDown(self):
        actions.DRY_RUN = self._dry

    def test_open_url_dry_run_records_and_does_not_open(self):
        from unittest import mock
        with mock.patch("webbrowser.open") as opener:
            self.assertTrue(actions.open_url("https://example.com"))
        opener.assert_not_called()
        self.assertEqual(actions.history[-1], "open_url")

    def test_open_url_real_mode_uses_webbrowser(self):
        from unittest import mock
        with mock.patch.object(actions, "is_dry_run", return_value=False), \
                mock.patch("webbrowser.open", return_value=True) as opener:
            self.assertTrue(actions.open_url("https://example.com"))
        opener.assert_called_once_with("https://example.com", new=2)

    def test_open_url_failure_returns_false(self):
        from unittest import mock
        with mock.patch.object(actions, "is_dry_run", return_value=False), \
                mock.patch("webbrowser.open", return_value=False):
            self.assertFalse(actions.open_url("https://example.com"))


if __name__ == "__main__":
    unittest.main()
