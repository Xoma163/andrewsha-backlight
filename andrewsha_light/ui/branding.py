"""Draw the same RGB mark for the tray, window and packaged application."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap


def logo(size):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 64, size / 64)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#10151d"))
    painter.drawRoundedRect(0, 0, 64, 64, 15, 15)
    for x, y, height, color in ((10, 23, 30, "#72ead1"), (26, 10, 43, "#73bfff"), (42, 17, 36, "#c294ff")):
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(x, y, 12, height, 5, 5)
    painter.end()
    return image


def icon():
    return QIcon(QPixmap.fromImage(logo(128)))


if __name__ == "__main__":
    import sys

    target = sys.argv[1]
    if not logo(512 if target.endswith(".icns") else 256).save(target):
        raise SystemExit("Не удалось создать значок приложения.")
