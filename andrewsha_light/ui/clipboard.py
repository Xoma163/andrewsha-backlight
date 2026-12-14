"""Portable HEX text with optional lighting metadata for other editor tabs."""

import json
from copy import deepcopy

from PySide6.QtCore import QMimeData

from ..core.profiles import DEVICE_ZONES, HEX, OWN_COLORS, effects_for

FORMAT = "application/x-andrewsha-light-v1"


def ordered(device, cells):
    zones = DEVICE_ZONES[device]
    return sorted(cells, key=lambda cell: (zones.index(cell[0]), cell[1]))


def copy_pixels(scene, device, cells):
    if not cells:
        raise ValueError("Сначала выдели клавиши или светодиоды.")
    colors = [scene.colors[z][i] for z, i in ordered(device, cells)]
    effect = scene.effects[device] if scene.effect_cells(device).intersection(cells) else "static"
    data = {"colors": colors, "effect": effect, "brightness": scene.brightness[device]}
    if effect == "gradient":
        data["gradient"] = scene.gradients.get(device)
    mime = QMimeData()
    mime.setText(colors[0])
    mime.setData(FORMAT, json.dumps(data).encode())
    return mime


def paste_pixels(scene, device, cells, mime):
    if not cells:
        raise ValueError("Сначала выдели клавиши или светодиоды.")
    internal = mime is not None and mime.hasFormat(FORMAT)
    if not internal:
        text = mime.text().strip() if mime else ""
        data = {"colors": ["#" + text.removeprefix("#")], "effect": "static"}
    else:
        raw = mime.data(FORMAT)
        if len(raw) > 32768:
            raise ValueError("Слишком большой фрагмент подсветки.")
        try:
            data = json.loads(bytes(raw))
        except (ValueError, RecursionError):
            raise ValueError("Повреждены настройки в буфере обмена.") from None
    colors = data.get("colors") if isinstance(data, dict) else None
    if (not isinstance(colors, list) or not colors
            or not all(isinstance(c, str) and HEX.fullmatch(c) for c in colors)):
        raise ValueError("Скопируй цвет в формате #RRGGBB или выделение в редакторе.")
    effect = data.get("effect")
    if not isinstance(effect, str) or effect not in effects_for("monitor"):
        raise ValueError("Неизвестный эффект в буфере обмена.")
    result = deepcopy(scene)
    for n, (zone, index) in enumerate(ordered(device, cells)):
        result.colors[zone][index] = colors[n % len(colors)]
    area = {(z, i) for z, i in cells if z != "logo"}
    supported = bool(area) and effect in effects_for(device)
    if effect != "static" and supported:
        result.effects[device] = effect
        result.brightness[device] = data.get("brightness")
        result.set_effect_cells(device, area)
        if effect == "gradient":
            if data.get("gradient") is None:
                result.gradients.pop(device, None)
            else:
                result.gradients[device] = data["gradient"]
    elif area and (result.effects[device] in OWN_COLORS or internal and effect == "static"):
        remaining = result.effect_cells(device) - area if device in result.masks else set()
        if remaining:
            result.set_effect_cells(device, remaining)
        else:
            result.effects[device] = "static"
            result.masks.pop(device, None)
    result.validate()
    return result, colors[0], effect != "static" and not supported
