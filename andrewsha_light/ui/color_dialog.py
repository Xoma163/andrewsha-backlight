"""Shared color picker for the editor, effects and gradient stops."""

from PySide6.QtCore import QEvent, QLibraryInfo, Qt, QTranslator
from PySide6.QtGui import QAccessible, QColor
from PySide6.QtWidgets import QApplication, QColorDialog, QLabel, QPushButton


def install_translations(app):
    translator = QTranslator(app)
    if translator.load("qtbase_ru", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)


class ColorDialog(QColorDialog):
    def __init__(self, initial, parent, title):
        super().__init__(initial, parent)
        self.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)
        self.setWindowTitle(title)
        self.custom_grid = None
        for label in self.findChildren(QLabel):
            if label.text() == QApplication.translate("QColorDialog", "&HTML:"):
                label.setText("&HEX:")
            elif label.text() == QApplication.translate("QColorDialog", "&Custom colors"):
                self.custom_grid = label.buddy()
        if self.custom_grid is not None:
            self.custom_grid.setToolTip("ПКМ — очистить ячейку")
            self.custom_grid.installEventFilter(self)
        for button in self.findChildren(QPushButton):
            if button.text() == QApplication.translate("QColorDialog", "&Add to Custom Colors"):
                button.setText("&Добавить в палитру")

    def eventFilter(self, obj, event):
        if (obj is not self.custom_grid or event.type() not in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick)
                or event.button() != Qt.MouseButton.RightButton):
            return super().eventFilter(obj, event)
        if event.type() == QEvent.Type.MouseButtonPress:
            # Qt exposes the actual cell bounds and palette indices through accessibility.
            grid = QAccessible.queryAccessibleInterface(obj)
            point = obj.mapToGlobal(event.position().toPoint())
            cell = grid.childAt(point.x(), point.y()) if grid else None
            index = grid.indexOfChild(cell) if cell else -1
            if 0 <= index < self.customCount():
                self.setCustomColor(index, QColor("#ffffff"))
                obj.update()
        return True


def choose_color(initial, parent, title):
    dialog = ColorDialog(initial, parent, title)
    try:
        return dialog.selectedColor() if dialog.exec() else QColor()
    finally:
        dialog.deleteLater()
