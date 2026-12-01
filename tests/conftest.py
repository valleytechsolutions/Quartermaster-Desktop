import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QMDESK_OFFLINE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import qmdesk  # noqa: E402  puts the engine on the path

assert qmdesk.__version__

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_windows_left_running():
    """Every window a test opened is put to rest after it. A closed window is only hidden, and its timers tick on:
    left alone, the hundreds of windows of a whole run would starve the animations that later tests time. The
    windows are kept, not deleted, so that a call a test left waiting still finds its window."""
    yield
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return
    for widget in app.topLevelWidgets():
        if widget.parent() is not None or widget.property("qm_at_rest"):
            continue
        widget.setProperty("qm_at_rest", True)
        widget.hide()
        for timer in widget.findChildren(QTimer):
            timer.stop()
