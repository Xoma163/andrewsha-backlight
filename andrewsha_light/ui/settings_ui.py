"""Settings are staged until Save; exports write a separate file immediately."""

import os
import subprocess
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from .. import EDITOR_TITLE, __version__
from ..core.automation import DEFAULT_FPS, FPS_CHOICES, POWER_DEFAULTS, SESSION_DEFAULTS
from ..core.library import Library
from ..core.profiles import JARGB, MAX_LEDS, profile_data, profile_names
from ..core.storage import write_json
from ..platforms import MAC, MAC_DEVICES
from ..release_info import BUILD
from .app import STYLE, TITLES, StatusLabel, button, label
from .combo import ComboBox
from .diagnostics import device_status, report
from .updates_ui import UpdateControls

if MAC:
    from ..macos.controller import request
    from ..macos.session import shortcut, startup_enabled
else:
    from ..windows.ipc import request
    from ..windows.startup import startup_enabled


STYLE_SETTINGS = STYLE + """
QListWidget, QPlainTextEdit {background:#151e29; border:1px solid #283748; border-radius:8px; padding:5px}
QListWidget::item {padding:8px; border-radius:5px}
QListWidget::item:selected {background:#214043; color:#86f1d8}
QListWidget#nav {background:#131b25; padding:8px; outline:none}
QListWidget#nav::item {padding:12px 10px; margin:2px 0; font-weight:600}
QListWidget#nav::item:hover:!selected {background:#203040}
QCheckBox {spacing:10px; padding:4px 0}
QCheckBox::indicator {width:16px; height:16px; border:2px solid #b0c1d6; border-radius:5px; background:#1d2734}
QCheckBox::indicator:checked {background:#79e9d0; border-color:#79e9d0}
QCheckBox::indicator:hover, QCheckBox::indicator:focus {border-color:#ffffff}
QCheckBox:disabled {color:#94a3b7}
QCheckBox::indicator:disabled {border-color:#627388}
QCheckBox::indicator:disabled:checked {background:#8298a9; border-color:#8298a9}
QSpinBox {background:#1d2734;border:1px solid #344251;border-radius:6px;padding:6px 8px}
QSpinBox:disabled {color:#8298a9; background:#171f2b}
QPlainTextEdit {font-family:'Consolas','Menlo',monospace; font-size:13px; padding:10px}
QLabel#title {font:600 21px 'Segoe UI'}
QLabel#muted {color:#b0bed0}
"""
DEVICES = {"keyboard": "Razer BlackWidow V4", "case": "MSI Mystic Light", "memory": "G.Skill DDR5",
           "monitor": "AORUS FI32Q"}
if MAC:
    DEVICES = {key: DEVICES[key] for key in MAC_DEVICES}


class SettingsCheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        tick = QPainterPath()
        tick.moveTo(5, 10)
        tick.lineTo(8.5, 13.5)
        tick.lineTo(15, 6.5)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(rect.topLeft())
        painter.scale(rect.width() / 20, rect.height() / 20)
        painter.setPen(QPen(QColor("#0f2325"), 2.5, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(tick)
        painter.end()


def row(layout):
    line = QHBoxLayout()
    line.setSpacing(10)
    layout.addLayout(line)
    return line


def number_row(layout, title, minimum, maximum, suffix=""):
    line = row(layout)
    line.addWidget(label(title, "normal"), 1)
    field = QSpinBox()
    field.setAccessibleName(title)
    field.setRange(minimum, maximum)
    field.setSuffix(suffix)
    field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    field.setAlignment(Qt.AlignmentFlag.AlignCenter)
    field.setFixedWidth(108)
    minus = button("−", field.stepDown)
    plus = button("+", field.stepUp)
    for control, action in ((minus, "Уменьшить"), (plus, "Увеличить")):
        control.clicked.connect(lambda: field.lineEdit().deselect())
        control.setFixedSize(32, 32)
        control.setStyleSheet("padding:0;font-size:18px")
        control.setAccessibleName(f"{action}: {title}")
    line.addWidget(minus)
    line.addWidget(field)
    line.addWidget(plus)
    return field


def note(layout, text):
    widget = label(text)
    widget.setWordWrap(True)
    layout.addWidget(widget)
    return widget


class FpsCombo(ComboBox):
    def __init__(self, title):
        super().__init__()
        self.setAccessibleName(title)
        for value in FPS_CHOICES:
            self.addItem(f"{value} FPS", value)


class SettingsDialog(QDialog):
    def __init__(self, editor, library, rules, commit):
        super().__init__(editor)
        self.editor = editor
        self.io = getattr(editor.controller, "io", None)
        self.closed = False
        self.test_seq = 0
        self.finished.connect(self._finish_requests)
        self.library = library
        self.original = deepcopy(library.settings)
        self.rules = rules
        self.commit = commit
        self.folder = editor.path.parent
        self.setWindowTitle("Настройки · andrewsha-light")
        self.setStyleSheet(STYLE_SETTINGS.replace("Segoe UI", "Helvetica Neue") if MAC else STYLE_SETTINGS)
        self.resize(910, 630)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(16)
        content = row(outer)
        content.setSpacing(22)
        self.nav = QListWidget()
        self.nav.setFixedWidth(184)
        self.nav.setObjectName("nav")
        self.nav.setAccessibleName("Разделы настроек")
        self.stack = QStackedWidget()
        content.addWidget(self.nav)
        content.addWidget(self.stack, 1)
        self.fields = {}
        self.devices = {}
        self.lengths = {}
        self.states = {}
        self.general_page(self.page("Общие"))
        self.devices_index = self.stack.count()
        self.device_page(self.page("Устройства"))
        self.power_page(self.page("События"))
        self.library_page(self.page("Профили"))
        self.page("Автопрофили").addWidget(rules)
        if not MAC:
            from .dota_ui import DotaPage
            self.dota_index = self.stack.count()
            self.dota = DotaPage(self, self.page("Dota 2", inline_title=True))
        self.about_index = self.stack.count()
        self.about_page(self.page("О программе"))
        self.nav.currentRowChanged.connect(self.show_page)
        self.nav.setCurrentRow(0)
        footer = row(outer)
        self.hint = StatusLabel()
        footer.addWidget(self.hint, 1)
        footer.addWidget(button("Отмена", self.reject))
        footer.addWidget(button("Сохранить", self.accept, "primary"))
        self.reload()

    def page(self, name, *, inline_title=False):
        self.nav.addItem(name)
        page = QWidget()
        self.stack.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 6, 0)
        layout.setSpacing(12)
        if not inline_title:
            layout.addWidget(label(name, "title"))
            layout.addSpacing(4)
        return layout

    def show_page(self, index):
        if index != self.devices_index:
            self.stop_test()
        self.stack.setCurrentIndex(index)
        if not MAC:
            self.dota.timer.stop()
            self.dota.preview.timer.stop()
            if index == self.dota_index:
                self.dota.find_game()
                self.dota.refresh()
                self.dota.update_heroes()
                self.dota.preview_profile()
                self.dota.timer.start(1000)
        if index in (self.devices_index, self.about_index):
            self.refresh_status()
        if index == self.devices_index:
            self.status_timer.start(1000)
        else:
            self.status_timer.stop()

    def check(self, layout, key, title):
        field = SettingsCheckBox(title)
        layout.addWidget(field)
        self.fields[key] = field
        return field

    def general_page(self, layout):
        layout.addWidget(label("Запуск и окно", "tag"))
        self.autostart = SettingsCheckBox("Запускать редактор при входе в macOS" if MAC
                                         else "Запускать редактор при входе в Windows")
        layout.addWidget(self.autostart)
        try:
            self.old_startup = startup_enabled()
            if MAC and not self.old_startup and shortcut().is_file():
                note(layout, "Автозапуск указывает на другую копию. Включи его заново, чтобы обновить путь.")
        except OSError as e:
            self.old_startup = False
            self.autostart.setEnabled(False)
            note(layout, str(e))
        self.autostart.setChecked(self.old_startup)
        hidden = self.check(layout, "start_hidden", "При автозапуске открывать в трее")
        hidden.setEnabled(self.old_startup)
        self.autostart.toggled.connect(hidden.setEnabled)
        self.check(layout, "close_to_tray", "При закрытии окна сворачивать в трей")
        self.check(layout, "remember_window", "Запоминать размер и положение окна")
        if MAC:
            note(layout, "На Mac контроллер работает вместе с приложением. Оставь его в строке меню "
                         "для анимации, автопрофилей и восстановления после сна.")
        else:
            note(layout, "Служба Windows управляет подсветкой независимо от редактора. "
                         "Для автопрофилей, блокировки и гашения при бездействии оставь редактор в трее.")
        layout.addSpacing(8)
        layout.addWidget(label("Предпросмотр", "tag"))
        self.check(layout, "live", "Сразу показывать изменения на устройствах")
        note(layout, "Цвет, яркость, эффект и отмена правок сразу видны на устройстве. "
                     "Чтобы сохранить результат в профиле, нажми Ctrl+S.")
        layout.addStretch()

    def power_page(self, layout):
        layout.setSpacing(5)
        self.check(layout, "enabled", "Включить подсветку")
        self.session = {}
        header = row(layout)
        header.addWidget(label("Событие", "tag"), 1)
        header.addWidget(label("Действие", "tag"), 1)
        for event, title in (
            ("lock", "Блокировка экрана"),
            ("unlock", "Разблокировка экрана"),
            ("sleep", "Переход в сон" if MAC else "Сон или гибернация"),
            ("wake", "Пробуждение"),
            ("shutdown", "Выход или выключение" if MAC else "Выключение или перезагрузка"),
        ):
            line = row(layout)
            line.addWidget(label(title), 1)
            combo = ComboBox(flexible=True, profiles=True)
            combo.setAccessibleName(title)
            line.addWidget(combo, 1)
            self.session[event] = combo
        note(layout, "«Вернуть по умолчанию» включает основной профиль. «Вернуть прежнюю подсветку» "
                     "восстанавливает и применённые правки.")
        self.repeat = number_row(layout, "Повтор после запуска и пробуждения", 0, 60, " с")
        self.repeat.setSpecialValueText("Без повтора")
        layout.addWidget(label("Бездействие", "tag"))
        self.check(layout, "idle_enabled", "Автоматически гасить подсветку").toggled.connect(self.update_idle)
        screen = self.check(layout, "idle_screen", "Вместо таймера гасить только клавиатуру при выключении экрана")
        screen.toggled.connect(self.update_idle)
        self.idle_row = QWidget()
        idle_layout = QVBoxLayout(self.idle_row)
        idle_layout.setContentsMargins(0, 0, 0, 0)
        self.idle_minutes = number_row(idle_layout, "Гасить все устройства через", 1, 1440, " мин")
        layout.addWidget(self.idle_row)
        note(layout, "Для обработки событий оставь приложение в строке меню." if MAC else
             "Для блокировки, разблокировки и бездействия оставь редактор в трее.")
        layout.addStretch()

    def update_idle(self):
        enabled = self.fields["idle_enabled"].isChecked()
        self.fields["idle_screen"].setEnabled(enabled)
        self.idle_row.setEnabled(enabled and not self.fields["idle_screen"].isChecked())

    def device_page(self, layout):
        layout.setSpacing(8)
        note(layout, "FPS в строке устройства действует во всех профилях. «Тест» запускает «Сканер» на 10 секунд.")
        self.fps = {}
        self.rates = {}
        self.test_buttons = {}
        self.testing = set()
        for key, title in DEVICES.items():
            line = row(layout)
            field = self.devices[key] = SettingsCheckBox(title)
            field.setMinimumWidth(field.sizeHint().width())
            field.toggled.connect(self.update_test_controls)
            line.addWidget(field, 1)
            combo = self.fps[key] = FpsCombo(f"Частота эффектов: {title}")
            combo.setToolTip(f"Частота программных эффектов. По умолчанию: {DEFAULT_FPS[key]} FPS.")
            line.addWidget(combo)
            self.states[key] = label("")
            self.states[key].setFixedWidth(145)
            line.addWidget(self.states[key])
            rate = self.rates[key] = label("")
            rate.setFixedWidth(106)
            rate.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rate.setToolTip("Средняя частота отправки кадров за тест или за последние две секунды анимации.")
            line.addWidget(rate)
            control = self.test_buttons[key] = button("Тест", lambda checked=False, k=key: self.toggle_test(k))
            control.setAccessibleName(f"Тест: {title}")
            control.setFixedWidth(76)
            line.addWidget(control)
        line = row(layout)
        line.addStretch()
        line.addWidget(label("Частота теста", "normal"))
        self.trial_rate = FpsCombo("Частота теста")
        self.trial_rate.setCurrentIndex(self.trial_rate.findData(120))
        self.trial_rate.setToolTip("Только для теста. Не меняет частоты устройств.")
        line.addWidget(self.trial_rate)
        self.all_button = button("Тест всех", lambda: self.toggle_test("all"))
        self.all_button.setVisible(not MAC)
        self.all_button.setFixedWidth(118)
        line.addWidget(self.all_button)
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status)
        self.trial_rate.activated.connect(self.change_test_rate)
        self.finished.connect(self.stop_test)
        self.finished.connect(self.status_timer.stop)
        if MAC:
            note(layout, "Переключи USB клавиатуры на Mac. При ошибке наведи курсор на статус.")
        else:
            layout.addWidget(label("Количество адресуемых светодиодов", "tag"))
            for zone in JARGB:
                self.lengths[zone] = number_row(layout, TITLES[zone], 1, MAX_LEDS, " LED")
            note(layout, "Длина меняет кадр Direct. Цвета за пределами укороченной ленты сохраняются. "
                         "Для длинных лент в редакторе появятся стрелки.")
        line = row(layout)
        line.addWidget(label("Статус по последней отправке кадра."), 1)
        line.addWidget(button("Диагностика", self.diagnose))
        line.addWidget(button("Обновить", self.refresh_status))
        layout.addStretch()

    def set_fps(self, rates):
        for key, combo in self.fps.items():
            combo.setCurrentIndex(combo.findData(rates[key]))

    def update_test_controls(self):
        checked = {key for key, field in self.devices.items() if field.isChecked()}
        if not self.testing.issubset(checked):
            self.stop_test()
        settings = self.library.settings
        active = {key for key in DEVICES if settings.output.devices[key] and settings.enabled}
        for key, control in self.test_buttons.items():
            self.fps[key].setEnabled(key in checked)
            control.setEnabled(key in active and key in checked)
        self.all_button.setEnabled(bool(active) and active.issubset(checked))
        self.all_button.setToolTip("Проверить все включённые устройства. Сначала сохрани изменения флажков.")

    def toggle_test(self, target):
        if target in self.testing or (target == "all" and self.testing):
            self.stop_test()
        else:
            self.set_test(target, self.trial_rate.itemData(self.trial_rate.currentIndex()))

    def change_test_rate(self, index):
        if self.testing:
            target = next(iter(self.testing)) if len(self.testing) == 1 else "all"
            self.set_test(target, self.trial_rate.itemData(index))

    def stop_test(self):
        if self.testing:
            self.set_test("all", 0)

    def _finish_requests(self):
        self.closed = True

    def _request(self, message, done, *, stream=None):
        if self.io is not None:
            self.io.submit(message, done, stream=stream)
            return
        try:
            reply = request(message)
        except (RuntimeError, OSError, ValueError, KeyError) as e:
            reply = e
        done(reply)

    def set_test(self, target, fps):
        # A close or tab switch must enqueue Stop even if Start has not replied yet.
        self.test_seq += 1
        seq = self.test_seq
        self.testing = ({k for k in DEVICES if target in ("all", k) and self.devices[k].isChecked()}
                        if fps else set())
        self._show_test_buttons()

        def finished(result):
            if self.closed or seq != self.test_seq:
                return
            if isinstance(result, Exception):
                self.hint.setText(str(result), "error")
            else:
                self.hint.setText("; ".join(result["errors"].values()), "error")
            self.refresh_status()

        self._request({"op": "device", "device": target, "test_fps": fps}, finished)

    def _show_test_buttons(self):
        self.all_button.setText("Остановить" if self.testing else "Тест всех")
        for key, control in self.test_buttons.items():
            control.setText("Стоп" if key in self.testing else "Тест")

    def library_page(self, layout):
        layout.addWidget(label("Импорт и экспорт", "tag"))
        line = row(layout)
        self.export_name = ComboBox(flexible=True, profiles=True)
        self.export_name.setAccessibleName("Экспортируемый профиль")
        line.addWidget(self.export_name, 1)
        line.addWidget(button("Экспорт…", lambda: self.export(False)))
        line.addWidget(button("Импорт…", lambda: self.read(False)))
        note(layout, "Экспорт сохраняет выбранный профиль в JSON без черновика. Импорт JSON или ORP v5 "
                     "добавляет профили, не заменяя одноимённые.")
        layout.addSpacing(8)
        layout.addWidget(label("Резервные копии", "tag"))
        line = row(layout)
        line.addWidget(button("Создать копию…", lambda: self.export(True)))
        line.addWidget(button("Восстановить…", lambda: self.read(True)))
        line.addStretch()
        note(layout, "Копия содержит профили, правила, параметры подсветки и историю цветов. "
                     "Перед восстановлением текущие данные сохранятся в папке backups.")
        layout.addSpacing(8)
        layout.addWidget(label("История цветов", "tag"))
        line = row(layout)
        self.history = label("")
        line.addWidget(self.history, 1)
        line.addWidget(button("Очистить историю", self.clear_history))
        layout.addStretch()

    def about_page(self, layout):
        version = f"{__version__} · сборка {BUILD}" if BUILD else __version__
        line = row(layout)
        title = label(f"{EDITOR_TITLE}  ·  {version}", "heading")
        title.setWordWrap(True)
        line.addWidget(title, 1)
        self.updates = UpdateControls(self, line, layout)
        self.state = StatusLabel()
        layout.addWidget(self.state)
        line = row(layout)
        line.addWidget(label("Журнал контроллера подсветки", "normal"), 1)
        line.addWidget(button("Обновить", self.refresh_status))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log, 1)
        layout.addWidget(button("Открыть папку конфигурации", self.open_folder))

    def open_folder(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if MAC:
                subprocess.Popen(["/usr/bin/open", str(self.folder)])
            else:
                os.startfile(self.folder)
        except OSError as e:
            self.hint.setText(str(e), "error")

    def diagnose(self):
        self.refresh_status(diagnostics=True)

    def show_report(self, status):
        box = QMessageBox(self)
        box.setWindowTitle("Диагностика подсветки")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(report(status, DEVICES, self.state.text()))
        box.exec()

    def refresh_status(self, *, diagnostics=False):
        seq = self.test_seq

        def ready(reply):
            if self.closed or seq != self.test_seq:
                return
            status = self._show_status(reply)
            if diagnostics and self.stack.currentIndex() == self.devices_index:
                self.show_report(status)

        self._request({"op": "status"}, ready, stream=None if diagnostics else "settings-status")

    def _show_status(self, status):
        if isinstance(status, Exception) or "sleeping" not in status:
            self.state.setText(str(status) if isinstance(status, Exception) else "Нет связи с контроллером.", "error")
            status = {}
        else:
            self.state.setText("Контроллер подсветки · " + ("Сон" if status["sleeping"] else "Работает"),
                               "warning" if status["sleeping"] else "ok")
        self.editor.show_connections(status)
        if status:
            self.testing = set(status.get("test_devices", []))
        self._show_test_buttons()
        for key, widget in self.states.items():
            rate = status.get("sent_fps", {}).get(key)
            prefix = ""
            if rate is None and key in status.get("last_test", {}):
                rate = status["last_test"][key]
                prefix = "Тест: "
            self.rates[key].setText("—" if rate is None else "Измерение…" if not rate
                                    else f"{prefix}{rate:.1f} FPS".replace(".", ","))
            text, color, detail = device_status(status, key)
            widget.setText(text)
            widget.setToolTip(detail)
            widget.setStyleSheet("color:" + color)
        if self.stack.currentIndex() == self.about_index:
            path = (self.folder / "controller.log" if MAC else
                    Path(os.environ["PROGRAMFILES"]) / "andrewsha-light/service/service.log")
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                self.log.setPlainText("\n".join(lines[-150:]))
                bar = self.log.verticalScrollBar()
                bar.setValue(bar.maximum())
            except FileNotFoundError:
                self.log.setPlainText("Пока нет записей. Журнал появится после запуска контроллера.")
            except OSError as e:
                self.log.setPlainText(str(e))
        return status

    def clear_history(self):
        self.library.recent.clear()
        self.history.setText("История будет очищена после сохранения.")

    def reload(self):
        settings = self.library.settings
        for key, field in self.fields.items():
            owner = settings if hasattr(settings, key) else settings.output
            field.setChecked(getattr(owner, key))
        self.repeat.setValue(settings.output.repeat_seconds)
        actions = settings.session | settings.power_actions()
        for event, combo in self.session.items():
            combo.clear()
            combo.addItem("Ничего не делать", "keep")
            combo.addItem("Вернуть по умолчанию", "default")
            combo.addItem("Выключить", "off")
            if event in ("unlock", "wake"):
                combo.addItem("Вернуть прежнюю подсветку", "restore")
            for name in profile_names(self.library.scenes):
                combo.addItem(f"Профиль: {name}", "profile:" + name)
            combo.setCurrentIndex(combo.findData(actions[event]))
        self.idle_minutes.setValue(settings.idle_minutes)
        self.update_idle()
        self.set_fps(settings.output.fps)
        for key, field in self.devices.items():
            field.setChecked(settings.output.devices[key])
        self.update_test_controls()
        for zone, field in self.lengths.items():
            field.setValue(settings.lengths[zone])
        self.rules.reload(self.library)
        if not MAC:
            self.dota.reload()
        self.export_name.clear()
        self.export_name.addItems(profile_names(self.library.scenes))
        self.export_name.setCurrentText(self.editor.active)
        self.history.setText(f"Сохранено цветов: {len(self.library.recent)}")

    def collect(self):
        settings = self.library.settings
        for key, field in self.fields.items():
            owner = settings if hasattr(settings, key) else settings.output
            setattr(owner, key, field.isChecked())
        settings.output.repeat_seconds = self.repeat.value()
        settings.session = {key: self.session[key].currentData() for key in SESSION_DEFAULTS}
        settings.set_power_actions({key: self.session[key].currentData() for key in POWER_DEFAULTS})
        settings.idle_minutes = self.idle_minutes.value()
        settings.output.fps.update({key: combo.itemData(combo.currentIndex()) for key, combo in self.fps.items()})
        settings.output.devices.update({k: f.isChecked() for k, f in self.devices.items()})
        settings.lengths.update({k: f.value() for k, f in self.lengths.items()})
        self.rules.collect()
        if not MAC:
            self.dota.collect()

    def has_changes(self):
        self.collect()
        return (self.library.restored or self.library.settings != self.original
                or self.library.scenes != self.editor.scenes or self.library.recent != self.editor.recent
                or self.autostart.isChecked() != self.old_startup)

    def close_for_tray(self):
        if self.has_changes():
            buttons = QMessageBox.StandardButton
            choice = QMessageBox.question(
                self, "Настройки изменены", "Сохранить изменения перед закрытием настроек?",
                buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel,
            )
            if choice == buttons.Save:
                self.accept()
                return self.result() == QDialog.DialogCode.Accepted
            if choice != buttons.Discard:
                return False
        self.reject()
        return True

    def export(self, backup):
        name = self.export_name.currentText()
        filename, _ = QFileDialog.getSaveFileName(
            self, "Сохранить файл", "andrewsha-light-backup.json" if backup else "profile.json", "JSON (*.json)")
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".json":
            path = Path(filename + ".json")
            if path.exists():
                QMessageBox.warning(self, "Ошибка экспорта", "Файл уже существует. Выбери другое имя.")
                return
        try:
            if (path.resolve().is_relative_to((self.folder / "profiles").resolve())
                    or path.resolve().parent == self.folder.resolve() and path.name.casefold() in (
                        "profiles.json", "automation.json", "recent-colors.json", "controller.log", "window.json")):
                raise ValueError("Выбери отдельный файл, не рабочий файл приложения.")
            if not MAC and path.resolve().is_relative_to((Path(os.environ["PROGRAMFILES"]) / "andrewsha-light").resolve()):
                raise ValueError("Сохрани копию вне каталога установки.")
            self.collect()
            if backup:
                self.library.backup(path)
            else:
                write_json(path, profile_data({name: self.library.scenes[name]}))
            self.hint.setText("Файл сохранён.", "ok")
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Ошибка экспорта", str(e))

    def read(self, restore):
        if restore and self.editor.dirty:
            self.hint.setText("Сначала сохрани или отмени правки в редакторе.", "warning")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Восстановить копию" if restore else "Импорт профилей", "",
            "JSON (*.json)" if restore else "Профили (*.json *.orp)")
        if not filename:
            return
        try:
            if restore:
                # Validate into a separate draft before offering to discard or save anything.
                incoming = Library(self.library.scenes, self.library.settings, self.library.recent)
                incoming.restore(Path(filename))
                if self.has_changes():
                    buttons = QMessageBox.StandardButton
                    choice = QMessageBox.question(
                        self, "Настройки изменены",
                        "Сохранить текущие настройки и изменения профилей перед загрузкой копии?\n"
                        "Если не сохранять, эти правки будут потеряны.",
                        buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel,
                    )
                    if choice == buttons.Save:
                        if not self._save():
                            return
                        self.old_startup = self.autostart.isChecked()
                        self.original = deepcopy(self.library.settings)
                    elif choice == buttons.Discard:
                        self.autostart.setChecked(self.old_startup)
                    else:
                        return
                self.library = incoming
                self.hint.setText("Копия загружена. Нажми «Сохранить» для восстановления.", "warning")
            else:
                self.collect()
                count = self.library.import_profiles(Path(filename))
                self.hint.setText(f"Добавлено профилей: {count}. Нажми «Сохранить».", "ok")
            self.reload()
        except (OSError, TypeError, KeyError, ValueError, AttributeError, RecursionError, IndexError):
            QMessageBox.warning(self, "Не удалось прочитать файл", "Проверь формат и содержимое файла.")

    def _save(self):
        self.collect()
        if self.library.restored and QMessageBox.question(
            self, "Восстановить копию?", "Заменить текущие профили, настройки и историю цветов данными из копии?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return False
        try:
            self.stop_test()
            self.commit(self.library, self.old_startup, self.autostart.isChecked())
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Не удалось сохранить настройки", str(e))
            return False
        return True

    def accept(self):
        if self._save():
            super().accept()
