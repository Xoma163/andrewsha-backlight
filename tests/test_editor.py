import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox, QPushButton

from andrewsha_light.core.automation import Settings
from andrewsha_light.core.keymap import LABELS, ROWS
from andrewsha_light.core.storage import load_profiles as load
from andrewsha_light.core.storage import write_json
from andrewsha_light.hardware.devices import MSI, RAZER, case_reports, keyboard_reports
from andrewsha_light.ui.app import RECENT_LIMIT, Editor, EffectsDialog, initial_scenes, read_recent
from andrewsha_light.ui.clipboard import copy_pixels, paste_pixels
from andrewsha_light.ui.keyboard import layout, strips


class EditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "profiles"
        scenes, _ = initial_scenes(self.path.parent)
        self.editor = Editor(self.path, scenes)
        self.addCleanup(self.editor.deleteLater)

    def choose_effect(self, effect):
        def choose(dialog):
            dialog.choices[effect].click()
            return True
        with patch.object(EffectsDialog, "exec", choose):
            self.editor.effects_button.click()

    def test_entrypoint(self):
        script = """
import os
from pathlib import Path
from PySide6.QtCore import QTimer
import andrewsha_light.ui.app as ui
import andrewsha_light.__main__ as app
ui.data_dir = lambda: Path(os.environ["LOCALAPPDATA"]) / "user"
open_editor = app.open_editor
def preview():
    editor = open_editor()
    QTimer.singleShot(50, editor.close)
    return editor
app.open_editor = preview
raise SystemExit(app.main(enable_tray=False))
"""
        env = dict(os.environ, APPDATA=str(self.path.parent), LOCALAPPDATA=str(self.path.parent),
                   QT_QPA_PLATFORM="offscreen")
        subprocess.run([sys.executable, "-c", script], env=env, timeout=12, check=True)

    def test_alt_pick_keeps_selection_and_uses_base_color(self):
        editor = self.editor
        editor.board.select([50])
        editor.scene.colors["left"][1] = "#aa0012"
        editor.scene.brightness["keyboard"] = 0
        with patch.object(QApplication, "clipboard") as clipboard:
            pos = editor.board.cell_rects()["left", 1].center().toPoint()
            QTest.mouseClick(editor.board, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, pos)
            clipboard.return_value.setText.assert_called_once_with("#aa0012")
            self.assertEqual(editor.board.cells, {("keys", 50)})
            editor.open_page(3)
            pos = editor.monitor_preview.rect().center()
            QTest.mouseClick(editor.monitor_preview, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, pos)
            self.assertEqual(editor.target, "rear")
            self.assertEqual(editor.hex.text(), editor.scene.colors["logo"][0])
        self.assertFalse(editor.past)

    def test_copy_gradient_between_devices_limits_area_and_undoes_once(self):
        editor = self.editor
        editor.board.select([50, 51])
        editor.scene.colors["keys"][50:52] = ["#123456", "#abcdef"]
        editor.scene.effects["keyboard"] = "gradient"
        editor.scene.gradients["keyboard"] = {
            "mode": "wave", "angle": 77, "colors": ["#000001", "#000002"], "transition_ms": 1100,
        }
        editor.scene.brightness["keyboard"] = 43
        with patch.object(QApplication, "clipboard") as clipboard:
            editor.copy_selection()
            mime = clipboard.return_value.setMimeData.call_args.args[0]
            self.assertEqual(mime.text(), "#123456")
            clipboard.return_value.mimeData.return_value = mime
            editor.open_page(2)
            editor.choose_led("ram71", 2, Qt.KeyboardModifier.NoModifier)
            editor.choose_led("ram71", 4, Qt.KeyboardModifier.ShiftModifier)
            before = editor.scene
            editor.paste_selection()
        self.assertEqual(editor.scene.colors["ram71"][2:5], ["#123456", "#abcdef", "#123456"])
        self.assertEqual(editor.scene.gradients["memory"], before.gradients["keyboard"])
        self.assertEqual(editor.scene.masks["memory"], {"ram71": [2, 3, 4]})
        self.assertEqual(editor.scene.brightness["memory"], 43)
        self.assertEqual(len(editor.past), 1)
        editor.undo()
        self.assertEqual(editor.scene, before)

    def test_monitor_only_effect_pastes_colors_on_keyboard_and_logo(self):
        scene = self.editor.scene
        scene.effects["monitor"] = "rainbow"
        scene.colors["rear"][1] = "#abc123"
        mime = copy_pixels(scene, "monitor", {("rear", 1)})
        for device, cell in (("keyboard", ("keys", 50)), ("monitor", ("logo", 0))):
            result, _, fallback = paste_pixels(scene, device, {cell}, mime)
            self.assertTrue(fallback)
            self.assertEqual(result.colors[cell[0]][cell[1]], "#abc123")
            self.assertEqual(result.effects, scene.effects)

    def test_layout(self):
        self.assertEqual([len(r.split()) for r in ROWS], [23] * 6)
        self.assertEqual(len(LABELS), 114)
        rects = layout(1000, 250)
        for key, rect in rects.items():
            self.assertLessEqual(rect.right(), 1000)
            self.assertLessEqual(rect.bottom(), 250)
            self.assertFalse(any(rect.intersects(r) for k, r in rects.items() if k != key))

    def test_undo_redo_across_devices_and_after_save(self):
        e = self.editor
        e.board.select([50, 72])
        e.paint_color("#123abc")
        e.store()
        e.tabs[1].click()
        e.choose_led("argb1", 4, Qt.KeyboardModifier.NoModifier)
        e.paint_color("#223344")
        self.choose_effect("breath")
        e.slider.setSliderDown(True)
        for level in (85, 60, 40):
            e.slider.setValue(level)
        e.slider.setSliderDown(False)
        e.tabs[2].click()
        e.undo_button.click()
        self.assertEqual(e.pages.currentIndex(), 1)
        self.assertEqual(e.slider.value(), 100)
        self.assertEqual(e.scene.effects["case"], "breath")
        e.undo()
        e.undo()
        self.assertFalse(e.dirty)
        self.assertEqual(e.scene, load(self.path)[e.active])
        e.undo()
        self.assertEqual(e.pages.currentIndex(), 0)
        self.assertNotEqual(e.scene.colors["keys"][50], "#123abc")
        e.redo_button.click()
        self.assertFalse(e.dirty)
        e.paint_color("#ee33ff")
        self.assertFalse(e.redo_button.isEnabled())

    def test_profile_buttons_duplicate_rename_delete(self):
        e = self.editor
        original = e.active
        e.save_button.click()
        self.assertEqual(load(self.path), e.scenes)
        e.paint_color("#456789")
        with patch.object(QInputDialog, "getText", return_value=("Игра", True)):
            e.clone_button.click()
        self.assertEqual(e.active, "Игра")
        saved = load(self.path)
        self.assertNotEqual(saved[original], saved["Игра"])
        self.assertFalse(e.past)
        path = self.path.with_name("automation.json")
        settings = Settings("Игра", {"a.exe": "Игра", "b.exe": original})
        settings.dota.heroes["phoenix"] = "Игра"
        settings.session = {"lock": "profile:Игра", "unlock": "profile:Игра"}
        settings.power = {"sleep": "profile:Игра", "wake": "profile:Игра"}
        settings.save(path)
        e.paint_color("#123456")
        with patch.object(QInputDialog, "getText", return_value=("Игры", True)):
            e.rename_button.click()
        self.assertTrue(e.dirty)
        self.assertEqual(e.active, "Игры")
        self.assertTrue((self.path / "Игры.json").is_file())
        self.assertFalse((self.path / "Игра.json").exists())
        self.assertNotIn("Игра", load(self.path))
        self.assertEqual(load(self.path)["Игры"], saved["Игра"])
        settings = Settings.load(path, load(self.path))
        self.assertEqual(settings.default, "Игры")
        self.assertEqual(settings.rules["a.exe"], "Игры")
        self.assertEqual(settings.dota.heroes["phoenix"], "Игры")
        self.assertEqual(settings.session, {"lock": "profile:Игры", "unlock": "profile:Игры"})
        self.assertEqual(settings.power, {"sleep": "profile:Игры", "wake": "profile:Игры"})
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            e.delete_button.click()
        self.assertEqual(e.active, "Игры")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            e.delete_button.click()
        settings = Settings.load(path, load(self.path))
        self.assertEqual(settings.default, original)
        self.assertEqual(settings.rules, {"b.exe": original})
        self.assertEqual(settings.dota.heroes, {})
        self.assertEqual(settings.session, {"lock": "off", "unlock": "restore"})
        self.assertEqual(settings.power, {})
        self.assertNotIn("Игры", load(self.path))
        self.assertFalse(e.dirty)
        self.assertFalse(e.past)

    def test_last_profile_and_write_failure(self):
        e = self.editor
        e.store()
        before = load(self.path)
        def fail_settings(path, data):
            if path.name == "automation.json":
                raise OSError("disk full")
            write_json(path, data)

        with patch("andrewsha_light.core.storage.write_json", side_effect=fail_settings), \
                patch.object(QMessageBox, "warning") as warning:
            e.edit_profiles("New name")
        warning.assert_called_once()
        self.assertEqual(load(self.path), before)
        self.assertEqual(e.scenes, before)
        single = Editor(self.path, {e.active: e.scene})
        self.addCleanup(single.deleteLater)
        self.assertFalse(single.delete_button.isEnabled())
        single.delete_profile()
        self.assertEqual(load(self.path), before)

    def test_keyboard_scales_as_one_and_has_english_legends(self):
        self.assertFalse(any("А" <= c <= "я" or c in "ёЁ" for c in "".join(LABELS.values())))
        for w, h in ((865, 216), (940, 1200), (2000, 230), (2400, 900)):
            keys = layout(w, h)
            edges = strips(w, h)
            self.assertAlmostEqual(keys[50].height(), keys[50].width())
            self.assertAlmostEqual(edges["left"].left(), w - edges["right"].right())
            self.assertGreaterEqual(edges["left"].left(), 15.99)
            self.assertAlmostEqual(keys[1].top(), h - keys[116].bottom())
            for rect in keys.values():
                self.assertGreater(rect.left(), edges["left"].right())
                self.assertLess(rect.right(), edges["right"].left())

    def test_mouse_range_and_ctrl(self):
        board = self.editor.board
        rects = layout(board.width(), board.height())
        def click(index, modifiers=Qt.KeyboardModifier.NoModifier):
            QTest.mouseClick(board, Qt.MouseButton.LeftButton, modifiers, rects[index].center().toPoint())

        click(49)  # Q
        click(52, Qt.KeyboardModifier.ShiftModifier)  # R
        self.assertEqual(board.selected, {49, 50, 51, 52})
        click(51, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(board.selected, {49, 50, 51})
        click(50, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(board.selected, {49, 51})
        click(72, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(board.selected, {49, 51, 72})
        self.editor.tabs[1].click()
        self.editor.tabs[0].click()
        self.assertEqual(board.selected, {49, 51, 72})

    def test_resize_during_drag_keeps_cells_and_drops_old_rectangle(self):
        board = self.editor.board
        board.resize(1102, 377)
        board.grab()
        left = Qt.MouseButton.LeftButton
        plain = Qt.KeyboardModifier.NoModifier
        start, end = QPoint(8, 12), QPoint(board.width() + 1, board.height() + 1)
        QTest.mousePress(board, left, plain, start)
        self.assertFalse(board.cells)
        move = QMouseEvent(QEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton, left, plain)
        QApplication.sendEvent(board, move)
        self.assertEqual(len(board.cells), 132)
        self.assertFalse(board.band.isEmpty())
        board.resize(1478, 610)
        board.grab()
        self.assertTrue(board.band.isEmpty())
        QTest.mouseRelease(board, left, plain, end)
        self.assertEqual(board.cells, set(board.cell_rects()))

    def test_strip_drag_from_gutter_survives_lost_mouse_capture(self):
        board = self.editor.board
        board.resize(1102, 377)
        board.grab()
        left = Qt.MouseButton.LeftButton
        plain = Qt.KeyboardModifier.NoModifier
        start = QPoint(board.width() - 8, 4)
        end = board.cell_rects()["right", 8].center().toPoint()
        QTest.mousePress(board, left, plain, start)
        move = QMouseEvent(QEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton, left, plain)
        QApplication.sendEvent(board, move)
        QApplication.sendEvent(board, QEvent(QEvent.Type.UngrabMouse))
        self.assertTrue(board.band.isEmpty())
        QTest.mouseRelease(board, left, plain, start)
        self.assertEqual(board.cells, {("right", i) for i in range(9)})

    def test_strip_led_ranges_and_hid_order(self):
        e = self.editor
        board = e.board
        board.resize(865, 216)
        edges = strips(board.width(), board.height())

        def click(side, index, mods=Qt.KeyboardModifier.NoModifier):
            edge = edges[side]
            pos = edge.center().toPoint()
            pos.setY(round(edge.top() + (index + .5) * edge.height() / 9))
            QTest.mouseClick(board, Qt.MouseButton.LeftButton, mods, pos)

        click("left", 0)
        click("left", 3, Qt.KeyboardModifier.ShiftModifier)
        click("left", 1, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(e.indices(), {0, 2, 3})
        e.paint_color("#123456")
        click("right", 8)
        self.assertEqual(e.indices(), {8})
        self.assertEqual(board.selected_leds, {"right": {8}})
        e.paint_color("#aabbcc")
        row = keyboard_reports(e.scene)[6][14:68]
        self.assertEqual([i for i in range(18) if row[3*i:3*i+3] == b"\x12\x34\x56"], [0, 2, 3])
        self.assertEqual(row[27:], bytes.fromhex("aabbcc" + "66daca" * 8))
        e.undo()
        self.assertEqual(e.scene.colors["right"], ["#66daca"] * 9)
        e.redo()
        e.save_button.click()
        self.assertEqual(load(self.path)[e.active], e.scene)

    def test_strip_double_click_without_extra_buttons(self):
        e = self.editor
        labels = {b.text() for b in e.findChildren(QPushButton)}
        removed = {"Левая полоса", "Правая полоса", "Обе полосы", "Вся клавиатура",
                   "Все клавиши", "Выбрать все устройства"}
        self.assertFalse(removed & labels)
        board = e.board
        for side, color in (("left", "#223344"), ("right", "#445566")):
            pos = strips(board.width(), board.height())[side].center().toPoint()
            QTest.mouseDClick(board, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
            self.assertEqual(e.target, side)
            self.assertIsNone(e.indices())
            e.paint_color(color)
        self.assertEqual(board.sides["left"], ["#223344"] * 9)
        self.assertEqual(board.sides["right"], ["#445566"] * 9)
        self.assertNotIn("#445566", board.colors)
        self.assertNotIn("#223344", board.colors)

    def test_keyboard_mixed_selection_one_edit_and_undo(self):
        e = self.editor
        board = e.board
        rects = board.cell_rects()
        ctrl = Qt.KeyboardModifier.ControlModifier
        left = Qt.MouseButton.LeftButton
        key = rects["keys", 50].center().toPoint()
        led = rects["left", 2].center().toPoint()
        right = rects["right", 5].center().toPoint()
        QTest.mouseClick(board, left, Qt.KeyboardModifier.NoModifier, key)
        e.paint_color("#ff9900")
        QTest.mouseClick(board, left, ctrl, led)
        QTest.mouseClick(board, left, ctrl, right)
        self.assertEqual(e.hex.text(), "")
        QTest.mouseDClick(board, left, ctrl, right)
        self.assertEqual(board.selected, {50})
        self.assertEqual(board.selected_leds, {"left": {2}, "right": set(range(9))})
        QTest.mouseClick(board, left, ctrl, right)
        e.open_page(2)
        e.open_page(0)
        e.paint_color("#ab1234")
        self.assertEqual(e.scene.colors["keys"].count("#ab1234"), 1)
        self.assertEqual(e.scene.colors["left"][2], "#ab1234")
        self.assertEqual(e.scene.colors["left"].count("#ab1234"), 1)
        self.assertEqual(e.scene.colors["right"].count("#ab1234"), 8)
        self.assertNotEqual(e.scene.colors["right"][5], "#ab1234")
        e.undo()
        self.assertEqual(e.scene.colors["keys"][50], "#ff9900")
        for side in ("left", "right"):
            self.assertEqual(e.scene.colors[side], e.scenes[e.active].colors[side])
        self.assertEqual(e.hex.text(), "")
        e.redo()
        self.assertEqual(e.hex.text(), "#ab1234")

    def test_drag_from_strip_and_shift_across_keyboard(self):
        board = self.editor.board
        cells = board.cell_rects()
        start = cells["left", 0].center().toPoint()
        bottom = cells["left", 8].center().toPoint()
        end = cells["right", 8].center().toPoint()
        left = Qt.MouseButton.LeftButton
        plain = Qt.KeyboardModifier.NoModifier
        QTest.mousePress(board, left, plain, bottom)
        QTest.mouseRelease(board, left, plain, start)
        self.assertEqual(board.selected_leds, {"left": set(range(9))})
        self.assertFalse(board.selected)
        QTest.mousePress(board, left, plain, start)
        QTest.mouseRelease(board, left, plain, end)
        self.assertEqual(board.selected, set(LABELS))
        self.assertEqual(board.selected_leds, {"left": set(range(9)), "right": set(range(9))})
        QTest.mouseClick(board, left, plain, cells["keys", 1].center().toPoint())
        QTest.mouseClick(board, left, Qt.KeyboardModifier.ShiftModifier, start)
        self.assertEqual(board.cells, {("keys", 1), ("left", 0)})
        QTest.mouseClick(board, left, Qt.KeyboardModifier.ControlModifier, cells["keys", 1].center().toPoint())
        QTest.mouseClick(board, left, Qt.KeyboardModifier.ControlModifier, start)
        self.editor.paint_color("#999999")
        self.assertFalse(board.cells)
        self.assertFalse(self.editor.dirty)

    def test_device_brightness_and_legacy_profile(self):
        e = self.editor
        old = {"colors": {k: v for k, v in e.scene.colors.items() if k not in ("logo", "rear")}, "brightness": 60}
        self.path.with_suffix(".json").write_text(json.dumps({"version": 1, "scenes": {"old": old}}))
        editor = Editor(self.path, load(self.path, migrate=True))
        self.addCleanup(editor.deleteLater)
        self.assertEqual(editor.slider.value(), 60)
        editor.slider.setValue(0)
        self.assertFalse(any(editor.scene.rgb("keys") + editor.scene.rgb("left")))
        self.assertTrue(any(editor.scene.rgb("argb1")))
        editor.tabs[1].click()
        self.assertEqual(editor.slider.value(), 60)
        editor.slider.setValue(85)
        editor.tabs[2].click()
        self.assertEqual(editor.slider.value(), 60)
        editor.tabs[0].click()
        self.assertEqual(editor.slider.value(), 0)
        editor.store()
        self.assertEqual(load(self.path)["old"].brightness, {"keyboard": 0, "case": 85, "memory": 60, "monitor": 60})

    def test_monitor_mirrored_edits_and_effect_history(self):
        e = self.editor
        e.tabs[3].click()
        self.assertFalse(e.send_monitor.isHidden())
        row = e.zone_buttons["rear"]
        row.resize(960, 92)
        for i, mods in ((22, Qt.KeyboardModifier.NoModifier), (24, Qt.KeyboardModifier.ShiftModifier)):
            QTest.mouseClick(row, Qt.MouseButton.LeftButton, mods, row.pixel_rect(i).center().toPoint())
        self.assertEqual(e.indices(), {22, 23, 24})
        e.monitor_preview.resize(960, 100)
        for i, rect in e.monitor_preview.cells():
            if i == 45:
                QTest.mouseClick(e.monitor_preview, Qt.MouseButton.LeftButton,
                                 Qt.KeyboardModifier.ControlModifier, rect.center().toPoint())
        self.assertEqual(e.indices(), {22, 23, 24})
        self.choose_effect("rainbow")
        e.paint_color("#123456")
        self.assertEqual(e.scene.colors["rear"].count("#123456"), 3)
        self.assertEqual(e.scene.effects["monitor"], "static")
        e.undo()
        self.assertEqual(e.scene.effects["monitor"], "rainbow")
        e.zone_buttons["logo"].click()
        e.paint_color("#aabbcc")
        e.slider.setValue(75)
        e.store()
        scene = load(self.path)[e.active]
        self.assertEqual(scene.effects["monitor"], "rainbow")
        self.assertEqual(scene.colors["logo"], ["#aabbcc"])
        self.assertEqual(scene.brightness["monitor"], 75)
        self.assertEqual(scene.brightness["keyboard"], 100)
        e.tabs[0].click()
        with patch.object(EffectsDialog, "exec", lambda dlg: self.assertNotIn("rainbow", dlg.choices)):
            e.effects_button.click()

    def test_effect_area_tracks_selection_and_saves_per_device(self):
        e = self.editor
        e.board.select([50, 72])
        self.assertFalse(e.dirty)
        self.choose_effect("fire")
        self.assertEqual(e.scene.masks["keyboard"], {"keys": [50, 72]})
        e.board.select([49, 50, 72])
        self.assertEqual(e.scene.masks["keyboard"], {"keys": [49, 50, 72]})
        e.board.select([72])
        e.board.select_strip("right", add=True)
        expected = {"keys": [72], "right": list(range(9))}
        self.assertEqual(e.scene.masks["keyboard"], expected)
        e.paint_color("#abcdef")
        self.assertNotIn("keyboard", e.scene.masks)
        self.assertEqual(e.scene.effects["keyboard"], "static")
        e.undo()
        self.assertEqual(e.scene.masks["keyboard"], expected)
        e.open_page(2)
        e.choose_led("ram71", 3, Qt.KeyboardModifier.NoModifier)
        e.choose_led("ram73", 5, Qt.KeyboardModifier.ControlModifier)
        self.choose_effect("breath")
        e.store()
        self.assertEqual(load(self.path)[e.active].masks,
                         {"keyboard": expected, "memory": {"ram71": [3], "ram73": [5]}})
        e.choose("memory")
        e.show_profile(e.active)
        self.assertEqual(set(e.selected_pixels()), {("ram71", 3), ("ram73", 5)})
        e.choose_led("ram73", 5, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(e.scene.masks["memory"], {"ram71": [3]})
        e.undo()
        e.open_page(0)
        e.select_all.activated.emit()
        self.assertEqual(len(e.scene.effect_cells("keyboard")), 132)
        e.undo()
        self.assertEqual(e.scene.masks["keyboard"], expected)
        self.assertFalse(e.dirty)

    def test_drag_moves_effect_with_one_undo_and_updates_live_preview(self):
        e = self.editor
        e.board.select([50])
        self.choose_effect("gradient")
        sent = []
        e.preview.connect(sent.append)
        steps = len(e.past)
        left, plain = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        keys = e.board.cell_rects()
        start = keys["keys", 72].center().toPoint()
        end = keys["keys", 74].center().toPoint()
        QTest.mousePress(e.board, left, plain, start)
        move = QMouseEvent(QEvent.Type.MouseMove, end, end, Qt.MouseButton.NoButton, left, plain)
        QApplication.sendEvent(e.board, move)
        self.assertEqual(e.scene.masks["keyboard"], {"keys": [72, 73, 74]})
        self.assertEqual(sent[-1], "keyboard")
        QTest.mouseRelease(e.board, left, plain, end)
        self.assertEqual(len(e.past), steps + 1)
        e.undo()
        self.assertEqual(e.scene.masks["keyboard"], {"keys": [50]})
        self.assertEqual(e.board.selected, {50})
        e.redo()
        self.assertEqual(e.scene.masks["keyboard"], {"keys": [72, 73, 74]})
        self.assertEqual(e.board.selected, {72, 73, 74})

    def test_selecting_other_strip_moves_effect_without_selecting_whole_strip_first(self):
        e = self.editor
        for page, device, start, end in ((1, "case", "argb2", "argb1"), (2, "memory", "ram71", "ram73"),
                                         (3, "monitor", "rear", "rear")):
            e.open_page(page)
            e.choose(start)
            self.choose_effect("gradient")
            steps = len(e.past)
            e.choose_led(end, 4, Qt.KeyboardModifier.NoModifier)
            self.assertEqual(len(e.past), steps + 1)
            e.choose_led(end, 6, Qt.KeyboardModifier.ShiftModifier)
            e.choose_led(end, 5, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(e.scene.masks[device], {end: [4, 6]})
        e.choose("logo")
        self.assertEqual(e.scene.masks["monitor"], {"rear": [4, 6]})

    def test_gradient_dialog_stages_changes_and_undo_restores_palette(self):
        e = self.editor
        def edit(dialog):
            dialog.choices["gradient"].click()
            dialog.load_palette(dialog.presets.findText("Лагуна"))
            self.assertFalse(dialog.remove.isEnabled())
            with patch("andrewsha_light.ui.effects_ui.choose_color", return_value=QColor("#123456")):
                dialog.add.click()
            dialog.left.click()
            dialog.duration.setValue(42)
            dialog.edit_hex("1122")
            self.assertFalse(dialog.done_button.isEnabled())
            dialog.edit_hex("123456")
            return dialog.done_button.isEnabled()
        with patch.object(EffectsDialog, "exec", lambda dialog: edit(dialog) and False):
            e.effects_button.click()
        self.assertFalse(e.scene.gradients)
        with patch.object(EffectsDialog, "exec", edit):
            e.effects_button.click()
        gradient = {"colors": ["#006aff", "#123456", "#00ffcf"], "transition_ms": 4200}
        self.assertEqual(e.scene.gradients, {"keyboard": gradient})
        e.undo()
        self.assertFalse(e.scene.gradients)
        self.assertFalse(e.scene.masks)
        self.assertEqual(e.scene.effects["keyboard"], "static")
        e.redo()
        e.store()
        self.assertEqual(load(self.path)[e.active].gradients, {"keyboard": gradient})

    def test_color_wave_angle_preview_cancel_and_reuse_palette(self):
        e = self.editor
        def edit(dialog):
            self.assertEqual(len(dialog.choices), 7)
            dialog.choices["gradient"].click()
            self.assertEqual(set(dialog.modes), {"fade", "wave"})
            self.assertTrue(dialog.direction.isHidden())
            dialog.modes["wave"].click()
            self.assertFalse(dialog.direction.isHidden())
            dialog.arrows[225].click()
            self.assertEqual(dialog.preview.scene.gradients["keyboard"]["angle"], 225)
            dialog.angle.setValue(137)
            self.assertEqual(dialog.degrees.text(), "137°")
            dialog.load_palette(dialog.presets.findText("Лагуна"))
            self.assertEqual(dialog.preview.scene.gradients["keyboard"]["angle"], 137)
            return True

        with patch.object(EffectsDialog, "exec", lambda dlg: edit(dlg) and False):
            e.edit_effects()
        self.assertFalse(e.scene.gradients)
        with patch.object(EffectsDialog, "exec", edit):
            e.edit_effects()
        e.undo()
        self.assertFalse(e.scene.gradients)
        e.redo()
        e.store()
        saved = load(self.path)[e.active].gradients["keyboard"]
        self.assertEqual(saved["mode"], "wave")
        self.assertEqual(saved["angle"], 137)

        def switch_to_fade(dialog):
            self.assertTrue(dialog.wave)
            dialog.modes["fade"].click()
            self.assertFalse(dialog.wave)
            self.assertTrue(dialog.direction.isHidden())
            return True

        with patch.object(EffectsDialog, "exec", switch_to_fade):
            e.edit_effects()
        self.assertEqual(e.scene.gradients["keyboard"]["angle"], 137)
        self.assertEqual(e.scene.gradients["keyboard"]["colors"], saved["colors"])
        self.assertEqual(e.scene.gradients["keyboard"].get("mode", "fade"), "fade")

    def test_effect_area_rejects_logo_or_empty_selection(self):
        e = self.editor
        e.open_page(3)
        e.choose("logo")
        self.assertFalse(e.effects_button.isEnabled())
        self.assertFalse(e.scene.masks)
        e.choose_led("rear", 0, Qt.KeyboardModifier.NoModifier)
        self.choose_effect("rainbow")
        self.assertEqual(e.scene.masks["monitor"], {"rear": [0]})
        self.assertEqual(len(e.past), 1)
        e.choose_led("rear", 0, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(e.effects_button.isEnabled())
        self.assertEqual(e.scene.effects["monitor"], "static")
        e.undo()
        self.assertEqual(e.indices(), {0})
        e.open_page(0)
        e.board.select([])
        self.assertFalse(e.effects_button.isEnabled())

    def test_effects_preview_is_private_and_confirms_color_brightness_and_selection_together(self):
        e = self.editor
        e.board.select([49, 50])
        sent = []
        e.preview.connect(sent.append)

        def edit(dialog):
            dialog.choices["scanner"].click()
            with patch("andrewsha_light.ui.effects_ui.choose_color", return_value=QColor("#ff1133")):
                dialog.color_button.click()
            dialog.brightness.setValue(38)
            preview = dialog.preview.scene
            self.assertEqual(preview.effect_cells("keyboard"), e.board.cells)
            self.assertEqual(preview.colors["keys"].count("#ff1133"), 2)
            self.assertEqual(preview.brightness["keyboard"], 38)
            self.assertEqual(e.scene, e.scenes[e.active])
            self.assertFalse(sent)
            return True

        with patch.object(EffectsDialog, "exec", lambda dlg: edit(dlg) and False):
            e.effects_button.click()
        self.assertFalse(e.past)
        self.assertFalse(sent)
        with patch.object(EffectsDialog, "exec", edit):
            e.effects_button.click()
        self.assertEqual(sent, ["keyboard"])
        self.assertEqual(e.slider.value(), 38)
        self.assertEqual(e.hex.text(), "#ff1133")
        e.undo()
        self.assertEqual(e.scene, e.scenes[e.active])

    def test_saved_full_effect_restores_full_selection_and_follows_next_click(self):
        e = self.editor
        e.scenes[e.active].effects.update(keyboard="breath", case="scanner", memory="fire")
        e.show_profile(e.active)
        self.assertEqual(len(e.board.cells), 132)
        e.board.select([49])
        self.assertEqual(e.scene.masks["keyboard"], {"keys": [49]})
        e.undo()
        self.assertEqual(len(e.board.cells), 132)
        for page, count in ((1, 27), (2, 16)):
            e.open_page(page)
            self.assertEqual(len(e.selected_effect_cells()), count)

    def test_shared_effect_preview_and_paint_undo_on_every_tab(self):
        e = self.editor
        sent = []
        e.preview.connect(sent.append)
        for index, device in enumerate(("keyboard", "case", "memory", "monitor")):
            e.open_page(index)
            self.choose_effect("aurora")
            self.assertEqual(e.scene.effects[device], "aurora")
            sent.clear()
            past = len(e.past)
            e.draw_preview()
            self.assertFalse(sent)
            self.assertEqual(len(e.past), past)
            e.paint_color("#00eeff")
            self.assertEqual(e.scene.effects[device], "static")
            e.undo()
            self.assertEqual(e.scene.effects[device], "aurora")
            self.assertEqual(sent, [device, device])
            self.choose_effect("scanner")
            e.paint_color("#101010")
            self.assertEqual(e.scene.effects[device], "scanner")
        e.store()
        self.assertEqual(set(load(self.path)[e.active].effects.values()), {"scanner"})

    def test_device_tabs_and_scoped_color(self):
        e = self.editor
        e.tabs[1].click()
        self.assertTrue(e.send_key.isHidden())
        self.assertFalse(e.send_case.isHidden())
        e.zone_buttons["argb2"].click()
        e.paint_color("#884422")
        e.tabs[2].click()
        self.assertTrue(e.send_key.isHidden() and e.send_case.isHidden())
        self.assertFalse(e.send_memory.isHidden())
        e.zone_buttons["memory"].click()
        e.paint_color("#880000")
        self.assertEqual(e.scene.colors["ram71"], ["#880000"] * 8)
        self.assertEqual(e.scene.colors["ram71"], e.scene.colors["ram73"])
        e.tabs[1].click()
        self.assertEqual(e.target, "argb2")
        self.assertEqual(e.hex.text(), "#884422")
        self.assertNotIn("#884422", e.scene.colors["argb1"])

    def test_click_jargb_pixels_and_restore_whole_zone(self):
        e = self.editor
        e.tabs[1].click()
        zone = e.zone_buttons["argb1"]
        zone.resize(960, 48)
        def click(i, modifiers=Qt.KeyboardModifier.NoModifier):
            QTest.mouseClick(zone, Qt.MouseButton.LeftButton, modifiers, zone.pixel_rect(i).center().toPoint())
        click(3)
        click(7, Qt.KeyboardModifier.ShiftModifier)
        click(5, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(e.indices(), {3, 4, 6, 7})
        e.paint_color("#ff0077")
        payload = case_reports(e.scene)[1][7:79]
        self.assertEqual([i for i in range(24) if payload[3*i:3*i+3] == b"\xff\x00\x77"], [3, 4, 6, 7])
        zone.click()
        self.assertIsNone(e.indices())
        e.paint_color("#112233")
        self.assertEqual(e.scene.colors["argb1"], ["#112233"] * 24)

    def test_memory_individual_led_and_send(self):
        e = self.editor
        e.tabs[2].click()
        row = e.zone_buttons["ram73"]
        row.resize(960, 48)
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         row.pixel_rect(7).center().toPoint())
        e.paint_color("#6600ff")
        self.assertEqual(e.scene.colors["ram73"][7], "#6600ff")
        self.assertEqual(e.scene.colors["ram73"].count("#6600ff"), 1)
        self.assertNotIn("#6600ff", e.scene.colors["ram71"])
        with patch("andrewsha_light.ui.app.apply_memory") as send:
            e.send_memory.click()
            send.assert_called_once_with(e.scene)

    def test_right_click_removes_only_recent_color(self):
        e = self.editor
        for c in ("#ffffff", "#112233", "#445566"):
            e.paint_color(c)
        e.store()
        QTest.mouseClick(e.chips[1], Qt.MouseButton.RightButton)
        self.assertEqual(e.recent, ["#445566", "#ffffff"])
        self.assertEqual(read_recent(e.history_path), e.recent)
        self.assertFalse(e.dirty)
        self.assertEqual(e.scene.colors["keys"][50], "#445566")
        QTest.mouseClick(e.chips[0], Qt.MouseButton.RightButton)
        QTest.mouseClick(e.chips[0], Qt.MouseButton.RightButton)
        self.assertEqual(read_recent(e.history_path), [])
        self.assertFalse(e.empty_history.isHidden())

    def test_recent_colors_survive_restart_and_reorder(self):
        e = self.editor
        self.assertFalse(e.recent)
        for n in range(RECENT_LIMIT + 1):
            e.paint_color(f"#{n:06X}")
        e.chips[1].click()
        self.assertEqual(e.recent[:2], ["#000009", "#00000a"])
        self.assertEqual(len(e.recent), RECENT_LIMIT)
        self.assertNotIn("#000000", e.recent)
        self.assertEqual(read_recent(e.history_path), e.recent)
        self.assertFalse(self.path.exists())
        e.history_path.write_text('["not a color", null, "#AABBCC", "#aabbcc"]')
        self.assertEqual(read_recent(e.history_path), ["#aabbcc"])

    def test_edit_two_keys_and_save_copy(self):
        e = self.editor
        e.board.select([50, 72])
        e.hex.setText("ff0055")
        QTest.keyClick(e.hex, Qt.Key.Key_Return)
        e.slider.setValue(15)
        e.choose("left")
        e.paint_color("#cc4422")
        e.store(name="Копия")
        saved = load(self.path)
        self.assertEqual(saved["Копия"].colors["keys"].count("#ff0055"), 2)
        self.assertEqual(saved["Копия"].brightness["keyboard"], 15)
        self.assertEqual(saved["Копия"].colors["left"], ["#cc4422"] * 9)
        self.assertNotIn("#ff0055", saved["Основной"].colors["keys"])
        e.switch("black")
        self.assertEqual(e.scene.rgb("keys"), bytes(414))

    @patch("andrewsha_light.ui.app.apply_scene")
    @patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No)
    def test_only_explicit_apply_sends_without_prompt(self, question, send):
        e = self.editor
        e.board.select([50])
        e.paint_color("#ffff00")
        e.switch("black")
        self.assertTrue(e.dirty)
        e.store()
        send.assert_not_called()
        question.reset_mock()
        e.send_key.click()
        send.assert_called_once_with(RAZER, e.scene)
        e.tabs[1].click()
        e.send_case.click()
        send.assert_called_with(MSI, e.scene)
        question.assert_not_called()
