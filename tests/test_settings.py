import json
import os
import sys
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from andrewsha_light.core.automation import OutputOptions, Settings
from andrewsha_light.core.engine import Engine
from andrewsha_light.core.library import Library
from andrewsha_light.core.profiles import DEVICE_ZONES, JARGB, MAX_LEDS, Scene, profile_data
from andrewsha_light.core.storage import load_profiles as load
from andrewsha_light.core.storage import save_profiles as save
from andrewsha_light.core.storage import write_json
from andrewsha_light.hardware.devices import case_reports
from andrewsha_light.platforms import data_dir, windows_local_dir
from andrewsha_light.ui.app import Editor
from andrewsha_light.ui.diagnostics import device_status, report
from andrewsha_light.ui.tray import Controller, RulesPage, SettingsDialog
from andrewsha_light.windows import ipc, startup


class SettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "profiles"
        self.boot = self.root / "boot.json"
        self.scenes = {"main": Scene.solid("#010203"), "Игры": Scene.solid("#332211")}
        self.settings = Settings("main", {"game.exe": "Игры"})
        self.library = Library(self.scenes, self.settings, ["#123456"])
        write_json(self.boot, vars(self.scenes["main"]))
        self.outputs = {d: Mock() for d in DEVICE_ZONES}

    def tray_with_settings(self):
        self.enterContext(patch("andrewsha_light.ui.tray.ForegroundWatcher"))
        self.enterContext(patch("andrewsha_light.ui.tray.request", return_value={"errors": {}}))
        self.enterContext(patch("andrewsha_light.ui.settings_ui.startup_enabled", return_value=False))
        tray = self.enterContext(patch("andrewsha_light.ui.tray.QSystemTrayIcon"))
        tray.return_value.icon.return_value = QIcon()
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        ctrl = Controller(editor)
        lib = Library(editor.scenes, ctrl.settings, editor.recent)
        ctrl.dialog = SettingsDialog(editor, lib, RulesPage(editor, lib.settings, []), ctrl.commit)
        ctrl.dialog.setModal(True)
        ctrl.dialog.show()
        self.addCleanup(ctrl.dialog.reject)
        ctrl.populate()
        return ctrl

    def test_tray_commands_stay_enabled_and_open_editor_closes_clean_settings(self):
        ctrl = self.tray_with_settings()
        self.assertTrue(all(action.isEnabled() for action in ctrl.menu.actions()))
        with patch.object(QMessageBox, "question") as ask:
            ctrl.open_action.trigger()
            ask.assert_not_called()
        self.assertFalse(ctrl.dialog.isVisible())
        self.assertTrue(ctrl.editor.isVisible())

    def test_tray_open_can_cancel_or_discard_settings(self):
        ctrl = self.tray_with_settings()
        ctrl.dialog.fields["live"].toggle()
        buttons = QMessageBox.StandardButton
        with patch.object(QMessageBox, "question", side_effect=[buttons.Cancel, buttons.Discard]):
            ctrl.open_action.trigger()
            self.assertTrue(ctrl.dialog.isVisible())
            self.assertFalse(ctrl.editor.isVisible())
            ctrl.open_action.trigger()
            self.assertFalse(ctrl.dialog.isVisible())
            self.assertTrue(ctrl.editor.isVisible())
            self.assertFalse(ctrl.settings.live)

    def test_tray_quit_discards_both_drafts_without_prompt_or_commit(self):
        ctrl = self.tray_with_settings()
        ctrl.editor.dirty = True
        ctrl.dialog.fields["live"].toggle()
        with (patch.object(QApplication, "exit") as exit_app,
              patch.object(QMessageBox, "question") as ask,
              patch.object(ctrl.editor, "can_discard") as discard,
              patch.object(ctrl.dialog, "commit") as commit):
            ctrl.quit_action.trigger()
            exit_app.assert_called_once_with(0)
            ask.assert_not_called()
            discard.assert_not_called()
            commit.assert_not_called()
        self.assertFalse(ctrl.dialog.isVisible())
        self.assertFalse(ctrl.settings.live)
        self.assertFalse(ctrl.path.exists())

    def test_tray_quit_without_settings_bypasses_window_close_policy(self):
        ctrl = self.tray_with_settings()
        ctrl.dialog.reject()
        ctrl.dialog = None
        ctrl.editor.dirty = True
        ctrl.editor.hide_on_close = False
        with (patch.object(QApplication, "exit") as exit_app,
              patch.object(ctrl.editor, "can_discard") as discard):
            ctrl.quit_action.trigger()
            exit_app.assert_called_once_with(0)
            discard.assert_not_called()

    def test_tray_profile_waits_for_successful_settings_save(self):
        ctrl = self.tray_with_settings()
        ctrl.dialog.fields["live"].toggle()
        action = next(a for a in ctrl.profile_menu.actions() if a.text() == "Игры")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
            with (patch.object(ctrl.dialog, "commit", side_effect=OSError("test")),
                  patch.object(QMessageBox, "warning")):
                action.trigger()
                self.assertTrue(ctrl.dialog.isVisible())
                self.assertEqual(ctrl.settings.default, "main")
            action.trigger()
        self.assertFalse(ctrl.dialog.isVisible())
        saved = Settings.load(ctrl.path, ctrl.editor.scenes)
        self.assertTrue(saved.live)
        self.assertEqual(saved.default, "Игры")

    def test_windows_data_follows_project_or_standalone_package(self):
        project = self.root.resolve() / "Проект"
        module = project / "andrewsha_light/platforms.py"
        module.parent.mkdir(parents=True)
        module.touch()
        with patch("andrewsha_light.platforms.__file__", str(module)):
            self.assertEqual(data_dir(), project / "user")
        with patch.object(sys, "frozen", True, create=True):
            for package, expected in ((project / "dist", project), (self.root / "portable", self.root / "portable")):
                for relative in ("andrewsha-light-editor.exe", "andrewsha-light-editor/andrewsha-light-editor.exe"):
                    with patch.object(sys, "executable", str(package / relative)):
                        self.assertEqual(data_dir(), expected / "user")
            renamed = self.root / "andrewsha-light-editor"
            renamed.mkdir()
            (renamed / "install-service.bat").touch()
            with patch.object(sys, "executable", str(renamed / "andrewsha-light-editor.exe")):
                self.assertEqual(data_dir(), renamed / "user")

    def test_installed_editor_uses_user_path_and_refuses_missing_target(self):
        installed = self.root / "Program Files"
        exe = installed / "andrewsha-light/editor/andrewsha-light-editor.exe"
        with (patch.dict(os.environ, LOCALAPPDATA=str(self.root), ProgramFiles=str(installed)),
              patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(exe))):
            local = windows_local_dir()
            self.assertEqual(data_dir(), local)
            local.mkdir()
            folder = self.root / "Мой проект/user"
            (local / "user.path").write_text(str(folder), encoding="utf-8-sig")
            with self.assertRaises(ValueError):
                data_dir()
            folder.mkdir(parents=True)
            self.assertEqual(data_dir(), folder)

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    @patch("andrewsha_light.ui.tray.request", return_value={"errors": {}})
    def test_window_migrates_to_json_and_can_be_forgotten(self, request, tray, watcher):
        tray.return_value.icon.return_value = QIcon()
        path = self.root / "automation.json"
        self.settings.save(path)
        original = path.read_bytes()
        geometry = self.root / "window.json"
        legacy = self.root / "window.bin"
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        editor.setGeometry(60, 85, 1150, 750)
        legacy.write_bytes(bytes(editor.saveGeometry()))
        editor.move(0, 0)
        control = Controller(editor)
        self.assertFalse(legacy.exists())
        saved = json.loads(geometry.read_text())
        self.assertEqual(saved["x"], editor.geometry().x())
        self.assertEqual(saved["width"], editor.width())
        editor.setGeometry(110, 120, 1180, 760)
        editor.setWindowState(Qt.WindowState.WindowMaximized)
        control.save_geometry()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(json.loads(geometry.read_text()),
                         {"x": 110, "y": 120, "width": 1180, "height": 760, "maximized": True})
        reopened = Editor(self.path, self.scenes)
        self.addCleanup(reopened.deleteLater)
        other = Controller(reopened)
        self.assertTrue(reopened.isMaximized())
        self.assertEqual(reopened.normalGeometry().topLeft(), editor.normalGeometry().topLeft())
        self.library.settings.remember_window = False
        other.commit(self.library, False, False)
        other.save_geometry()
        self.assertFalse(geometry.exists())

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    @patch("andrewsha_light.ui.tray.request", return_value={"errors": {}})
    def test_window_migration_keeps_legacy_on_write_error(self, request, tray, watcher):
        tray.return_value.icon.return_value = QIcon()
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        legacy = self.root / "window.bin"
        legacy.write_bytes(bytes(editor.saveGeometry()))
        with patch("andrewsha_light.ui.tray.write_json", side_effect=OSError("disk full")) as write:
            Controller(editor)
        write.assert_called_once()
        self.assertTrue(legacy.is_file())
        self.assertFalse((self.root / "window.json").exists())

    def test_old_settings_and_invalid_values(self):
        settings = Settings.parse({"default": "Игры", "enabled": False}, self.scenes)
        self.assertFalse(settings.enabled)
        self.assertEqual(settings.delay_ms, 180)
        self.assertEqual(settings.output.repeat_seconds, 5)
        self.assertEqual(settings.output.fps, {"keyboard": 15, "case": 30, "memory": 15, "monitor": 60})
        rates = settings.output.fps
        for bad in ({"delay_ms": -1}, {"live": 1}, {"output": {"restore": "no"}},
                    {"idle_screen": 1}, {"idle_enabled": "yes"}, {"idle_minutes": 0}, {"idle_minutes": 1441},
                    {"output": {"keyboard_fps": 121}}, {"output": {"keyboard_fps": 60.0}},
                    {"output": {"fps": {"keyboard": 30}}}, {"output": {"fps": {**rates, "monitor": 90}}},
                    {"output": {"fps": {**rates, "memory": 15.0}}}, {"output": {"fps": {**rates, "gpu": 5}}},
                    {"lengths": {"argb1": 241, "argb2": 1, "argb3": 1}}):
            with self.assertRaises(ValueError):
                Settings.parse(bad, self.scenes)

    @patch("andrewsha_light.windows.diagnostics.service_state", side_effect=[4, None])
    def test_diagnostics_distinguishes_missing_driver_disabled_and_disconnected(self, query):
        status = {"output": {"devices": {"case": False}}, "errors": {"keyboard": "Нет USB"},
                  "connected": ["case", "monitor"]}
        self.assertEqual(device_status(status, "case")[0], "Отключено")
        self.assertEqual(device_status(status, "monitor")[0], "Подключено")
        self.assertEqual(device_status({}, "memory")[0], "Нет связи")
        text = report(status, {"keyboard": "Razer"}, "OK")
        self.assertIn("pawnio.eu", text)
        self.assertIn("KVM", text)
        self.assertIn("Нет USB", text)

    def test_profile_migration_preserves_names_order_and_original(self):
        scenes = {name: Scene.solid("#abcdef") for name in ("Ночной", "a:b", "a/b", "CON", "../x", "main")}
        legacy = self.root / "profiles.json"
        write_json(legacy, profile_data(scenes))
        original = legacy.read_bytes()
        self.assertEqual(load(self.path), scenes)
        self.assertFalse(self.path.exists())
        with (patch("andrewsha_light.core.storage.write_json", side_effect=OSError("disk full")),
              self.assertRaises(OSError)):
            load(self.path, migrate=True)
        self.assertFalse(self.path.exists())
        self.assertEqual(legacy.read_bytes(), original)
        load(self.path, migrate=True)
        self.assertFalse(legacy.exists())
        self.assertEqual(next((self.root / "backups").glob("*.json")).read_bytes(), original)
        self.assertEqual(list(load(self.path).items()), list(scenes.items()))
        self.assertTrue((self.path / "Ночной.json").exists())
        self.assertFalse((self.root / "x.json").exists())
        self.assertEqual(len(list(self.path.glob("*.json"))), len(scenes))
        imported = Library({}, self.settings, [])
        imported.import_profiles(self.path / "main.json")
        self.assertEqual(imported.scenes, {"main": scenes["main"]})

    def test_saving_one_profile_keeps_other_files_and_detects_external_change(self):
        save(self.path, self.scenes)
        updated = {**self.scenes, "main": Scene.solid("#abba00")}
        with patch("andrewsha_light.core.storage.write_json", wraps=write_json) as write:
            save(self.path, updated, self.scenes)
        self.assertEqual([call.args[0].name for call in write.call_args_list], ["main.json"])
        with self.assertRaises(ValueError):
            save(self.path, {"Игры": self.scenes["Игры"]}, self.scenes)
        self.assertEqual(load(self.path), updated)

    def test_large_backup_cannot_replace_good_copy_or_start_restore(self):
        path = self.root / "backup.json"
        self.library.backup(path)
        original = path.read_bytes()
        self.library.restore(path)
        with patch("andrewsha_light.core.storage.MAX_JSON_BYTES", len(original) - 1):
            with self.assertRaises(ValueError):
                self.library.backup(path)
            with self.assertRaises(ValueError):
                self.library.commit(self.root, self.library)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(self.path.exists())
        self.assertFalse(list(self.root.rglob("*.tmp")))
        self.library.restore(path)

    def test_orp_fallback_names_are_unique_and_reloadable(self):
        name = "Импортированный профиль"
        self.library.scenes[name.upper()] = self.scenes["main"]
        with patch("andrewsha_light.core.library.import_orp", return_value=self.scenes["Игры"]):
            for stem in ("   ", "a\x01b", " " * 49 + "Рабочий"):
                self.library.import_profiles(self.root / f"{stem}.orp")
        for expected in (name + " (2)", name + " (3)", "Рабочий"):
            self.assertEqual(self.library.scenes[expected], self.scenes["Игры"])
        save(self.path, self.library.scenes)
        self.assertEqual(load(self.path), self.library.scenes)
        with self.assertRaises(ValueError):
            save(self.path, {" ": self.scenes["main"]}, self.library.scenes)
        self.assertEqual(load(self.path), self.library.scenes)

    def restore_dialog(self):
        ctrl = self.tray_with_settings()
        backup = self.root / "incoming.json"
        Library({"Другой": self.scenes["Игры"]}, Settings("Другой"), []).backup(backup)
        self.enterContext(patch.object(QFileDialog, "getOpenFileName", return_value=(str(backup), "")))
        return ctrl, backup

    def test_restore_clean_no_extra_prompt_and_final_confirmation(self):
        ctrl, _ = self.restore_dialog()
        dialog = ctrl.dialog
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
            dialog.read(True)
            ask.assert_not_called()
            self.assertEqual(dialog.library.settings.default, "Другой")
            dialog.accept()
            ask.assert_called_once()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(ctrl.settings.default, "main")
        self.assertFalse(ctrl.path.exists())

    def test_restore_cancel_invalid_and_failed_save_preserve_draft(self):
        ctrl, backup = self.restore_dialog()
        dialog = ctrl.dialog
        draft = dialog.library
        draft.scenes["Импорт"] = self.scenes["main"]
        dialog.fields["live"].toggle()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as ask:
            dialog.read(True)
            ask.assert_called_once()
        with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save),
              patch.object(dialog, "commit", side_effect=OSError("disk full")),
              patch.object(QMessageBox, "warning") as warn):
            dialog.read(True)
            warn.assert_called_once()
        backup.write_text("{}")
        with patch.object(QMessageBox, "question") as ask, patch.object(QMessageBox, "warning") as warn:
            dialog.read(True)
            warn.assert_called_once()
            ask.assert_not_called()
        self.assertIs(dialog.library, draft)
        self.assertIn("Импорт", draft.scenes)
        self.assertTrue(dialog.fields["live"].isChecked())
        self.assertFalse(ctrl.path.exists())

    def test_discard_before_restore_does_not_change_startup_or_saved_settings(self):
        ctrl, _ = self.restore_dialog()
        dialog = ctrl.dialog
        dialog.autostart.setChecked(True)
        dialog.fields["live"].toggle()
        with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard),
              patch("andrewsha_light.ui.tray.set_startup") as startup):
            dialog.read(True)
            self.assertFalse(dialog.autostart.isChecked())
            self.assertFalse(dialog.fields["live"].isChecked())
            self.assertTrue(dialog.library.restored)
            self.assertFalse(ctrl.path.exists())
            self.assertEqual(ctrl.settings.default, "main")
            startup.assert_not_called()

    def test_save_before_restore_keeps_saved_import_in_automatic_backup(self):
        ctrl, _ = self.restore_dialog()
        dialog = ctrl.dialog
        dialog.library.scenes["Импорт"] = self.scenes["main"]
        dialog.fields["live"].toggle()
        dialog.autostart.setChecked(True)
        buttons = QMessageBox.StandardButton
        with (patch.object(QMessageBox, "question", side_effect=[buttons.Save, buttons.Yes]),
              patch("andrewsha_light.ui.tray.set_startup") as startup):
            dialog.read(True)
            self.assertIn("Импорт", load(self.path))
            self.assertTrue(ctrl.settings.live)
            self.assertFalse(dialog.fields["live"].isChecked())
            self.assertEqual(ctrl.settings.default, "main")
            self.assertTrue(dialog.isVisible())
            dialog.accept()
            startup.assert_called_once_with(True)
        self.assertEqual(list(load(self.path)), ["Другой"])
        self.library.restore(next((self.root / "backups").glob("*.json")))
        self.assertIn("Импорт", self.library.scenes)
        self.assertTrue(self.library.settings.live)

    def test_backup_restore_and_non_destructive_import(self):
        save(self.path, self.scenes)
        export = self.root / "export.json"
        write_json(export, profile_data(self.scenes))
        self.library.import_profiles(export)
        self.assertEqual(set(self.library.scenes), {"main", "Игры", "main (2)", "Игры (2)"})
        self.library.settings.output.devices["memory"] = False
        self.library.settings.output.fps.update(case=10, monitor=120)
        self.library.settings.lengths["argb1"] = 48
        backup = self.root / "backup.json"
        self.library.backup(backup)
        target = Library(self.scenes, self.settings, [])
        previous = Library(self.scenes, self.settings, [])
        target.restore(backup)
        target.commit(self.root, previous)
        self.assertEqual(load(self.path), self.library.scenes)
        self.assertEqual(Settings.load(self.root / "automation.json", load(self.path)), self.library.settings)
        self.assertEqual(json.loads((self.root / "recent-colors.json").read_text()), ["#123456"])
        target.restore(next((self.root / "backups").glob("*.json")))
        self.assertEqual(target.scenes, self.scenes)
        self.assertEqual(target.settings, self.settings)
        self.assertEqual(target.recent, [])

    def test_restore_rollback_on_write_error(self):
        save(self.path, self.scenes)
        self.library.recent.clear()
        self.library.scenes.pop("Игры")
        previous = Library(self.scenes, self.settings, ["#123456"])

        def fail_on_history(path, data):
            if path.name == "recent-colors.json":
                raise OSError("disk full")
            write_json(path, data)

        with (patch("andrewsha_light.core.storage.write_json", side_effect=fail_on_history),
              self.assertRaises(OSError)):
            self.library.commit(self.root, previous)
        self.assertFalse((self.root / "automation.json").exists())
        self.assertEqual(load(self.path), self.scenes)

    def test_power_and_disabled_devices_survive_restart(self):
        engine = Engine(self.boot, self.outputs)
        options = OutputOptions(off_sleep=False, restore=False, repeat_seconds=0)
        options.fps.update(keyboard=10, case=5, memory=30, monitor=120)
        options.devices["keyboard"] = False
        frame = vars(self.scenes["main"])
        engine.request({"op": "profile", "scene": frame, "base": frame, "output": asdict(options)})
        engine = Engine(self.boot, self.outputs)
        self.assertEqual(engine.options, options)
        engine.suspend()
        self.assertEqual(self.outputs["case"].call_count, 1)
        engine.resume()
        self.assertIsNone(engine.reapply_at)
        with self.assertRaises(RuntimeError):
            engine.request({"op": "device", "scene": frame, "device": "keyboard"})
        with self.assertRaises(RuntimeError):
            engine.request({"op": "device", "device": "keyboard", "test_fps": 60})
        engine.suspend(shutdown=True)
        self.outputs["keyboard"].assert_not_called()
        self.outputs["case"].assert_called_with(Scene.solid("#000000"))

    def test_event_table_converts_legacy_flags_and_round_trips_profiles(self):
        settings = Settings.parse({"output": {"off_sleep": False, "restore": False}}, self.scenes)
        self.assertEqual(settings.power_actions(), {"sleep": "keep", "wake": "keep", "shutdown": "off"})
        self.library.settings = settings
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        dialog = SettingsDialog(editor, self.library, RulesPage(editor, settings, []), None)
        self.assertEqual([dialog.nav.item(i).text() for i in range(dialog.nav.count())],
                         ["Общие", "Устройства", "События", "Профили", "Автопрофили", "Dota 2", "О программе"])
        self.assertEqual(set(dialog.session), {"lock", "unlock", "sleep", "wake", "shutdown"})
        for key, combo in dialog.session.items():
            self.assertEqual([combo.itemData(i) for i in range(3)], ["keep", "default", "off"])
            self.assertEqual(combo.findData("restore") >= 0, key in ("wake", "unlock"))
            self.assertGreaterEqual(combo.findData("profile:Игры"), 0)
        actions = {"sleep": "profile:Игры", "wake": "off", "shutdown": "default"}
        for key, action in actions.items():
            combo = dialog.session[key]
            combo.setCurrentIndex(combo.findData(action))
        self.assertFalse(settings.power)
        dialog.collect()
        settings.save(self.root / "automation.json")
        saved = Settings.load(self.root / "automation.json", self.scenes)
        self.assertEqual(saved.power_actions(), actions)
        self.assertTrue(saved.output.restore)
        self.assertTrue(saved.output.off_sleep)
        self.assertEqual(Settings.parse(asdict(saved), {"main": self.scenes["main"]}).power_actions()["sleep"], "off")
        saved.enabled = False
        self.assertEqual(saved.power_frames(self.scenes), {})

    def test_power_scenes_survive_restart_and_do_not_replace_base(self):
        self.settings.set_power_actions({"sleep": "profile:Игры", "wake": "off", "shutdown": "default"})
        self.settings.output.devices["memory"] = False
        main, game = self.scenes["main"], self.scenes["Игры"]
        game.effects["keyboard"] = "gradient"
        engine = Engine(self.boot, self.outputs)
        msg = {"op": "profile", "scene": vars(game), "base": vars(main),
               "output": asdict(self.settings.output), "power": self.settings.power_frames(self.scenes)}
        self.assertTrue(engine.request(msg)["power_ready"])
        before = self.boot.read_bytes()
        self.assertNotIn("Игры", self.boot.read_text(encoding="utf-8"))
        engine = Engine(self.boot, self.outputs)
        self.assertEqual(engine.scene, main)
        engine.suspend()
        frozen = self.outputs["keyboard"].call_args.args[0]
        self.assertNotEqual(frozen.rgb("keys"), game.rgb("keys"))
        self.assertFalse(frozen.animated("keyboard"))
        self.assertEqual(self.outputs["case"].call_args.args[0].rgb("argb1"), game.rgb("argb1"))
        self.assertTrue(engine.power["sleep"].animated("keyboard"))
        self.assertFalse(engine.next_frame)
        engine.resume()
        engine.tick()
        self.outputs["keyboard"].assert_called_with(Scene.solid("#000000"))
        engine.suspend(shutdown=True)
        self.outputs["case"].assert_called_with(main)
        self.outputs["memory"].assert_not_called()
        self.assertEqual(self.boot.read_bytes(), before)

    def test_invalid_event_rejected_before_base_or_hardware_changes(self):
        engine = Engine(self.boot, self.outputs)
        before = self.boot.read_bytes()
        frame = vars(self.scenes["Игры"])
        for power in ({"login": frame}, {"wake": "file"}, {"sleep": {"colors": {}}},
                      {"shutdown": vars(self.scenes["main"].for_output({"argb1": 222}))}):
            with self.assertRaises((ValueError, TypeError)):
                engine.request({"op": "profile", "scene": frame, "base": frame, "power": power})
        self.assertEqual(self.boot.read_bytes(), before)
        self.assertEqual(engine.scene, self.scenes["main"])
        for output in self.outputs.values():
            output.assert_not_called()

    def test_largest_power_request_stays_inside_single_pipe_message(self):
        scene = self.scenes["Игры"].for_output(dict.fromkeys(JARGB, MAX_LEDS))
        for device in DEVICE_ZONES:
            scene.set_effect_cells(device, scene.effect_cells(device))
            scene.effects[device] = "gradient"
            scene.gradients[device] = {"mode": "wave", "angle": 359, "transition_ms": 30000,
                                       "colors": ["#fe00ee"] * 10}
        frame = vars(scene)
        message = {"op": "profile", "base": frame, "scene": frame, "temporary": True,
                   "power": dict.fromkeys(("sleep", "wake", "shutdown"), frame),
                   "output": asdict(self.settings.output)}
        data = ipc.encode_message(message)
        self.assertLessEqual(len(data), ipc.SIZE)
        self.assertTrue(json.loads(data)["packed"])
        self.assertEqual(ipc.decode_message(data), message)
        bad = json.loads(data)
        bad["power"]["sleep"]["colors"]["keys"] = "AA=="
        with self.assertRaises(ValueError):
            ipc.decode_message(json.dumps(bad, separators=(",", ":")).encode())
        with self.assertRaises(ValueError):
            ipc.decode_message(b" " * (ipc.SIZE + 1))

    def test_retired_fps_migrates_only_from_disk(self):
        legacy = {"keyboard_fps": 90}
        settings = Settings.parse({"output": legacy}, self.scenes)
        self.assertEqual(settings.output.fps, {"keyboard": 60, "case": 30, "memory": 15, "monitor": 60})
        self.assertEqual(OutputOptions.from_saved(keyboard_fps=120).fps["keyboard"], 120)
        frame = vars(self.scenes["main"])
        write_json(self.boot, {**frame, "output": legacy})
        engine = Engine(self.boot, self.outputs)
        self.assertEqual(engine.options, settings.output)
        with self.assertRaises(ValueError):
            engine.request({"op": "profile", "scene": frame, "base": frame,
                            "output": {"fps": {**engine.options.fps, "keyboard": 90}}})

    @patch("andrewsha_light.core.engine.monotonic")
    def test_repeat_during_test_preserves_fps_history(self, clock):
        clock.return_value = 0
        engine = Engine(None, self.outputs)
        engine.request({"op": "device", "device": "keyboard", "test_fps": 30})
        engine.reapply_at = 5
        engine.second_pass = False
        for i in range(1, 151):
            clock.return_value = i / 30 + .00001
            engine.tick()
        self.assertEqual(len(engine.sent["keyboard"]), 150)
        self.assertEqual(engine.request({"op": "status"})["keyboard_sent_fps"], 30)

    @patch("andrewsha_light.core.engine.monotonic")
    def test_device_rates_survive_temporary_override(self, clock):
        clock.return_value = 0
        engine = Engine(None, self.outputs)
        scene = self.scenes["main"]
        scene.effects.update(dict.fromkeys(DEVICE_ZONES, "scanner"))
        rates = {"keyboard": 10, "case": 60, "memory": 5, "monitor": 30}
        engine.request({"op": "profile", "scene": vars(scene), "base": vars(scene),
                        "output": {"fps": rates, "repeat_seconds": 0}})
        for i in range(1, 121):
            clock.return_value = i / 120 + 0.00001
            engine.tick()
        self.assertEqual(engine.request({"op": "status"})["sent_fps"], rates)
        engine.request({"op": "device", "device": "all", "test_fps": 120})
        self.assertAlmostEqual(engine.tick(), 1 / 120)
        engine.request({"op": "device", "device": "all", "test_fps": 0})
        for device, rate in rates.items():
            self.assertAlmostEqual(engine.next_frame[device] - clock.return_value, 1 / rate)

    @patch("andrewsha_light.core.engine.monotonic")
    def test_timed_fps_comparison_restores_applied_scene_not_boot(self, clock):
        clock.return_value = 0
        engine = Engine(None, self.outputs)
        current = self.scenes["Игры"]
        engine.request({"op": "device", "device": "keyboard", "scene": vars(current)})
        trial = {"op": "device", "device": "keyboard"}
        for bad in (True, 0.0, -1, 90, 10000):
            with self.assertRaises(ValueError):
                engine.request(dict(trial, test_fps=bad))
        engine.request(dict(trial, test_fps=120))
        for i in range(1, 121):
            clock.return_value = i / 120 + 0.00001
            engine.tick()
        status = engine.request({"op": "status"})
        self.assertEqual(status["keyboard_sent_fps"], 120)
        self.assertEqual(status["output"]["fps"]["keyboard"], 15)
        for fps in (5, 10, 15, 30, 60):
            engine.request(dict(trial, test_fps=fps))
            self.assertAlmostEqual(engine.tick(), 1 / fps)
        clock.return_value = 11.1
        self.assertIsNone(engine.tick())
        self.assertIsNone(engine.request({"op": "status"})["keyboard_sent_fps"])
        self.assertEqual(self.outputs["keyboard"].call_args.args[0].rgb("keys"), current.rgb("keys"))
        for name in ("case", "memory", "monitor"):
            self.outputs[name].assert_not_called()

    @patch("andrewsha_light.ui.settings_ui.startup_enabled", return_value=False)
    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    def test_background_output_coalesces_previews_and_stops_pending_test(self, tray, watcher, startup):
        tray.return_value.icon.return_value = QIcon()
        engine = Engine(None, self.outputs)
        entered, release, sent = Event(), Event(), Event()
        calls = []

        def slow_request(message):
            calls.append((get_ident(), message))
            if len(calls) == 1:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("test request stalled")
            result = engine.request(message)
            if message.get("test_fps") == 0:
                sent.set()
            return result

        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        with patch("andrewsha_light.ui.tray.request", side_effect=slow_request):
            ctrl = Controller(editor, background=True)
            try:
                self.assertTrue(entered.wait(2))
                ctrl.settings.live = True
                for color in ("#ff0000", "#00ff00", "#0000ff"):
                    editor.paint_color(color)
                    ctrl.flush_preview()
                editor.scene.colors["keys"][50] = "#cccccc"
                dialog = SettingsDialog(editor, self.library, RulesPage(editor, self.library.settings, []), None)
                self.addCleanup(dialog.deleteLater)
                dialog.nav.setCurrentRow(dialog.devices_index)
                dialog.test_buttons["keyboard"].click()
                dialog.reject()
                self.assertEqual(len(calls), 1)
                release.set()
                self.assertTrue(sent.wait(2))
                self.app.processEvents()
                self.assertEqual(engine.scene.colors["keys"][50], "#0000ff")
                self.assertEqual(sum("device" in m and "scene" in m for _, m in calls), 1)
                self.assertTrue(all(tid != get_ident() for tid, _ in calls))
                self.assertIn("main", ctrl.tray.setToolTip.call_args.args[0])
                self.assertIsNone(engine.test_fps)
            finally:
                release.set()
                ctrl.stop()
            self.assertFalse(ctrl.io.thread.is_alive())
            self.assertEqual(engine.scene, self.scenes["main"])

    @patch("andrewsha_light.ui.settings_ui.request")
    def test_fps_comparison_switch_and_cancel(self, request):
        engine = Engine(None, self.outputs)
        request.side_effect = engine.request
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        rules = RulesPage(editor, self.library.settings, [])
        dialog = SettingsDialog(editor, self.library, rules, None)
        dialog.nav.setCurrentRow(1)
        self.assertTrue(dialog.status_timer.isActive())
        dialog.test_buttons["keyboard"].click()
        self.assertEqual(engine.test_fps, 120)
        dialog.trial_rate.setCurrentIndex(dialog.trial_rate.findData(5))
        dialog.trial_rate.activated.emit(dialog.trial_rate.currentIndex())
        self.assertEqual(engine.test_fps, 5)
        dialog.test_buttons["memory"].click()
        self.assertEqual(engine.test_devices, {"memory"})
        self.assertNotIn("keyboard", engine.next_frame)
        dialog.stop_test()
        dialog.all_button.click()
        self.assertEqual(engine.test_devices, set(DEVICE_ZONES))
        dialog.nav.setCurrentRow(3)
        self.assertFalse(dialog.status_timer.isActive())
        self.assertIsNone(engine.test_fps)
        dialog.nav.setCurrentRow(1)
        dialog.all_button.click()
        self.assertEqual(engine.test_devices, set(DEVICE_ZONES))
        dialog.reject()
        self.assertFalse(dialog.status_timer.isActive())
        self.assertIsNone(engine.test_fps)
        self.assertEqual(self.library.settings.output.fps["keyboard"], 15)
        self.assertNotIn("keyboard", engine.next_frame)

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    def test_exit_resolves_outstanding_apply_before_reverting_live(self, tray, watcher):
        tray.return_value.icon.return_value = QIcon()
        for fail in (True, False):
            with self.subTest(fail=fail):
                engine = Engine(None, self.outputs)

                def send(message):
                    if fail and message["scene"]["colors"]["keys"][50] == "#eeeeee":
                        raise RuntimeError("offline")
                    return engine.request(message)

                editor = Editor(self.path, self.scenes)
                self.addCleanup(editor.deleteLater)
                with patch("andrewsha_light.ui.tray.request", side_effect=send):
                    ctrl = Controller(editor, background=True)
                    ctrl.settings.live = True
                    editor.paint_color("#ff0000")
                    ctrl.flush_preview()
                    editor.paint_color("#eeeeee")
                    ctrl.send_device("keyboard")
                    # Exit without processing any queued GUI signals.
                    ctrl.stop()
                self.assertEqual(engine.scene.colors["keys"][50], "#010203" if fail else "#eeeeee")
                if fail:
                    self.assertNotEqual(ctrl.applied.colors["keys"][50], "#eeeeee")

    @patch("andrewsha_light.core.engine.monotonic")
    def test_all_fps_preserves_disabled_device_lengths_logo_and_scene(self, clock):
        clock.return_value = 0
        engine = Engine(None, self.outputs)
        engine.options.devices["keyboard"] = False
        scene = self.scenes["main"].for_output({"argb1": 40})
        scene.brightness["monitor"] = 55
        scene.effects["monitor"] = "rainbow"
        engine.request({"op": "profile", "scene": vars(scene)})
        engine.request({"op": "device", "device": "all", "test_fps": 120})
        self.assertEqual(engine.test_devices, {"case", "memory", "monitor"})
        self.assertEqual(len(self.outputs["case"].call_args.args[0].colors["argb1"]), 40)
        self.assertEqual(self.outputs["monitor"].call_args.args[0].rgb("logo"), scene.rgb("logo"))
        for i in range(1, 121):
            clock.return_value = i / 120 + 0.00001
            engine.tick()
        clock.return_value = 10.01
        self.assertIsNone(engine.tick())
        self.assertEqual(engine.request({"op": "status"})["last_test"],
                         {"case": 120, "memory": 120, "monitor": 120})
        self.outputs["keyboard"].assert_not_called()
        for key in ("case", "memory", "monitor"):
            self.outputs[key].assert_called_with(scene)

    def test_comparison_failure_retries_real_scene_only(self):
        engine = Engine(None, self.outputs)
        self.outputs["memory"].side_effect = OSError("offline")
        with self.assertLogs(level="ERROR"):
            reply = engine.request({"op": "device", "device": "all", "test_fps": 120})
        self.assertEqual(reply["errors"], {"memory": "offline"})
        self.assertNotIn("memory", engine.test_devices)
        self.outputs["memory"].side_effect = None
        engine.retry["memory"] = (0, 1)
        engine.tick()
        self.outputs["memory"].assert_called_with(engine.scene)
        engine.suspend()
        self.assertFalse(engine.test_devices)
        self.assertIsNone(engine.test_until)

    def test_invalid_service_options_cannot_change_boot_or_write(self):
        engine = Engine(self.boot, self.outputs)
        frame = vars(self.scenes["Игры"])
        before = self.boot.read_bytes()
        with self.assertRaises(ValueError):
            engine.request({"op": "profile", "scene": frame, "base": frame, "output": {"repeat_seconds": -1}})
        self.assertEqual(self.boot.read_bytes(), before)
        self.assertEqual(engine.scene, self.scenes["main"])
        for output in self.outputs.values():
            output.assert_not_called()

    def test_long_strip_last_page_and_shortening(self):
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        editor.open_page(1)
        lengths = {"argb1": 49, "argb2": 240, "argb3": 8}
        editor.set_lengths(lengths)
        zone = editor.zone_buttons["argb1"]
        zone.resize(960, 48)
        zone.next.click()
        zone.next.click()
        QTest.mouseClick(zone, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         zone.pixel_rect(48).center().toPoint())
        editor.paint_color("#fff123")
        editor.set_lengths({**lengths, "argb1": 5})
        editor.paint_color("#444444")
        editor.store()
        saved = load(self.path)["main"]
        self.assertEqual(saved.colors["argb1"][48], "#fff123")
        self.assertEqual([r[6] for r in case_reports(saved.for_output(editor.lengths))], [1, 5, 240, 8])
        engine = Engine(self.boot, self.outputs)
        engine.request({"op": "profile", "scene": vars(saved)})
        engine.suspend()
        dark = self.outputs["case"].call_args.args[0]
        self.assertEqual(len(dark.colors["argb1"]), 49)
        self.assertEqual(dark.rgb("argb2"), bytes(720))

    def test_portable_startup_uses_current_exe_and_protects_other_copies(self):
        exe = self.root / "Мои программы/andrewsha-light-editor.exe"
        exe.parent.mkdir()
        exe.touch()
        path = self.root / "andrewsha-light.lnk"
        with (patch.object(startup, "shortcut", return_value=path),
              patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(exe))):
            self.assertFalse(startup.startup_enabled())
            startup.set_startup(True)
            self.assertTrue(startup.startup_enabled())
            _, link, _ = startup._editor_link()
            self.assertEqual(Path(link.GetPath(0)[0]), exe.resolve())
            self.assertEqual(Path(link.GetWorkingDirectory()), exe.parent.resolve())
            self.assertEqual(link.GetArguments(), "--tray")
            other = self.root / exe.name
            other.touch()
            original = path.read_bytes()
            with patch.object(sys, "executable", str(other)):
                for enabled in (False, True):
                    with self.assertRaises(OSError):
                        startup.set_startup(enabled)
            self.assertEqual(path.read_bytes(), original)
            startup.set_startup(False)
            self.assertFalse(path.exists())

    @patch("andrewsha_light.ui.settings_ui.startup_enabled", return_value=False)
    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    @patch("andrewsha_light.ui.tray.request", return_value={"errors": {}})
    def test_dialog_cancel_save_and_live_preview(self, send, tray, watcher, startup_enabled):
        tray.return_value.icon.return_value = QIcon()
        editor = Editor(self.path, self.scenes)
        self.addCleanup(editor.deleteLater)
        ctrl = Controller(editor)
        send.reset_mock()
        for accept in (False, True):
            lib = Library(editor.scenes, ctrl.settings, editor.recent)
            rules = RulesPage(editor, lib.settings, [])
            dialog = SettingsDialog(editor, lib, rules, ctrl.commit)
            self.assertTrue(dialog.autostart.isEnabled())
            self.assertFalse(dialog.fields["start_hidden"].isEnabled())
            dialog.autostart.setChecked(True)
            self.assertTrue(dialog.fields["start_hidden"].isEnabled())
            dialog.autostart.setChecked(False)
            dialog.fields["live"].setChecked(True)
            self.assertFalse(dialog.idle_minutes.isEnabled())
            dialog.fields["idle_enabled"].setChecked(True)
            dialog.idle_minutes.setValue(75)
            dialog.fields["idle_screen"].setChecked(True)
            self.assertFalse(dialog.idle_minutes.isEnabled())
            dialog.fields["idle_screen"].setChecked(False)
            self.assertTrue(dialog.idle_minutes.isEnabled())
            dialog.rules.delay.setValue(600)
            dialog.devices["memory"].setChecked(False)
            self.assertFalse(dialog.fps["memory"].isEnabled())
            for device, rate in (("keyboard", 60), ("monitor", 30), ("case", 10)):
                combo = dialog.fps[device]
                combo.setCurrentIndex(combo.findData(rate))
            if not accept:
                dialog.reject()
                self.assertFalse(ctrl.settings.live)
                self.assertFalse(ctrl.path.exists())
                send.assert_not_called()
            else:
                with patch("andrewsha_light.ui.tray.idle_seconds", return_value=0):
                    dialog.accept()
                self.addCleanup(ctrl.idle_timer.stop)
                self.assertEqual(ctrl.settings.idle_minutes, 75)
        watcher.return_value.timer.setInterval.assert_called_with(600)
        self.assertFalse(send.call_args.args[0]["output"]["devices"]["memory"])
        self.assertEqual(send.call_args.args[0]["output"]["fps"],
                         {"keyboard": 60, "case": 10, "memory": 15, "monitor": 30})
        self.assertEqual(Settings.load(ctrl.path, editor.scenes), ctrl.settings)
        send.reset_mock()
        editor.paint_color("#ffffff")
        editor.paint_color("#ff0000")
        ctrl.flush_preview()
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[0]["device"], "keyboard")
        editor.open_page(2)
        editor.paint_color("#00ff00")
        ctrl.flush_preview()
        self.assertEqual(send.call_count, 1)
        self.assertFalse(self.path.exists())
