"""Cross-platform tests for the Mac bundle. Never open physical USB devices."""

import os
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
from andrewsha_light.hardware.devices import RAZER, Endpoint
from andrewsha_light.macos import usb as mac_hid
from andrewsha_light.macos.controller import MacController
from andrewsha_light.macos.session import set_startup
from tools.mac_seed import seed


class MacTest(unittest.TestCase):
    def test_mac_imports_ui_and_rules_without_windows(self):
        script = """
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import andrewsha_light.platforms as platforms
platforms.MAC = True
from PySide6.QtWidgets import QApplication
from andrewsha_light.core.automation import Settings
from andrewsha_light.core.profiles import Scene
from andrewsha_light.macos.controller import controller
from andrewsha_light.ui.app import Editor, EffectsDialog
from andrewsha_light.ui.tray import RulesPage, SettingsDialog, Library
assert 'andrewsha_light.hardware.memory' not in sys.modules
assert 'andrewsha_light.windows' not in sys.modules
assert set(controller.engine.outputs) == {'keyboard', 'monitor'}
app = QApplication([])
with TemporaryDirectory() as folder:
    scenes = {'main': Scene.solid('#004455'), 'other': Scene.solid('#110033')}
    editor = Editor(Path(folder) / 'profiles', scenes)
    assert [t.isHidden() for t in editor.tabs] == [False, True, True, False]
    editor.open_page(1)
    assert editor.pages.currentIndex() == 0
    editor.open_page(3)
    def pick(dialog):
        assert 'rainbow' in dialog.choices
        dialog.choices['gradient'].click()
        dialog.modes['wave'].click()
        return True
    with patch.object(EffectsDialog, 'exec', pick):
        editor.effects_button.click()
    assert editor.scene.gradients['monitor']['mode'] == 'wave'
    from PySide6.QtCore import Qt
    editor.choose_led('rear', 6, Qt.KeyboardModifier.NoModifier)
    assert editor.scene.masks == {'monitor': {'rear': [6]}}
    settings = Settings.parse({'rules': {'Safari.app': 'other', 'game.exe': 'other'}}, scenes)
    assert settings.resolve('safari.app') == 'other' and settings.resolve('game.exe') == 'main'
    library = Library(scenes, settings, [])
    rules = RulesPage(editor, library.settings, [])
    with patch('andrewsha_light.ui.settings_ui.shortcut', return_value=Path(folder)/'dummy.plist'):
        dialog = SettingsDialog(editor, library, rules, None)
        assert set(dialog.fps) == {'keyboard', 'monitor'}
        dialog.fps['monitor'].setCurrentIndex(dialog.fps['monitor'].findData(120))
        dialog.collect()
        assert library.settings.output.fps == {'keyboard': 15, 'case': 30, 'memory': 15, 'monitor': 120}
        assert set(dialog.devices) == {'keyboard', 'monitor'} and not dialog.lengths
        assert library.settings.output.devices == {'keyboard': True, 'monitor': True, 'case': False, 'memory': False}
        assert library.settings.lengths == settings.lengths
"""
        subprocess.run([sys.executable, "-c", script], check=True, timeout=30,
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))

    def test_worker_copies_scene_and_restores_profile_on_wake(self):
        worker = MacController()
        outputs = {"keyboard": Mock(), "monitor": Mock()}
        worker.engine.outputs = worker.engine.frame_outputs = outputs
        scene = Scene.solid("#aa1100")
        with patch.object(Endpoint, "locate", return_value=b"dummy"):
            worker.start()
            try:
                options = OutputOptions(repeat_seconds=0)
                options.devices.update(case=False, memory=False)
                worker.request({"op": "profile", "scene": vars(scene), "base": vars(scene),
                                "output": asdict(options)})
                preview = Scene.solid("#112233")
                worker.request({"op": "device", "device": "monitor", "scene": vars(preview)})
                self.assertEqual(scene.colors["logo"], ["#aa1100"])
                self.assertEqual(outputs["keyboard"].call_count, 1)
                self.assertEqual(outputs["monitor"].call_count, 2)
                worker.sleep()
                self.assertTrue(worker.request({"op": "status"})["sleeping"])
                for callback in outputs.values():
                    callback.assert_called_with(Scene.solid("#000000"))
                worker.wake()
                self.assertEqual(worker.request({"op": "status"})["connected"], ["keyboard", "monitor"])
                self.assertEqual(outputs["monitor"].call_args.args[0].colors["logo"], ["#112233"])
                with self.assertRaises(RuntimeError):
                    worker.request({"op": "device", "device": "case", "scene": vars(scene)})
            finally:
                worker.close()
        self.assertFalse(worker.thread.is_alive())

    def test_kvm_path_change_restores_only_changed_device(self):
        worker = MacController()
        engine = worker.engine
        engine.options.devices.update(case=False, memory=False)
        engine.outputs = engine.frame_outputs = {"keyboard": Mock(), "monitor": Mock()}
        worker.paths = {"keyboard": b"old", "monitor": b"same"}
        with patch.object(Endpoint, "locate", side_effect=[b"new", b"same"]):
            worker._scan(1)
        engine._handle_keyboard_event(1)
        self.assertEqual(set(engine.retry), {"keyboard"})
        with patch("andrewsha_light.core.engine.monotonic", return_value=1.5):
            engine.tick()
        engine.outputs["keyboard"].assert_called_once()
        engine.outputs["monitor"].assert_not_called()
        worker.paths["monitor"] = b"old"
        with patch.object(Endpoint, "locate", side_effect=[b"new", b"changed"]):
            worker._scan(2)
        self.assertEqual(set(engine.retry), {"monitor"})

    def test_mac_hid_rejects_exclusive_access_and_wrong_display(self):
        with patch.object(mac_hid, "_library") as lib, patch("andrewsha_light.hardware.devices.MAC", True), \
                patch("andrewsha_light.hardware.devices.hid.enumerate") as enum:
            lib.return_value.hid_init.return_value = 0
            lib.return_value.hid_darwin_get_open_exclusive.return_value = 1
            with self.assertRaises(OSError):
                RAZER.locate()
            lib.return_value.hid_darwin_set_open_exclusive.assert_called_with(0)
            enum.assert_not_called()
        with patch.object(mac_hid, "displays") as displays:
            for ids in ([], [(0x1c54, 0x3207)], [(0x1c54, 0x3201)] * 2):
                displays.return_value = ids
                with self.assertRaises(OSError):
                    mac_hid.check_display()
            displays.return_value = [(0x610, 1), (0x1c54, 0x3201)]
            mac_hid.check_display()

    def test_seed_preserves_existing_files_and_hidden_colors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "my-profiles.json"
            folder = root / "settings"
            scenes = {"active": Scene.solid("#001122"), "main": Scene.solid("#000000")}
            scenes["active"].colors["ram71"][2] = "#ff0000"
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
                set_startup(True)
                self.assertIn(b"--tray", path.read_bytes())
                set_startup(False)
                self.assertFalse(path.exists())
                path.write_bytes(b"unrelated")
                with self.assertRaises(OSError):
                    set_startup(False)
                self.assertEqual(path.read_bytes(), b"unrelated")
