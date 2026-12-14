"""Idle time and display sleep in the current macOS session."""

import ctypes as ct
from functools import lru_cache


@lru_cache(maxsize=1)
def _idle_time():
    cg = ct.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    fn = cg.CGEventSourceSecondsSinceLastEventType
    fn.argtypes = (ct.c_int32, ct.c_uint32)
    fn.restype = ct.c_double
    return fn


def idle_seconds():
    return _idle_time()(0, 0xffffffff)  # Combined session, any input event.


class ScreenWatcher:
    def __init__(self):
        from AppKit import (
            NSWorkspace,
            NSWorkspaceScreensDidSleepNotification,
            NSWorkspaceScreensDidWakeNotification,
        )
        from Foundation import NSOperationQueue

        self.off = False
        self.center = NSWorkspace.sharedWorkspace().notificationCenter()
        self.observers = [
            self.center.addObserverForName_object_queue_usingBlock_(
                event, None, NSOperationQueue.mainQueue(), callback)
            for event, callback in ((NSWorkspaceScreensDidSleepNotification, self._sleep),
                                    (NSWorkspaceScreensDidWakeNotification, self._wake))
        ]

    def _sleep(self, notification):
        self.off = True

    def _wake(self, notification):
        self.off = False

    def close(self):
        for token in self.observers:
            self.center.removeObserver_(token)
        self.observers.clear()
