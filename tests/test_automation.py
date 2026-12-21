import ctypes
import json
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock, patch

import win32con
import win32gui_struct
import win32service
from PySide6.QtWidgets import QApplication

from andrewsha_light.core.automation import Settings, exe_name
from andrewsha_light.core.engine import Engine, animate, decode
from andrewsha_light.core.profiles import DEVICE_ZONES, GRADIENT_PRESETS, Scene, parse_profiles, profile_data
from andrewsha_light.core.storage import save_profiles
from andrewsha_light.ui.app import Editor
from andrewsha_light.ui.tray import Controller, RulesPage
from andrewsha_light.windows.service import GUID_DEVINTERFACE_HID, LightingService, prepare_boot


class PolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "automation.json"
        self.scenes = {"main": Scene.solid("#112233"), "Игра": Scene.solid("#4488cc")}
        self.settings = Settings("main", {"game.exe": "Игра"})

    def test_service_install_without_profiles_waits_for_editor(self):
        boot = self.path.parent / "boot.json"
        prepare_boot(self.path.parent, boot)
        engine = Engine(boot, {d: Mock() for d in DEVICE_ZONES})
        engine.tick()
        self.assertFalse(any(engine.options.devices.values()))
        for output in engine.outputs.values():
            output.assert_not_called()
        self.assertFalse((self.path.parent / "profiles.json").exists())
        self.assertFalse((self.path.parent / "profiles").exists())

    def test_service_install_reads_only_base_and_honors_disabled_lighting(self):
        folder = self.path.parent
        boot = folder / "boot.json"
        save_profiles(folder / "profiles", self.scenes)
        self.settings.lengths["argb1"] = 8
        self.settings.output.devices["memory"] = False
        for enabled in (True, False):
            self.settings.enabled = enabled
            self.settings.save(self.path)
            prepare_boot(folder, boot)
            engine = Engine(boot, {d: Mock() for d in DEVICE_ZONES})
            expected = self.scenes["main"] if enabled else Scene.solid("#000000")
            self.assertEqual(engine.scene, expected.for_output(self.settings.lengths))
            self.assertEqual(engine.options, self.settings.output)
            self.assertNotIn("game.exe", boot.read_text())

    def test_rule_round_trip_and_manual_off(self):
        self.settings.save(self.path)
        s = Settings.load(self.path, self.scenes)
        self.assertEqual(s.resolve(exe_name(r"C:\Games\GAME.EXE")), "Игра")
        self.assertEqual(s.resolve("notepad.exe"), "main")
        s.automatic = False
        self.assertEqual(s.resolve("game.exe"), "main")
        s.enabled = False
        self.assertIsNone(s.resolve("game.exe"))
        with self.assertRaises(ValueError):
            exe_name("app.exe --flag")

    def test_assign_and_remove(self):
        editor = Editor(self.path.with_name("profiles"), self.scenes)
        self.addCleanup(editor.deleteLater)
        dialog = RulesPage(editor, self.settings, ["other.exe"])
        dialog.profile.setCurrentText("Игра")
        dialog.assign()
        self.assertEqual(dialog.settings.resolve("other.exe"), "Игра")
        dialog.remove()
        self.assertEqual(dialog.settings.resolve("other.exe"), "main")
        self.assertEqual(self.settings.rules, {"game.exe": "Игра"})

    def test_capture_waits_for_external_window_and_does_not_assign_automatically(self):
        editor = Editor(self.path.with_name("profiles"), self.scenes)
        self.addCleanup(editor.deleteLater)
        rules = RulesPage(editor, self.settings, [])
        rules.capture.click()
        with patch("andrewsha_light.ui.tray.foreground", side_effect=["", None, "Player.EXE"]):
            rules.capture_window()
            rules.capture_window()
            self.assertTrue(rules.capture_timer.isActive())
            rules.capture_window()
        self.assertFalse(rules.capture_timer.isActive())
        self.assertEqual(rules.exe.currentText(), "player.exe")
        self.assertNotIn("player.exe", self.settings.rules)

    def idle_controller(self, **options):
        from PySide6.QtGui import QIcon
        options.setdefault("idle_enabled", True)
        replace(self.settings, **options).save(self.path)
        editor = Editor(self.path.with_name("profiles"), self.scenes)
        self.addCleanup(editor.deleteLater)
        self.enterContext(patch("andrewsha_light.ui.tray.ForegroundWatcher"))
        tray = self.enterContext(patch("andrewsha_light.ui.tray.QSystemTrayIcon"))
        tray.return_value.icon.return_value = QIcon()
        self.send = self.enterContext(patch("andrewsha_light.ui.tray.request", return_value={"errors": {}}))
        control = Controller(editor)
        self.addCleanup(control.idle_timer.stop)
        self.send.reset_mock()
        return control

    def test_lock_restores_last_applied_edits_without_idle_or_boot_changes(self):
        control = self.idle_controller(idle_enabled=False, live=True)
        control.editor.scene.colors["keys"][50] = "#ffff00"
        control.send_device("keyboard")
        control.editor.scene.colors["keys"][50] = "#aa1122"
        control.queue_preview("keyboard")
        self.send.reset_mock()
        control.session_changed(True)
        control.session_changed(True)
        control.foreground("game.exe")
        control.flush_preview()
        control.send_device("keyboard")
        control.check_idle()
        self.send.assert_called_once_with({"op": "profile", "scene": vars(Scene.solid("#000000"))})
        control.session_changed(False)
        control.session_changed(False)
        self.assertEqual(self.send.call_count, 2)
        restored = self.send.call_args.args[0]
        self.assertEqual(restored.keys(), {"op", "scene"})
        self.assertEqual(restored["scene"]["colors"]["keys"][50], "#ffff00")
        self.assertEqual(control.editor.scene.colors["keys"][50], "#aa1122")
        self.assertEqual(control.settings.default, "main")
        self.assertFalse(control.idle_timer.isActive())

    @patch("andrewsha_light.ui.tray.idle_seconds", return_value=0)
    def test_session_profiles_override_idle_and_do_not_replace_default(self, idle):
        self.scenes["Ночь"] = Scene.solid("#000011")
        actions = {"lock": "profile:Ночь", "unlock": "profile:Игра"}
        control = self.idle_controller(session=actions)
        control.session_changed(True)
        idle.return_value = 1200
        control.check_idle()
        self.send.assert_called_once_with({"op": "profile", "scene": vars(self.scenes["Ночь"])})
        idle.return_value = 0
        control.session_changed(False)
        control.foreground("browser.exe")
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.send.call_args.args[0], {"op": "profile", "scene": vars(self.scenes["Игра"])})
        self.assertEqual(control.editor.active, "main")
        self.assertEqual(Settings.load(self.path, self.scenes).default, "main")
        control.foreground("game.exe")
        control.foreground("browser.exe")
        self.assertEqual(control.current, "main")

    def test_locked_wake_defers_selected_profile_until_unlock(self):
        engine = Engine(None, {device: Mock() for device in DEVICE_ZONES})
        control = self.idle_controller(idle_enabled=False, power={"wake": "profile:Игра"})
        self.send.side_effect = engine.request
        control.sync_base = True
        control.apply_policy()
        control.session_changed(True)
        engine.suspend()
        engine.resume()
        engine.tick()
        control.power_resumed()
        self.assertEqual(engine.scene, Scene.solid("#000000"))
        control.session_changed(False)
        self.assertEqual(engine.scene, self.scenes["Игра"])
        self.assertEqual(control.settings.default, "main")
        self.assertFalse(engine.temporary)
        control.select("main")
        engine.suspend()
        engine.resume()
        engine.tick()
        control.power_resumed()
        self.assertEqual(engine.scene, self.scenes["Игра"])
        self.assertEqual(control.applied, engine.scene)
        self.assertEqual(control.editor.active, "main")

    def test_second_windows_resume_keeps_unlocked_scene_and_deadline(self):
        engine = Engine(None, {device: Mock() for device in DEVICE_ZONES})
        control = self.idle_controller(idle_enabled=False, power={"wake": "profile:Игра"},
                                       session={"lock": "off", "unlock": "default"})
        self.send.side_effect = engine.request
        control.select("main")
        control.session_changed(True)
        service = Mock(engine=engine)
        def power(event):
            LightingService.SvcOtherEx(service, win32service.SERVICE_CONTROL_POWEREVENT, event, None)

        power(win32con.PBT_APMSUSPEND)
        power(win32con.PBT_APMRESUMEAUTOMATIC)
        engine.tick()
        control.power_resumed()
        control.session_changed(False)
        deadline = engine.reapply_at
        power(win32con.PBT_APMRESUMESUSPEND)
        self.assertEqual(engine.reapply_at, deadline)
        self.assertEqual(engine.scene, self.scenes["main"])
        power(win32con.PBT_APMRESUMECRITICAL)
        self.assertEqual(engine.scene, self.scenes["Игра"])

    def test_kvm_does_not_report_previous_connection_as_confirmed(self):
        control = self.idle_controller(idle_enabled=False)
        self.send.return_value = {"errors": {}, "keyboard_pending": True}
        control.send_device("keyboard")
        status = control.editor.status
        self.assertEqual(status.tone, "warning")
        self.send.return_value = {"errors": {}, "connected": ["keyboard"], "keyboard_pending": True}
        control.check_connections()
        self.assertEqual(status.tone, "warning")
        self.send.return_value["keyboard_pending"] = False
        control.check_connections()
        self.assertEqual(status.tone, "ok")

    def test_failed_keyboard_restore_does_not_claim_success(self):
        control = self.idle_controller(idle_enabled=False)
        control.idle = "keyboard"
        control.apply_policy()
        self.send.return_value = {"errors": {"keyboard": "offline"}}
        control.idle = None
        control.apply_policy()
        self.assertEqual(control.editor.status.tone, "error")
        self.assertIn("offline", control.editor.status.text())
        self.assertNotIn("восстановлена", control.editor.status.text())
        self.assertFalse(control.retry.isActive())  # The engine owns hardware retries.
        self.send.return_value = {"errors": {}, "connected": []}
        control.check_connections()
        self.assertEqual(control.editor.status.tone, "error")
        self.send.return_value = {"errors": {}, "connected": ["keyboard"]}
        control.check_connections()
        self.assertEqual(control.editor.status.tone, "ok")
        self.assertNotIn("ошибка", control.tray.setToolTip.call_args.args[0])

    def test_live_exit_reverts_only_previews_not_explicit_apply(self):
        engine = Engine(None, {device: Mock() for device in DEVICE_ZONES})
        control = self.idle_controller(idle_enabled=False, live=True)
        self.send.side_effect = engine.request
        control.select("main")
        editor = control.editor
        editor.paint_color("#ffee00")
        self.assertEqual(editor.status.tone, "warning")
        control.flush_preview()
        self.assertIn("не сохранены", editor.status.text())
        editor.open_page(2)
        editor.paint_color("#ccddee")
        control.send_device("memory")
        self.assertEqual(engine.scene.colors["keys"][50], "#ffee00")
        self.send.reset_mock()
        control.stop()
        self.assertEqual(engine.scene.colors["keys"], self.scenes["main"].colors["keys"])
        self.assertEqual(engine.scene.colors["ram71"][0], "#ccddee")
        self.assertEqual(self.send.call_count, 1)
        self.assertNotIn("base", self.send.call_args.args[0])

    def test_tray_tooltip_and_apply_controls_follow_policy(self):
        control = self.idle_controller(idle_enabled=False)
        editor = control.editor
        control.foreground("game.exe")
        self.assertIn("Игра", control.tray.setToolTip.call_args.args[0])
        self.assertEqual(editor.profiles.currentText(), "main")
        self.assertEqual(editor.profiles.toolTip(), "main")
        control.change(replace(control.settings, enabled=False))
        self.assertTrue(all(not b.isEnabled() and "События" in b.toolTip() for b in editor.send_buttons.values()))
        control.settings.output.devices["keyboard"] = False
        control.select("main")
        self.assertFalse(editor.send_key.isEnabled())
        self.assertIn("Устройства", editor.send_key.toolTip())
        self.assertTrue(editor.send_case.isEnabled())

    def test_keep_lock_scene_and_manual_off(self):
        control = self.idle_controller(idle_enabled=False, session={"lock": "profile:Игра", "unlock": "keep"})
        control.session_changed(True)
        control.session_changed(False)
        self.send.assert_called_once_with({"op": "profile", "scene": vars(self.scenes["Игра"])})
        self.assertEqual(control.current, "Игра")
        control.select("main")
        self.assertEqual(control.current, "main")
        control.change(replace(control.settings, enabled=False))
        self.send.reset_mock()
        control.session_changed(True)
        control.session_changed(False)
        self.send.assert_not_called()

    def test_keep_on_lock_and_default_on_unlock(self):
        control = self.idle_controller(idle_enabled=False, session={"lock": "keep", "unlock": "default"})
        control.foreground("game.exe")
        self.send.reset_mock()
        control.session_changed(True)
        self.send.assert_not_called()
        control.session_changed(False)
        self.send.assert_called_once_with({"op": "profile", "scene": vars(self.scenes["main"])})

    def test_session_settings_missing_profiles_and_reserved_names(self):
        self.scenes["off"] = Scene.solid("#445566")
        defaults = {"lock": "off", "unlock": "restore"}
        self.assertEqual(Settings.parse({}, self.scenes).session, defaults)
        for bad in ("profile:missing", "unknown", []):
            settings = Settings.parse({"session": {"lock": bad, "unlock": bad}}, self.scenes)
            self.assertEqual(settings.session, defaults)
        settings = Settings.parse({"session": {"lock": "profile:off"}}, self.scenes)
        self.assertEqual(settings.session_profile(settings.session["lock"]), "off")

    def test_native_session_window_only_handles_lock_and_unlock(self):
        from ctypes import wintypes
        from andrewsha_light.windows.focus import _SessionWindow
        events = []
        with (patch("win32ts.WTSRegisterSessionNotification") as register,
              patch("win32ts.WTSUnRegisterSessionNotification") as unregister):
            window = _SessionWindow(events.append, lambda: events.append("wake"))
            hwnd = window.hwnd
            try:
                register.assert_called_once_with(hwnd, 0)
                message = wintypes.MSG()
                message.message = 0x02B1
                for message.wParam in (7, 8):
                    window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(message))
                message.message = win32con.WM_POWERBROADCAST
                message.wParam = win32con.PBT_APMRESUMEAUTOMATIC
                with patch("PySide6.QtWidgets.QWidget.nativeEvent", return_value=(False, 0)):
                    window.nativeEvent(b"windows_generic_MSG", ctypes.addressof(message))
                self.assertEqual(events, [True, False, "wake"])
            finally:
                window.unregister()
            unregister.assert_called_once_with(hwnd)

    @patch("andrewsha_light.ui.tray.idle_seconds", return_value=0)
    def test_idle_timeout_restores_applied_edits_without_changing_boot(self, idle):
        control = self.idle_controller(idle_minutes=2)
        control.editor.scene.colors["keys"][50] = "#aa1122"
        control.send_device("keyboard")
        control.editor.scene.colors["keys"][50] = "#333333"
        self.send.reset_mock()
        idle.return_value = 119
        control.check_idle()
        self.send.assert_not_called()
        idle.return_value = 120
        control.check_idle()
        control.check_idle()
        self.send.assert_called_once_with({"op": "profile", "scene": vars(Scene.solid("#000000"))})
        idle.return_value = 0
        control.check_idle()
        restored = self.send.call_args.args[0]
        self.assertNotIn("base", restored)
        self.assertEqual(restored["scene"]["colors"]["keys"][50], "#aa1122")
        self.assertEqual(control.editor.scene.colors["keys"][50], "#333333")
        self.assertEqual(self.scenes["main"].colors["keys"][50], "#112233")

    @patch("andrewsha_light.ui.tray.ScreenWatcher")
    def test_display_off_affects_only_keyboard_and_follows_focus(self, screen):
        screen.return_value.off = False
        control = self.idle_controller(idle_screen=True)
        screen.return_value.off = True
        control.check_idle()
        dark = self.send.call_args.args[0]
        self.assertEqual((dark["op"], dark["device"]), ("device", "keyboard"))
        self.assertEqual(dark["scene"]["brightness"]["keyboard"], 0)
        control.foreground("game.exe")
        game = self.send.call_args.args[0]
        self.assertEqual(game["scene"]["brightness"]["keyboard"], 0)
        self.assertEqual(game["scene"]["brightness"]["monitor"], 100)
        screen.return_value.off = False
        control.check_idle()
        self.assertEqual(self.send.call_args.args[0], {"op": "device", "device": "keyboard",
                                                     "scene": vars(self.scenes["Игра"])})
        control.change(replace(control.settings, enabled=False))
        self.send.reset_mock()
        screen.return_value.off = True
        control.check_idle()
        screen.return_value.off = False
        control.check_idle()
        self.send.assert_not_called()
        control.stop()
        screen.return_value.close.assert_called_once()

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    @patch("andrewsha_light.ui.tray.request", return_value={"errors": {}})
    def test_editor_selection_applies_one_full_profile_and_updates_default(self, request, tray, watcher):
        from PySide6.QtGui import QIcon
        tray.return_value.icon.return_value = QIcon()
        self.scenes = dict(reversed(self.scenes.items()))
        self.settings.enabled = False
        self.settings.default = "Игра"
        self.settings.save(self.path)
        editor = Editor(self.path.with_name("profiles"), self.scenes)
        self.addCleanup(editor.deleteLater)
        control = Controller(editor)
        self.assertEqual(editor.profiles.currentText(), "Игра")
        request.reset_mock()
        editor.tabs[2].click()
        editor.profiles.setCurrentText("main")
        editor.profiles.textActivated.emit("main")
        expected = vars(self.scenes["main"])
        request.assert_called_once_with({"op": "profile", "scene": expected, "base": expected,
                                         "output": asdict(self.settings.output)})
        saved = Settings.load(self.path, self.scenes)
        self.assertTrue(saved.enabled)
        self.assertEqual(saved.default, "main")
        self.assertEqual(saved.rules, self.settings.rules)
        self.assertEqual(editor.active, "main")
        self.assertEqual(editor.pages.currentIndex(), 2)
        control.foreground("game.exe")
        self.assertEqual(control.current, "Игра")
        control.foreground("browser.exe")
        self.assertEqual(control.current, "main")
        control.populate()
        actions = control.menu.actions()
        self.assertEqual([a.text() for a in actions], ["Открыть редактор", "Профили", "Настройки", "Выход"])
        profiles = actions[1].menu().actions()
        self.assertEqual([a.text() for a in profiles], ["main", "Игра"])
        self.assertEqual(editor.profiles.itemText(0), "main")
        self.assertTrue(profiles[0].isChecked())
        profiles[1].trigger()
        self.assertEqual(editor.profiles.currentText(), "Игра")
        self.assertEqual(Settings.load(self.path, self.scenes).default, "Игра")
        control.populate()
        self.assertTrue(actions[1].menu().actions()[1].isChecked())

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    @patch("andrewsha_light.ui.tray.request", return_value={"errors": {}})
    def test_cancel_switch_leaves_hardware_and_default_unchanged(self, request, tray, watcher):
        from PySide6.QtGui import QIcon
        tray.return_value.icon.return_value = QIcon()
        editor = Editor(self.path.with_name("profiles"), self.scenes)
        self.addCleanup(editor.deleteLater)
        control = Controller(editor)
        editor.paint_color("#ffff00")
        request.reset_mock()
        with patch.object(editor, "can_discard", return_value=False):
            editor.profiles.setCurrentText("Игра")
            editor.profiles.textActivated.emit("Игра")
        request.assert_not_called()
        self.assertEqual(editor.profiles.currentText(), "main")
        self.assertTrue(editor.dirty)
        self.assertEqual(control.settings.default, "main")
        self.assertFalse(self.path.exists())
        with patch.object(editor, "can_discard", return_value=True):
            editor.switch("Игра")
        self.assertFalse(editor.dirty)
        self.assertEqual(editor.scene, self.scenes["Игра"])
        self.assertEqual(request.call_count, 1)

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    @patch("andrewsha_light.ui.tray.request", return_value={"errors": {}})
    def test_focus_changes_without_overwriting_draft(self, request, tray, watcher):
        from PySide6.QtGui import QIcon
        tray.return_value.icon.return_value = QIcon()
        self.settings.save(self.path)
        editor = Editor(self.path.with_name("profiles"), self.scenes)
        self.addCleanup(editor.deleteLater)
        control = Controller(editor)
        self.assertIn("base", request.call_args.args[0])
        editor.board.select([50])
        editor.paint_color("#ff00ff")
        request.reset_mock()
        control.foreground("game.exe")
        control.foreground("game.exe")
        request.assert_called_once_with({"op": "profile", "scene": vars(self.scenes["Игра"])})
        control.foreground("browser.exe")
        control.foreground("other.exe")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.args[0]["scene"], vars(self.scenes["main"]))
        self.assertEqual(editor.scene.colors["keys"][50], "#ff00ff")
        self.assertTrue(editor.dirty)
        control.change(replace(control.settings, enabled=False))
        control.foreground("game.exe")
        self.assertEqual(request.call_count, 3)
        self.assertEqual(request.call_args.args[0]["scene"], vars(Scene.solid("#000000")))
        control.change(replace(control.settings, enabled=True))
        self.assertEqual(request.call_args.args[0]["scene"], vars(self.scenes["Игра"]))
        self.assertEqual(request.call_args.args[0]["base"], vars(self.scenes["main"]))


class EngineTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "boot.json"
        self.base = Scene.solid("#eefefe")
        self.path.write_text(json.dumps(vars(self.base)))
        self.outputs = {d: Mock() for d in DEVICE_ZONES}
        self.engine = Engine(self.path, self.outputs)

    def test_masked_frames_keep_other_pixels_and_boot_scene(self):
        self.base.masks = {"keyboard": {"keys": [50], "left": [1]}, "case": {"argb1": [4]},
                           "memory": {"ram73": [5]}, "monitor": {"rear": [0, 45]}}
        self.base.effects.update(dict.fromkeys(DEVICE_ZONES, "breath"))
        self.engine.request({"op": "profile", "scene": vars(self.base), "base": vars(self.base)})
        for device in DEVICE_ZONES:
            frame = animate(self.engine.scene, device, 2)
            self.assertEqual(frame.brightness, self.base.brightness)
            changed = {(z, i) for z, pixels in frame.colors.items()
                       for i, color in enumerate(pixels) if color != "#eefefe"}
            self.assertEqual(changed, self.base.effect_cells(device))
        updated = Scene.solid("#112233")
        updated.effects["case"] = "fire"
        updated.masks["case"] = {"jaf": [0]}
        self.engine.request({"op": "device", "device": "case", "scene": vars(updated)})
        self.assertEqual(self.engine.scene.masks, {**self.base.masks, "case": {"jaf": [0]}})
        self.engine.request({"op": "device", "device": "case", "scene": vars(Scene.solid("#112233"))})
        self.assertNotIn("case", self.engine.scene.masks)
        self.assertEqual(Engine(self.path, self.outputs).scene, self.base)

    def test_gradient_loops_synchronously_and_respects_scope_and_brightness(self):
        for device, zone in (("keyboard", "keys"), ("case", "argb1"), ("memory", "ram71"), ("monitor", "rear")):
            with self.subTest(device=device):
                scene = Scene.solid("#112233")
                scene.effects[device] = "gradient"
                scene.brightness[device] = 50
                scene.gradients[device] = {"colors": ["#ff0000", "#0000ff", "#00ff00"], "transition_ms": 2000}
                scene.masks[device] = {zone: [4, 6]}
                scene.validate()
                for time, color in ((0, "#ff0000"), (2, "#0000ff"), (4, "#00ff00"), (6, "#ff0000")):
                    frame = animate(scene, device, time)
                    self.assertEqual(frame.colors[zone][4:7], [color, "#112233", color])
                    self.assertEqual(frame.rgb("logo"), scene.rgb("logo"))
                self.assertEqual(frame.rgb(zone)[12:15], b"\x80\0\0")
                self.assertEqual(animate(scene, device, 5).rgb(zone)[12:15], b"\x40\x40\0")
                self.assertEqual(scene.colors[zone][4], "#112233")

    def test_retired_effects_upgrade_in_library_and_boot_but_not_in_live_messages(self):
        custom = {"colors": ["#110011", "#55ffaa"], "transition_ms": 1800, "angle": 137}
        self.base.effects.update(keyboard="color_wave", case="neon", memory="ocean", monitor="mosaic")
        self.base.gradients.update(keyboard=custom, monitor=custom)
        self.base.masks["keyboard"] = {"keys": [49, 50]}
        old = vars(self.base)
        self.path.write_text(json.dumps(old))
        converted = parse_profiles({"version": 3, "scenes": {"old": old}})["old"]
        self.assertEqual(converted, Engine(self.path, self.outputs).scene)
        self.assertEqual(converted.masks, self.base.masks)
        self.assertEqual(set(converted.effects.values()), {"gradient"})
        self.assertEqual(converted.gradients["keyboard"], {**custom, "mode": "wave"})
        self.assertEqual(converted.gradients["monitor"], custom)
        for device, name in (("case", "Неон"), ("memory", "Океан")):
            self.assertEqual(converted.gradients[device]["colors"], list(GRADIENT_PRESETS[name]))
        self.assertEqual(parse_profiles(profile_data({"new": converted}))["new"], converted)
        with self.assertRaises(ValueError):
            self.engine.request({"op": "profile", "scene": old})
        self.base.effects["keyboard"] = "wave"
        self.assertEqual(Scene.from_saved(**old).effects["keyboard"], "breath")

    def test_color_wave_moves_between_key_centers_in_selected_direction(self):
        scene = Scene.solid("#110011")
        scene.effects["keyboard"] = "gradient"
        settings = {"colors": ["#ff0000", "#00ff00", "#0000ff"], "transition_ms": 2000, "mode": "wave"}
        scene.gradients["keyboard"] = settings
        for angle, start, end, delay in ((0, 49, 50, 6 / 25), (180, 50, 49, 6 / 25),
                                         (90, 24, 47, 6 / 7.3), (270, 47, 24, 6 / 7.3)):
            with self.subTest(angle=angle):
                settings["angle"] = angle
                first = animate(scene, "keyboard", 0.55)
                later = animate(scene, "keyboard", 0.55 + delay)
                self.assertNotEqual(first.colors["keys"][start], first.colors["keys"][end])
                self.assertEqual(first.colors["keys"][start], later.colors["keys"][end])
                self.assertEqual(first.colors["keys"][0], "#110011")
                self.assertEqual(len(set(first.colors["left"])) == 1, angle in (0, 180))
        settings["angle"] = 45
        full = animate(scene, "keyboard", 1)
        self.assertEqual(full.colors["keys"][66], full.colors["keys"][88])
        scene.masks["keyboard"] = {"keys": [66], "right": [3]}
        partial = animate(scene, "keyboard", 1)
        self.assertEqual(partial.colors["keys"][66], full.colors["keys"][66])
        self.assertEqual(partial.colors["right"][3], full.colors["right"][3])
        self.assertEqual(partial.colors["keys"][88], "#110011")
        self.engine.request({"op": "profile", "scene": vars(scene), "base": vars(scene)})
        self.assertEqual(Engine(self.path, self.outputs).scene, scene)

    def test_gradient_follows_device_changes_and_preserves_boot_palette(self):
        self.base.effects.update(keyboard="gradient", monitor="gradient")
        self.base.gradients["monitor"] = {"colors": ["#ff0000", "#00ff00"], "transition_ms": 1500}
        self.engine.request({"op": "profile", "scene": vars(self.base), "base": vars(self.base)})
        self.assertIn("monitor", self.engine.next_frame)
        other = Scene.solid("#000000")
        other.effects["keyboard"] = "gradient"
        other.gradients["keyboard"] = {"colors": ["#ff0000", "#0000ff"], "transition_ms": 1000}
        self.engine.request({"op": "device", "device": "keyboard", "scene": vars(other)})
        self.assertEqual(self.engine.scene.gradients, {**self.base.gradients, **other.gradients})
        self.assertEqual(Engine(self.path, self.outputs).scene, self.base)
        self.engine.request({"op": "device", "device": "keyboard", "scene": vars(self.base)})
        self.assertEqual(self.engine.scene.gradients, self.base.gradients)

    def test_invalid_palettes_never_reach_output(self):
        valid = ["#00ffff", "#ff00ff"]
        for mode in ("mosaic", "", None, []):
            gradient = {"colors": valid, "transition_ms": 3000, "mode": mode}
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.engine.request({"op": "profile", "scene": {**vars(self.base), "gradients": {"keyboard": gradient}}})
        for angle in (-1, 360, 45.5, True, "90"):
            gradient = {"colors": valid, "transition_ms": 3000, "angle": angle}
            with self.subTest(angle=angle), self.assertRaises(ValueError):
                self.engine.request({"op": "profile", "scene": {**vars(self.base), "gradients": {"keyboard": gradient}}})
        for colors, duration in ((valid, 0), (valid, 30001), (valid, 1000.0), (valid[:1], 500),
                                 (valid * 6, 500), (["#aaaaaa", "#123"], 500), (None, 500)):
            gradient = {"colors": colors, "transition_ms": duration}
            with self.subTest(gradient=gradient), self.assertRaises(ValueError):
                self.engine.request({"op": "profile", "scene": {**vars(self.base), "gradients": {"case": gradient}}})
        for output in self.outputs.values():
            output.assert_not_called()

    def test_shortened_strip_does_not_move_effect_to_other_leds(self):
        self.base.effects["case"] = "gradient"
        self.base.masks["case"] = {"argb1": [3, 16]}
        short = self.base.for_output({"argb1": 4})
        short.validate()
        self.assertEqual(short.masks["case"], {"argb1": [3]})
        hidden = self.base.for_output({"argb1": 2})
        hidden.validate()
        self.assertFalse(hidden.animated("case"))
        self.assertEqual(self.base.masks["case"], {"argb1": [3, 16]})
        self.assertTrue(self.base.animated("case"))

    def test_invalid_effect_masks_rejected_before_output(self):
        for masks in (None, {"memory": {}}, {"keyboard": {"keys": [0]}}, {"keyboard": {"left": [True]}},
                      {"case": {"rear": [0]}}, {"monitor": {"logo": [0]}}, {"monitor": {"rear": [-1]}},
                      {"case": {"argb1": [24]}}, {"memory": {"ram71": [1, 1]}}):
            with self.subTest(masks=masks), self.assertRaises(ValueError):
                self.engine.request({"op": "profile", "scene": {**vars(self.base), "masks": masks}})
        for output in self.outputs.values():
            output.assert_not_called()

    def test_sleep_resume_restores_temp_but_reboot_uses_base(self):
        ready = Event()
        self.outputs["monitor"].side_effect = lambda scene: ready.set()
        thread = Thread(target=self.engine.run, daemon=True)
        thread.start()
        try:
            self.assertTrue(ready.wait(2))
            temp = Scene.solid("#554433")
            self.engine.request({"op": "profile", "scene": vars(temp)})
            self.engine.suspend()
            for output in self.outputs.values():
                output.assert_called_with(Scene.solid("#000000"))
            with self.assertRaises(RuntimeError):
                self.engine.request({"op": "profile", "scene": vars(self.base)})
            ready.clear()
            self.engine.resume()
            self.assertTrue(ready.wait(2))
            with self.engine.lock:
                for output in self.outputs.values():
                    output.assert_called_with(temp)
            self.assertEqual(decode(json.loads(self.path.read_text())), self.base)
        finally:
            self.engine.suspend(shutdown=True)
            thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_slow_memory_does_not_block_other_frames_or_queue_stale_writes(self):
        started = Event()
        release = Event()
        progressed = Event()
        ready = Event()
        self.outputs["monitor"].side_effect = lambda scene: ready.set()
        worker = Thread(target=self.engine.run, daemon=True)
        worker.start()
        try:
            self.assertTrue(ready.wait(2))
            self.engine.request({"op": "device", "device": "all", "test_fps": 120})
            calls = []

            def slow_memory(scene):
                if scene.animated("memory"):
                    started.set()
                    release.wait(2)
                calls.append(scene.effects["memory"])

            def fast_monitor(scene):
                if (started.is_set() and not release.is_set() and scene.animated("monitor")
                        and self.outputs["monitor"].call_count >= 6):
                    progressed.set()

            with self.engine.lock:
                self.outputs["memory"].side_effect = slow_memory
                self.outputs["monitor"].side_effect = fast_monitor
                self.outputs["monitor"].reset_mock()
            self.assertTrue(started.wait(1))
            self.assertTrue(progressed.wait(1))
            self.assertEqual(self.engine.request({"op": "status"})["test_fps"], 120)
            self.assertFalse(calls)
            with self.engine.lock:
                release.set()
                self.engine.request({"op": "profile", "scene": vars(self.base)})
            self.assertEqual(calls, ["scanner", "static"])
            self.assertFalse(self.engine.test_devices)
            self.assertFalse(self.engine.pending)
            self.engine.suspend()
            for output in self.outputs.values():
                output.assert_called_with(Scene.solid("#000000"))
        finally:
            release.set()
            self.engine.suspend(shutdown=True)
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertFalse(self.engine.workers)

    def test_power_notifications(self):
        service = Mock()
        service.engine = self.engine
        LightingService.SvcOtherEx(service, win32service.SERVICE_CONTROL_POWEREVENT,
                                   win32con.PBT_APMSUSPEND, None)
        self.assertTrue(self.engine.sleeping)
        LightingService.SvcOtherEx(service, win32service.SERVICE_CONTROL_POWEREVENT,
                                   win32con.PBT_APMRESUMEAUTOMATIC, None)
        self.assertFalse(self.engine.sleeping)
        LightingService.SvcOtherEx(service, win32service.SERVICE_CONTROL_PRESHUTDOWN, 0, None)
        self.assertTrue(self.engine.stopping)
        self.assertEqual(self.outputs["case"].call_count, 2)

    @patch("andrewsha_light.core.engine.apply_scene")
    def test_case_rechecks_direct_on_resume_even_for_animations(self, apply):
        engine = Engine(self.path)
        engine.options.devices.update(keyboard=False, memory=False, monitor=False)
        engine.scene.effects["case"] = "gradient"
        engine.suspend()
        self.assertFalse(apply.call_args.kwargs["check_direct"])
        apply.reset_mock()
        engine.resume()
        # Stop after the first restore, before the next animation tick.
        engine.tick()
        apply.assert_called_once()
        self.assertTrue(apply.call_args.kwargs.get("check_direct", True))
        self.assertIn("case", engine.next_frame)

    def notify_hid(self, hardware_id, event):
        path = rf"\\?\HID#{hardware_id}#test#{GUID_DEVINTERFACE_HID}"
        data = ctypes.create_string_buffer(win32gui_struct.PackDEV_BROADCAST_DEVICEINTERFACE(
            GUID_DEVINTERFACE_HID, path))
        service = Mock(engine=self.engine)
        LightingService.SvcOtherEx(service, win32service.SERVICE_CONTROL_DEVICEEVENT,
                                   event, ctypes.addressof(data))

    @patch("andrewsha_light.core.engine.monotonic", return_value=1)
    def test_kvm_defers_restore_and_merges_profile_and_manual_updates(self, clock):
        engine = self.engine
        engine.reapply_at = 1
        engine.keyboard_event(True)
        self.assertAlmostEqual(engine.tick(), .35)
        keyboard = self.outputs["keyboard"]
        keyboard.assert_not_called()
        for key in ("case", "memory", "monitor"):
            self.outputs[key].assert_called_once()
        clock.return_value = 1.1
        profile = Scene.solid("#223344")
        self.assertTrue(engine.request({"op": "profile", "scene": vars(profile)})["keyboard_pending"])
        self.outputs["case"].assert_called_with(profile)
        for color in ("#445566", "#667788"):
            latest = Scene.solid(color)
            reply = engine.request({"op": "device", "device": "keyboard", "scene": vars(latest)})
            self.assertTrue(reply["keyboard_pending"])
        clock.return_value = 1.349
        engine.tick()
        keyboard.assert_not_called()
        clock.return_value = 1.35
        engine.tick()
        engine.tick()
        keyboard.assert_called_once()
        self.assertEqual(keyboard.call_args.args[0].colors["keys"], latest.colors["keys"])
        self.assertEqual(self.outputs["case"].call_count, 2)
        self.assertFalse(engine.request({"op": "status"})["keyboard_pending"])
        self.assertEqual(decode(json.loads(self.path.read_text())), self.base)

    @patch("andrewsha_light.core.engine.monotonic", return_value=1)
    def test_kvm_ipc_before_tick_and_repeated_connection_restart_delay(self, clock):
        engine = self.engine
        engine.reapply_at = None
        engine.keyboard_event(True)
        scene = Scene.solid("#112233")
        scene.effects["keyboard"] = "scanner"
        engine.request({"op": "profile", "scene": vars(scene)})
        keyboard = self.outputs["keyboard"]
        keyboard.assert_not_called()
        clock.return_value = 1.25
        engine.keyboard_event(True)
        engine.tick()
        clock.return_value = 1.4
        engine.tick()
        keyboard.assert_not_called()
        clock.return_value = 1.6
        engine.reapply_at = 1.6
        engine.tick()
        keyboard.assert_called_once()
        self.assertIn("keyboard", engine.next_frame)
        self.assertIsNone(engine.keyboard_ready_at)

    @patch("andrewsha_light.core.engine.monotonic", return_value=1)
    def test_kvm_disconnect_or_disable_cancels_waiting_write(self, clock):
        engine = self.engine
        engine.reapply_at = None
        engine.keyboard_event(True)
        engine.tick()
        engine.keyboard_event(False)
        engine.tick()
        clock.return_value = 2
        engine.tick()
        self.assertIsNone(engine.keyboard_ready_at)
        engine.keyboard_event(True)
        engine.tick()
        options = asdict(engine.options)
        options["devices"]["keyboard"] = False
        engine.request({"op": "profile", "scene": vars(self.base), "base": vars(self.base), "output": options})
        clock.return_value = 3
        engine.tick()
        self.outputs["keyboard"].assert_not_called()
        self.assertIsNone(engine.keyboard_ready_at)

    def test_kvm_notification_during_profile_send_marks_reply_pending(self):
        self.outputs["case"].side_effect = lambda _: self.engine.keyboard_event(True)
        reply = self.engine.request({"op": "profile", "scene": vars(self.base)})
        self.assertTrue(reply["keyboard_pending"])
        self.assertTrue(self.engine.request({"op": "status"})["keyboard_pending"])

    def test_kvm_restores_current_keyboard_only_and_skips_old_backoff(self):
        ready = Event()
        self.outputs["memory"].side_effect = lambda scene: ready.set()
        worker = Thread(target=self.engine.run, daemon=True)
        worker.start()
        try:
            self.assertTrue(ready.wait(2))
            game = Scene.solid("#663322")
            game.colors["left"][4] = "#112244"
            game.brightness["keyboard"] = 42
            self.engine.request({"op": "profile", "scene": vars(game)})
            with self.engine.lock:
                for output in self.outputs.values():
                    output.reset_mock()
                self.engine.reapply_at = None
                self.engine.retry["keyboard"] = (float("inf"), 30)
                ready.clear()
                # The transfer finishes before the scheduler commits its result.
                complete = self.engine._complete

                def notify_completion(device, result, streaming):
                    complete(device, result, streaming)
                    if device == "keyboard":
                        ready.set()

                self.engine._complete = notify_completion
                for event in (win32con.DBT_DEVICEREMOVECOMPLETE, win32con.DBT_DEVICEARRIVAL,
                              win32con.DBT_DEVICEARRIVAL):
                    self.notify_hid("vid_1532&pid_0287&mi_03", event)
                self.outputs["keyboard"].assert_not_called()
            self.assertTrue(ready.wait(2))
            with self.engine.lock:
                self.outputs["keyboard"].assert_called_once_with(game)
                self.outputs["case"].assert_not_called()
                self.outputs["memory"].assert_not_called()
                self.assertNotIn("keyboard", self.engine.retry)
                self.assertEqual(decode(json.loads(self.path.read_text())), self.base)
        finally:
            self.engine.suspend(shutdown=True)
            worker.join(2)

    def test_hid_filter_disconnect_and_power_guards(self):
        for device in ("VID_1532&PID_0287&MI_01", "VID_1532&PID_0001&MI_03", "VID_1234&PID_0287&MI_03"):
            self.notify_hid(device, win32con.DBT_DEVICEARRIVAL)
        self.assertFalse(self.engine.keyboard_events)
        self.engine.connected.add("keyboard")
        self.engine.next_frame["keyboard"] = 0
        self.notify_hid("VID_1532&PID_0287&MI_03", win32con.DBT_DEVICEREMOVECOMPLETE)
        self.engine._handle_keyboard_event(1)
        self.assertNotIn("keyboard", self.engine.connected)
        self.assertNotIn("keyboard", self.engine.next_frame)
        self.engine.keyboard_event(True)
        self.engine.suspend()
        self.engine.keyboard_event(True)
        self.assertFalse(self.engine.keyboard_events)
        self.engine.resume()
        self.engine.options.devices["keyboard"] = False
        self.engine.keyboard_event(True)
        self.assertFalse(self.engine.keyboard_events)

    def test_partial_apply_retries_only_failed_device(self):
        self.outputs["case"].side_effect = OSError("offline")
        with self.assertLogs(level="ERROR"):
            reply = self.engine.request({"op": "profile", "scene": vars(self.base)})
        self.assertEqual(reply["errors"], {"case": "offline"})
        self.assertEqual(set(self.engine.retry), {"case"})
        self.outputs["case"].side_effect = None
        self.engine.request({"op": "device", "device": "case", "scene": vars(Scene.solid("#334455"))})
        self.assertFalse(self.engine.retry)
        self.outputs["keyboard"].assert_called_once()
        self.assertEqual(self.engine.scene.colors["keys"][1], "#eefefe")
        self.assertEqual(self.engine.scene.colors["argb1"][0], "#334455")

    def test_invalid_payload_cannot_write_or_persist(self):
        original = self.path.read_bytes()
        invalid = Scene.solid("#zzzzzz")
        with self.assertRaises(ValueError):
            self.engine.request({"op": "profile", "scene": vars(invalid), "base": vars(self.base)})
        self.assertEqual(self.path.read_bytes(), original)
        for output in self.outputs.values():
            output.assert_not_called()

    def test_effects_do_not_modify_source(self):
        self.base.effects.update(keyboard="breath", case="gradient")
        self.base.gradients["case"] = {"mode": "wave", "colors": ["#ff0000", "#00ffff"], "transition_ms": 1500}
        frame = animate(self.base, "keyboard", 2)
        self.assertEqual(frame.brightness["keyboard"], 20)
        self.assertEqual(self.base.brightness["keyboard"], 100)
        frame = animate(self.base, "case", 0)
        self.assertGreater(len(set(frame.colors["argb1"])), 1)
        self.assertEqual(len(set(self.base.colors["argb1"])), 1)

    def test_shared_effects_are_scoped_and_move_on_every_device(self):
        source = Scene.solid("#ee55aa").for_output({"argb1": 240})
        for device, zones in DEVICE_ZONES.items():
            for effect in ("aurora", "fire", "gradient", "scanner", "ripples"):
                with self.subTest(device=device, effect=effect):
                    source.effects[device] = effect
                    source.brightness[device] = 40
                    # A scanner needs half a cycle to reach the right strip.
                    frames = [animate(source, device, t) for t in (0, 1.1, 2)]
                    for frame in frames:
                        frame.validate()
                    for zone, values in source.colors.items():
                        self.assertEqual(set(values), {"#ee55aa"})
                        if zone not in zones or zone == "logo":
                            self.assertTrue(all(frame.colors[zone] == values for frame in frames))
                        else:
                            self.assertTrue(all(len(frame.colors[zone]) == len(values) for frame in frames))
                            samples = {frame.rgb(zone) for frame in frames}
                            self.assertGreater(len(samples), 1)
                            self.assertLessEqual(max(map(max, samples)), 102)
                    source.brightness[device] = 0
                    self.assertFalse(source.animated(device))
                    self.assertTrue(all(not any(animate(source, device, 1).rgb(z)) for z in zones))

    def test_scanner_moves_across_keyboard_and_ripples_are_symmetric(self):
        scene = Scene.solid("#ff0000")
        scene.effects.update(keyboard="scanner", memory="ripples")
        left = animate(scene, "keyboard", 0)
        right = animate(scene, "keyboard", 2)
        self.assertEqual(left.colors["left"], right.colors["right"])
        self.assertGreater(left.rgb("left")[0], left.rgb("right")[0])
        self.assertGreater(left.rgb("keys")[3], right.rgb("keys")[3])
        self.assertFalse(any(left.rgb("keys")[1::3] + left.rgb("keys")[2::3]))
        ram = animate(scene, "memory", 0.7).colors["ram71"]
        self.assertEqual(ram, ram[::-1])
        self.assertGreater(len(set(ram)), 1)
