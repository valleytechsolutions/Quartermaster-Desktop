"""The local history index, kept up to date for every page that reads it, and read off the window's thread.

Device History brings its index up to date when it is opened. The Wardrive list and the Bookmarks page read the same
index, so the logs of a drive are added once it has ended, not only when someone opens Device History. Nothing is
indexed while a drive runs: the radios and the recording come first."""

import threading

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal

from .devicehistory import DeviceHistory
from .widgets import WorkerInbox

AFTER_DRIVE_MS = 8000       # a drive that just ended still closes its files


class HistoryIndex(QObject):
    updated = Signal()              # the index has taken in new logs, or could not
    changed = Signal()              # started, progress or done, for a status line

    def __init__(self, ctl, parent=None, store=None):
        super().__init__(parent)
        self.ctl = ctl
        self.store = store or DeviceHistory(ctl.root)
        self.busy, self.error, self.done = False, "", None
        self._closed = False
        self._cancel = threading.Event()
        self._recordings = getattr(ctl, "recording_revision", 0)
        self._inbox = WorkerInbox(self, self._received)
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self.ensure)

    def _revision(self):
        return getattr(self.ctl, "recording_revision", 0), getattr(self.ctl, "import_revision", 0)

    @property
    def current(self):
        """True once every log saved or imported since the app opened is in the index."""
        return self.done == self._revision()

    def tick(self):
        """Once a second: a drive that ended has its logs indexed a little later."""
        recordings = getattr(self.ctl, "recording_revision", 0)
        if recordings != self._recordings:
            self._recordings = recordings
            self._later.start(AFTER_DRIVE_MS)

    def ensure(self, force=False):
        """Bring the index up to date unless it is. False when a running drive puts it off."""
        if self._closed or self.busy or self.current and not force:
            return True
        if self.ctl.wardriving and not force:
            return False
        self._later.stop()
        self.busy, self.error = True, ""
        revision = self._revision()
        cancel = self._cancel = threading.Event()
        store, send = self.store, self._inbox.begin()

        def work():
            try:
                result, error = store.sync(cancel=cancel, verify=False), ""
            except Exception as exc:
                result, error = {}, str(exc) or type(exc).__name__
            send(revision, result, error)

        QThreadPool.globalInstance().start(work)
        self.changed.emit()
        return True

    def stop(self):
        """Give up the update that runs. What was indexed before stays."""
        self._later.stop()
        self._cancel.set()

    def _received(self, revision, result, error):
        self.busy, self.error = False, error
        if not error and result.get("status") == "complete":
            self.done = revision
        self.changed.emit()
        self.updated.emit()

    def close(self):
        self._closed = True
        self.stop()
        self._inbox.close()


class Lane(QObject):
    """One question to the index at a time. A newer question cancels and replaces the one before it."""

    ready = Signal(object, str)     # the answer, or None with what went wrong

    def __init__(self, parent=None):
        super().__init__(parent)
        self._number, self._busy, self._next = 0, False, None
        self._cancel = threading.Event()
        self._inbox = WorkerInbox(self, self._received)

    @property
    def busy(self):
        return self._busy or self._next is not None

    def ask(self, method, *args, **kwargs):
        self.drop()
        self._next = self._number, method, args, kwargs
        self._start()

    def drop(self):
        """Forget the question that waits or runs. Its answer is not told."""
        self._number += 1
        self._cancel.set()
        self._next = None

    def _start(self):
        if self._busy or self._next is None:
            return
        number, method, args, kwargs = self._next
        self._next, self._busy = None, True
        cancel, send = threading.Event(), self._inbox.begin()
        self._cancel = cancel

        def work():
            try:
                result, error = method(*args, cancel=cancel, **kwargs), ""
            except Exception as exc:
                result, error = None, str(exc) or type(exc).__name__
            send(number, result, error)

        QThreadPool.globalInstance().start(work)

    def _received(self, number, result, error):
        self._busy = False
        if number == self._number:
            self.ready.emit(result, error)
        self._start()

    def close(self):
        self.drop()
        self._inbox.close()
