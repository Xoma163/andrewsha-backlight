"""Static RGB scenes. Imported data never includes device paths or serial numbers."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from .keymap import KEY_RECTS

ZONE_SIZES = {
    "keys": 138, "left": 9, "right": 9,
    "jaf": 1, "argb1": 24, "argb2": 1, "argb3": 1,
    "ram71": 8, "ram73": 8,
    "logo": 1, "rear": 46,
}
DEVICE_ZONES = {
    "keyboard": ("keys", "left", "right"),
    "case": ("jaf", "argb1", "argb2", "argb3"),
    "memory": ("ram71", "ram73"),
    "monitor": ("logo", "rear"),
}
ZONE_DEVICE = {zone: device for device, zones in DEVICE_ZONES.items() for zone in zones}
JARGB = ("argb1", "argb2", "argb3")
MAX_LEDS = 720 // 3  # MSI Direct frame payload in RGB triplets
HEX = re.compile(r"#[0-9a-fA-F]{6}")
PALETTE_EFFECTS = {"aurora": "Северное сияние", "fire": "Огонь"}
GRADIENT_MODES = {"fade": "Переливание", "wave": "Волна"}
EFFECTS = {
    "static": "Постоянный", "breath": "Дыхание", "gradient": "Градиент",
    **PALETTE_EFFECTS, "scanner": "Сканер", "ripples": "Волны от центра",
}
MAX_STOPS = 10
DEFAULT_TRANSITION_MS = 3000
GRADIENT_PRESETS = {
    "Полярное сияние": ("#23e6ab", "#009aff", "#874bff"),
    "Закат": ("#ff962b", "#ff3659", "#a340ff"),
    "Лагуна": ("#006aff", "#00ffcf"),
    "Сакура": ("#ff4691", "#ffd2e9", "#c692ff"),
    "Янтарь": ("#ff3500", "#ffb400", "#ffe4a0"),
    "Океан": ("#00042a", "#001b84", "#0066da", "#00d3ef", "#acfffc"),
    "Неон": ("#00f5ff", "#1c16fc", "#5300c6", "#fc00b5", "#ff3468"),
    "Спектр": ("#ff0000", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#ff00ff"),
}
DEFAULT_PALETTE = GRADIENT_PRESETS["Полярное сияние"]
MONITOR_PRESETS = {"cycle": "Смена цветов", "rainbow": "Радуга"}
OWN_COLORS = {*PALETTE_EFFECTS, *MONITOR_PRESETS, "gradient", "rain"}
MONITOR_EFFECTS = {
    **EFFECTS, "meteor": "Метеор", "double_meteor": "Двойной метеор",
    "stars": "Звёздный поток", "rain": "Цветовой дождь", **MONITOR_PRESETS,
}


def effects_for(device):
    return MONITOR_EFFECTS if device == "monitor" else EFFECTS


def profile_names(scenes):
    """Sort for display without changing the default or the order of portable exports."""
    return sorted(scenes, key=lambda name: name.casefold().replace("ё", "е\u0308"))


@dataclass
class Scene:
    colors: dict[str, list[str]]
    brightness: dict[str, int]
    effects: dict[str, str] = field(default_factory=lambda: dict.fromkeys(DEVICE_ZONES, "static"))
    # Missing device means all its addressable LEDs. Indices use editor order.
    masks: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    gradients: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def solid(cls, color: str):
        return cls({zone: [color] * count for zone, count in ZONE_SIZES.items()},
                   dict.fromkeys(DEVICE_ZONES, 100))

    @classmethod
    def from_saved(cls, colors, brightness, effects=None, **fields):
        """Upgrade complete three-device scenes only, never partial monitor data."""
        old_devices = DEVICE_ZONES.keys() - {"monitor"}
        if (isinstance(colors, dict) and colors.keys() == ZONE_SIZES.keys() - set(DEVICE_ZONES["monitor"])
                and isinstance(brightness, dict) and brightness.keys() == old_devices
                and (effects is None or isinstance(effects, dict) and effects.keys() == old_devices)):
            if not isinstance(colors["left"], list) or not colors["left"]:
                raise ValueError("Некорректная зона: left")
            colors = {**colors, **{z: [colors["left"][0]] * ZONE_SIZES[z] for z in DEVICE_ZONES["monitor"]}}
            brightness = {**brightness, "monitor": brightness["keyboard"]}
            if effects is not None:
                effects = {**effects, "monitor": "static"}
        scene = cls(colors, brightness, **fields) if effects is None else cls(colors, brightness, effects, **fields)
        scene.upgrade_effects()
        scene.validate()
        return scene

    def upgrade_effects(self):
        """Translate retired effects only when reading saved data, never on live IPC."""
        if not isinstance(self.effects, dict) or not isinstance(self.gradients, dict):
            return
        self.effects = self.effects.copy()
        self.gradients = self.gradients.copy()
        for device, effect in self.effects.items():
            if effect == "wave":
                # The old brightness wave used the original per-LED drawing.
                self.effects[device] = "breath"
            elif effect in ("color_wave", "mosaic", "ocean", "neon"):
                self.effects[device] = "gradient"
                if effect == "mosaic":
                    continue
                palette = {"ocean": "Океан", "neon": "Неон"}.get(effect)
                settings = self.gradients.get(device)
                if device not in self.gradients:
                    colors = GRADIENT_PRESETS[palette] if palette else DEFAULT_PALETTE
                    settings = {"colors": list(colors), "transition_ms": DEFAULT_TRANSITION_MS}
                if isinstance(settings, dict):
                    self.gradients[device] = {**settings, "mode": "wave"}

    def validate(self):
        if (not isinstance(self.effects, dict) or self.effects.keys() != DEVICE_ZONES.keys()
                or any(not isinstance(v, str) or v not in effects_for(d) for d, v in self.effects.items())):
            raise ValueError("Некорректный эффект")
        if (not isinstance(self.brightness, dict) or self.brightness.keys() != DEVICE_ZONES.keys()
                or any(type(v) is not int or not 0 <= v <= 100 for v in self.brightness.values())):
            raise ValueError("Некорректная яркость")
        if not isinstance(self.colors, dict) or self.colors.keys() != ZONE_SIZES.keys():
            raise ValueError("Несовместимый список зон")
        for zone, count in ZONE_SIZES.items():
            values = self.colors[zone]
            if not isinstance(values, list) or not (
                1 <= len(values) <= MAX_LEDS if zone in JARGB else len(values) == count
            ) or not all(
                isinstance(value, str) and HEX.fullmatch(value) for value in values
            ):
                raise ValueError(f"Некорректная зона: {zone}")
        if not isinstance(self.masks, dict) or not self.masks.keys() <= DEVICE_ZONES.keys():
            raise ValueError("Некорректный список областей эффекта")
        if not isinstance(self.gradients, dict) or not self.gradients.keys() <= DEVICE_ZONES.keys():
            raise ValueError("Некорректный список градиентов")
        for gradient in self.gradients.values():
            if (not isinstance(gradient, dict) or gradient.keys() - {"angle", "mode"} != {"colors", "transition_ms"}
                    or not isinstance(gradient.get("mode", "fade"), str)
                    or gradient.get("mode", "fade") not in GRADIENT_MODES):
                raise ValueError("Некорректный градиент")
            angle = gradient.get("angle", 0)
            if type(angle) is not int or not 0 <= angle < 360:
                raise ValueError("Угол волны должен быть целым числом от 0 до 359°")
            colors, duration = gradient["colors"], gradient["transition_ms"]
            if (not isinstance(colors, list) or not 2 <= len(colors) <= MAX_STOPS
                    or not all(isinstance(c, str) and HEX.fullmatch(c) for c in colors)
                    or type(duration) is not int or not 500 <= duration <= 30000):
                raise ValueError("Некорректные цвета или длительность перехода")
        for device, mask in self.masks.items():
            if not isinstance(mask, dict) or not mask or not mask.keys() <= set(DEVICE_ZONES[device]) - {"logo"}:
                raise ValueError("Некорректная область эффекта")
            for zone, indices in mask.items():
                size = len(self.colors[zone])
                if (not isinstance(indices, list) or not 1 <= len(indices) <= size
                        or any(type(i) is not int or not 0 <= i < size
                               or (zone == "keys" and i not in KEY_RECTS) for i in indices)
                        or indices != sorted(set(indices))):
                    raise ValueError(f"Некорректные позиции эффекта: {zone}")

    def effect_cells(self, device):
        mask = self.masks.get(device)
        if mask is not None:
            return {(z, i) for z, indices in mask.items() for i in indices}
        return {(z, i) for z in DEVICE_ZONES[device] if z != "logo"
                for i in (KEY_RECTS if z == "keys" else range(len(self.colors[z])))}

    def set_effect_cells(self, device, cells):
        if not cells:
            raise ValueError("Выбери хотя бы один светодиод для эффекта.")
        mask = {}
        for zone, i in sorted(cells):
            mask.setdefault(zone, []).append(i)
        self.masks[device] = mask

    def extend_strips(self, lengths):
        for zone, count in lengths.items():
            pixels = self.colors[zone]
            pixels.extend([pixels[-1]] * (count - len(pixels)))

    def for_output(self, lengths):
        """Keep colors beyond a shortened strip in the editable profile."""
        scene = Scene(self.colors.copy(), self.brightness, self.effects.copy(), self.masks.copy(), self.gradients)
        for zone, count in lengths.items():
            scene.colors[zone] = self.colors[zone][:count]
        scene.extend_strips(lengths)
        if "case" in self.masks:
            visible = {(z, i) for z, i in self.effect_cells("case") if i < len(scene.colors[z])}
            if visible:
                scene.set_effect_cells("case", visible)
            else:
                del scene.masks["case"]
                scene.effects["case"] = "static"
        return scene

    def rgb(self, zone: str) -> bytes:
        raw = bytes.fromhex("".join(c[1:] for c in self.colors[zone]))
        level = self.brightness[ZONE_DEVICE[zone]]
        return bytes((v * level + 50) // 100 for v in raw)

    def animated(self, device):
        effect = self.effects[device]
        return (self.brightness[device] > 0 and effect != "static"
                and (effect not in MONITOR_PRESETS or
                     device in self.masks and len(self.masks[device]["rear"]) < len(self.colors["rear"])))


def import_orp(path: Path) -> Scene:
    """Read only the supported OpenRGB v5 Direct layout, not arbitrary ORP."""
    data = path.read_bytes()
    if not data.startswith(b"OPENRGB_PROFILE\0\x05\0\0\0"):
        raise ValueError("Ожидается профиль OpenRGB v5")
    zones = {}
    offset = 20
    while offset < len(data):
        size = int.from_bytes(data[offset:offset + 4], "little")
        if size < 32 or offset + size > len(data):
            raise ValueError("Повреждён блок устройства")
        block = data[offset:offset + size]
        offset += size
        name = block[10:10 + int.from_bytes(block[8:10], "little")]
        if name == b"Razer Blackwidow V4\0" and b"Underglow Right\0" in block:
            layout = DEVICE_ZONES["keyboard"]
        elif name == b"MSI MYSTIC LIGHT\0" and b"JARGB 3\0" in block:
            layout = DEVICE_ZONES["case"]
        elif name == b"ENE DRAM\0" and b"PIIX4, address 0x71\0" in block:
            layout = ("ram71",)
        elif name == b"ENE DRAM\0" and b"PIIX4, address 0x73\0" in block:
            layout = ("ram73",)
        else:
            raise ValueError("Неизвестный контроллер")
        # In these v5 files the RGBX array precedes six bytes of controller flags.
        if layout[0] == "jaf":
            for z, title in zip(layout, ("JAF", "JARGB 1", "JARGB 2", "JARGB 3"), strict=True):
                index = block.find(title.encode() + b"\0")
                size_at = index + len(title) + 13
                if index < 0 or int.from_bytes(block[size_at:size_at + 4], "little") != ZONE_SIZES[z]:
                    raise ValueError(f"Изменился размер {title}")
        count = sum(ZONE_SIZES[z] for z in layout)
        start = len(block) - 6 - count * 4
        if (start < 12 or block[start - 2:start] != count.to_bytes(2, "little")
                or b"\0\0\0\0\x07\0Direct\0" not in block[:start]
                or block[-6:] != b"\0\0\1\0\0\0"):
            raise ValueError("Изменился режим или размер зоны")
        for zone in layout:
            if zone in zones:
                raise ValueError("Повторяющаяся зона")
            end = start + 4 * ZONE_SIZES[zone]
            zones[zone] = ["#" + block[i:i + 3].hex() for i in range(start, end, 4)]
            start = end
    return Scene.from_saved(zones, dict.fromkeys(DEVICE_ZONES.keys() - {"monitor"}, 100))


def valid_profile_name(name):
    return isinstance(name, str) and bool(name.strip()) and len(name) <= 48 and all(ord(ch) >= 32 for ch in name)


def parse_profiles(obj):
    if not isinstance(obj, dict) or obj.get("version") not in (1, 2, 3) or not obj.get("scenes"):
        raise ValueError("Неизвестный формат профилей")
    if not isinstance(obj["scenes"], dict):
        raise ValueError("Некорректный список профилей")
    scenes = {}
    for name, entry in obj["scenes"].items():
        if not valid_profile_name(name):
            raise ValueError("Некорректное имя профиля")
        levels = entry["brightness"]
        if obj["version"] == 1:
            levels = dict.fromkeys(DEVICE_ZONES.keys() - {"monitor"}, levels)
        if obj["version"] == 3:
            scene = Scene(**entry)
            scene.upgrade_effects()
            scene.validate()
        else:
            scene = Scene.from_saved(entry["colors"], levels, entry.get("effects"))
        scenes[name] = scene
    return scenes


def profile_data(scenes):
    for name, scene in scenes.items():
        if not valid_profile_name(name):
            raise ValueError("Некорректное имя профиля")
        scene.validate()
    return {"version": 3, "scenes": {k: vars(v) for k, v in scenes.items()}}
