"""Choose and preview an effect on a private copy of the selected LEDs."""

from copy import deepcopy
from time import perf_counter

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..core.effects import animate, gradient_color
from ..core.profiles import (
    DEFAULT_PALETTE,
    DEFAULT_TRANSITION_MS,
    DEVICE_ZONES,
    GRADIENT_MODES,
    GRADIENT_PRESETS,
    HEX,
    MAX_STOPS,
    MONITOR_PRESETS,
    OWN_COLORS,
    effects_for,
)
from .color_dialog import choose_color
from .combo import ComboBox
from .keyboard import layout, strips

DESCRIPTIONS = {
    "static": "Светодиоды постоянно светятся выбранными цветами.",
    "breath": "Выбранные цвета плавно гаснут и снова набирают яркость.",
    "aurora": "Зелёные, синие и фиолетовые переливы движутся вдоль подсветки.",
    "fire": "Тёплые всполохи меняются от тёмно-красного до золотистого.",
    "scanner": "Светлая полоса движется от края до края и обратно.",
    "ripples": "Волны яркости расходятся от центра к краям.",
    "meteor": "Яркая точка с затухающим следом проходит вдоль обеих полос.",
    "double_meteor": "Две яркие точки движутся друг за другом на равном расстоянии.",
    "stars": "Отдельные огоньки вспыхивают и медленно гаснут.",
    "rain": "Цветные дорожки бегут по полосам сверху вниз.",
    "cycle": "Все выбранные позиции одновременно проходят цвета спектра.",
    "rainbow": "Цвета спектра движутся вдоль обеих полос.",
}


def rear_color(scene, data, index, elapsed):
    effect = scene.effects["monitor"]
    if effect in MONITOR_PRESETS and not scene.animated("monitor"):
        hue = (elapsed / 10 - (index / 46 if effect == "rainbow" else 0)) % 1
        return QColor.fromHsvF(hue, 1, scene.brightness["monitor"] / 100)
    return QColor(*data[3 * index:3 * index + 3])


class EffectPreview(QWidget):
    def __init__(self, device, cells, fps):
        super().__init__()
        self.device = device
        self.cells = cells
        self.setMinimumHeight(164)
        self.setMinimumWidth(558)
        self.start = perf_counter()
        self.interval = round(1000 / fps)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)

    def display(self, scene, restart=False):
        self.scene = scene
        if restart:
            self.start = perf_counter()
        if scene.effects[self.device] != "static" and scene.brightness[self.device]:
            self.timer.start(self.interval)
        else:
            self.timer.stop()
        self.update()

    def preview_cells(self):
        w, h = self.width(), self.height()
        if self.scene.effects[self.device] == "gradient":
            h -= 16
        if self.device == "keyboard":
            for key, rect in layout(w, h).items():
                yield "keys", key, rect
            for zone, rect in strips(w, h).items():
                pitch = rect.height() / 9
                for i in range(9):
                    yield zone, i, QRectF(rect.left(), rect.top() + i * pitch + 1, rect.width(), pitch - 2)
            return
        if self.device == "monitor":
            pitch = (w / 2 - 70) / 46
            for i in range(46):
                x = w / 2 + 54 + i * pitch
                y = h / 2 - 12 + (22.5 - i) * 1.7
                for left in (x, w - x - pitch):
                    yield "rear", i, QRectF(left, y, pitch - 1, 24)
            return
        zones = DEVICE_ZONES[self.device]
        for row, zone in enumerate(zones):
            count = len(self.scene.colors[zone])
            pitch = (w - 112) / count
            y = (row + 0.5) * (h - 20) / len(zones) + 10
            for i in range(count):
                yield zone, i, QRectF(96 + i * pitch, y - 12, pitch - min(3, pitch * .15), 24)

    def paintEvent(self, event):
        elapsed = perf_counter() - self.start
        frame = animate(self.scene, self.device, elapsed)
        data = {zone: frame.rgb(zone) for zone in DEVICE_ZONES[self.device]}
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor("#2b394c"))
        p.setBrush(QColor("#090e16"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        if self.device == "monitor":
            p.setPen(QColor(*data["logo"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "AORUS")
        for zone, i, rect in self.preview_cells():
            if i == 0 and self.device in ("case", "memory"):
                name = zone.upper().replace("ARGB", "JARGB ") if self.device == "case" else (
                    "Планка 1" if zone == "ram71" else "Планка 2")
                p.setPen(QColor("#a5b2c6"))
                p.drawText(QRectF(8, rect.top(), 80, 24), Qt.AlignmentFlag.AlignCenter, name)
            rgb = data[zone]
            color = (rear_color(frame, rgb, i, elapsed) if zone == "rear"
                     else QColor(*rgb[3 * i:3 * i + 3]))
            selected = (zone, i) in self.cells
            p.setPen(Qt.PenStyle.NoPen)
            if selected and rect.width() > 6:
                p.setBrush(QColor(color.red(), color.green(), color.blue(), 36))
                p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 5, 5)
            if not selected:
                p.setBrush(QColor("#192331"))
                p.drawRoundedRect(rect, 3, 3)
                rect = rect.adjusted(0, rect.height() * .72, 0, 0)
            elif rect.width() > 6:
                p.setPen(QColor(255, 255, 255, 80))
            p.setBrush(color)
            radius = min(3, rect.width() / 2)
            p.drawRoundedRect(rect, radius, radius)
        if self.scene.effects[self.device] == "gradient":
            settings = self.scene.gradients[self.device]
            colors, duration = settings["colors"], settings["transition_ms"]
            width = self.width() - 48
            gradient = QLinearGradient(15, 0, 15 + width, 0)
            for i, color in enumerate(colors + colors[:1]):
                gradient.setColorAt(i / len(colors), QColor(color))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(gradient)
            p.drawRoundedRect(QRectF(15, self.height() - 15, width, 5), 2, 2)
            position = elapsed * 1000 / duration % len(colors) / len(colors)
            p.setBrush(QColor(gradient_color(colors, duration, elapsed)))
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            p.drawRoundedRect(QRectF(10 + position * width, self.height() - 18, 11, 11), 5, 5)
            p.drawRoundedRect(QRectF(self.width() - 25, self.height() - 18, 11, 11), 3, 3)
        p.end()


class EffectsDialog(QDialog):
    def __init__(self, parent, device, title, cells, saved, fps):
        super().__init__(parent)
        self.setWindowTitle(f"Эффекты · {title} · andrewsha-light")
        self.device = device
        self.cells = cells
        self.draft = deepcopy(parent.scene)
        self.lengths = parent.lengths.copy()
        self.effect = self.draft.effects[device]
        # Preserve saved indices beyond shortened strips when editing other settings.
        self.replace_mask = (self.effect == "static"
                             or self.draft.for_output(self.lengths).effect_cells(device) != cells)
        self.base_color = None
        self.valid_hex = True
        settings = self.draft.gradients.get(device, {})
        self.colors = list(settings.get("colors", DEFAULT_PALETTE))
        self.index = 0
        outer = QHBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(20)
        menu = QVBoxLayout()
        menu.setSpacing(6)
        outer.addLayout(menu)
        root = QVBoxLayout()
        outer.addLayout(root, 1)
        root.setSpacing(10)

        def row(layout=root):
            line = QHBoxLayout()
            line.setSpacing(8)
            layout.addLayout(line)
            return line

        def button(line, text, callback):
            control = QPushButton(text)
            control.setAutoDefault(False)
            control.setCursor(Qt.CursorShape.PointingHandCursor)
            control.clicked.connect(callback)
            line.addWidget(control)
            return control

        heading = QLabel("Эффекты")
        heading.setObjectName("heading")
        menu.addWidget(heading)
        menu.addSpacing(4)
        self.choices = {}
        for key, name in effects_for(device).items():
            if key == "meteor":
                subheading = QLabel("Монитор")
                subheading.setObjectName("muted")
                menu.addWidget(subheading)
            choice = button(menu, name, lambda checked=False, k=key: self.set_effect(k))
            choice.setObjectName("zone")
            choice.setFixedSize(192, 36)
            choice.setCheckable(True)
            self.choices[key] = choice
        menu.addStretch()
        header = row()
        device_label = QLabel(title)
        device_label.setObjectName("heading")
        header.addWidget(device_label)
        header.addStretch()
        count = QLabel(f"Выделено: {len(cells)} LED")
        count.setObjectName("tag")
        header.addWidget(count)
        self.preview = EffectPreview(device, cells, fps)
        root.addWidget(self.preview, 1)
        dim = row()
        dim.addWidget(QLabel("Яркость устройства"))
        self.brightness = QSlider(Qt.Orientation.Horizontal)
        self.brightness.setAccessibleName("Яркость устройства")
        self.brightness.setRange(0, 100)
        self.brightness.setValue(self.draft.brightness[device])
        self.brightness.valueChanged.connect(self.update_preview)
        dim.addWidget(self.brightness, 1)
        self.percent = QLabel()
        self.percent.setFixedWidth(48)
        dim.addWidget(self.percent)

        self.description = QLabel()
        self.description.setWordWrap(True)
        root.addWidget(self.description)
        self.color_button = button(root, "Цвет выделенных…", self.pick_base)
        self.gradient = QWidget()
        root.addWidget(self.gradient)
        palette = QVBoxLayout(self.gradient)
        palette.setContentsMargins(0, 0, 0, 0)
        palette.setSpacing(9)
        modes = row(palette)
        self.modes = {}
        for mode, name in GRADIENT_MODES.items():
            control = button(modes, name, lambda checked=False, m=mode: self.set_mode(m))
            control.setCheckable(True)
            control.setObjectName("tab")
            self.modes[mode] = control

        top = row(palette)
        title = QLabel("Палитра")
        title.setObjectName("heading")
        top.addWidget(title)
        self.presets = ComboBox(profiles=True)
        self.presets.setAccessibleName("Палитра")
        self.presets.setFixedWidth(350)
        self.presets.addItem("Своя палитра")
        self.palettes = [tuple(self.colors)]
        for name, colors in [*GRADIENT_PRESETS.items(), *saved]:
            if tuple(colors) not in self.palettes[1:]:
                self.presets.addItem(name)
                self.palettes.append(tuple(colors))
        self.presets.activated.connect(self.load_palette)
        top.addStretch()
        top.addWidget(self.presets)
        stops = row(palette)
        self.chips = []
        for i in range(MAX_STOPS):
            chip = button(stops, "", lambda checked=False, n=i: self.select(n))
            chip.setFixedSize(38, 38)
            chip.setAccessibleName(f"Цвет {i + 1}")
            self.chips.append(chip)
        self.add = button(stops, "+", lambda: self.pick(add=True))
        self.add.setToolTip("Добавить цвет в конец палитры")
        stops.addStretch()

        edit = row(palette)
        self.hex = QLineEdit()
        self.hex.setAccessibleName("HEX выбранного цвета")
        self.hex.setMaxLength(7)
        self.hex.setFixedWidth(103)
        self.hex.textEdited.connect(self.edit_hex)
        self.hex.returnPressed.connect(self.confirm)
        edit.addWidget(self.hex)
        button(edit, "Выбрать цвет…", self.pick)
        edit.addStretch()
        self.left = button(edit, "←", lambda: self.move_stop(-1))
        self.right = button(edit, "→", lambda: self.move_stop(1))
        self.left.setToolTip("Переместить цвет влево")
        self.right.setToolTip("Переместить цвет вправо")
        self.remove = button(edit, "Удалить", self.remove_stop)

        speed = row(palette)
        speed.addWidget(QLabel("Переход между цветами"))
        self.duration = QSlider(Qt.Orientation.Horizontal)
        self.duration.setAccessibleName("Длительность перехода в десятых долях секунды")
        self.duration.setRange(5, 300)
        self.duration.setValue(round(settings.get("transition_ms", DEFAULT_TRANSITION_MS) / 100))
        self.duration.valueChanged.connect(self.update_speed)
        speed.addWidget(self.duration, 1)
        self.seconds = QLabel()
        self.seconds.setFixedWidth(56)
        speed.addWidget(self.seconds)
        self.direction = QWidget()
        palette.addWidget(self.direction)
        angles = QVBoxLayout(self.direction)
        angles.setContentsMargins(0, 0, 0, 0)
        direction = row(angles)
        direction.addWidget(QLabel("Угол волны"))
        self.angle = QSlider(Qt.Orientation.Horizontal)
        self.angle.setAccessibleName("Угол волны в градусах")
        self.angle.setRange(0, 359)
        self.angle.setValue(settings.get("angle", 0))
        direction.addWidget(self.angle, 1)
        self.degrees = QLabel()
        self.degrees.setFixedWidth(56)
        direction.addWidget(self.degrees)
        self.angle.valueChanged.connect(self.update_angle)
        arrows = row(angles)
        self.arrows = {}
        for i, arrow in enumerate("→↘↓↙←↖↑↗"):
            angle = i * 45
            control = button(arrows, arrow, lambda checked=False, a=angle: self.angle.setValue(a))
            control.setAccessibleName(f"Направление волны: {angle}°")
            control.setToolTip(f"{angle}°")
            self.arrows[angle] = control
        bottom = row()
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        bottom.addWidget(self.hint)
        bottom.addStretch()
        button(bottom, "Отмена", self.reject)
        self.done_button = button(bottom, "Готово", self.confirm)
        self.done_button.setObjectName("primary")
        self.set_mode(settings.get("mode", "fade"))
        self.update_angle(self.angle.value())
        self.select(0)
        self.set_effect(self.effect)
        self.resize(840, 610)

    def set_effect(self, effect):
        self.effect = effect
        for key, choice in self.choices.items():
            choice.setChecked(key == effect)
        if effect != "gradient":
            self.gradient.hide()
        self.description.setVisible(effect != "gradient")
        self.description.setText(DESCRIPTIONS.get(effect, ""))
        self.color_button.setVisible(effect not in OWN_COLORS)
        if effect == "gradient":
            self.gradient.show()
        self.update_hint()
        self.update_preview(restart=True)

    def pick_base(self):
        zone, i = min(self.cells)
        color = choose_color(QColor(self.base_color or self.draft.colors[zone][i]), self,
                             "Цвет выделенных светодиодов")
        if color.isValid():
            self.base_color = color.name()
            self.color_button.setText(f"Цвет выделенных · {self.base_color.upper()}…")
            self.update_preview()

    def result_scene(self):
        scene = deepcopy(self.draft)
        device = self.device
        if self.effect == "static":
            if scene.effects[device] != "static":
                scene.masks.pop(device, None)
        elif self.replace_mask:
            scene.set_effect_cells(device, self.cells)
        scene.effects[device] = self.effect
        if self.effect == "gradient":
            scene.gradients[device] = self.settings()
        if self.effect not in OWN_COLORS and self.base_color:
            for zone, i in self.cells:
                scene.colors[zone][i] = self.base_color
        scene.brightness[device] = self.brightness.value()
        return scene

    def update_preview(self, *, restart=False):
        self.percent.setText(f"{self.brightness.value()}%")
        self.preview.display(self.result_scene().for_output(self.lengths), restart)

    def set_mode(self, mode):
        for key, control in self.modes.items():
            control.setChecked(key == mode)
        self.wave = mode == "wave"
        self.direction.setVisible(self.wave)
        self.update_preview()
        self.update_hint()

    def settings(self):
        result = {"colors": self.colors.copy(), "transition_ms": self.duration.value() * 100}
        if self.wave:
            result["mode"] = "wave"
        if self.wave or self.angle.value():
            result["angle"] = self.angle.value()
        return result

    def update_angle(self, angle):
        self.degrees.setText(f"{angle}°")
        for degrees, control in self.arrows.items():
            control.setStyleSheet("background:#193638;color:#8defd8;border-color:#68e6ca" if degrees == angle else "")
        self.update_preview()

    def update_speed(self):
        self.seconds.setText(f"{self.duration.value() / 10:.1f} с".replace(".", ","))
        self.update_preview(restart=True)

    def load_palette(self, index):
        self.colors = list(self.palettes[index])
        self.select(0)

    def select(self, index):
        self.index = index
        self.valid_hex = True
        self.hex.setText(self.colors[index].upper())
        self.refresh()

    def refresh(self):
        colors = tuple(self.colors)
        if colors not in self.palettes[1:]:
            self.palettes[0] = colors
            self.presets.setCurrentIndex(0)
        else:
            self.presets.setCurrentIndex(self.palettes.index(colors, 1))
        for i, chip in enumerate(self.chips):
            chip.setVisible(i < len(colors))
            if i < len(colors):
                border = "3px solid #ffffff" if i == self.index else "1px solid #52647a"
                chip.setStyleSheet(f"background:{colors[i]};border:{border};border-radius:8px")
                chip.setToolTip(colors[i].upper())
        self.left.setEnabled(self.index > 0)
        self.right.setEnabled(self.index < len(colors) - 1)
        self.add.setEnabled(len(colors) < MAX_STOPS)
        self.remove.setEnabled(len(colors) > 2)
        self.update_hint()
        self.update_speed()

    def update_hint(self):
        if self.effect != "gradient":
            self.done_button.setEnabled(True)
            if self.effect in MONITOR_PRESETS:
                text = "Встроенный эффект · примерный вид" if len(self.cells) == 46 else "Программный эффект"
            else:
                text = "Собственная палитра эффекта" if self.effect in OWN_COLORS else "Используются цвета выделенных LED"
            self.hint.setText(text)
            return
        self.done_button.setEnabled(self.valid_hex)
        self.hint.setText("Введи цвет в формате #RRGGBB." if not self.valid_hex else
                          "0° — вправо, 90° — вниз. Шаг стрелок — 45°." if self.wave else
                          "Выделенные LED меняют цвет одновременно.")

    def edit_hex(self, text):
        color = "#" + text.strip().removeprefix("#").lower()
        self.valid_hex = bool(HEX.fullmatch(color))
        if self.valid_hex:
            self.colors[self.index] = color
            self.refresh()
        else:
            self.update_hint()

    def confirm(self):
        if self.done_button.isEnabled():
            self.accept()

    def pick(self, add=False):
        color = choose_color(QColor(self.colors[self.index]), self, "Цвет палитры")
        if color.isValid():
            if add:
                self.colors.append(color.name())
                self.select(len(self.colors) - 1)
            else:
                self.colors[self.index] = color.name()
                self.select(self.index)

    def move_stop(self, direction):
        i, j = self.index, self.index + direction
        self.colors[i], self.colors[j] = self.colors[j], self.colors[i]
        self.select(j)

    def remove_stop(self):
        self.colors.pop(self.index)
        self.select(min(self.index, len(self.colors) - 1))
