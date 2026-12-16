"""Manual update check. Background work never closes or writes to an open dialog."""

from concurrent.futures import Future
from copy import deepcopy
from threading import Thread

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from ..core import updates
from ..platforms import MAC
from .app import button, label


class UpdateControls:
    def __init__(self, dialog, line, layout):
        self.dialog = dialog
        self.original = deepcopy(dialog.library.settings)
        self.root = updates.installation()
        self.build = None
        self.action = button("Проверить обновления", self.clicked)
        self.action.setAutoDefault(False)
        line.addWidget(self.action)
        self.status = label("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.timer = QTimer(dialog)
        self.timer.timeout.connect(self.poll)
        dialog.finished.connect(self.timer.stop)
        if not updates.REPOSITORY:
            self.action.setEnabled(False)
            self.status.setText("Обновления доступны в сборках из GitHub Releases.")
        elif not self.root:
            self.status.setText("Для установки обновлений перенеси приложение в /Applications или ~/Applications."
                                if MAC else "В тестовой копии доступна только проверка обновлений.")

    def clean(self):
        dialog = self.dialog
        dialog.collect()
        library = dialog.library
        if (dialog.editor.dirty or library.restored or library.settings != self.original
                or library.scenes != dialog.editor.scenes or library.recent != dialog.editor.recent
                or dialog.autostart.isChecked() != dialog.old_startup):
            self.status.setText("Сначала сохрани или отмени правки профиля и настроек.")
            return False
        return True

    def clicked(self):
        if self.build:
            if not self.clean():
                return
            message = ("Готовое приложение заменит текущую версию. Профили и настройки сохранятся." if MAC else
                       "Если файлы установленной службы изменились, Windows может запросить права администратора.")
            if QMessageBox.question(self.dialog, "Обновление",
                                    f"Установить сборку {self.build} и перезапустить редактор?\n{message}",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        self.action.setEnabled(False)
        self.status.setText("Загрузка и проверка архива…" if self.build else "Проверка GitHub Releases…")
        self.pending = Future()
        build, root, pending = self.build, self.root, self.pending

        def run():
            try:
                pending.set_result(updates.prepare(build, root) if build else updates.latest())
            except Exception as error:
                pending.set_exception(error)

        Thread(target=run, daemon=True).start()
        self.timer.start(100)

    def poll(self):
        if not self.pending.done():
            return
        self.timer.stop()
        self.action.setEnabled(True)
        try:
            result = self.pending.result()
            if self.build:
                if not self.clean():
                    result.cleanup()
                    return
                updates.launch(result, self.root, self.build)
                self.dialog.reject()
                QApplication.quit()
            elif not result:
                self.status.setText("Нет доступных выпусков. Проверь доступ к репозиторию.")
            elif result <= updates.BUILD:
                self.status.setText("Установлена последняя версия.")
            elif self.root:
                self.build = result
                self.action.setText(f"Установить сборку {result}")
                self.status.setText("Доступна новая версия. При установке редактор перезапустится.")
            else:
                self.status.setText(f"Доступна сборка {result}. Установка в тестовой копии отключена.")
        except Exception as error:
            self.status.setText(str(error) if type(error) is ValueError else
                                "Обновление не удалось. Проверь доступ к GitHub и права на запись.")
            self.action.setText("Проверить обновления")
            self.build = None
