"""One local USB worker for the macOS application. No IPC server or system service."""

import logging
from concurrent.futures import Future
from copy import deepcopy
from queue import Empty, Queue
from threading import Thread
from time import perf_counter as monotonic

from ..core.engine import Engine
from ..hardware.devices import RAZER

_UNSCANNED = object()


class MacController:
    def __init__(self):
        self.engine = Engine(None)
        self.commands = Queue()
        self.keyboard_path = _UNSCANNED
        self.thread = Thread(target=self._run, name="lighting-usb", daemon=True)

    def start(self):
        self.thread.start()

    def _call(self, fn, *args):
        if not self.thread.is_alive():
            raise RuntimeError("Контроллер подсветки не запущен.")
        future = Future()
        self.commands.put((future, fn, args))
        try:
            return future.result(timeout=3)
        except TimeoutError as e:
            future.cancel()
            raise RuntimeError("Контроллер USB не ответил.") from e

    def request(self, message):
        # Engine.request mutates the current scene on device previews. Never alias the editor.
        return self._call(self.engine.request, deepcopy(message))

    def sleep(self, shutdown=False):
        self._call(self.engine.suspend, shutdown)

    def wake(self):
        self._call(self.engine.resume)

    def close(self):
        self.commands.put(None)
        self.thread.join(timeout=3)

    def _scan(self):
        # A KVM can remove and reattach the same model between two scans.
        # The HID registry path then changes even when VID/PID stay the same.
        engine = self.engine
        if not engine.options.devices["keyboard"]:
            self.keyboard_path = _UNSCANNED
            return
        try:
            path = RAZER.locate()
        except OSError:
            path = None
        if self.keyboard_path is not _UNSCANNED and self.keyboard_path != path:
            engine.keyboard_event(path is not None)
        self.keyboard_path = path

    def _run(self):
        engine = self.engine
        scan_at = 0
        configured = False
        try:
            while True:
                timeout = None
                if configured and not engine.sleeping and not engine.stopping:
                    now = monotonic()
                    if now >= scan_at:
                        self._scan()
                        scan_at = now + 1
                    delay = engine.tick()
                    timeout = max(0.005, scan_at - monotonic())
                    if delay is not None:
                        timeout = min(timeout, delay)
                try:
                    command = self.commands.get(timeout=timeout)
                except Empty:
                    continue
                if command is None:
                    break
                future, fn, args = command
                if future.set_running_or_notify_cancel():
                    try:
                        result = fn(*args)
                        if fn == engine.request and args[0].get("op") == "profile":
                            configured = True
                        future.set_result(result)
                    except Exception as e:
                        future.set_exception(e)
        except Exception:
            logging.exception("macOS USB worker failed")
        finally:
            engine.keyboard.close()


def request(message):
    return controller.request(message)


controller = MacController()
