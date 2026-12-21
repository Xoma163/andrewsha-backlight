"""Shared status labels, tab indicators and read-only diagnostic report."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from ..platforms import MAC

if not MAC:
    from ..windows.diagnostics import service_report


HINTS = {
    "keyboard": "Проверь USB клавиатуры и положение переключателя KVM.",
    "case": "Проверь модель платы и закрой другие программы управления RGB.",
    "memory": "Проверь PawnIO, модуль SmbusPIIX4.bin и доступ к обеим планкам.",
    "monitor": "Проверь видеокабель, USB-B и выбор USB-входа в KVM монитора.",
}


def device_status(status, key):
    muted = "#a5b2c6"
    if not status:
        return "Нет связи", "#ff929e", "Контроллер подсветки недоступен."
    if not status.get("output", {}).get("devices", {}).get(key, True):
        return "Отключено", muted, "Управление выключено в настройках."
    if status.get("sleeping"):
        return "Сон", muted, ""
    if key == "keyboard" and status.get("keyboard_pending"):
        return "Подключение…", "#e8bb6c", "После переключения KVM клавиатуре нужно 350 мс на подключение."
    error = status.get("errors", {}).get(key)
    if error:
        return "Ошибка подключения", "#ff929e", f"{error}\n{HINTS[key]}"
    if key in status.get("connected", []):
        return "Подключено", "#7ce9cf", ""
    return "Нет данных", "#e8bb6c", "Нет подтверждения отправки кадра."


def update_tab(tab, status, key):
    text, color, detail = device_status(status, key)
    hint = f"{text} · по последней отправке" + (f"\n{detail}" if detail else "")
    if tab.toolTip() == hint:
        return
    image = QPixmap(32, 32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(7, 7, 18, 18)
    painter.end()
    tab.setIcon(QIcon(image))
    tab.setToolTip(hint)
    tab.setAccessibleDescription(hint)


def report(status, devices, controller_text):
    lines = [] if MAC else service_report()
    lines.append(controller_text)
    if status:
        lines.extend(("", "Устройства по последней отправке:"))
        for key, title in devices.items():
            text, _, detail = device_status(status, key)
            lines.append(f"{title}: {text.lower()}" + (f"\n{detail}" if detail else ""))
    elif not MAC:
        lines.append("Если служба работает, проверь, что её установили из этой учётной записи.")
    return "\n".join(lines)
