"""Shared drop-down control for the editor and its dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox


class ComboBox(QComboBox):
    def __init__(self, *, flexible=False):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if flexible:
            # A long profile or process name must not force the entire dialog off screen.
            self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.setMinimumContentsLength(8)

    def paintEvent(self, event):
        super().paintEvent(event)
        arrow = QPainterPath()
        arrow.moveTo(-4, -2)
        arrow.lineTo(0, 2)
        arrow.lineTo(4, -2)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() - 16, self.height() / 2)
        painter.setPen(QPen(QColor("#b0c1d6" if self.isEnabled() else "#637286"), 1.6,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(arrow)
        painter.end()
