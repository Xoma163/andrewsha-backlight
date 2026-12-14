"""English ANSI legends indexed by the BlackWidow V4's 6 × 23 address matrix."""

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..core.keymap import KEY_RECTS, LABELS
from ..platforms import MAC

SIDE_PADDING = 16


def geometry(width: int, height: int):
    # Keep the gutters inside the mouse target, outside the two LED strips.
    unit = min(max(1, width - 2 * SIDE_PADDING) / 25.3, height / 6.3)
    return unit, (width - 24 * unit) / 2, (height - 6.3 * unit) / 2


def strips(width: int, height: int):
    unit, left, top = geometry(width, height)
    return {
        side: QRectF(left + x * unit, top + 0.05 * unit, 0.42 * unit, 6.2 * unit)
        for side, x in (("left", -0.65), ("right", 24.23))
    }


def layout(width: int, height: int) -> dict[int, QRectF]:
    unit, left, top = geometry(width, height)
    margin = unit * 0.055
    rects = {}
    for key, (x, y, w, h) in KEY_RECTS.items():
        rect = QRectF(left + x * unit, top + y * unit, w * unit, h * unit)
        rects[key] = rect.adjusted(margin, margin, -margin, -margin)
    return rects


class Keyboard(QWidget):
    selection_changed = Signal()
    selection_finished = Signal()
    sampled = Signal(str, int)

    def __init__(self):
        super().__init__()
        self.origin = None
        self.band = QRect()
        self.setMinimumSize(865, 216)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.cells = {("keys", key) for key in LABELS}
        self.colors = ["#000000"] * 138
        self.sides = {"left": ["#000000"] * 9, "right": ["#000000"] * 9}
        self.anchor = None

    @property
    def selected(self):
        return {i for zone, i in self.cells if zone == "keys"}

    @property
    def selected_leds(self):
        sides = {}
        for zone, i in self.cells:
            if zone != "keys":
                sides.setdefault(zone, set()).add(i)
        return sides

    def select(self, keys):
        self.anchor = None
        self._set_selection({("keys", key) for key in keys})

    def select_strip(self, side, add=False):
        self.anchor = None
        cells = {(side, i) for i in range(len(self.sides[side]))}
        self._set_selection(self.cells | cells if add else cells)

    def select_all(self):
        self._finish_drag()
        self.anchor = None
        self._set_selection(set(self.cell_rects()))

    def _set_selection(self, cells):
        if self.cells != cells:
            self.cells = cells
            self.selection_changed.emit()
        self.update()

    def strip_cells(self):
        for side, strip in strips(self.width(), self.height()).items():
            step = strip.height() / len(self.sides[side])
            for index in range(len(self.sides[side])):
                yield side, index, QRectF(strip.left(), strip.top() + index * step, strip.width(), step)

    def cell_rects(self):
        rects = {("keys", key): rect for key, rect in layout(self.width(), self.height()).items()}
        rects.update({(side, i): rect for side, i, rect in self.strip_cells()})
        return rects

    def mouseDoubleClickEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            for side, rect in strips(self.width(), self.height()).items():
                if rect.contains(event.position()):
                    self.select_strip(side, bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
                    return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            for cell, rect in self.cell_rects().items():
                if rect.contains(event.position()):
                    self.sampled.emit(*cell)
                    break
            return
        point = event.position().toPoint()
        self.origin = point
        self.previous = self.cells.copy()
        self.ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        self.shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        rects = self.cell_rects()
        self.pressed = next((cell for cell, rect in rects.items() if rect.contains(event.position())), None)
        if not self.shift or self.anchor is None:
            self.anchor = self.pressed
        self._drag(point)

    def _drag(self, point: QPoint):
        rects = self.cell_rects()
        dragging = (point - self.origin).manhattanLength() > 3
        self.band = QRect(self.origin, point).normalized() if dragging else QRect()
        if dragging:
            box = QRectF(self.origin, point).normalized().adjusted(-.5, -.5, .5, .5)
            cells = {cell for cell, rect in rects.items() if rect.intersects(box)}
        elif self.shift and self.anchor in rects and self.pressed in rects:
            # Use the visual area, not the raw HID indices containing empty slots.
            box = QRectF(rects[self.anchor].center(), rects[self.pressed].center()).normalized()
            box = box.adjusted(-1, -1, 1, 1)
            cells = {cell for cell, rect in rects.items() if rect.intersects(box)}
        else:
            cells = {self.pressed} if self.pressed is not None else set()
        if self.shift and (dragging or self.ctrl):
            cells |= self.previous
        elif self.ctrl:
            cells ^= self.previous
        self._set_selection(cells)

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self._drag(event.position().toPoint())
            else:
                self._finish_drag()

    def mouseReleaseEvent(self, event):
        if self.origin is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag(event.position().toPoint())
            self._finish_drag()

    def _finish_drag(self):
        if self.origin is not None:
            self.origin = None
            self.band = QRect()
            self.selection_finished.emit()
            self.update()

    def event(self, event):
        # Pixel coordinates expire with the drag; selected cell IDs survive resizing.
        if event.type() in (QEvent.Type.Resize, QEvent.Type.UngrabMouse,
                            QEvent.Type.WindowDeactivate, QEvent.Type.Hide):
            self._finish_drag()
        return super().event(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        unit, _, _ = geometry(self.width(), self.height())
        font = QFont("Helvetica Neue" if MAC else "Segoe UI", 9, QFont.Weight.DemiBold)
        font.setPixelSize(round(unit * .28))
        p.setFont(font)
        for side, index, cell in self.strip_cells():
            active = (side, index) in self.cells
            rect = cell.adjusted(0, 2, 0, -2)
            color = QColor(self.sides[side][index])
            p.setPen(QPen(QColor("#7ce9cf" if active else "#49586b"), 2 if active else 1))
            p.setBrush(color)
            p.drawRoundedRect(rect, 4, 4)
            if active:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QColor("#10151d"))
                p.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5), 2, 2)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#7ce9cf"))
                x = rect.right() + 2 if side == "left" else rect.left() - 5
                p.drawRoundedRect(QRectF(x, rect.top() + 2, 3, rect.height() - 4), 1.5, 1.5)
            luma = .299 * color.red() + .587 * color.green() + .114 * color.blue()
            p.setPen(QColor("#10151d" if luma > 145 else "#ffffff"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(index + 1))
        font.setPixelSize(round(unit * 0.30))
        p.setFont(font)
        for key, rect in layout(self.width(), self.height()).items():
            active = ("keys", key) in self.cells
            color = QColor(self.colors[key])
            p.setBrush(QColor("#293847" if active else "#1b222e"))
            p.setPen(QPen(QColor("#68e6ca" if active else "#394453"), 1.3 if active else 1))
            p.drawRoundedRect(rect, unit * .12, unit * .12)
            p.setPen(QColor("#e2ebf3"))
            p.drawText(rect.adjusted(0, 0, 0, -unit * .12), Qt.AlignmentFlag.AlignCenter, LABELS[key])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            bar = QRectF(rect.x() + unit * .12, rect.bottom() - unit * .17,
                         rect.width() - unit * .24, unit * .1)
            p.drawRoundedRect(bar, 2, 2)
        if self.band.width() > 4 or self.band.height() > 4:
            p.setBrush(QColor(104, 230, 202, 35))
            p.setPen(QColor("#68e6ca"))
            p.drawRect(self.band)
        p.end()
