"""Serialize editor requests off the GUI thread. USB remains owned by the controller."""

import logging
from collections import deque
from copy import deepcopy
from threading import Condition, Thread

from PySide6.QtCore import QObject, Qt, Signal


class OutputQueue(QObject):
    completed = Signal()

    def __init__(self, request, parent):
        super().__init__(parent)
        self.request = request
        self.jobs = deque()
        self.replies = deque()
        self.busy = False
        self.condition = Condition()
        self.closed = False
        self.completed.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self.thread = Thread(target=self._run, name="editor-output", daemon=True)
        self.thread.start()

    def submit(self, message, callback, *, stream=None):
        job = (deepcopy(message), callback, stream)
        with self.condition:
            if self.closed:
                return
            # A profile change, explicit Apply or test is a barrier. Never move a frame across it.
            if stream:
                for i in reversed(range(len(self.jobs))):
                    key = self.jobs[i][2]
                    if not key:
                        break
                    if key == stream:
                        del self.jobs[i]
                        break
            self.jobs.append(job)
            self.condition.notify()

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.jobs or self.closed)
                if not self.jobs:
                    return
                message, callback, _ = self.jobs.popleft()
                self.busy = True
            try:
                result = self.request(message)
            except Exception as error:
                result = error
            with self.condition:
                self.busy = False
                self.condition.notify_all()
                if not self.closed:
                    self.replies.append((callback, result))
                    self.completed.emit()

    def _deliver(self):
        while not self.closed and self.replies:
            callback, result = self.replies.popleft()
            callback(result)

    def finish_edits(self):
        # aboutToQuit no longer pumps queued replies. Resolve Apply vs. Live before reverting.
        with self.condition:
            if not self.condition.wait_for(lambda: not self.jobs and not self.busy, timeout=4):
                logging.warning("Timed out waiting for final lighting acknowledgements")
        self._deliver()

    def close(self):
        # Drain the final restore before tearing down the local controller.
        with self.condition:
            self.closed = True
            self.condition.notify()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            logging.error("Controller did not complete the final lighting request before exit")
