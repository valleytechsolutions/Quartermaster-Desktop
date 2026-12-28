"""Keep Python cycle collection on Qt's GUI thread.

Automatic collection can run in an allocating log/map worker and destroy unreachable
QWidgets while the GUI is painting. Reference counting still runs normally; cycles
are collected periodically from the event loop, including old cycles once a minute.
"""

import gc
import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Slot

_active = False


def active():
    return _active


class Collector(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.owner = threading.get_ident()
        self.last_full = time.monotonic()
        self.collecting = False
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.CoarseTimer)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.collect)
        self.timer.start()

    @Slot()
    def collect(self, full=False):
        if threading.get_ident() != self.owner:
            raise RuntimeError("Qt cycle collection must run on the GUI thread")
        if self.collecting:
            return
        now = time.monotonic()
        full = full or now - self.last_full >= 60
        self.collecting = True
        try:
            # Use generations 0 and 2 explicitly. Python 3.14.0-3.14.4's
            # incremental (generation 1) stack walker faulted in mark_stacks
            # during the Windows history stress test; neither path below uses it.
            if full:
                self.last_full = now
                gc.collect(2)
            elif gc.get_count()[0] >= max(1000, gc.get_threshold()[0]):
                gc.collect(0)
        finally:
            self.collecting = False


def install(app=None):
    """One collector for the application lifetime, installed before starting workers."""
    global _active
    app = app or QCoreApplication.instance()
    if app is None or threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Install Qt collection from the GUI thread after QApplication")
    collector = getattr(app, "_qm_collector", None)
    if collector is None:
        gc.disable()
        _active = True
        collector = app._qm_collector = Collector(app)
    return collector
