import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QMDESK_OFFLINE", "1")
# No test may read or write the settings of whoever runs it: the engine's settings file and the app's own are both
# found through these, when the modules are first loaded, so they are pointed at an empty folder before that.
_SETTINGS = tempfile.mkdtemp(prefix="qmdesk-tests-")
os.environ["QUARTERMASTER_CONFIG"] = os.path.join(_SETTINGS, "quartermaster", "config.json")
os.environ["QUARTERMASTER_ACCOUNTS"] = os.path.join(_SETTINGS, "quartermaster", "accounts.json")
os.environ["XDG_CONFIG_HOME"] = _SETTINGS
os.environ["APPDATA"] = _SETTINGS
os.environ["LOCALAPPDATA"] = _SETTINGS
os.environ["XDG_DATA_HOME"] = _SETTINGS
os.environ["XDG_CACHE_HOME"] = _SETTINGS
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import qmdesk  # noqa: E402  puts the engine on the path

assert qmdesk.__version__


def _settings_are_not_the_users():
    """Checked here, whichever test file is run."""
    from quartermaster import accounts, config
    from qmdesk import prefs
    assert str(config.PATH).startswith(_SETTINGS) and str(prefs.PATH).startswith(_SETTINGS)
    assert str(accounts.PATH).startswith(_SETTINGS)


_settings_are_not_the_users()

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


@pytest.fixture(scope="module", autouse=True)
def windows_go_with_their_test_file():
    """Once a test file is done, the windows its tests put to rest are deleted. Kept for the whole run they made it
    slower and slower: every app.setStyleSheet() (a dozen files set one) restyles every widget of every window still
    alive, and late in a run one call took minutes, which looked like the suite had stalled. Within a file they are
    kept, for a module's own windows and for calls its tests left waiting."""
    yield
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return
    # What the file's last test left waiting runs first, while its windows are still there.
    for _ in range(3):
        app.processEvents()
    for widget in app.topLevelWidgets():
        if widget.parent() is None and widget.property("qm_at_rest"):
            widget.deleteLater()
    # Whatever a deleted window lets go of with deleteLater() of its own goes now too, not at some later moment in
    # an unrelated test.
    for _ in range(3):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


@pytest.fixture(autouse=True)
def _stick_settings_from_defaults():
    """The stick's settings are the process's own (sdrset.current): one test's Controller must not hand the next
    its gain."""
    yield
    from qmdesk import sdrset
    sdrset.load({})


# Two kinds of test that only the Linux runs can answer (the app is built for Linux; the Windows job checks that
# everything else works there and that the package builds):
#   linux_fonts  "nothing is cut off at 600x960 / 720x720 / 800x480" is measured in the widths of the fonts a Linux
#                desktop draws with; Windows draws Segoe UI at other widths, so these sizes are checked on Linux.
#   linux_only   Linux itself: sysfs paths (iio:device0 is not a legal Windows name), touch through the offscreen
#                platform.
def pytest_configure(config):
    config.addinivalue_line("markers", "linux_fonts: fit-on-screen check measured with Linux fonts; skipped on Windows")
    config.addinivalue_line("markers", "linux_only: needs Linux (sysfs, offscreen touch); skipped on Windows")


def pytest_collection_modifyitems(config, items):
    if os.name != "nt":
        return
    fonts = pytest.mark.skip(reason="Fit checks are measured with Linux fonts; run on the Linux and Fedora jobs")
    linux = pytest.mark.skip(reason="Needs Linux; run on the Linux and Fedora jobs")
    for item in items:
        if "linux_fonts" in item.keywords:
            item.add_marker(fonts)
        elif "linux_only" in item.keywords:
            item.add_marker(linux)
