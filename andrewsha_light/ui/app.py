"""Local profile editor. Rendering and saving are independent of HID output."""

import os
from copy import deepcopy
from dataclasses import asdict
from math import cos, sin, tau
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import EDITOR_TITLE
from ..core.automation import DEFAULT_FPS, POWER_DEFAULTS, SESSION_DEFAULTS, Settings
from ..core.effects import animate
from ..core.keymap import LABELS
from ..core.profiles import (
    DEVICE_ZONES,
    GRADIENT_MODES,
    HEX,
    JARGB,
    OWN_COLORS,
    ZONE_SIZES,
    Scene,
    effects_for,
    import_orp,
    profile_names,
    valid_profile_name,
)
from ..core.storage import load_profiles, read_json, save_profiles, write_json
from ..hardware.devices import MSI, RAZER, apply_scene
from ..platforms import MAC, MAC_DEVICES, data_dir, shortcut_text
from .clipboard import copy_pixels, paste_pixels
from .color_dialog import choose_color
from .combo import ComboBox
from .diagnostics import update_tab
from .effects_ui import EffectsDialog, rear_color
from .keyboard import Keyboard

if not MAC:
    from ..hardware.memory import apply_memory
    from ..hardware.monitor import Monitor


RECENT_LIMIT = 10
HISTORY_LIMIT = 100
PAGES = ("Клавиатура", "Корпус и вентиляторы", "Оперативная память", "Монитор")
PAGE_DEVICES = ("keyboard", "case", "memory", "monitor")
BRIGHTNESS_LABELS = ("Яркость клавиатуры", "Яркость корпуса и вентиляторов", "Яркость памяти",
                     "Яркость монитора")
SIDES = ("left", "right")
TITLES = {
    "left": "Левая полоса", "right": "Правая полоса", "jaf": "JAF", "argb1": "JARGB 1",
    "argb2": "JARGB 2", "argb3": "JARGB 3", "ram71": "Планка 1", "ram73": "Планка 2",
    "case": "Все разъёмы", "memory": "Обе планки",
    "monitor": "Весь монитор", "logo": "Логотип", "rear": "Задние полосы",
}


def scope_details(mask):
    lines = []
    for zone, indices in mask.items():
        if zone == "keys":
            lines.append("Клавиши: " + ", ".join(LABELS[i] for i in indices))
            continue
        ranges = []
        start = end = indices[0] + 1
        for i in indices[1:]:
            if i != end:
                ranges.append(str(start) if start == end else f"{start}–{end}")
                start = i + 1
            end = i + 1
        ranges.append(str(start) if start == end else f"{start}–{end}")
        lines.append(f"{TITLES[zone]}: " + ", ".join(ranges))
    return "\n".join(lines)


STYLE = """
QWidget {background:#10151d;color:#ebf1fa;font: 14px 'Segoe UI'}
QLineEdit, QPlainTextEdit, QSpinBox {selection-background-color:#79e9d0; selection-color:#0f2325}
QLineEdit:focus, QSpinBox:focus {border-color:#79e9d0}
QInputDialog QLineEdit {min-width:300px}
QToolTip {background:#1d2734; color:#ebf1fa; padding:5px; border:1px solid #465d73}
QLabel#brand {font: 700 24px 'Segoe UI'}
QLabel#heading {font: 600 17px 'Segoe UI'}
QLabel#muted {color:#a5b2c6; font-size:13px}
QLabel#tag {color:#7ce9cf; font: 600 12px 'Segoe UI'}
QPushButton, QLineEdit, QComboBox {background:#1d2734; border:1px solid #344251;
    padding:7px 12px; border-radius:7px}
QPushButton:hover, QComboBox:hover {background:#304052}
ComboBox::drop-down {width:30px; border:none; background:transparent}
ComboBox:focus, ComboBox:on {border-color:#79e9d0}
ComboBox:disabled {color:#8298a9}
ComboBox QLineEdit {background:transparent; border:none; padding:0}
ComboBox QAbstractItemView {background:#1d2734; border:1px solid #344251;
    selection-background-color:#214043; selection-color:#86f1d8; outline:none}
QPushButton:pressed {border-color:#68e6ca}
QPushButton:disabled {color:#637286}
QPushButton#icon {padding:0}
QPushButton#delete:hover {background:#47282f;border-color:#b95a65}
QPushButton#tab {background:#171f2b;border:1px solid #273341;padding:10px;color:#aebdd2;font-weight:600}
QPushButton#tab:hover {background:#213043}
QPushButton#tab:checked {background:#193638;border-color:#407c74;color:#86f1d8}
QPushButton#zone {text-align:left;padding:8px 16px;font-weight:600}
QPushButton:checked {background:#193638;color:#8defd8;border-color:#68e6ca}
QPushButton#primary {background:#79e9d0;color:#0f2325;font-weight:600;border-color:#79e9d0}
QPushButton#primary:hover {background:#a0f6e4}
QPushButton#primary:disabled {background:#202a38;color:#94a3b7;border-color:#344251}
QSlider::groove:horizontal {height:5px;background:#334051;border-radius:2px}
QSlider::sub-page:horizontal {background:#73e7cd;border-radius:2px}
QSlider::handle:horizontal {width:14px;margin:-5px 0;background:#e6fffa;border-radius:7px}
"""


def initial_scenes(folder):
    scenes = {}
    warnings = []
    for name in ("main", "black"):
        path = folder / f"{name}.orp"
        if path.exists():
            try:
                scenes[name] = import_orp(path)
            except (OSError, ValueError) as e:
                warnings.append(f"{name}: {e}")
    if "main" not in scenes:
        scenes = {"Основной": Scene.solid("#66daca"), **scenes}
    scenes.setdefault("Ночной", Scene.solid("#321708"))
    scenes.setdefault("black", Scene.solid("#000000"))
    return scenes, "; ".join(warnings)


def label(text, role="muted"):
    widget = QLabel(shortcut_text(text))
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(role)
    return widget


class StatusLabel(QLabel):
    COLORS = {"info": "#a5b2c6", "ok": "#7ce9cf", "warning": "#e8bb6c", "error": "#ff929e"}

    def __init__(self, text=""):
        super().__init__()
        self.revision = 0
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text, tone="info"):
        self.revision += 1
        self.tone = tone
        self.setStyleSheet(f"font-size:13px;color:{self.COLORS[tone]}")
        self.setToolTip(text if len(text) > 80 else "")
        super().setText(text)


def button(text, callback, role=""):
    widget = QPushButton(text)
    widget.setObjectName(role)
    widget.clicked.connect(callback)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def read_recent(path):
    try:
        values = read_json(path)
    except (OSError, ValueError):
        return []
    if not isinstance(values, list):
        return []
    colors = (v.lower() for v in values if isinstance(v, str) and HEX.fullmatch(v))
    return list(dict.fromkeys(colors))[:RECENT_LIMIT]


class IconButton(QPushButton):
    """Draw vector symbols on a shared grid, independent of font baselines."""

    def __init__(self, symbol, title, callback):
        super().__init__()
        self.setObjectName("delete" if symbol == "delete" else "icon")
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setFixedSize(36, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(callback)
        self.symbol = symbol
        path = self.path = QPainterPath()

        def line(x, y, *points):
            path.moveTo(x, y)
            for px, py in points:
                path.lineTo(px, py)

        if symbol in ("undo", "redo"):
            line(7, 2, (2, 7), (7, 12))
            line(2, 7, (12, 7))
            path.cubicTo(20, 7, 20, 18, 12, 18)
            path.lineTo(6, 18)
        elif symbol == "save":
            line(2, 2, (14, 2), (18, 6), (18, 18), (2, 18), (2, 2))
            line(6, 2, (6, 7), (13, 7), (13, 2))
            line(6, 18, (6, 12), (14, 12), (14, 18))
        elif symbol == "rename":
            line(2, 18, (3, 13), (14, 2), (18, 6), (7, 17), (2, 18))
            line(11, 5, (15, 9))
        elif symbol == "duplicate":
            path.addRoundedRect(QRectF(7, 7, 11, 11), 2, 2)
            line(4, 13, (2, 13), (2, 2), (13, 2), (13, 4))
        elif symbol == "delete":
            line(2, 5, (18, 5))
            line(7, 5, (7, 2), (13, 2), (13, 5))
            line(4, 5, (5, 18), (15, 18), (16, 5))
            for x in (8, 12):
                line(x, 9, (x, 14))
        elif symbol == "settings":
            for i in range(32):
                angle = (i - .5) * tau / 32
                r = 9 if i % 4 < 2 else 7
                point = (10 + r * cos(angle), 10 + r * sin(angle))
                if i:
                    path.lineTo(*point)
                else:
                    path.moveTo(*point)
            path.closeSubpath()
            path.addEllipse(7, 7, 6, 6)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = {"save": "#79e9d0", "delete": "#ff929e"}.get(self.symbol, "#ebf1fa")
        pen = QPen(QColor(color if self.isEnabled() else "#637286"), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.translate(self.width() / 2, self.height() / 2)
        if self.symbol == "redo":
            painter.scale(-1, 1)
        painter.translate(-10, -10)
        painter.drawPath(self.path)
        painter.end()


class HexEdit(QLineEdit):
    """Use native text history while typing; after Enter undo the color change."""

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Undo) and not self.isUndoAvailable():
            self.window().undo()
        elif event.matches(QKeySequence.StandardKey.Redo) and not self.isRedoAvailable():
            self.window().redo()
        else:
            super().keyPressEvent(event)


class RecentColor(QPushButton):
    removed = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.removed.emit()
            return
        super().mousePressEvent(event)


class ZoneRow(QPushButton):
    """One selectable physical channel with a preview of its saved LED colors."""

    pixel_clicked = Signal(int, object)
    page_size = 24

    def __init__(self, zone):
        super().__init__(TITLES[zone])
        self.zone = zone
        self.setObjectName("zone")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(44)
        self.pixels = []
        self.selected = set()
        self.offset = 0
        self.prev = button("‹", lambda: self.turn(-1))
        self.next = button("›", lambda: self.turn(1))
        for arrow, hint in ((self.prev, "Предыдущие светодиоды"), (self.next, "Следующие светодиоды")):
            arrow.setParent(self)
            arrow.setFixedSize(36, 32)
            arrow.setStyleSheet("padding:0;font-size:20px")
            arrow.setToolTip(hint)
            arrow.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.prev.move(self.width() - 100, (self.height() - 32) // 2)
        self.next.move(self.width() - 56, (self.height() - 32) // 2)

    def turn(self, delta):
        self.offset = max(0, min(self.offset // self.page_size + delta,
                                 (len(self.pixels) - 1) // self.page_size)) * self.page_size
        self.prev.setVisible(len(self.pixels) > self.page_size)
        self.next.setVisible(len(self.pixels) > self.page_size)
        self.prev.setEnabled(self.offset > 0)
        self.next.setEnabled(self.offset + self.page_size < len(self.pixels))
        self.update()

    def visible_indices(self):
        return range(self.offset, min(len(self.pixels), self.offset + self.page_size))

    def pixel_rect(self, i):
        pitch = (self.width() - 345) / min(self.page_size, len(self.pixels))
        return QRectF(225 + pitch * (i - self.offset), self.height() / 2 - 13, pitch - 4, 26)

    def mousePressEvent(self, event):
        toggle = (event.modifiers() & Qt.KeyboardModifier.AltModifier or
                  self.zone != "logo" and event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if event.button() == Qt.MouseButton.LeftButton and (len(self.pixels) > 1 or toggle):
            pos = event.position()
            for i in self.visible_indices():
                rect = self.pixel_rect(i)
                if rect.adjusted(-2, -4, 2, 4).contains(pos):
                    self.pixel_clicked.emit(i, event.modifiers())
                    return
        super().mousePressEvent(event)

    def paint_labels(self, p):
        p.setPen(QColor("#a8b6c9"))
        p.drawText(135, 0, 80, self.height(), Qt.AlignmentFlag.AlignCenter, f"{len(self.pixels)} LED")
        if len(self.pixels) <= self.page_size:
            p.drawText(self.width() - 110, 0, 100, self.height(), Qt.AlignmentFlag.AlignCenter,
                       self.pixels[0].upper() if len(set(self.pixels)) == 1 else "Разные")
        else:
            font = p.font()
            font.setPixelSize(min(13, int(self.pixel_rect(self.offset).width() / 1.9)))
            p.setFont(font)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.pixels:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint_labels(p)
        for i in self.visible_indices():
            color = self.pixels[i]
            rect = self.pixel_rect(i)
            fill = QColor(color)
            p.setBrush(fill)
            p.setPen(QColor("#516077"))
            p.drawRoundedRect(rect, 4, 4)
            if len(self.pixels) > 1:
                luma = 0.299 * fill.red() + 0.587 * fill.green() + 0.114 * fill.blue()
                p.setPen(QColor("#10151d" if luma > 145 else "#ffffff"))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(i + 1))
            if i in self.selected:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#82ffe3"))
                p.drawRoundedRect(QRectF(rect.left(), rect.bottom() + 3, rect.width(), 3), 1, 1)
        p.end()


class RearRow(ZoneRow):
    """Show the whole shared drawing at once, including the 23/24 boundary."""

    page_size = ZONE_SIZES["rear"]

    def __init__(self):
        super().__init__("rear")
        self.setMinimumHeight(92)

    def pixel_rect(self, i):
        pitch = (self.width() - 218) / 23
        y = self.height() / 2 + (8 if i < 23 else -34)
        return QRectF(202 + pitch * (i % 23), y, pitch - 4, 26)

    def paint_labels(self, p):
        p.setPen(QColor("#a8b6c9"))
        for i, title in ((23, "Верх"), (0, "Низ")):
            p.drawText(QRectF(123, self.pixel_rect(i).top(), 70, 26), Qt.AlignmentFlag.AlignCenter, title)


class MonitorPreview(QWidget):
    """Two views of the same rear pixels, with a separate central logo."""

    pixel_clicked = Signal(int, object)
    logo_clicked = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(70)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scene = None

    def display(self, scene, selected, logo_selected):
        self.scene = scene
        self.selected = selected
        self.logo_selected = logo_selected
        self.update()

    def cells(self):
        center = self.width() / 2
        step = (center - 98) / 46
        for i in range(46):
            x = 80 + step * i
            y = self.height() / 2 + (22.5 - i) * min(1.3, (self.height() - 38) / 46)
            for left in (center + x, center - x - step):
                yield i, QRectF(left, y - 10, step - 1, 20)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if abs(event.position().x() - self.width() / 2) < 75:
            self.logo_clicked.emit(event.modifiers())
            return
        for i, rect in self.cells():
            if rect.adjusted(-0.5, -6, 0.5, 6).contains(event.position()):
                self.pixel_clicked.emit(i, event.modifiers())
                return

    def paintEvent(self, event):
        if self.scene is None:
            return
        scene = self.scene
        t = perf_counter()
        data = scene.rgb("rear")
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor("#314155"))
        p.setBrush(QColor("#161f2c"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        for i, rect in self.cells():
            p.setPen(QColor("#82ffe3") if i in self.selected else Qt.PenStyle.NoPen)
            p.setBrush(rear_color(scene, data, i, t))
            p.drawRoundedRect(rect, 2, 2)
        logo = QRectF(self.width() / 2 - 62, self.height() / 2 - 22, 124, 44)
        p.setPen(QColor("#82ffe3" if self.logo_selected else "#39495c"))
        p.setBrush(QColor("#080b10"))
        p.drawRoundedRect(logo, 7, 7)
        font = p.font()
        font.setBold(True)
        font.setPixelSize(19)
        p.setFont(font)
        p.setPen(QColor(*scene.rgb("logo")))
        p.drawText(logo, Qt.AlignmentFlag.AlignCenter, "AORUS")
        p.end()


class Editor(QWidget):
    saved = Signal(str)
    configure = Signal()
    preview = Signal(str)
    geometry_changed = Signal()

    def __init__(self, path: Path, scenes: dict[str, Scene]):
        super().__init__()
        self.path = path
        self.scenes = scenes
        self.active = next(iter(scenes))
        self.scene = deepcopy(scenes[self.active])
        self.animation_timer = QTimer(self)
        self.animation_timer.timeout.connect(self.draw_preview)
        self.connection_timer = QTimer(self)
        self.connection_timer.timeout.connect(self.check_connections)
        self.controller = None
        self.hide_on_close = False
        self.dirty = False
        self.past = []
        self.future = []
        self.drag_start = None
        self.selection_start = None
        self.target = "keys"
        self.page_targets = ["keys", "argb1", "ram71", "rear"]
        self.led_selection = {}
        self.led_anchor = {}
        self.zone_buttons = {}
        self.lengths = {z: ZONE_SIZES[z] for z in JARGB}
        self.history_path = path.with_name("recent-colors.json")
        self.recent = read_recent(self.history_path)
        self.setWindowTitle(EDITOR_TITLE)
        self.setStyleSheet(STYLE.replace("Segoe UI", "Helvetica Neue") if MAC else STYLE)
        area = self.screen().availableGeometry()
        self.resize(min(1150, area.width() - 20), min(750, area.height() - 44))
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 12, 24, 12)
        root.setSpacing(8)

        def row(parent=root):
            box = QHBoxLayout()
            box.setSpacing(8)
            parent.addLayout(box)
            return box

        top = row()
        top.addWidget(label("andrewsha-light", "brand"))
        top.addStretch()
        self.undo_button = IconButton("undo", shortcut_text("Отменить (Ctrl+Z)"), self.undo)
        self.redo_button = IconButton("redo", shortcut_text("Повторить (Ctrl+Y или Ctrl+Shift+Z)"), self.redo)
        top.addWidget(self.undo_button)
        top.addWidget(self.redo_button)
        for key, slot in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                          ("Ctrl+Shift+Z", self.redo), ("Ctrl+S", self.store),
                          ("Ctrl+C", self.copy_selection), ("Ctrl+V", self.paste_selection)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(slot)
        self.automation = IconButton("settings", "Настройки", lambda: self.configure.emit())
        top.addWidget(self.automation)
        top.addWidget(label("Профиль"))
        self.profiles = ComboBox(flexible=True, profiles=True)
        self.profiles.setAccessibleName("Профиль подсветки")
        self.profiles.addItems(profile_names(scenes))
        self.profiles.setCurrentText(self.active)
        self.profiles.setAccessibleDescription("Выбор применяет профиль и делает его основным.")
        self.profiles.setMinimumWidth(185)
        self.profiles.setMaximumWidth(320)
        self.profiles.textActivated.connect(self.switch)
        top.addWidget(self.profiles)
        self.save_button = IconButton("save", shortcut_text("Сохранить профиль (Ctrl+S)"), self.store)
        self.rename_button = IconButton("rename", "Переименовать профиль", self.rename_profile)
        self.clone_button = IconButton("duplicate", "Дублировать профиль", self.clone)
        self.delete_button = IconButton("delete", "Удалить профиль", self.delete_profile)
        for widget in (self.save_button, self.rename_button, self.clone_button, self.delete_button):
            top.addWidget(widget)

        root.addSpacing(4)
        navigation = row()
        self.tabs = []
        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)
        layouts = []
        for index, title in enumerate(PAGES):
            tab = button(title, lambda checked=False, i=index: self.open_page(i), "tab")
            tab.setCheckable(True)
            self.tabs.append(tab)
            navigation.addWidget(tab, 1)
            if MAC and PAGE_DEVICES[index] not in MAC_DEVICES:
                tab.hide()
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(9)
            layouts.append(box)
            self.pages.addWidget(page)

        keys = layouts[0]
        tools = row(keys)
        tools.addWidget(label("Razer BlackWidow V4", "heading"))
        tools.addStretch()
        tools.addWidget(label("Ctrl — добавить или убрать   ·   Shift — диапазон   ·   Ctrl+A — всё   ·   Двойной клик — вся полоса"))
        self.board = Keyboard()
        self.board.sampled.connect(self.sample_color)
        self.board.selection_changed.connect(self.select_keys)
        self.board.selection_finished.connect(self.finish_selection)
        self.select_all = QShortcut(QKeySequence("Ctrl+A"), self)
        self.select_all.activated.connect(
            lambda: self.board.select_all() if self.pages.currentIndex() == 0
            else self.choose(PAGE_DEVICES[self.pages.currentIndex()])
        )
        keys.addWidget(self.board, 1)

        for box, group, heading, info in (
            (layouts[1], "case", "MSI MAG X870 TOMAHAWK WIFI",
             "Номер — один светодиод, название разъёма — вся лента. "
             "Shift — диапазон, Ctrl — добавить или убрать."),
            (layouts[2], "memory", "G.Skill DDR5  ·  2 × 48 ГБ",
             "Нажми на название планки или выбери отдельные светодиоды. "
             "Shift — диапазон, Ctrl — добавить или убрать."),
            (layouts[3], "monitor", "AORUS FI32Q",
             "Обе полосы повторяют один рисунок. Нажми на номер или полосу. "
             "Shift — диапазон, Ctrl — добавить или убрать."),
        ):
            header = row(box)
            header.addWidget(label(heading, "heading"))
            header.addStretch()
            select_group = button(TITLES[group], lambda checked=False, g=group: self.choose(g))
            select_group.setCheckable(True)
            self.zone_buttons[group] = select_group
            header.addWidget(select_group)
            hint = label(info)
            hint.setWordWrap(True)
            box.addWidget(hint)
            if group == "monitor":
                self.monitor_preview = MonitorPreview()
                self.monitor_preview.logo_clicked.connect(
                    lambda mods: self.sample_color("logo", 0) if mods & Qt.KeyboardModifier.AltModifier
                    else self.choose("logo"))
                self.monitor_preview.pixel_clicked.connect(lambda i, mods: self.choose_led("rear", i, mods))
                box.addWidget(self.monitor_preview, 1)
            else:
                box.addStretch()
            for zone in DEVICE_ZONES[group]:
                widget = RearRow() if zone == "rear" else ZoneRow(zone)
                widget.clicked.connect(lambda checked=False, z=zone: self.choose(z))
                widget.pixel_clicked.connect(lambda i, mods, z=zone: self.choose_led(z, i, mods))
                self.zone_buttons[zone] = widget
                box.addWidget(widget)
            if group == "monitor":
                self.monitor_note = label("")
                box.addWidget(self.monitor_note)
            else:
                box.addStretch()

        paint = row()
        self.selection = label("", "tag")
        paint.addWidget(self.selection)
        paint.addStretch()
        self.swatch = button("", self.pick_color)
        self.swatch.setAccessibleName("Открыть палитру")
        self.swatch.setToolTip("Открыть палитру")
        self.swatch.setFixedSize(30, 30)
        paint.addWidget(self.swatch)
        self.hex = HexEdit()
        self.hex.setAccessibleName("Цвет выделения в HEX")
        self.hex.setPlaceholderText("HEX")
        self.hex.setToolTip("Введи #RRGGBB и нажми Enter")
        self.hex.setMaxLength(7)
        self.hex.setFixedWidth(100)
        self.hex.returnPressed.connect(self.use_hex)
        self.hex.textChanged.connect(self.update_swatch)
        paint.addWidget(self.hex)
        paint.addWidget(button("Выбрать цвет…", self.pick_color))

        history = row()
        history.addWidget(label("Последние цвета"))
        history.addSpacing(8)
        self.empty_history = label("Здесь появятся выбранные цвета")
        self.empty_history.setMinimumHeight(27)
        history.addWidget(self.empty_history)
        self.chips = []
        for i in range(RECENT_LIMIT):
            chip = RecentColor()
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda checked=False, index=i: self.paint_color(self.recent[index]))
            chip.removed.connect(lambda index=i: self.remove_color(index))
            chip.setFixedSize(27, 27)
            self.chips.append(chip)
            history.addWidget(chip)
        history.addStretch()
        history.addWidget(label(("Option" if MAC else "Alt") + "+клик — пипетка   ·   Ctrl+C / Ctrl+V — цвет и эффект"))
        self.update_history()

        dim = row()
        self.brightness_label = label("")
        dim.addWidget(self.brightness_label)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.sliderPressed.connect(self.begin_drag)
        self.slider.sliderReleased.connect(self.end_drag)
        self.slider.valueChanged.connect(self.brightness)
        dim.addWidget(self.slider, 1)
        self.percent = label("")
        self.percent.setFixedWidth(42)
        dim.addWidget(self.percent)
        dim.addSpacing(12)
        self.effect_name = label("", "tag")
        dim.addWidget(self.effect_name)
        self.effects_button = button("Эффекты", self.edit_effects)
        dim.addWidget(self.effects_button)

        bottom = row()
        self.status = StatusLabel("Выбор профиля меняет подсветку всех устройств.")
        bottom.addWidget(self.status, 1)
        self.send_key = button("Применить на клавиатуре", lambda: self.send(RAZER), "primary")
        self.send_case = button("Применить на корпусе", lambda: self.send(MSI), "primary")
        self.send_memory = button("Применить на ОЗУ", self.send_ram, "primary")
        self.send_monitor = button("Применить на мониторе", self.apply_monitor, "primary")
        self.send_buttons = dict(zip(PAGE_DEVICES, (self.send_key, self.send_case, self.send_memory, self.send_monitor),
                                     strict=True))
        for item in self.send_buttons.values():
            bottom.addWidget(item)
        self.restore_scope_selection()
        self.open_page(0)

    def update_output_controls(self, settings):
        for device, item in self.send_buttons.items():
            reason = ""
            if not settings.enabled:
                reason = "Включи подсветку в настройках, раздел «События»."
            elif not settings.output.devices[device]:
                reason = "Включи управление в настройках, раздел «Устройства»."
            item.setEnabled(not reason)
            item.setToolTip(reason or "Применить только к этому устройству без сохранения профиля.")
            item.setAccessibleDescription(item.toolTip())

    def open_page(self, index):
        if MAC and PAGE_DEVICES[index] not in MAC_DEVICES:
            return
        self.pages.setCurrentIndex(index)
        for i, tab in enumerate(self.tabs):
            tab.setChecked(i == index)
        self.send_key.setVisible(index == 0)
        self.send_case.setVisible(index == 1)
        self.send_memory.setVisible(index == 2)
        self.send_monitor.setVisible(index == 3)
        self.target = self.page_targets[index]
        self.display_color()
        self.refresh()

    def update_swatch(self):
        value = self.hex.text()
        color = value if HEX.fullmatch(value) else "transparent"
        self.swatch.setStyleSheet(f"background:{color};border:1px solid #64768a;border-radius:7px")

    def update_history(self):
        self.empty_history.setVisible(not self.recent)
        for i, chip in enumerate(self.chips):
            chip.setVisible(i < len(self.recent))
            if i < len(self.recent):
                color = self.recent[i]
                chip.setToolTip(f"{color.upper()} · ПКМ — удалить из истории")
                chip.setStyleSheet(f"background:{color};border:1px solid #768398;border-radius:7px")

    def remember(self, color):
        color = color.lower()
        self.recent = [color] + [c for c in self.recent if c != color][:RECENT_LIMIT - 1]
        self.save_history()

    def remove_color(self, index):
        self.recent.pop(index)
        self.save_history()

    def save_history(self):
        self.update_history()
        try:
            write_json(self.history_path, self.recent)
        except OSError:
            self.status.setText("Не удалось сохранить историю цветов на диск.", "error")

    def targets(self):
        if self.target in self.led_selection:
            return tuple(z for z in DEVICE_ZONES[PAGE_DEVICES[self.pages.currentIndex()]]
                         if self.led_selection.get(z))
        return DEVICE_ZONES.get(self.target, (self.target,))

    def set_lengths(self, lengths):
        if self.lengths == lengths:
            return
        self.lengths = lengths.copy()
        for zone in DEVICE_ZONES["case"]:
            self.led_selection.pop(zone, None)
            self.led_anchor.pop(zone, None)
            self.zone_buttons[zone].offset = 0
        self.restore_scope_selection("case")
        self.target = self.page_targets[self.pages.currentIndex()]
        self.display_color()
        self.refresh()

    def selected_pixels(self):
        if self.pages.currentIndex() == 0:
            yield from self.board.cells
            return
        for zone in self.targets():
            count = self.lengths.get(zone, len(self.scene.colors[zone]))
            for i in self.led_selection.get(zone, range(count)):
                yield zone, i

    def selected_effect_cells(self):
        return {(zone, i) for zone, i in self.selected_pixels() if zone != "logo"}

    def display_color(self):
        self.scene.extend_strips(self.lengths)
        values = {self.scene.colors[zone][i] for zone, i in self.selected_pixels()}
        self.hex.setText(next(iter(values)) if len(values) == 1 else "")
        self.update_swatch()

    def showEvent(self, event):
        super().showEvent(event)
        self.update_animation()
        if self.controller:
            self.connection_timer.start(2000)
            QTimer.singleShot(0, self, self.check_connections)

    def check_connections(self):
        if self.isVisible() and self.controller and not QApplication.activeModalWidget():
            self.controller.check_connections()

    def show_connections(self, status):
        for tab, key in zip(self.tabs, PAGE_DEVICES, strict=True):
            if not MAC or key in MAC_DEVICES:
                update_tab(tab, status, key)

    def hideEvent(self, event):
        self.animation_timer.stop()
        self.connection_timer.stop()
        super().hideEvent(event)

    def update_animation(self):
        device = PAGE_DEVICES[self.pages.currentIndex()]
        if self.isVisible() and self.scene.brightness[device] and self.scene.effects[device] != "static":
            fps = self.controller.settings.output.fps if self.controller else DEFAULT_FPS
            self.animation_timer.start(round(1000 / fps[device]))
        else:
            self.animation_timer.stop()

    def draw_preview(self):
        """Only repaint pixels. A timer tick must not touch selection, history or hardware."""
        device = PAGE_DEVICES[self.pages.currentIndex()]
        scene = self.scene.for_output(self.lengths) if device == "case" else self.scene
        frame = animate(scene, device, perf_counter())
        if device == "monitor":
            self.monitor_preview.display(frame, self.zone_buttons["rear"].selected, "logo" in self.targets())
            # The numbered cells always show the underlying drawing.
            frame = scene

        def colors(zone):
            pixels = frame.rgb(zone)
            return ["#" + pixels[i:i + 3].hex() for i in range(0, len(pixels), 3)]

        if device == "keyboard":
            self.board.colors = colors("keys")
            self.board.sides = {side: colors(side) for side in SIDES}
            self.board.update()
        else:
            for zone in DEVICE_ZONES[device]:
                widget = self.zone_buttons[zone]
                widget.pixels = colors(zone)
                widget.update()

    def refresh(self):
        self.undo_button.setEnabled(bool(self.past))
        self.redo_button.setEnabled(bool(self.future))
        self.delete_button.setEnabled(len(self.scenes) > 1)
        device = PAGE_DEVICES[self.pages.currentIndex()]
        level = self.scene.brightness[device]
        effect = self.scene.effects[device]
        title = effects_for(device)[effect]
        if effect == "gradient":
            settings = self.scene.gradients.get(device, {})
            mode = settings.get("mode", "fade")
            angle = f" · {settings.get('angle', 0)}°" if mode == "wave" else ""
            title += f" · {GRADIENT_MODES[mode]}{angle}"
        self.effect_name.setText(title)
        self.brightness_label.setText(BRIGHTNESS_LABELS[self.pages.currentIndex()])
        self.slider.setAccessibleName(self.brightness_label.text())
        mask = self.scene.masks.get(device)
        self.effect_name.setToolTip(scope_details(mask) if mask and effect != "static" else "")
        available = bool(self.selected_effect_cells())
        self.effects_button.setEnabled(available)
        self.effects_button.setToolTip(shortcut_text(
            "Предпросмотр и настройки эффекта для выделенных LED" if available else
            "Выбери LED на задних полосах. Логотип всегда статичен." if device == "monitor" else
            "Выдели клавиши или LED. Ctrl+A — выбрать всё."))
        self.slider.blockSignals(True)
        self.slider.setValue(level)
        self.slider.blockSignals(False)
        self.percent.setText(f"{level}%")

        for zone, widget in self.zone_buttons.items():
            selected = self.target == zone
            if isinstance(widget, ZoneRow):
                selected = zone in self.targets()
                widget.selected = self.led_selection.get(zone, set()) if selected else set()
            widget.setChecked(selected)
        self.draw_preview()
        self.update_animation()
        if device != "keyboard":
            for zone in DEVICE_ZONES[device]:
                self.zone_buttons[zone].turn(0)
        if device == "monitor":
            self.monitor_note.setText("Эффект действует на выделенные позиции обеих полос. Логотип всегда статичен.")
        if device == "keyboard":
            keys = len(self.board.selected)
            parts = [f"Выбрано клавиш: {keys}"] if keys else []
            sides = self.board.selected_leds
            for side in SIDES:
                if side in sides:
                    leds = sides[side]
                    count = f"LED №{next(iter(leds)) + 1}" if len(leds) == 1 else str(len(leds))
                    parts.append(f"{TITLES[side]}: {count}")
            self.selection.setText("  ·  ".join(parts) or "Нет выделения")
        elif not self.targets():
            self.selection.setText("Нет выделения")
        elif self.target in self.led_selection and len(self.targets()) > 1:
            self.selection.setText(f"Зон: {len(self.targets())}  ·  LED: {len(list(self.selected_pixels()))}")
        elif self.target in self.led_selection:
            leds = self.led_selection[self.target]
            title = f"LED №{next(iter(leds)) + 1}" if len(leds) == 1 else f"{len(leds)} LED"
            self.selection.setText(f"{TITLES[self.target]} · {title}")
        else:
            self.selection.setText(TITLES[self.target])
        self.setWindowTitle(f"{EDITOR_TITLE}  ·  {self.active}" + (" *" if self.dirty else ""))

    def select_keys(self):
        if self.pages.currentIndex() != 0:
            return
        sides = self.board.selected_leds
        self.target = next(iter(sides)) if len(sides) == 1 and not self.board.selected else "keys"
        self.page_targets[0] = self.target
        self.selection_changed()

    def restore_scope_selection(self, only=None):
        """Reflect a restored area without issuing an edit or live hardware update."""
        for device, effect in self.scene.effects.items():
            if (only and device != only) or (effect == "static" and device not in self.scene.masks):
                continue
            page = PAGE_DEVICES.index(device)
            mask = self.scene.masks.get(device)
            if device == "keyboard":
                self.board.anchor = None
                self.board.cells = self.scene.effect_cells(device)
                self.page_targets[page] = next(iter(mask)) if mask and len(mask) == 1 else "keys"
                continue
            for zone in DEVICE_ZONES[device]:
                self.led_anchor.pop(zone, None)
                self.led_selection.pop(zone, None)
            if not mask:
                self.page_targets[page] = "rear" if device == "monitor" else device
                continue
            for zone, indices in mask.items():
                self.led_selection[zone] = {i for i in indices if i < self.lengths.get(zone, len(self.scene.colors[zone]))}
            self.page_targets[page] = next((z for z in mask if self.led_selection[z]), next(iter(mask)))

    def selection_changed(self):
        self.display_color()
        device = PAGE_DEVICES[self.pages.currentIndex()]
        if self.scene.effects[device] == "static" or self.target == "logo":
            self.refresh()
            return
        dragging = device == "keyboard" and self.board.origin is not None
        if dragging and self.selection_start is None:
            self.selection_start = deepcopy(self.scene)
        before = self.selection_start or deepcopy(self.scene)
        cells = self.selected_effect_cells()
        if cells:
            self.scene.set_effect_cells(device, cells)
        elif not dragging:
            self.scene.effects[device] = "static"
            self.scene.masks.pop(device, None)
        if dragging:
            self.refresh()
            self.preview.emit(device)
        elif before != self.scene:
            self.changed(before)
        else:
            self.refresh()

    def finish_selection(self):
        before, self.selection_start = self.selection_start, None
        if before is not None:
            if not self.board.cells:
                self.scene.effects["keyboard"] = "static"
                self.scene.masks.pop("keyboard", None)
            self.changed(before)
        elif self.pages.currentIndex() == 0:
            # A click on the same keys can reselect them after undo or a profile change.
            self.selection_changed()

    def choose(self, target):
        index = self.pages.currentIndex()
        device = PAGE_DEVICES[index]
        if target not in DEVICE_ZONES[device] and target != device:
            return
        if target not in TITLES:
            return
        if target in SIDES:
            self.board.select_strip(target)
            return
        for zone in DEVICE_ZONES[device]:
            self.led_selection.pop(zone, None)
            self.led_anchor.pop(zone, None)
        self.target = target
        self.page_targets[index] = target
        self.selection_changed()

    def indices(self):
        if self.target in SIDES:
            leds = self.board.selected_leds[self.target]
            return None if len(leds) == len(self.board.sides[self.target]) else leds
        return self.board.selected if self.target == "keys" else self.led_selection.get(self.target)

    def choose_led(self, zone, index, modifiers):
        page = self.pages.currentIndex()
        zones = DEVICE_ZONES[PAGE_DEVICES[page]]
        if zone not in zones:
            return
        if modifiers & Qt.KeyboardModifier.AltModifier:
            self.sample_color(zone, index)
            return
        add = modifiers & Qt.KeyboardModifier.ControlModifier
        if not add:
            for other in zones:
                if other != zone:
                    self.led_selection.pop(other, None)
                    self.led_anchor.pop(other, None)
        elif self.target not in self.led_selection and self.target != "logo":
            for z, i in self.selected_effect_cells():
                self.led_selection.setdefault(z, set()).add(i)
        previous = self.led_selection.get(zone, set())
        if modifiers & Qt.KeyboardModifier.ShiftModifier and zone in self.led_anchor:
            start, end = sorted((self.led_anchor[zone], index))
            selected = set(range(start, end + 1))
            if add:
                selected |= previous
        else:
            self.led_anchor[zone] = index
            selected = previous ^ {index} if add else {index}
        self.led_selection[zone] = selected
        self.target = zone if selected else next((z for z in zones if self.led_selection.get(z)), zone)
        self.page_targets[page] = self.target
        self.selection_changed()

    def changed(self, before):
        if before != self.scene:
            self.past.append((self.pages.currentIndex(), before))
            del self.past[:-HISTORY_LIMIT]
            self.future.clear()
        self.dirty = self.is_modified()
        self.status.setText("Предпросмотр · изменения не сохранены" if self.dirty
                            else "Настройки совпадают с сохранённым профилем.", "warning" if self.dirty else "info")
        self.refresh()
        if before != self.scene:
            self.preview.emit(PAGE_DEVICES[self.pages.currentIndex()])

    def is_modified(self):
        saved = deepcopy(self.scenes[self.active])
        saved.extend_strips(self.lengths)
        return self.scene != saved

    def step_history(self, source, destination, message):
        if not source or self.drag_start is not None or self.selection_start is not None:
            return
        page, scene = source.pop()
        destination.append((page, self.scene))
        self.scene = scene
        self.scene.extend_strips(self.lengths)
        self.restore_scope_selection()
        self.dirty = self.is_modified()
        self.open_page(page)
        self.status.setText(f"{message} · предпросмотр" if self.dirty else f"{message} · как в сохранённом профиле",
                            "warning" if self.dirty else "info")
        self.preview.emit(PAGE_DEVICES[page])

    def undo(self):
        self.step_history(self.past, self.future, "Изменение отменено")

    def redo(self):
        self.step_history(self.future, self.past, "Изменение повторено")

    def begin_drag(self):
        self.drag_start = deepcopy(self.scene)

    def end_drag(self):
        before, self.drag_start = self.drag_start, None
        if before is not None:
            self.changed(before)

    def brightness(self, value):
        before = self.drag_start or deepcopy(self.scene)
        self.scene.brightness[PAGE_DEVICES[self.pages.currentIndex()]] = value
        if self.drag_start is None:
            self.changed(before)
        else:
            self.refresh()
            self.preview.emit(PAGE_DEVICES[self.pages.currentIndex()])

    def edit_effects(self):
        page = self.pages.currentIndex()
        device = PAGE_DEVICES[page]
        cells = self.selected_effect_cells()
        if not cells:
            return
        scenes = {**self.scenes, self.active: self.scene}
        saved = [(f"{name} · {PAGES[PAGE_DEVICES.index(key)]}", gradient["colors"])
                 for name in profile_names(scenes) for key, gradient in scenes[name].gradients.items()]
        fps = self.controller.settings.output.fps if self.controller else DEFAULT_FPS
        before = self.scene
        dialog = EffectsDialog(self, device, PAGES[page], cells, saved, fps[device])
        try:
            if dialog.exec() and self.scene is before:
                self.scene = dialog.result_scene()
                if self.scene != before:
                    self.display_color()
                    self.changed(before)
                    if dialog.base_color and dialog.effect not in OWN_COLORS:
                        self.remember(dialog.base_color)
        finally:
            dialog.deleteLater()

    def sample_color(self, zone, index):
        color = self.scene.colors[zone][index]
        self.hex.setText(color)
        QApplication.clipboard().setText(color)
        self.status.setText(shortcut_text(f"Скопирован {color.upper()}. Выбери светодиоды и нажми Ctrl+V."))

    def copy_selection(self):
        device = PAGE_DEVICES[self.pages.currentIndex()]
        try:
            mime = copy_pixels(self.scene, device, set(self.selected_pixels()))
        except ValueError as e:
            self.status.setText(str(e), "warning")
            return
        QApplication.clipboard().setMimeData(mime)
        self.status.setText(shortcut_text("Выделение скопировано. Для вставки нажми Ctrl+V."))

    def paste_selection(self):
        device = PAGE_DEVICES[self.pages.currentIndex()]
        before = self.scene
        try:
            self.scene, color, fallback = paste_pixels(
                before, device, set(self.selected_pixels()), QApplication.clipboard().mimeData())
        except ValueError as e:
            self.status.setText(str(e), "warning")
            return
        self.display_color()
        self.changed(before)
        self.remember(color)
        if fallback:
            self.status.setText("Вставлены только цвета: эффект недоступен для этого выделения.", "warning")

    def use_hex(self):
        text = "#" + self.hex.text().strip().removeprefix("#")
        if not HEX.fullmatch(text):
            self.status.setText("Введи цвет в формате #RRGGBB.", "warning")
            return
        self.paint_color(text)

    def pick_color(self):
        default = self.recent[0] if self.recent else "#ffffff"
        color = choose_color(QColor(self.hex.text() or default), self, "Цвет подсветки")
        if color.isValid():
            self.paint_color(color.name())

    def paint_color(self, color):
        selection = list(self.selected_pixels())
        if not selection:
            self.status.setText("Сначала выбери клавиши, светодиоды или зону.", "warning")
            return
        self.hex.setText(color)
        before = deepcopy(self.scene)
        device = PAGE_DEVICES[self.pages.currentIndex()]
        if self.scene.effects[device] in OWN_COLORS and any(z != "logo" for z, _ in selection):
            remaining = self.scene.effect_cells(device) - set(selection) if device in self.scene.masks else set()
            if remaining:
                self.scene.set_effect_cells(device, remaining)
            else:
                self.scene.masks.pop(device, None)
                self.scene.effects[device] = "static"
        for zone, i in selection:
            self.scene.colors[zone][i] = color
        self.changed(before)
        self.remember(color)

    def can_discard(self):
        return not self.dirty or QMessageBox.question(
            self, "Профиль изменён", "Отбросить несохранённые изменения?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def switch(self, name):
        if (name == self.active and self.dirty) or not self.can_discard():
            self.profiles.setCurrentText(self.active)
            return
        if self.controller is not None and not self.controller.select(name):
            self.profiles.setCurrentText(self.active)
            return
        if self.active != name:
            self.show_profile(name)

    def show_profile(self, name):
        """Display a saved scene without triggering a second hardware update."""
        self.profiles.setCurrentText(name)
        self.active = name
        self.scene = deepcopy(self.scenes[name])
        self.restore_scope_selection()
        self.dirty = False
        self.past.clear()
        self.future.clear()
        self.open_page(self.pages.currentIndex())

    def store(self, checked=False, *, name=None):
        name = name or self.active
        updated = {**self.scenes, name: deepcopy(self.scene)}
        try:
            save_profiles(self.path, updated, self.scenes)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "Не удалось сохранить", str(e))
            return
        if name not in self.scenes:
            self.profiles.clear()
            self.profiles.addItems(profile_names(updated))
            self.past.clear()
            self.future.clear()
        self.scenes = updated
        self.active = name
        self.profiles.setCurrentText(name)
        self.dirty = False
        self.status.setText("Профиль сохранён локально.", "ok")
        self.refresh()
        self.saved.emit(name)
        return True

    def profile_name(self, title, initial, *, rename=False):
        name, ok = QInputDialog.getText(self, title, "Имя профиля", text=initial)
        if not ok:
            return
        name = name.strip()
        if rename and name == self.active:
            return
        taken = {k.casefold() for k in self.scenes if not rename or k != self.active}
        if not valid_profile_name(name) or name.casefold() in taken:
            self.status.setText("Нужно уникальное имя от 1 до 48 символов.", "warning")
            return
        return name

    def clone(self):
        taken = {k.casefold() for k in self.scenes}
        for number in range(1, len(taken) + 2):
            suffix = " — копия" + (f" {number}" if number > 1 else "")
            proposal = self.active[:48 - len(suffix)] + suffix
            if proposal.casefold() not in taken:
                break
        name = self.profile_name("Дублировать профиль", proposal)
        if name and self.store(name=name) and self.controller:
            self.controller.select(name)

    def rename_profile(self):
        name = self.profile_name("Переименовать профиль", self.active, rename=True)
        if name:
            self.edit_profiles(name)

    def delete_profile(self):
        if len(self.scenes) > 1:
            self.edit_profiles(None)

    def edit_profiles(self, new_name):
        old = self.active
        path = self.path.with_name("automation.json")
        settings = (deepcopy(self.controller.settings) if self.controller
                    else Settings.load(path, self.scenes))
        updated = {(new_name if k == old else k): v for k, v in self.scenes.items()
                   if k != old or new_name is not None}
        if settings.default == old:
            settings.default = new_name or ("main" if "main" in updated else next(iter(updated)))
        affected = [exe for exe, profile in settings.rules.items() if profile == old]
        heroes = [hero for hero, profile in settings.dota.heroes.items() if profile == old]
        power = settings.power_actions()
        events = [key for key, action in (settings.session | power).items() if action == "profile:" + old]
        if new_name is None:
            msg = f"Удалить профиль «{old}»? Откроется «{settings.default}»."
            if affected:
                msg += f"\nБудут удалены привязки приложений: {len(affected)}."
            if heroes:
                msg += f"\nБудут удалены привязки героев Dota 2: {len(heroes)}."
            if events:
                msg += f"\nДля связанных событий вернутся стандартные действия: {len(events)}."
            if self.dirty:
                msg += "\nНесохранённые изменения будут потеряны."
            if QMessageBox.question(self, "Удаление профиля", msg,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        for values, defaults in ((settings.session, SESSION_DEFAULTS), (power, POWER_DEFAULTS)):
            for event in values.keys() & set(events):
                values[event] = "profile:" + new_name if new_name else defaults[event]
        settings.set_power_actions(power)
        for mapping, keys in ((settings.rules, affected), (settings.dota.heroes, heroes)):
            for key in keys:
                if new_name is None:
                    del mapping[key]
                else:
                    mapping[key] = new_name
        try:
            save_profiles(self.path, updated, self.scenes, extra={path: asdict(settings)})
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Не удалось изменить профили", str(e))
            return
        self.scenes = updated
        self.profiles.clear()
        self.profiles.addItems(profile_names(updated))
        if new_name is None:
            self.show_profile(settings.default)
            self.status.setText("Профиль удалён.", "ok")
        else:
            self.active = new_name
            self.profiles.setCurrentText(new_name)
            self.refresh()
            self.status.setText("Профиль переименован. Привязки обновлены.", "ok")
        if self.controller:
            self.controller.settings = settings
            self.controller.sync_base = True
            self.controller.apply_policy()

    def send(self, endpoint):
        if self.controller is not None:
            self.controller.send_device("keyboard" if endpoint == RAZER else "case")
            return
        try:
            apply_scene(endpoint, self.scene)
            self.status.setText(f"{endpoint.label}: цвета отправлены.", "ok")
        except (OSError, ValueError, RuntimeError) as e:
            self.status.setText(f"Ошибка: {e}", "error")

    def apply_monitor(self):
        if MAC:
            return
        if self.controller is not None:
            self.controller.send_device("monitor")
            return
        monitor = Monitor()
        try:
            monitor.apply(self.scene)
            self.status.setText("Монитор: цвета отправлены.", "ok")
        except (OSError, ValueError, RuntimeError) as e:
            self.status.setText(f"Монитор: {e}", "error")
        finally:
            monitor.close()

    def send_ram(self):
        if MAC:
            return
        if self.controller is not None:
            self.controller.send_device("memory")
            return
        try:
            apply_memory(self.scene)
            self.status.setText("ОЗУ: цвета отправлены на обе планки.", "ok")
        except (OSError, ValueError, RuntimeError) as e:
            self.status.setText(f"ОЗУ: {e}", "error")

    def moveEvent(self, event):
        super().moveEvent(event)
        self.geometry_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.geometry_changed.emit()

    def closeEvent(self, event):
        if self.hide_on_close:
            self.hide()
            event.ignore()
        elif not self.can_discard():
            event.ignore()
        elif self.controller is not None:
            QApplication.quit()


def open_editor():
    path = data_dir() / "profiles"
    scenes = load_profiles(path, migrate=True)
    if scenes:
        return Editor(path, scenes)
    scenes, warning = initial_scenes((data_dir() if MAC else Path(os.environ["APPDATA"])) / "OpenRGB")
    editor = Editor(path, scenes)
    if warning:
        editor.status.setText(warning, "warning")
    return editor
