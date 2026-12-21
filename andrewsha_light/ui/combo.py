"""Shared drop-down control for the editor and its dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QListWidget


class HintList(QListWidget):
    """Keep the empty state out of the model so it can never be selected."""

    def __init__(self, hint):
        super().__init__()
        self.hint = hint
        self.setAccessibleDescription(hint)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.count():
            painter = QPainter(self.viewport())
            painter.setPen(QColor("#a5b2c6"))
            painter.drawText(self.viewport().rect().adjusted(10, 4, -10, -4),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.hint)
            painter.end()


class ComboBox(QComboBox):
    def __init__(self, *, flexible=False, profiles=False):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if profiles:
            self.currentTextChanged.connect(self.setToolTip)
            self.model().rowsInserted.connect(self._profile_tips)
        if flexible:
            # A long profile or process name must not force the entire dialog off screen.
            self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            self.setMinimumContentsLength(8)

    def _profile_tips(self, parent, first, last):
        for i in range(first, last + 1):
            self.setItemData(i, self.itemText(i), Qt.ItemDataRole.ToolTipRole)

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
