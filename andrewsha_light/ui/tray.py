"""Tray UI and foreground policy, running without administrator privileges."""

from copy import deepcopy
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from time import monotonic

from PySide6.QtCore import QObject, QRect, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import EDITOR_TITLE
from ..core.automation import Settings, exe_name
from ..core.dota import STALE_SECONDS, overlay
from ..core.library import Library
from ..core.profiles import DEVICE_ZONES, Scene, profile_names
from ..core.storage import read_json, write_json
from ..platforms import MAC
from .app import StatusLabel, button, label
from .branding import icon
from .combo import ComboBox, HintList
from .output_queue import OutputQueue
from .settings_ui import DEVICES, SettingsCheckBox, SettingsDialog, number_row

if MAC:
    from ..macos.controller import request
    from ..macos.power import ScreenWatcher, idle_seconds
    from ..macos.session import ForegroundWatcher, foreground, set_startup
else:
    from ..windows.dota_gsi import PORT, Receiver
    from ..windows.dota_heroes import HERO_NAMES
    from ..windows.focus import ForegroundWatcher, foreground
    from ..windows.ipc import request
    from ..windows.power import ScreenWatcher, idle_seconds
    from ..windows.startup import set_startup


class RulesPage(QWidget):
    def __init__(self, editor, settings, recent):
        super().__init__(editor)
        self.settings = settings
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        layout.addLayout(top)
        top.addWidget(label("Профиль по умолчанию", "heading"))
        self.base = ComboBox(flexible=True, profiles=True)
        self.base.setAccessibleName("Профиль по умолчанию")
        self.base.addItems(profile_names(editor.scenes))
        self.base.setCurrentText(settings.default)
        top.addWidget(self.base, 1)
        self.auto = SettingsCheckBox("Переключать подсветку по активному окну")
        self.auto.setChecked(settings.automatic)
        layout.addWidget(self.auto)
        self.delay = number_row(layout, "Задержка переключения", 0, 5000, " мс")
        self.delay.setSingleStep(50)
        self.delay.setValue(settings.delay_ms)
        switch = "Cmd+Tab" if MAC else "Alt+Tab"
        info = label("Задержка помогает избежать мигания подсветки при быстром переключении окон "
                     f"через {switch}. При 0 мс профиль меняется сразу.")
        info.setWordWrap(True)
        layout.addWidget(info)
        fields = QHBoxLayout()
        layout.addLayout(fields)
        self.exe = ComboBox(flexible=True)
        self.exe.setAccessibleName("Приложение для правила")
        self.exe.setEditable(True)
        self.exe.addItems(recent)
        self.exe.lineEdit().setPlaceholderText("Например, Safari.app" if MAC else "Например, game.exe")
        fields.addWidget(self.exe, 2)
        fields.addWidget(button("Файл…", self.browse))
        self.profile = ComboBox(flexible=True, profiles=True)
        self.profile.setAccessibleName("Профиль для приложения")
        self.profile.addItems(profile_names(editor.scenes))
        self.profile.setCurrentText(editor.active)
        fields.addWidget(self.profile, 1)
        fields.addWidget(button("Назначить", self.assign))
        self.rules = HintList("Правил пока нет.\nВыбери приложение и профиль, затем нажми «Назначить».")
        self.rules.currentRowChanged.connect(self.select_rule)
        layout.addWidget(self.rules)
        suffix = ".app" if MAC else ".exe"
        self.hint = StatusLabel(f"Выбери программу или введи имя {suffix}. Без правила действует основной профиль.")
        layout.addWidget(self.hint)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.capture = button("Определить по окну", self.toggle_capture)
        bottom.addWidget(self.capture)
        self.capture_timer = QTimer(self)
        self.capture_timer.setInterval(200)
        self.capture_timer.timeout.connect(self.capture_window)
        self.remove_button = button("Удалить правило", self.remove)
        self.remove_button.setEnabled(False)
        bottom.addWidget(self.remove_button)
        bottom.addStretch()
        self.update_rules()

    def toggle_capture(self):
        if self.capture_timer.isActive():
            self.stop_capture("Определение отменено.")
            return
        self.capture.setText("Отменить")
        self.hint.setText("Переключись на нужное приложение в течение 15 секунд.")
        self.attempts = 75
        self.capture_timer.start()

    def capture_window(self):
        self.attempts -= 1
        try:
            name = exe_name(foreground() or "")
        except ValueError:
            if not self.attempts:
                self.stop_capture("Не удалось определить приложение. Выбери файл вручную.")
            return
        self.exe.setCurrentText(name)
        self.stop_capture(f"Определено: {name}. Выбери профиль и нажми «Назначить».")

    def stop_capture(self, text):
        self.capture_timer.stop()
        self.capture.setText("Определить по окну")
        self.hint.setText(text)

    def hideEvent(self, event):
        if self.capture_timer.isActive():
            self.stop_capture("Определение отменено.")
        super().hideEvent(event)

    def reload(self, library):
        self.settings = library.settings
        for combo in (self.base, self.profile):
            current = combo.currentText()
            combo.clear()
            combo.addItems(profile_names(library.scenes))
            combo.setCurrentText(current)
        self.base.setCurrentText(self.settings.default)
        self.auto.setChecked(self.settings.automatic)
        self.delay.setValue(self.settings.delay_ms)
        self.update_rules()

    def update_rules(self):
        self.rules.clear()
        self.names = sorted(self.settings.rules)
        for exe in self.names:
            self.rules.addItem(f"  {exe}     ·     {self.settings.rules[exe]}")
            self.rules.item(self.rules.count() - 1).setToolTip(f"{exe} · {self.settings.rules[exe]}")

    def select_rule(self, row):
        self.remove_button.setEnabled(row >= 0)
        if row >= 0:
            name = self.names[row]
            self.exe.setCurrentText(name)
            self.profile.setCurrentText(self.settings.rules[name])

    def browse(self):
        if MAC:
            filename, _ = QFileDialog.getOpenFileName(self, "Приложение", "/Applications", "Программы (*.app)")
            if filename:
                self.exe.setCurrentText(Path(filename).name)
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Исполняемый файл", "", "Программы (*.exe)")
        if filename:
            self.exe.setCurrentText(PureWindowsPath(filename).name)

    def assign(self):
        try:
            key = exe_name(self.exe.currentText())
        except ValueError as e:
            self.hint.setText(str(e), "warning")
            return
        self.settings.rules[key] = self.profile.currentText()
        self.update_rules()
        self.rules.setCurrentRow(self.names.index(key))
        self.hint.setText("Нажми «Сохранить», чтобы применить правила.", "ok")

    def remove(self):
        row = self.rules.currentRow()
        if row >= 0:
            del self.settings.rules[self.names[row]]
            self.update_rules()

    def collect(self):
        self.settings.default = self.base.currentText()
        self.settings.automatic = self.auto.isChecked()
        self.settings.delay_ms = self.delay.value()


class Controller(QObject):
    def __init__(self, editor, *, background=False):
        super().__init__(editor)
        self.editor = editor
        self.dialog = None
        self.path = editor.path.with_name("automation.json")
        self.settings = Settings.load(self.path, editor.scenes)
        editor.set_lengths(self.settings.lengths)
        editor.show_profile(self.settings.default)
        self.recent = []
        self.process = ""
        self.current = False
        self.applied = None
        self.live_devices = set()
        self.io = None
        self.sequence = self.policy_seq = self.base_seq = 0
        self.recovering = None
        self.dota = None
        self.dota_error = ""
        self.dota_frame = None
        self.dota_retry = 0
        self.dota_timer = QTimer(self)
        self.dota_timer.setInterval(100)
        self.dota_timer.timeout.connect(self.update_dota)
        self.idle = self.sent_idle = None
        self.locked = False
        self.event_action = None
        self.power_ready = False
        self.screen = None
        self.idle_timer = QTimer(self)
        self.idle_timer.timeout.connect(self.check_idle)
        self.sync_base = True
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self.apply_policy)
        self.live_timer = QTimer(self)
        self.live_timer.setSingleShot(True)
        self.live_timer.timeout.connect(self.flush_preview)
        self.pending = set()
        self.geometry_path = self.path.with_name("window.json")
        self.geometry_timer = QTimer(self)
        self.geometry_timer.setSingleShot(True)
        self.geometry_timer.timeout.connect(self.save_geometry)
        self.restore_geometry()
        editor.geometry_changed.connect(lambda: self.geometry_timer.start(400))
        editor.preview.connect(self.queue_preview)
        self.tray = QSystemTrayIcon(icon(), self)
        editor.setWindowIcon(self.tray.icon())
        editor.controller = self
        editor.configure.connect(self.configure)
        editor.saved.connect(self.on_save)
        self.menu = QMenu(editor)
        self.menu.setStyleSheet("QMenu::item {padding:6px 24px} QMenu::item:selected {background:#35465a}")
        self.open_action = self.menu.addAction("Открыть редактор", self.show)
        self.profile_menu = self.menu.addMenu("Профили")
        self.menu.addAction("Настройки", self.configure)
        self.quit_action = self.menu.addAction("Выход", self.quit)
        self.menu.aboutToShow.connect(self.populate)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.clicked)
        self.tray.show()
        self.watcher = ForegroundWatcher(self)
        self.apply_preferences()
        self.watcher.changed.connect(self.foreground)
        # Never run IPC or USB transfers inside a native session callback.
        self.watcher.lock_changed.connect(self.session_changed, Qt.ConnectionType.QueuedConnection)
        self.watcher.resumed.connect(self.power_resumed, Qt.ConnectionType.QueuedConnection)
        if background:
            self.io = OutputQueue(request, self)
        QApplication.instance().aboutToQuit.connect(self.stop)
        self.watcher.sample()
        if self.current is False and not self.retry.isActive():
            self.apply_policy()

    def apply_preferences(self):
        self.editor.update_output_controls(self.settings)
        self.configure_dota()
        self.watcher.timer.setInterval(self.settings.delay_ms)
        self.editor.hide_on_close = self.settings.close_to_tray and QSystemTrayIcon.isSystemTrayAvailable()
        QApplication.instance().setQuitOnLastWindowClosed(False)
        self.idle_timer.stop()
        self.idle = None
        watch_screen = self.settings.idle_enabled and self.settings.idle_screen
        if self.screen is not None and not watch_screen:
            self.screen.close()
            self.screen = None
        if self.settings.idle_enabled:
            if watch_screen and self.screen is None:
                try:
                    self.screen = ScreenWatcher()
                except (ImportError, OSError, AttributeError) as e:
                    QMessageBox.warning(self.editor, "Не удалось отслеживать экран", str(e))
                    return
            self.idle_timer.start(500)
        self.idle = self.idle_target()

    def configure_dota(self):
        self.dota_error = ""
        if MAC or not self.settings.dota.enabled:
            if self.dota:
                self.dota.close()
                self.dota = None
        elif not self.dota:
            try:
                self.dota = Receiver(self.path.parent)
            except FileNotFoundError:
                self.dota_error = "Сначала подключи Dota 2, затем сохрани настройки."
            except ValueError:
                self.dota_error = "Проверь ключ Dota 2 в папке данных."
            except OSError:
                self.dota_error = f"Проверь доступ к ключу и порту 127.0.0.1:{PORT}."

    def dota_status(self):
        if not self.dota:
            return self.dota_error or "Приём данных выключен."
        sample = self.dota.latest
        if not sample:
            return "Ожидаю данные от Dota 2."
        if monotonic() - sample[0] >= STALE_SECONDS:
            return "Нет свежих данных от Dota 2."
        if not sample[1]:
            return "Связь есть. Меню, наблюдение или повтор."
        hero = sample[1].hero
        state = "профиль назначен" if hero in self.settings.dota.heroes else "без профиля"
        return f"Связь есть. {HERO_NAMES.get(hero, hero)} · {state}."

    def update_dota(self):
        """Only replace the keyboard. Keep the last ordinary device edits for restoration."""
        if self.locked or self.event_action:
            self.dota_timer.stop()
            return
        active = (self.dota is not None and self.process.casefold() == "dota2.exe"
                  and self.settings.enabled and self.settings.output.devices["keyboard"]
                  and self.idle is None and self.sent_idle is None)
        if active or self.dota_frame is not None:
            if not self.dota_timer.isActive():
                self.dota_timer.start()
        else:
            self.dota_timer.stop()
            return
        if self.applied is None or self.retry.isActive() or monotonic() < self.dota_retry:
            return
        match = self.dota.match() if active else None
        opts = self.settings.dota
        profile = self.editor.scenes.get(opts.heroes.get(match.hero)) if match else None
        frame = overlay(profile, match, opts.keys) if profile else None
        if frame == self.dota_frame:
            return
        previous = self.dota_frame
        self.dota_frame = frame
        policy = self.policy_seq

        def sent(reply):
            if policy != self.policy_seq or self.dota_frame is not frame:
                return
            if isinstance(reply, Exception) or reply["errors"]:
                self.dota_retry = monotonic() + 2
                if isinstance(reply, Exception):
                    self.dota_frame = previous
                    if previous is not None:
                        self.dota_timer.start()

        self.dispatch({"op": "device", "device": "keyboard", "scene": vars(frame or self.applied)},
                      sent, stream="dota")

    def power_resumed(self):
        # Engine applies the wake scene even without an editor. Mirror it here so
        # a later idle/lock cycle restores this scene instead of the pre-sleep one.
        action = self.settings.power.get("wake")
        if not (action and self.settings.enabled and self.power_ready):
            return
        self.live_timer.stop()
        self.pending.clear()
        self.dota_timer.stop()
        self.dota_frame = None
        self.event_action = action
        self.current = self.policy_profile()
        self.sequence += 1
        self.policy_seq = self.sequence
        self.recovering = None
        scene = self.editor.scenes[self.current] if self.current else Scene.solid("#000000")
        self.applied = deepcopy(scene.for_output(self.settings.lengths))
        self.live_devices.clear()
        if self.idle == "keyboard":
            # Keep only the keyboard dark. Other devices should use the wake profile.
            self.apply_policy(force=True)
        elif not self.idle:
            title = self.current or "Выключено"
            self.tray.setToolTip(f"{EDITOR_TITLE} · {title}")
            self.editor.status.setText(f"После пробуждения: {title}")

    def session_changed(self, locked):
        if locked == self.locked:
            return
        self.locked = locked
        self.watcher.timer.stop()
        if locked:
            self.dota_timer.stop()
            self.live_timer.stop()
            self.pending.clear()
        else:
            self.watcher.timer.start()
            action = self.settings.session["unlock"]
            if action == "keep":
                action = self.settings.session["lock"]
            if self.settings.enabled and action not in ("restore", "keep"):
                self.event_action = action
                # An explicit profile means its saved colors, even for the same name.
                self.current = False
        self.idle = self.idle_target()
        self.apply_policy()

    def idle_target(self):
        if not self.settings.enabled:
            return None
        if self.locked and self.settings.session["lock"] != "keep":
            return "lock"
        if not self.settings.idle_enabled:
            return None
        if self.settings.idle_screen:
            if self.settings.output.devices["keyboard"] and self.screen and self.screen.off:
                return "keyboard"
            return None
        try:
            return "all" if idle_seconds() >= self.settings.idle_minutes * 60 else None
        except (OSError, AttributeError):
            return None

    def check_idle(self):
        target = self.idle_target()
        if target != self.idle:
            self.idle = target
            self.apply_policy()

    def restore_geometry(self):
        if not self.settings.remember_window:
            return
        try:
            if not self.geometry_path.exists():
                legacy = self.geometry_path.with_suffix(".bin")
                if legacy.is_file() and self.editor.restoreGeometry(legacy.read_bytes()) and self.save_geometry():
                    legacy.unlink()
                return
            window = read_json(self.geometry_path)
        except (OSError, ValueError):
            self.editor.status.setText("Не удалось восстановить положение окна.", "error")
            return
        if (not isinstance(window, dict)
                or any(type(window.get(k)) is not int or abs(window[k]) > 100000 for k in ("x", "y"))
                or any(type(window.get(k)) is not int or not 1 <= window[k] <= 32768 for k in ("width", "height"))):
            return
        rect = QRect(window["x"], window["y"], window["width"], window["height"])
        screen = QApplication.screenAt(rect.center()) or QApplication.primaryScreen()
        # Leave room for the title bar when a monitor has been disconnected.
        area = screen.availableGeometry().adjusted(0, 32, 0, 0)
        rect.setSize(rect.size().boundedTo(area.size()))
        rect.moveLeft(max(area.left(), min(rect.left(), area.right() - rect.width() + 1)))
        rect.moveTop(max(area.top(), min(rect.top(), area.bottom() - rect.height() + 1)))
        self.editor.setGeometry(rect)
        if window.get("maximized") is True:
            self.editor.setWindowState(Qt.WindowState.WindowMaximized)

    def save_geometry(self):
        try:
            if not self.settings.remember_window:
                self.geometry_path.unlink(missing_ok=True)
                self.geometry_path.with_suffix(".bin").unlink(missing_ok=True)
                return False
            rect = self.editor.normalGeometry()
            if self.editor.isMinimized() or not rect.isValid():
                return False
            write_json(self.geometry_path, {
                "x": rect.x(), "y": rect.y(), "width": rect.width(), "height": rect.height(),
                "maximized": self.editor.isMaximized(),
            })
            return True
        except OSError:
            self.editor.status.setText("Не удалось сохранить положение окна.", "error")
            return False

    def queue_preview(self, device):
        if (not self.locked and self.settings.live and self.settings.enabled and self.settings.output.devices[device]
                and self.current == self.editor.active):
            self.pending.add(device)
            if not self.live_timer.isActive():
                self.live_timer.start(65)

    def flush_preview(self):
        pending, self.pending = self.pending, set()
        if self.settings.live and self.current == self.editor.active:
            for device in pending:
                self.send_device(device, live=True)

    def foreground(self, process):
        if self.locked:
            return
        if (self.settings.resolve(process) != self.settings.resolve(self.process)
                or self.dota and process.casefold() == "dota2.exe" and self.process.casefold() != "dota2.exe"):
            self.event_action = None
        self.process = process
        if process:
            self.recent = [process] + [x for x in self.recent if x != process][:14]
        self.apply_policy()

    def check_connections(self):
        policy = self.policy_seq

        def checked(reply):
            if self.editor.isVisible():
                self.editor.show_connections({} if isinstance(reply, Exception) else reply)
            if self.recovering and policy == self.policy_seq and not isinstance(reply, Exception):
                title, devices, revision, text, tone = self.recovering
                if (not reply.get("sleeping") and not reply.get("errors")
                        and not ("keyboard" in devices and reply.get("keyboard_pending"))
                        and devices.issubset(reply.get("connected", []))):
                    self.recovering = None
                    self.tray.setToolTip(f"{EDITOR_TITLE} · {title}")
                    if self.editor.status.revision == revision:
                        self.editor.status.setText(text, tone)
                elif reply.get("errors", {}).get("keyboard") and self.editor.status.revision == revision:
                    self.editor.status.setText("Клавиатура: " + reply["errors"]["keyboard"], "error")
                    self.recovering = title, devices, self.editor.status.revision, text, tone

        self.dispatch({"op": "status"}, checked, stream="status")

    def dispatch(self, message, callback, *, stream=None):
        if self.io is not None:
            self.io.submit(message, callback, stream=stream)
            return True
        try:
            reply = request(message)
        except (RuntimeError, ValueError, OSError) as error:
            callback(error)
            return False
        callback(reply)
        return True

    def policy_profile(self):
        if self.event_action:
            return self.settings.session_profile(self.event_action)
        return self.settings.resolve(self.process)

    def transmit(self, message, *, policy=False, live=False, saved=False, accepted=None):
        self.sequence += 1
        seq = self.sequence
        if policy:
            self.policy_seq = seq
            self.recovering = None
        if "base" in message:
            self.base_seq = seq
        name = self.policy_profile()
        title = name or "Выключено"
        tone = "ok"
        if not policy:
            if self.editor.dirty:
                text, tone = "Применено на устройстве · изменения не сохранены", "warning"
            else:
                text = "Настройки устройства применены."
        elif self.idle:
            title = {"lock": "Экран заблокирован", "keyboard": "Клавиатура погашена",
                     "all": "Бездействие"}[self.idle]
            text = title if self.locked else title + " · подсветка восстановится автоматически."
        elif message["op"] == "device":
            text = "Подсветка клавиатуры восстановлена."
        else:
            enabled = [self.settings.output.devices[d] for d in DEVICES]
            targets = "ко всем устройствам" if all(enabled) else "к выбранным устройствам"
            text = f"Профиль «{name}» применён {targets}." if name else "Подсветка выключена."
            if not any(enabled):
                title = "Нет устройств"
                text, tone = "Управление всеми устройствами отключено.", "warning"
        prefix = "Сохранено. " if saved else ""
        status = self.editor.status
        if self.io and not live:
            status.setText(prefix + "Отправка…")
        revision = status.revision

        def received(reply):
            failed = isinstance(reply, Exception)
            if not failed and accepted is not None:
                accepted(reply["errors"])
            if seq == self.base_seq:
                self.power_ready = not failed and reply.get("power_ready", False)
                if failed:
                    self.sync_base = True
            if failed and policy and self.io and (seq == self.policy_seq or seq == self.base_seq):
                self.current = False
                self.retry.start(4000)
            if seq == self.policy_seq:
                shown = "Нет связи" if failed else title
                if not failed and reply["errors"]:
                    shown += " · ошибка"
                self.tray.setToolTip(f"{EDITOR_TITLE} · {shown}")
            if seq != self.sequence:
                return
            if failed:
                status.setText(prefix + str(reply), "error")
            elif reply["errors"]:
                details = "; ".join(f"{DEVICES.get(k, k)}: {v}" for k, v in reply["errors"].items())
                status.setText(prefix + "Повторная попытка: " + details, "error")
                devices = set(reply["errors"])
                if reply.get("keyboard_pending"):
                    devices.add("keyboard")
                self.recovering = title, devices, status.revision, "Связь с устройствами восстановлена.", "ok"
            elif "power" in message and not self.power_ready:
                status.setText("Для профилей событий обнови службу Windows вместе с редактором.", "warning")
            elif reply.get("keyboard_pending") and status.revision == revision:
                status.setText(prefix + "Клавиатура подключается. Изменения в очереди.", "warning")
                self.recovering = title, {"keyboard"}, status.revision, prefix + text, tone
            elif status.revision == revision:
                status.setText(prefix + text, tone)

        return self.dispatch(message, received, stream=message["device"] if live else None)

    def apply_policy(self, force=False, *, saved=False):
        if self.sync_base:
            self.event_action = None
        name = self.policy_profile()
        same = self.current == name and not force and not self.sync_base
        if same and self.idle == self.sent_idle:
            self.update_dota()
            return
        if not same:
            self.live_timer.stop()
            self.pending.clear()
        scenes = self.editor.scenes
        off = Scene.solid("#000000")
        # Idle is temporary. Keep the last applied per-device edits for wake, never in boot.json.
        scene = self.applied if same else (scenes[name] if name else off).for_output(self.settings.lengths)
        frame = scene
        if self.idle == "lock":
            target = self.settings.session_profile(self.settings.session["lock"])
            frame = (scenes[target] if target else off).for_output(self.settings.lengths)
        elif self.idle == "all":
            frame = off.for_output(self.settings.lengths)
        elif self.idle == "keyboard":
            frame = deepcopy(scene)
            frame.brightness["keyboard"] = 0
            frame.effects["keyboard"] = "static"
        msg = {"op": "profile", "scene": vars(frame)}
        if same and {self.idle, self.sent_idle} <= {None, "keyboard"}:
            msg.update(op="device", device="keyboard")
        if "wake" in self.settings.power and (self.idle or self.sent_idle):
            msg["temporary"] = self.idle is not None
        if self.sync_base:
            base = scenes[self.settings.default] if self.settings.enabled else off
            msg["base"] = vars(base.for_output(self.settings.lengths))
            msg["output"] = asdict(self.settings.output)
            power = self.settings.power_frames(scenes)
            if power:
                msg["power"] = power
        # "Keep" adopts an already running lock profile without restarting its animation.
        keep = (self.sent_idle == "lock" and self.idle is None and not self.sync_base
                and self.settings.session["unlock"] == "keep"
                and self.event_action == self.settings.session["lock"] and "temporary" not in msg)
        if not keep and not self.transmit(msg, policy=True, saved=saved):
            self.retry.start(4000)
            return
        self.retry.stop()
        self.sync_base = False
        self.current = name
        self.sent_idle = self.idle
        self.dota_frame = None
        self.dota_retry = 0
        if not same:
            self.applied = deepcopy(scene)
            self.live_devices.clear()
        if keep:
            self.sequence += 1
            self.policy_seq = self.sequence
            self.recovering = None
            title = name or "Выключено"
            self.tray.setToolTip(f"{EDITOR_TITLE} · {title}")
            self.editor.status.setText(title)
        self.update_dota()

    def send_device(self, device, *, live=False):
        self.pending.discard(device)
        if self.locked:
            return
        if not self.settings.output.devices[device]:
            self.editor.status.setText("Управление отключено в разделе «Устройства».", "warning")
            return
        if not self.settings.enabled:
            self.editor.status.setText("Подсветка выключена. Выбери профиль или включи её в разделе «События».", "warning")
            return
        if self.idle in ("all", device):
            self.check_idle()
            if self.idle in ("all", device):
                return
        scene = deepcopy(self.editor.scene.for_output(self.settings.lengths))
        applied = self.applied

        def accepted(errors):
            if applied is None or applied is not self.applied:
                return
            # A device error leaves the frame scheduled for retry in Engine.
            if live:
                self.live_devices.add(device)
            if errors:
                return
            if not live:
                self.live_devices.discard(device)
            if device == "keyboard":
                self.dota_frame = None
            for zone in DEVICE_ZONES[device]:
                applied.colors[zone] = scene.colors[zone].copy()
            for field in ("brightness", "effects", "masks", "gradients"):
                target, source = getattr(applied, field), getattr(scene, field)
                if device in source:
                    target[device] = deepcopy(source[device])
                else:
                    target.pop(device, None)

        self.transmit({"op": "device", "device": device, "scene": vars(scene)}, live=live, accepted=accepted)

    def on_save(self, name):
        if name == self.settings.default or "profile:" + name in self.settings.power.values():
            self.sync_base = True
        if self.sync_base or name == self.current:
            self.apply_policy(force=True, saved=True)

    def change(self, settings):
        try:
            settings.save(self.path)
        except OSError as e:
            QMessageBox.warning(self.editor, "Настройки", str(e))
            return False
        self.settings = settings
        self.editor.update_output_controls(settings)
        self.idle = self.idle_target()
        if not self.editor.dirty and self.editor.active != settings.default:
            self.editor.show_profile(settings.default)
        self.sync_base = True
        self.apply_policy()
        return True

    def select(self, name):
        settings = deepcopy(self.settings)
        settings.default = name
        settings.enabled = True
        return self.change(settings)

    def configure(self):
        if self.dialog is not None:
            if self.dialog.isMinimized():
                self.dialog.showNormal()
            self.dialog.raise_()
            self.dialog.activateWindow()
            return
        library = Library(self.editor.scenes, self.settings, self.editor.recent)
        rules = RulesPage(self.editor, library.settings, self.recent)
        self.dialog = SettingsDialog(self.editor, library, rules, self.commit)
        try:
            self.dialog.exec()
        finally:
            self.dialog.deleteLater()
            self.dialog = None

    def commit(self, library, old_startup, new_startup):
        editor = self.editor
        previous = Library(editor.scenes, self.settings, editor.recent)
        if old_startup != new_startup:
            set_startup(new_startup)
        try:
            library.commit(self.path.parent, previous)
        except (OSError, ValueError):
            if old_startup != new_startup:
                set_startup(old_startup)
            raise
        self.settings = library.settings
        editor.recent = library.recent
        editor.update_history()
        editor.scenes = library.scenes
        editor.profiles.clear()
        editor.profiles.addItems(profile_names(editor.scenes))
        editor.profiles.setCurrentText(editor.active)
        editor.set_lengths(self.settings.lengths)
        if library.restored or (not editor.dirty and editor.active != self.settings.default):
            editor.show_profile(self.settings.default)
        self.apply_preferences()
        self.save_geometry()
        editor.refresh()
        self.sync_base = True
        self.apply_policy()
        if editor.dirty and self.settings.live:
            for device in self.settings.output.devices:
                self.queue_preview(device)

    def populate(self):
        self.profile_menu.clear()
        for name in profile_names(self.editor.scenes):
            action = self.profile_menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(name == self.settings.default)
            action.triggered.connect(lambda checked=False, n=name: self.tray_select(n))

    def leave_settings(self):
        # Never dismiss an outstanding confirmation, file picker or effect editor.
        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not self.dialog:
            modal.raise_()
            modal.activateWindow()
            return False
        return self.dialog is None or self.dialog.close_for_tray()

    def tray_select(self, name):
        # Saving a restored library can remove the profile selected in the old menu.
        if self.leave_settings() and name in self.editor.scenes:
            self.select(name)

    def show(self):
        if not self.leave_settings():
            return
        if self.editor.isMaximized():
            self.editor.showMaximized()
        else:
            self.editor.showNormal()
        self.editor.raise_()
        self.editor.activateWindow()

    def clicked(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show()

    def quit(self):
        # Explicit tray exit discards drafts; the window's close button keeps its own policy.
        if self.dialog is not None:
            self.dialog.reject()
        QApplication.exit(0)

    def stop(self):
        self.save_geometry()
        self.live_timer.stop()
        self.pending.clear()
        self.idle_timer.stop()
        if self.io:
            self.editor.hide()
            self.tray.hide()
            self.io.finish_edits()
        if self.screen is not None:
            self.screen.close()
            self.screen = None
        self.idle = None
        self.watcher.close()
        self.tray.hide()
        self.process = ""
        if self.dota:
            self.dota.close()
            self.dota = None
        if not self.locked and (self.event_action or self.dota_frame is not None or self.sent_idle
                                or self.current and self.current != self.settings.default):
            self.event_action = None
            self.dota_retry = 0
            self.apply_policy()
        if not self.locked and self.live_devices and self.settings.enabled:
            # Revert only live previews. Preserve explicit Apply on other devices and never touch boot.json.
            scene = self.editor.scenes[self.settings.default].for_output(self.settings.lengths)
            for device in self.live_devices:
                self.transmit({"op": "device", "device": device, "scene": vars(scene)})
            self.live_devices.clear()
        self.dota_timer.stop()
        if self.io:
            self.io.close()
