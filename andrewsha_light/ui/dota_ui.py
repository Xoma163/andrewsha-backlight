"""Windows settings for Dota 2. Only explicit CFG creation writes before Save."""

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QVBoxLayout

from ..core.dota import Match, Slot, overlay
from ..core.profiles import Scene, profile_names
from ..windows.dota_gsi import cfg_path, cfg_ready, install_cfg
from ..windows.dota_heroes import ALIASES, HERO_NAMES
from ..windows.dota_keys import SCAN_CODES
from ..windows.dota_paths import find_games, is_game, remember_game
from .app import StatusLabel, button, label
from .combo import ComboBox, HintList
from .effects_ui import EffectPreview
from .settings_ui import SettingsCheckBox, note, row

LAUNCH_OPTION = "-gamestateintegration"
KEY_HELP = "Нажми на слот, затем на клавишу. ПКМ — очистить. Слоты 7 и 8 — нейтральный предмет и телепорт."


class KeyButton(QPushButton):
    picked = Signal(str)

    def __init__(self, title):
        super().__init__()
        self.binding = ""
        self.setAccessibleName(title)
        self.setToolTip(f"{title}. Нажми для назначения клавиши. ПКМ — очистить.")
        self.setAutoDefault(False)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QPushButton {padding:5px 2px}")
        self.toggled.connect(self.refresh)

    def refresh(self):
        self.setText("…" if self.isChecked() else self.binding or "—")

    def focusOutEvent(self, event):
        self.setChecked(False)
        super().focusOutEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.setChecked(False)
            self.picked.emit("")
            return
        super().mousePressEvent(event)

    def event(self, event):
        # Handle Tab and shortcut keys before Qt can move focus or trigger a dialog action.
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and self.isChecked():
            event.accept()
            if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                if event.key() == Qt.Key.Key_Escape:
                    self.setChecked(False)
                elif key := SCAN_CODES.get(event.nativeScanCode()):
                    self.setChecked(False)
                    self.picked.emit(key)
            return True
        return super().event(event)


class DotaPage:
    def __init__(self, dialog, layout):
        self.dialog = dialog
        layout.setSpacing(5)
        line = row(layout)
        line.addWidget(label("Dota 2", "title"))
        line.addSpacing(8)
        self.enabled = SettingsCheckBox("Включить подсветку")
        line.addWidget(self.enabled)
        self.status = StatusLabel()
        line.addWidget(self.status, 1)
        self.setup = note(layout, "")
        paths = row(layout)
        self.game = ComboBox(flexible=True)
        self.game.setAccessibleName("Папка Dota 2")
        self.game.setStyleSheet("ComboBox {font-size:12px; padding:8px 6px}")
        self.game.setPlaceholderText("Укажи папку dota 2 beta")
        self.game.currentIndexChanged.connect(self.check_game)
        paths.addWidget(self.game, 1)
        paths.addWidget(button("Обзор…", self.browse_game))
        self.connect_button = button("Подключить Dota 2", self.create_cfg, "primary")
        self.connect_button.setAutoDefault(False)
        self.connect_button.setStyleSheet("QPushButton#primary:disabled {background:#202a38; color:#94a3b7}")
        self.connect_button.setToolTip("Сразу создать файл в папке игры. Он нужен, чтобы Dota 2 передавала "
                                       "редактору данные о герое, здоровье и перезарядке способностей.")
        paths.addWidget(self.connect_button)
        self.timer = QTimer(dialog)
        self.timer.timeout.connect(self.refresh)
        launch = note(layout, "")
        launch.setTextFormat(Qt.TextFormat.RichText)
        launch.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                       | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        launch.setText('2. В Steam открой Dota 2 → Свойства → Параметры запуска и добавь '
                       f'<a href="copy" title="Скопировать параметр запуска" style="color:#79e9d0">{LAUNCH_OPTION}</a>.')
        launch.linkActivated.connect(self.copy_launch_option)
        note(layout, "3. Включи подсветку, назначь профиль и нажми «Сохранить». Перезапусти Dota 2.")
        self.build_heroes(layout)
        self.bindings = []
        for title, names in (("Способности", ["1", "2", "3", "4", "5", "Ульт"]),
                             ("Предметы", ["1", "2", "3", "4", "5", "6", "Нейтр.", "ТП"])):
            line = row(layout)
            line.setSpacing(5)
            caption = label(title, "tag")
            caption.setFixedWidth(90)
            line.addWidget(caption)
            for name in names:
                slot = KeyButton(f"{title}: {name}")
                slot.picked.connect(lambda key, s=slot: self.bind(s, key))
                slot.toggled.connect(self.key_prompt)
                line.addWidget(slot, 1)
                self.bindings.append(slot)
        self.key_help = note(layout, KEY_HELP)
        note(layout, "Слева — здоровье, справа — мана. F1–F12 — время до возрождения.\n"
             "Красный — запрет, затемнение — перезарядка, синий — мало маны. Готово — цвет профиля.")

    def copy_launch_option(self):
        QApplication.clipboard().setText(LAUNCH_OPTION)
        self.dialog.hint.setText(f"Скопировано: {LAUNCH_OPTION}", "ok")

    def find_game(self):
        selected = self.game.currentText()
        games = find_games(self.dialog.folder)
        self.game.clear()
        self.game.addItems([str(game) for game in games])
        if games:
            self.game.setCurrentIndex(max(0, self.game.findText(selected)))
        else:
            self.check_game()

    def browse_game(self):
        path = QFileDialog.getExistingDirectory(self.dialog, "Выбери папку dota 2 beta", self.game.currentText())
        if not path:
            return
        game = Path(path)
        if not is_game(game):
            self.dialog.hint.setText("Выбери папку «dota 2 beta» с подпапкой game/dota/cfg.", "warning")
            return
        if self.game.findText(str(game)) < 0:
            self.game.addItem(str(game))
        self.game.setCurrentIndex(self.game.findText(str(game)))
        self.dialog.hint.clear()
        self.check_game()

    def check_game(self):
        path = self.game.currentText()
        self.game.setToolTip(path)
        ready = False
        can_connect = False
        self.setup.setToolTip("")
        if not path:
            text = "Игра не найдена. Нажми «Обзор…», выбери папку «dota 2 beta» и нажми «Подключить Dota 2»."
        else:
            game = Path(path)
            self.setup.setToolTip(str(cfg_path(game)))
            try:
                ready = cfg_ready(self.dialog.folder, game)
            except (OSError, ValueError) as e:
                text = str(e)
            else:
                if ready:
                    text = "Файл подключения готов. Dota 2 сможет передавать редактору данные матча."
                else:
                    can_connect = True
                    text = "Нажми «Подключить Dota 2». Кнопка создаст файл, без которого игра не передаёт данные матча."
        self.setup.setText("1. " + text)
        self.setup.setStyleSheet("color:#79e9d0" if ready else "color:#e8bb6c" if not can_connect else "")
        self.connect_button.setVisible(not ready)
        self.connect_button.setEnabled(can_connect)

    def create_cfg(self):
        game = Path(self.game.currentText())
        try:
            install_cfg(self.dialog.folder, game)
            remember_game(self.dialog.folder, game)
        except (OSError, ValueError) as e:
            self.dialog.hint.setText(str(e), "error")
            self.check_game()
            return
        self.check_game()
        self.enabled.setChecked(True)
        self.dialog.hint.setText("Файл подключения создан. Проверь параметры запуска и сохрани настройки.", "ok")

    def refresh(self):
        ctrl = self.dialog.editor.controller
        if ctrl:
            self.status.setText(ctrl.dota_status(), "error" if ctrl.dota_error else "info")

    def reload(self):
        library = self.dialog.library
        self.options = library.settings.dota
        self.enabled.setChecked(self.options.enabled)
        for slot, key in zip(self.bindings, self.options.keys, strict=True):
            slot.binding = key
            slot.refresh()
        self.mapping = self.options.heroes
        self.profile.clear()
        self.profile.addItems(profile_names(library.scenes))
        self.profile.setCurrentText(self.dialog.editor.active)
        self.update_heroes()
        self.update_rules()
        if self.names:
            self.list.setCurrentRow(0)
        self.preview_profile()

    def key_prompt(self, active):
        self.key_help.setText("Нажмите клавишу. Esc — отмена. ПКМ — очистить слот." if active else KEY_HELP)
        self.key_help.setStyleSheet("color:#79e9d0" if active else "")

    def bind(self, slot, key):
        for other in self.bindings:
            if key and other is not slot and other.binding == key:
                other.binding = slot.binding
                other.refresh()
        slot.binding = key
        slot.refresh()
        self.collect()
        if self.demo.isChecked():
            self.preview_profile()

    def collect(self):
        self.options.enabled = self.enabled.isChecked()
        self.options.keys = [slot.binding for slot in self.bindings]

    def build_heroes(self, layout):
        top = row(layout)
        self.hero = ComboBox(flexible=True)
        self.hero.setAccessibleName("Герой Dota 2")
        self.hero.setEditable(True)
        self.hero.setInsertPolicy(ComboBox.InsertPolicy.NoInsert)
        self.hero.lineEdit().setPlaceholderText("Выбери героя")
        self.hero.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        top.addWidget(self.hero, 1)
        top.addWidget(label("+", "heading"))
        self.profile = ComboBox(flexible=True, profiles=True)
        self.profile.setAccessibleName("Профиль героя")
        self.profile.activated.connect(self.preview_profile)
        top.addWidget(self.profile, 1)
        top.addWidget(button("Назначить", self.assign))
        body = row(layout)
        left = QVBoxLayout()
        left.setSpacing(5)
        body.addLayout(left, 2)
        self.list = HintList("Пока нет привязок.\nВыбери героя и профиль,\nзатем нажми «Назначить».")
        self.list.setAccessibleName("Привязки героев Dota 2")
        self.list.setStyleSheet("QListWidget::item {padding:2px 6px}")
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self.select)
        self.hero.lineEdit().textEdited.connect(lambda: self.list.setCurrentRow(-1))
        self.hero.activated.connect(lambda: self.list.setCurrentRow(-1))
        left.addWidget(self.list, 1)
        self.remove_button = button("Удалить привязку", self.remove)
        left.addWidget(self.remove_button)
        right = QVBoxLayout()
        right.setSpacing(5)
        body.addLayout(right, 3)
        heading = row(right)
        heading.addWidget(label("Предпросмотр", "tag"), 1)
        self.demo = SettingsCheckBox("Пример в матче")
        self.demo.toggled.connect(self.preview_profile)
        heading.addWidget(self.demo)
        self.preview = EffectPreview("keyboard", Scene.solid("#000000").effect_cells("keyboard"), 15)
        self.preview.setMinimumSize(250, 108)
        self.preview.hide()
        right.addWidget(self.preview)
        self.description = note(right, "")
        right.addStretch()

    def update_heroes(self):
        ctrl = self.dialog.editor.controller
        sample = ctrl.dota.latest if ctrl and ctrl.dota else None
        heroes = HERO_NAMES.keys() | self.mapping.keys()
        if sample and sample[1]:
            heroes.add(sample[1].hero)
        current = self.hero.currentText()
        self.hero.clear()
        self.heroes = {HERO_NAMES.get(h, h).casefold(): h for h in heroes}
        self.heroes.update({alias: h for h, aliases in ALIASES.items() for alias in aliases.split()})
        self.hero.addItems(sorted(HERO_NAMES.get(h, h) for h in heroes))
        self.hero.setCurrentText(current)

    def update_rules(self):
        self.list.clear()
        self.remove_button.setEnabled(False)
        self.names = sorted(self.mapping, key=lambda h: HERO_NAMES.get(h, h))
        for hero in self.names:
            text = f"{HERO_NAMES.get(hero, hero)}\n{self.mapping[hero]}"
            self.list.addItem(text)
            self.list.item(self.list.count() - 1).setToolTip(text)

    def select(self, index):
        self.remove_button.setEnabled(index >= 0)
        if index >= 0:
            hero = self.names[index]
            self.hero.setCurrentText(HERO_NAMES.get(hero, hero))
            self.profile.setCurrentText(self.mapping[hero])
            self.preview_profile()

    def assign(self):
        query = self.hero.currentText().casefold().strip()
        hero = self.heroes.get(query)
        if not hero:
            self.dialog.hint.setText("Выбери героя из списка.", "warning")
            return
        self.mapping[hero] = self.profile.currentText()
        self.update_rules()
        self.list.setCurrentRow(self.names.index(hero))
        self.dialog.hint.setText("Нажми «Сохранить», чтобы применить привязки.", "ok")

    def remove(self):
        index = self.list.currentRow()
        if index >= 0:
            del self.mapping[self.names[index]]
            self.update_rules()
            self.dialog.hint.setText("Привязка будет удалена после сохранения.", "warning")

    def preview_profile(self):
        profile = self.profile.currentText()
        self.preview.timer.stop()
        self.preview.setVisible(bool(profile))
        self.demo.setEnabled(bool(profile))
        if not profile:
            self.description.setText("Выбери профиль клавиатуры.")
            return
        scene = self.dialog.library.scenes[profile]
        if self.demo.isChecked():
            match = Match("example", "", 0.65, 0.4, True, 0, 0, {
                0: Slot("example", 0, 0, False, True), 1: Slot("example", 7, 10, False, False),
            })
            scene = overlay(scene, match, self.options.keys)
            self.description.setText("Здоровье 65%, мана 40%. На первую способность не хватает маны, "
                                     "вторая перезаряжается.")
        else:
            self.description.setText("В матче меняется только клавиатура. Без привязки действует обычная подсветка.")
        self.preview.interval = round(1000 / self.dialog.fps["keyboard"].currentData())
        self.preview.display(scene)
        if self.dialog.stack.currentIndex() != self.dialog.dota_index:
            self.preview.timer.stop()
