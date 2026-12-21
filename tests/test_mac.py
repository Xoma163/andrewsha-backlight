"""Cross-platform tests for the Mac bundle. Never open physical USB devices."""

import os
import plistlib
import subprocess
import sys
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from andrewsha_light.core.automation import OutputOptions, Settings
from andrewsha_light.core.profiles import Scene, profile_data
from andrewsha_light.core.storage import load_profiles, write_json
from andrewsha_light.hardware.devices import RAZER, Endpoint, KeyboardStream, apply_scene
from andrewsha_light.macos import usb as mac_hid
from andrewsha_light.macos.controller import MacController
from andrewsha_light.macos.session import LABEL, set_startup, startup_enabled
from tools.mac_seed import seed


class MacTest(unittest.TestCase):
    def test_mac_imports_ui_and_rules_without_windows(self):
        script = """
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import andrewsha_light.platforms as platforms
platforms.MAC = True
from PySide6.QtWidgets import QApplication
from andrewsha_light.core.automation import Settings
from andrewsha_light.core.profiles import Scene
from andrewsha_light.macos.controller import controller
from andrewsha_light.macos.session import ForegroundWatcher
from andrewsha_light.ui.app import Editor, EffectsDialog
from andrewsha_light.ui.tray import RulesPage, SettingsDialog, Library
assert 'andrewsha_light.hardware.memory' not in sys.modules
assert 'andrewsha_light.windows' not in sys.modules
assert 'andrewsha_light.hardware.monitor' not in sys.modules
assert set(controller.engine.outputs) == set(controller.engine.frame_outputs) == {'keyboard'}
app = QApplication([])
with TemporaryDirectory() as folder:
    scenes = {'main': Scene.solid('#004455'), 'other': Scene.solid('#110033')}
    editor = Editor(Path(folder) / 'profiles', scenes)
    assert [t.isHidden() for t in editor.tabs] == [False, True, True, True]
    editor.open_page(1)
    assert editor.pages.currentIndex() == 0
    editor.open_page(3)
    assert editor.pages.currentIndex() == 0
    editor.board.select_all()
    def pick(dialog):
        dialog.choices['gradient'].click()
        dialog.modes['wave'].click()
        return True
    with patch.object(EffectsDialog, 'exec', pick):
        editor.effects_button.click()
    assert editor.scene.gradients['keyboard']['mode'] == 'wave'
    settings = Settings.parse({'rules': {'Safari.app': 'other', 'game.exe': 'other'}}, scenes)
    assert settings.resolve('safari.app') == 'other' and settings.resolve('game.exe') == 'main'
    library = Library(scenes, settings, [])
    rules = RulesPage(editor, library.settings, [])
    with patch.object(Path, 'home', return_value=Path(folder)):
        dialog = SettingsDialog(editor, library, rules, None)
        assert [dialog.nav.item(i).text() for i in range(dialog.nav.count())] == [
            'Общие', 'Устройства', 'События', 'Профили', 'Автопрофили', 'О программе']
        assert set(dialog.fps) == {'keyboard'} and dialog.all_button.isHidden()
        assert dialog.session['lock'].currentData() == 'off'
        assert dialog.session['unlock'].currentData() == 'restore'
        assert dialog.session['wake'].currentData() == 'restore'
        assert dialog.session['shutdown'].currentData() == 'off'
        wake = dialog.session['wake']
        wake.setCurrentIndex(wake.findData('profile:other'))
        combo = dialog.session['lock']
        combo.setCurrentIndex(combo.findData('profile:other'))
        assert library.settings.session['lock'] == 'off'
        dialog.fps['keyboard'].setCurrentIndex(dialog.fps['keyboard'].findData(120))
        dialog.collect()
        assert library.settings.session == {'lock': 'profile:other', 'unlock': 'restore'}
        assert library.settings.power == {'wake': 'profile:other'}
        dialog.reload()
        assert combo.currentData() == 'profile:other'
        assert wake.currentData() == 'profile:other'
        assert library.settings.output.fps == {'keyboard': 120, 'case': 30, 'memory': 15, 'monitor': 60}
        assert set(dialog.devices) == {'keyboard'} and not dialog.lengths
        assert library.settings.output.devices == {'keyboard': True, 'monitor': False, 'case': False, 'memory': False}
        assert library.settings.lengths == settings.lengths
    with patch.dict(sys.modules, AppKit=Mock(), Foundation=Mock()):
        center = sys.modules['Foundation'].NSDistributedNotificationCenter.defaultCenter.return_value
        callbacks = {}
        def listen(event, obj, queue, callback):
            callbacks[event] = callback
            return event
        center.addObserverForName_object_queue_usingBlock_.side_effect = listen
        watcher = ForegroundWatcher(editor)
        events = []
        watcher.lock_changed.connect(events.append)
        callbacks['com.apple.screenIsLocked'](None)
        callbacks['com.apple.screenIsUnlocked'](None)
        assert events == [True, False]
        watcher.close()
        assert [c.args[0] for c in center.removeObserver_.call_args_list] == list(callbacks)
"""
        subprocess.run([sys.executable, "-c", script], check=True, timeout=30,
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))

    def test_worker_copies_scene_and_restores_profile_on_wake(self):
        worker = MacController()
        outputs = {"keyboard": Mock()}
        worker.engine.outputs = worker.engine.frame_outputs = outputs
        scene = Scene.solid("#aa1100")
        with patch.object(Endpoint, "locate", return_value=b"dummy"):
            worker.start()
            try:
                options = OutputOptions(repeat_seconds=0)
                options.devices.update(case=False, memory=False, monitor=False)
                worker.request({"op": "profile", "scene": vars(scene), "base": vars(scene),
                                "output": asdict(options)})
                preview = Scene.solid("#112233")
                worker.request({"op": "device", "device": "keyboard", "scene": vars(preview)})
                self.assertEqual(scene.colors["left"][0], "#aa1100")
                self.assertEqual(outputs["keyboard"].call_count, 2)
                worker.sleep()
                self.assertTrue(worker.request({"op": "status"})["sleeping"])
                for callback in outputs.values():
                    callback.assert_called_with(Scene.solid("#000000"))
                worker.wake()
                self.assertEqual(worker.request({"op": "status"})["connected"], ["keyboard"])
                self.assertEqual(outputs["keyboard"].call_args.args[0].colors["left"][0], "#112233")
                with self.assertRaises(RuntimeError):
                    worker.request({"op": "device", "device": "monitor", "scene": vars(scene)})
            finally:
                worker.close()
        self.assertFalse(worker.thread.is_alive())

    def test_kvm_path_change_restores_only_changed_device(self):
        worker = MacController()
        engine = worker.engine
        engine.outputs = engine.frame_outputs = {"keyboard": Mock()}
        with patch.object(Endpoint, "locate", autospec=True, side_effect=[b"old", b"new"]) as locate:
            worker._scan()
            worker._scan()
            self.assertEqual([call.args[0] for call in locate.call_args_list], [RAZER, RAZER])
        engine._handle_keyboard_event(1)
        self.assertAlmostEqual(engine.keyboard_ready_at, 1.35)
        self.assertFalse(engine.retry)
        with patch("andrewsha_light.core.engine.monotonic", return_value=1.5):
            engine.tick()
        engine.outputs["keyboard"].assert_called_once()

    def test_mac_hid_rejects_exclusive_access(self):
        with patch.object(mac_hid, "_library") as lib, patch("andrewsha_light.hardware.devices.MAC", True), \
                patch("andrewsha_light.hardware.devices.hid.enumerate") as enum:
            lib.return_value.hid_init.return_value = 0
            lib.return_value.hid_darwin_get_open_exclusive.return_value = 1
            with self.assertRaises(OSError):
                RAZER.locate()
            lib.return_value.hid_darwin_set_open_exclusive.assert_called_with(0)
            enum.assert_not_called()

    def test_mac_open_failure_reports_iokit_and_retries_without_cached_handle(self):
        scene = Scene.solid("#004455")
        stream = KeyboardStream()
        with (patch("andrewsha_light.hardware.devices.MAC", True),
              patch.object(Endpoint, "locate", return_value=b"dummy"),
              patch.object(mac_hid, "_library") as lib,
              patch.object(mac_hid.hid, "device") as device):
            dev = device.return_value
            dev.open_path.side_effect = [OSError("open failed"), OSError("open failed"), None]
            lib.return_value.hid_error.side_effect = [
                "hid_open_path: failed to open IOHIDDevice from mach entry: (0xE00002E2) not permitted",
                "hid_open_path: failed to open IOHIDDevice from mach entry: (0xE00002C5) exclusive access",
            ]
            with self.assertRaisesRegex(OSError, "Мониторинг ввода.*0xE00002E2"):
                apply_scene(RAZER, scene)
            lib.return_value.hid_error.assert_called_once_with(None)
            with self.assertRaisesRegex(OSError, "занят.*0xE00002C5"):
                stream.frame(scene)
            self.assertIsNone(stream.dev)
            dev.send_feature_report.assert_not_called()
            dev.send_feature_report.side_effect = len
            self.assertTrue(stream.frame(scene))
            self.assertEqual(dev.send_feature_report.call_count, 9)
            stream.close()

    def test_mac_open_failure_does_not_expose_raw_details(self):
        with patch.object(mac_hid, "_library") as lib:
            lib.return_value.hid_error.return_value = "device mach entry not found: private-path"
            self.assertIn("исчез", mac_hid.open_failure())
            lib.return_value.hid_error.return_value = "private-path (0xE00002BC)"
            detail = mac_hid.open_failure()
            self.assertIn("0xE00002BC", detail)
            self.assertNotIn("private-path", detail)
            lib.return_value.hid_error.return_value = None
            self.assertIn("Не удалось открыть", mac_hid.open_failure())

    def test_seed_preserves_existing_files_and_hidden_colors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "my-profiles.json"
            folder = root / "settings"
            scenes = {"active": Scene.solid("#001122"), "main": Scene.solid("#000000")}
            scenes["active"].colors["ram71"][2] = "#ff0000"
            scenes["active"].colors["rear"][3] = "#aabbcc"
            write_json(source, profile_data(scenes))
            seed(folder, source)
            self.assertEqual(load_profiles(folder / "profiles"), scenes)
            settings = Settings.load(folder / "automation.json", scenes)
            self.assertEqual(settings.default, "active")
            self.assertFalse(settings.output.devices["memory"])
            write_json(source, profile_data({"new": Scene.solid("#ffffff")}))
            seed(folder, source)
            self.assertEqual(load_profiles(folder / "profiles"), scenes)

    def test_login_agent_uses_bundle_and_respects_other_files(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "login.plist"
            with patch("andrewsha_light.macos.session.shortcut", return_value=path), \
                    patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(Path(tmp) / "test.app/Contents/MacOS/andrewsha-light")):
                self.assertFalse(startup_enabled())
                set_startup(True)
                self.assertTrue(startup_enabled())
                original = path.read_bytes()
                with patch.object(Path, "is_symlink", return_value=True):
                    self.assertRaises(OSError, startup_enabled)
                    self.assertRaises(OSError, set_startup, True)
                    self.assertRaises(OSError, set_startup, False)
                moved = Path(tmp) / "Applications/test.app/Contents/MacOS/andrewsha-light"
                with patch.object(sys, "executable", str(moved)):
                    self.assertFalse(startup_enabled())
                    self.assertEqual(path.read_bytes(), original)
                    set_startup(True)
                    self.assertTrue(startup_enabled())
                    self.assertEqual(plistlib.loads(path.read_bytes())["ProgramArguments"],
                                     [str(moved.resolve()), "--tray"])
                set_startup(False)
                self.assertFalse(path.exists())
                for data in (b"unrelated", b"<plist><dict>", plistlib.dumps({"Label": "other"}),
                             plistlib.dumps({"Label": LABEL, "ProgramArguments": "bad"})):
                    path.write_bytes(data)
                    self.assertRaises(OSError, startup_enabled)
                    self.assertRaises(OSError, set_startup, True)
                    self.assertRaises(OSError, set_startup, False)
                    self.assertEqual(path.read_bytes(), data)
