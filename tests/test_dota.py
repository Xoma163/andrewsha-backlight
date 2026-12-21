import json
import unittest
from copy import deepcopy
from dataclasses import asdict
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from andrewsha_light.core.automation import Settings
from andrewsha_light.core.dota import ACTIVE, DEFAULT_KEYS, KEYS, STALE_SECONDS, overlay, parse_match
from andrewsha_light.core.effects import animate
from andrewsha_light.core.engine import Engine
from andrewsha_light.core.library import Library
from andrewsha_light.core.profiles import DEVICE_ZONES, Scene
from andrewsha_light.ui.app import Editor
from andrewsha_light.ui.dota_ui import KeyButton
from andrewsha_light.ui.tray import Controller, RulesPage, SettingsDialog
from andrewsha_light.windows.dota_gsi import MAX_BODY, Receiver, cfg_path, cfg_ready, install_cfg, read_key
from andrewsha_light.windows.dota_paths import GAME, find_games


class DiscoveryTests(unittest.TestCase):
    def test_registered_custom_library_and_standard_fallbacks(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            drives = [root / name for name in "CDE"]
            primary = drives[0] / "Program Files (x86)/Steam"
            custom = root / "Другие игры/Библиотека"
            games = [library / GAME for library in (
                primary, custom, drives[1] / "Games/SteamLibrary", drives[2] / "Program Files/Steam", drives[2],
            )]
            for game in games:
                (game / "game/dota/cfg").mkdir(parents=True)
            (drives[1] / "Steam" / GAME).mkdir(parents=True)
            paths = [str(p).replace("\\", "\\\\") for p in (primary, custom)]
            (primary / "steamapps/libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n"path" "{paths[0]}"\n"path" "{paths[1]}"\n}}', encoding="utf-8")
            with (patch("andrewsha_light.windows.dota_paths.DRIVES", drives),
                  patch("andrewsha_light.windows.dota_paths.winreg.OpenKey", side_effect=OSError)):
                found = find_games(root)
                self.assertCountEqual(found, games)
                self.assertEqual(found[:2], games[:2])
            self.assertFalse(any(cfg_path(game).exists() for game in games))

    def test_setup_finds_game_and_only_writes_on_explicit_click(self):
        self.app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            game = root / GAME
            (game / "game/dota/cfg").mkdir(parents=True)
            scenes = {"base": Scene.solid("#010203")}
            editor = Editor(root / "profiles", scenes)
            self.addCleanup(editor.deleteLater)
            lib = Library(scenes, Settings("base"), [])
            dialog = SettingsDialog(editor, lib, RulesPage(editor, lib.settings, []), Mock())
            self.addCleanup(dialog.deleteLater)
            page = dialog.dota
            with patch("andrewsha_light.ui.dota_ui.find_games", return_value=[game]):
                dialog.nav.setCurrentRow(dialog.dota_index)
            self.assertEqual(page.game.currentText(), str(game))
            self.assertTrue(page.connect_button.isEnabled())
            self.assertFalse(cfg_path(game).exists())
            page.connect_button.click()
            self.assertTrue(cfg_ready(root, game))
            self.assertTrue(page.connect_button.isHidden())
            self.assertTrue(page.enabled.isChecked())
            self.assertFalse((root / "automation.json").exists())
            with patch("andrewsha_light.windows.dota_paths._steam_roots", return_value=[]):
                self.assertEqual(find_games(root), [game])
            cfg_path(game).write_text("custom")
            page.check_game()
            self.assertFalse(page.connect_button.isEnabled())
            self.assertEqual(cfg_path(game).read_text(), "custom")
            with patch("andrewsha_light.ui.dota_ui.find_games", return_value=[]):
                page.find_game()
            self.assertFalse(page.connect_button.isEnabled())
            other = root / "other" / GAME
            (other / "game/dota/cfg").mkdir(parents=True)
            with patch("andrewsha_light.ui.dota_ui.QFileDialog.getExistingDirectory", return_value=str(other)):
                page.browse_game()
            self.assertTrue(page.connect_button.isEnabled())
            self.assertFalse(cfg_path(other).exists())
            dialog.reject()


def packet():
    return {
        "provider": {"appid": 570},
        "player": {"activity": "playing", "team_name": "dire"},
        "map": {"game_state": ACTIVE[1], "matchid": "0"},
        "hero": {"name": "npc_dota_hero_dazzle", "alive": True, "health": 500,
                 "max_health": 1000, "mana": 110, "max_mana": 990},
        "abilities": {
            "ability0": {"name": "dazzle_poison_touch", "level": 1, "can_cast": False},
            "ability1": {"name": "dazzle_shallow_grave", "level": 1, "cooldown": 12},
            "ability2": {"name": "dazzle_shadow_wave", "level": 0},
            "ability3": {"name": "dazzle_nothl_projection", "ultimate": True, "cooldown": 15},
            "ability4": {"name": "plus_high_five", "cooldown": 10},
        },
        "items": {"slot0": {"name": "item_empty_test", "passive": True},
                  "slot2": {"name": "item_blink", "cooldown": 5},
                  "slot3": {"name": "item_manta", "cooldown": 11},
                  "neutral0": {"name": "item_shovel", "cooldown": 20},
                  "teleport0": {"name": "item_tpscroll", "cooldown": 45}},
    }


class MatchTests(unittest.TestCase):
    def test_physical_key_capture_distinguishes_layout_and_keypad(self):
        self.app = QApplication.instance() or QApplication([])
        slot = KeyButton("Тест")
        self.addCleanup(slot.deleteLater)
        picked = []
        slot.picked.connect(picked.append)
        for scan, text in ((0x10, "q"), (0x10, "й"), (0x02, "1"), (0x4F, "1"),
                           (0x1C, "\r"), (0xE01C, "\r"), (0x0F, "\t")):
            slot.click()
            event = QKeyEvent(QEvent.Type.KeyPress, ord(text), Qt.KeyboardModifier.NoModifier,
                              scan, 0, 0, text)
            self.app.sendEvent(slot, event)
            self.assertFalse(slot.isChecked())
        self.assertEqual(picked, ["Q", "Q", "1", "Num1", "Enter", "NumEnter", "Tab"])
        self.assertNotEqual(KEYS["Num1"], KEYS["1"])
        self.assertNotEqual(KEYS["NumEnter"], KEYS["Enter"])
        slot.click()
        QTest.keyClick(slot, Qt.Key.Key_Escape)
        self.assertFalse(slot.isChecked())
        self.assertEqual(picked[-1], "Tab")
        QTest.mouseClick(slot, Qt.MouseButton.RightButton)
        self.assertEqual(picked[-1], "")

    def test_partial_strips_spell_and_item_signals_preserve_profile(self):
        hero = Scene.solid("#ffffff")
        hero.effects["keyboard"] = "breath"
        hero.brightness["keyboard"] = 71
        hero.set_effect_cells("keyboard", {("left", 0), ("keys", KEYS["A"]), ("keys", KEYS["W"])})
        original = deepcopy(hero)
        data = packet()
        match = parse_match(data)
        frame = overlay(hero, match, DEFAULT_KEYS)
        frame.validate()
        self.assertEqual(frame.effect_cells("keyboard"), {("keys", KEYS["A"])})
        self.assertEqual(frame.brightness["keyboard"], 71)
        self.assertEqual(frame.colors["left"][:4], ["#000000"] * 4)
        self.assertEqual(frame.colors["left"][4:], ["#13802d"] + ["#26ff5a"] * 4)
        self.assertEqual(frame.colors["right"], ["#000000"] * 8 + ["#168aff"])
        self.assertEqual(frame.colors["keys"][KEYS["Q"]], "#126aff")
        for key in "WRCVFT":
            self.assertEqual(frame.colors["keys"][KEYS[key]], "#0f0f0f")
        for key in "EDGZ":
            self.assertEqual(frame.colors["keys"][KEYS[key]], "#ffffff")
        data["abilities"]["ability1"]["cooldown"] = 6
        half = parse_match(data, match)
        frame = animate(overlay(hero, half, DEFAULT_KEYS), "keyboard", 2)
        self.assertEqual(frame.colors["keys"][KEYS["W"]], "#878787")
        data["hero"]["silenced"] = True
        frame = overlay(hero, parse_match(data, half), DEFAULT_KEYS)
        for key in "QWR":
            self.assertEqual(frame.colors["keys"][KEYS[key]], "#ff1010")
        self.assertEqual(frame.colors["keys"][KEYS["C"]], "#0f0f0f")
        data["hero"].update(silenced=False, mana=999)
        data["abilities"]["ability1"]["cooldown"] = 0
        frame = overlay(hero, parse_match(data, half), DEFAULT_KEYS)
        for key in "QW":
            self.assertEqual(frame.colors["keys"][KEYS[key]], "#ffffff")
        self.assertEqual(hero, original)

    def test_stun_and_hex_block_only_ready_non_castable_spells_and_items(self):
        profile = Scene.solid("#ffffff")
        for flag in ("stunned", "hexed"):
            with self.subTest(flag=flag):
                data = packet()
                data["hero"][flag] = True
                data["abilities"]["ability2"].update(level=1, can_cast=True)
                data["items"]["slot1"] = {"name": "item_force_staff", "cooldown": 0}
                data["items"]["slot2"].update(cooldown=0, can_cast=True)
                frame = overlay(profile, parse_match(data), DEFAULT_KEYS)
                for key in "QX":
                    self.assertEqual(frame.colors["keys"][KEYS[key]], "#ff1010")
                for key in "WV":
                    self.assertEqual(frame.colors["keys"][KEYS[key]], "#0f0f0f")
                for key in "ECZ":
                    self.assertEqual(frame.colors["keys"][KEYS[key]], "#ffffff")
                data["hero"].update(silenced=True, muted=True)
                frame = overlay(profile, parse_match(data), DEFAULT_KEYS)
                for key in "EWCV":
                    self.assertEqual(frame.colors["keys"][KEYS[key]], "#ff1010")

    def test_cooldown_does_not_follow_an_item_replacement_or_new_match(self):
        data = packet()
        old = parse_match(data)
        data["items"]["slot2"] = {"name": "item_wards", "cooldown": 2}
        data["abilities"]["ability1"]["cooldown"] = 3
        data["map"]["paused"] = True
        new = parse_match(data, old)
        self.assertEqual(new.slots[8].peak, 2)
        self.assertEqual(new.slots[1].peak, 12)
        data["map"]["matchid"] = "1"
        self.assertEqual(parse_match(data, new).slots[1].peak, 3)

    def test_respawn_meter_and_return_to_original_function_keys(self):
        data = packet()
        hero = Scene.solid("#ffffdd")
        data["hero"].update(alive=False, respawn_seconds=30)
        first = parse_match(data)
        data["hero"]["respawn_seconds"] = 10
        second = parse_match(data, first)
        frame = overlay(hero, second, DEFAULT_KEYS)
        self.assertEqual(frame.colors["keys"][4:16], ["#ff392b"] * 4 + ["#000000"] * 8)
        data["hero"]["alive"] = True
        frame = overlay(hero, parse_match(data, second), DEFAULT_KEYS)
        self.assertEqual(frame.colors["keys"][4:16], ["#ffffdd"] * 12)

    def test_non_player_states_and_untrusted_values(self):
        for section, update in (("map", {"is_replay": True}), ("player", {"activity": "menu"}),
                                ("player", {"team_name": "spectator"}), ("map", {"game_state": "POST_GAME"}),
                                ("player", {"team2": {}}), ("hero", {"alive": "true"})):
            data = packet()
            data[section].update(update)
            self.assertIsNone(parse_match(data))
        data = packet()
        data["hero"].update(health=None, health_percent=200, mana=float("nan"))
        data["abilities"]["ability0"].update(level=[], cooldown=float("inf"))
        data["items"] = []
        overlay(Scene.solid("#123456"), parse_match(data), DEFAULT_KEYS).validate()
        with self.assertRaises(ValueError):
            Settings.parse({"dota": {"keys": ["?"] * 14}}, {"main": None})


class GsiTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "dota 2 beta"
        (self.game / "game/dota/cfg").mkdir(parents=True)
        self.path = install_cfg(self.root, self.game)
        self.receiver = Receiver(self.root, 0)
        self.addCleanup(self.receiver.close)

    def post(self, data, **headers):
        client = HTTPConnection(*self.receiver.server_address, timeout=2)
        try:
            client.request("POST", "/", json.dumps(data), headers)
            return client.getresponse().status
        finally:
            client.close()

    def test_loopback_cfg_auth_heartbeat_expiry_and_menu(self):
        self.assertEqual(self.receiver.server_address[0], "127.0.0.1")
        self.assertEqual(install_cfg(self.root, self.game), self.path)
        self.assertTrue(read_key(self.root) in self.path.read_text())
        self.path.write_text("custom")
        with self.assertRaises(ValueError):
            install_cfg(self.root, self.game)
        self.assertEqual(self.path.read_text(), "custom")
        data = packet()
        self.assertEqual(self.post(data), 403)
        data["auth"] = {"token": read_key(self.root)}
        self.assertEqual(self.post(data, Origin="null"), 403)
        self.assertEqual(self.post(data, **{"Content-Length": str(MAX_BODY + 1)}), 413)
        self.assertIsNone(self.receiver.latest)
        self.assertEqual(self.post(data), 200)
        self.assertEqual(self.receiver.match().hero, "dazzle")
        self.assertIsNone(self.receiver.match(self.receiver.latest[0] + STALE_SECONDS))
        self.assertEqual(self.post({"auth": data["auth"], "provider": data["provider"]}), 200)
        self.assertIsNone(self.receiver.match())

    @patch("andrewsha_light.ui.tray.ForegroundWatcher")
    @patch("andrewsha_light.ui.tray.QSystemTrayIcon")
    def test_live_receiver_to_isolated_engine_and_restore(self, tray, watcher):
        self.app = QApplication.instance() or QApplication([])
        tray.return_value.icon.return_value = QIcon()
        scenes = {"base": Scene.solid("#010203"), "hero": Scene.solid("#aaaaff")}
        settings = Settings("base")
        settings.dota.enabled = True
        settings.dota.heroes = {"dazzle": "hero"}
        settings.save(self.root / "automation.json")
        boot = self.root / "boot.json"
        boot.write_text(json.dumps(vars(scenes["base"])))
        outputs = {key: Mock() for key in DEVICE_ZONES}
        engine = Engine(boot, outputs)
        editor = Editor(self.root / "profiles", scenes)
        self.addCleanup(editor.deleteLater)
        with (patch("andrewsha_light.ui.tray.Receiver", return_value=self.receiver),
              patch("andrewsha_light.ui.tray.request", side_effect=engine.request) as send):
            ctrl = Controller(editor)
            initial = boot.read_bytes()
            editor.scene.colors["keys"][KEYS["Z"]] = "#ffaa00"
            ctrl.send_device("keyboard")
            data = packet()
            data["auth"] = {"token": read_key(self.root)}
            self.assertEqual(self.post(data), 200)
            ctrl.update_dota()
            self.assertEqual(engine.scene.colors["keys"][KEYS["Q"]], "#010203")
            ctrl.foreground("DOTA2.EXE")
            self.assertEqual(engine.scene.colors["keys"][KEYS["Q"]], "#126aff")
            send.reset_mock()
            ctrl.update_dota()
            send.assert_not_called()
            with patch.object(ctrl, "dispatch") as delayed:
                ctrl.foreground("other.exe")
                ctrl.update_dota()
                self.assertFalse(ctrl.dota_timer.isActive())
                delayed.call_args.args[1](RuntimeError("offline"))
                self.assertTrue(ctrl.dota_timer.isActive())
                ctrl.dota_retry = 0
            ctrl.foreground("other.exe")
            self.assertEqual(engine.scene.colors["keys"][KEYS["Z"]], "#ffaa00")
            ctrl.foreground("dota2.exe")
            self.receiver.latest = (0, self.receiver.match())
            ctrl.update_dota()
            self.assertEqual(engine.scene.colors["keys"][KEYS["Z"]], "#ffaa00")
            data["hero"]["name"] = "npc_dota_hero_axe"
            self.assertEqual(self.post(data), 200)
            ctrl.update_dota()
            self.assertEqual(engine.scene.colors["keys"][KEYS["Q"]], "#010203")
            self.assertEqual(boot.read_bytes(), initial)
            self.assertTrue(all(c.args[0]["device"] == "keyboard" for c in send.call_args_list))
            self.assertTrue(all(outputs[d].call_count == 1 for d in ("memory", "case", "monitor")))
            data["hero"]["name"] = "npc_dota_hero_dazzle"
            self.post(data)
            ctrl.update_dota()
            ctrl.idle = "keyboard"
            ctrl.apply_policy()
            self.assertEqual(engine.scene.brightness["keyboard"], 0)
            ctrl.idle = None
            ctrl.apply_policy()
            self.assertEqual(engine.scene.colors["keys"][KEYS["Q"]], "#126aff")
            ctrl.settings.enabled = False
            ctrl.apply_policy()
            ctrl.update_dota()
            self.assertEqual(engine.scene.rgb("keys"), bytes(138 * 3))
            ctrl.stop()
        self.assertEqual(scenes["hero"], Scene.solid("#aaaaff"))

    def test_dialog_stages_bindings_and_keys_without_exporting_token(self):
        self.app = QApplication.instance() or QApplication([])
        scenes = {"base": Scene.solid("#010203"), "hero": Scene.solid("#aaaaff")}
        editor = Editor(self.root / "profiles", scenes)
        self.addCleanup(editor.deleteLater)
        original = Settings("base")
        lib = Library(scenes, original, [])
        dialog = SettingsDialog(editor, lib, RulesPage(editor, lib.settings, []), Mock())
        self.addCleanup(dialog.deleteLater)
        page = dialog.dota
        with patch("andrewsha_light.ui.dota_ui.find_games", return_value=[self.game]):
            dialog.nav.setCurrentRow(dialog.dota_index)
        self.assertGreater(page.hero.count(), 120)
        self.assertEqual(page.list.count(), 0)
        for search, hero in (("легионка", "legion_commander"), ("WINDRANGER", "windrunner")):
            page.hero.setCurrentText(search)
            page.profile.setCurrentText("hero")
            page.profile.activated.emit(page.profile.currentIndex())
            self.assertNotIn(hero, lib.settings.dota.heroes)
            page.assign()
            self.assertEqual(lib.settings.dota.heroes[hero], "hero")
        page.demo.setChecked(True)
        self.assertEqual(page.preview.scene.colors["keys"][KEYS["Q"]], "#126aff")
        self.assertEqual(scenes["hero"], Scene.solid("#aaaaff"))
        self.assertEqual(page.names, ["legion_commander", "windrunner"])
        page.profile.setCurrentText("base")
        page.assign()
        self.assertEqual(page.list.count(), 2)
        self.assertEqual(lib.settings.dota.heroes["windrunner"], "base")
        page.remove_button.click()
        self.assertEqual(page.names, ["legion_commander"])
        page.list.setCurrentRow(0)
        self.assertEqual(page.profile.currentText(), "hero")
        page.bindings[0].click()
        self.app.sendEvent(page.bindings[0], QKeyEvent(QEvent.Type.KeyPress, ord("Ц"),
                                                      Qt.KeyboardModifier.NoModifier, 0x11, 0, 0, "ц"))
        self.assertEqual(page.preview.scene.colors["keys"][KEYS["W"]], "#126aff")
        dialog.nav.setCurrentRow(0)
        self.assertFalse(page.preview.timer.isActive())
        self.assertFalse(page.timer.isActive())
        page.enabled.setChecked(True)
        dialog.collect()
        self.assertEqual(lib.settings.dota.heroes, {"legion_commander": "hero"})
        self.assertEqual(lib.settings.dota.keys[:2], ["W", "Q"])
        self.assertEqual(Settings.parse(asdict(lib.settings), scenes), lib.settings)
        dialog.reject()
        self.assertEqual(original, Settings("base"))
        backup = self.root / "backup.json"
        lib.backup(backup)
        self.assertFalse(read_key(self.root) in backup.read_text(encoding="utf-8"))
