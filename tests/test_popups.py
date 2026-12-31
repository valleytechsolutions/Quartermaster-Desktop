"""Popups are solid windows. Dialogs and message boxes were see-through (the style sheet's QWidget rule came after the
window rule and won), so on a compositor they flickered between the app and whatever was behind them."""

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QMenu, QMessageBox

from qmdesk import theme

PROBE = QColor("#ff00ff")       # a colour no theme uses: if it shows, the window let it through


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def original_theme(app):
    yield
    # Only when a test changed it: a new style sheet is worked through every window of the whole run, kept at rest
    # by conftest, and that takes minutes once there are hundreds of them.
    if theme.NAME != theme.DEFAULT or app.styleSheet() != theme.STYLE:
        theme.apply(theme.DEFAULT)
        app.setStyleSheet(theme.STYLE)


def see_through(widget):
    widget.resize(320, 200)
    widget.ensurePolished()
    img = QImage(widget.size(), QImage.Format.Format_ARGB32)
    img.fill(PROBE)
    widget.render(img, QPoint(0, 0))
    spots = [(3, 3), (3, widget.height() // 2), (widget.width() - 4, widget.height() - 4)]
    return [s for s in spots if QColor(img.pixel(*s)) == PROBE]


def kinds_of_popup():
    box = QMessageBox(QMessageBox.Icon.Question, "Update Quartermaster Desktop?", "A new version is out.",
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    box.button(QMessageBox.StandardButton.Yes).setText("Update now")
    menu = QMenu()
    menu.addAction("Export")
    files = QFileDialog()
    files.setOption(QFileDialog.Option.DontUseNativeDialog)
    combo = QComboBox()
    combo.addItems(["one", "two"])
    yield "message box", box
    yield "dialog", QDialog()
    yield "menu", menu
    yield "file dialog", files
    yield "combo list", combo.view().window()


@pytest.mark.parametrize("key", theme.ORDER)
def test_every_popup_is_solid_in_every_theme(app, key):
    theme.apply(key)
    app.setStyleSheet(theme.STYLE)
    for name, widget in kinds_of_popup():
        assert not see_through(widget), "%s is see-through in the %s theme" % (name, key)


def test_the_apps_own_dialogs_are_solid(app):
    from qmdesk.settingspage import ListEditor
    app.setStyleSheet(theme.STYLE)
    dialog = ListEditor("Ignored names", "One per line.", ["home"], 50, 32)
    assert not see_through(dialog)


# Popups inside the window. Over a full-screen window, a popup that is a window of its own was left to the desktop's
# compositor, which on Parrot (MATE) made it flicker and look half see-through. Now each is a card in the main window.

import os  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QMainWindow  # noqa: E402

from qmdesk import popups  # noqa: E402

HERE = Path(__file__).resolve().parent.parent


def window_for(tmp_path, splash=False):
    from quartermaster import config
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=splash)
    window.resize(960, 600)
    window.show()
    return window


def pump(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def later(app, fn, ms=50):
    QTimer.singleShot(ms, fn)


def test_a_question_is_a_card_in_the_window_and_answers(app, tmp_path):
    w = window_for(tmp_path)
    try:
        seen = {}

        def look_and_press():
            sheet = popups._modal[-1]
            box = sheet.dialog
            seen["window"] = box.isWindow()
            seen["inside"] = w.isAncestorOf(box)
            seen["visible"] = box.isVisible() and sheet.isVisible()
            seen["fits"] = w.rect().contains(sheet.card.geometry())
            box.button(QMessageBox.StandardButton.Yes).click()

        later(app, look_and_press)
        got = popups.ask(w, "Quit Quartermaster Desktop?", "The scan stops and its log is saved.")
        assert got == QMessageBox.StandardButton.Yes
        assert seen == {"window": False, "inside": True, "visible": True, "fits": True}
        assert not popups._modal and popups._guard is None      # nothing left behind

        later(app, lambda: popups._modal[-1].dialog.reject())  # Esc, or the ✕ on the card
        assert popups.ask(w, "Sure?", "Really?") == QMessageBox.StandardButton.No
    finally:
        w.close()


def test_the_update_question_is_inside_the_window(app, tmp_path, monkeypatch):
    from qmdesk import winupdate
    monkeypatch.setattr(winupdate, "supported", lambda: True)       # the packaged app, on Windows
    w = window_for(tmp_path)
    try:
        seen = {}

        def look():
            box = popups._modal[-1].dialog
            seen["title"] = box.windowTitle()
            seen["window"] = box.isWindow()
            seen["inside"] = w.isAncestorOf(box)
            box.button(QMessageBox.StandardButton.Cancel).click()

        later(app, look)
        w._offer_update("9.9.9")
        assert seen == {"title": "Update Quartermaster Desktop?", "window": False, "inside": True}
        assert w.isVisible()        # Cancel: the app stays open
    finally:
        w.close()


def test_the_page_behind_a_modal_card_takes_no_shortcuts(app, tmp_path):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeySequence, QShortcut
    w = window_for(tmp_path)
    try:
        seen = {}

        def look():
            sheet = popups._modal[-1]
            try:
                behind = QShortcut(QKeySequence("Ctrl+Alt+J"), w)
                own = QShortcut(QKeySequence("Ctrl+Alt+K"), sheet.dialog)
                guard = popups._guard
                seen["behind"] = guard.eventFilter(behind, QEvent(QEvent.Type.Shortcut))
                seen["own"] = guard.eventFilter(own, QEvent(QEvent.Type.Shortcut))
                seen["key behind"] = guard.eventFilter(w.stack, QEvent(QEvent.Type.KeyPress))
                seen["key on card"] = guard.eventFilter(sheet.dialog, QEvent(QEvent.Type.KeyPress))
            finally:
                sheet.dialog.reject()

        later(app, look)
        popups.ask(w, "Sure?", "Really?")
        assert seen == {"behind": True, "own": False, "key behind": True, "key on card": False}
        assert popups._guard is None        # gone with the card
    finally:
        w.close()


def test_queued_focus_only_returns_to_an_open_modal_sheet(app):
    from PySide6.QtCore import QEvent
    w = QMainWindow()
    w.show()
    dialog = QDialog(w)
    sheet = popups.show(dialog, modal=True)
    try:
        app.processEvents()
        focused = []
        sheet.focus = lambda: focused.append(True)
        popups._guard.eventFilter(w, QEvent(QEvent.Type.FocusIn))
        app.processEvents()
        assert focused
        focused.clear()

        # The window can receive focus as the dialog closes. A queued callback must not touch
        # the old dialog after popups.run has detached it, even if its card still exists.
        popups._guard.eventFilter(w, QEvent(QEvent.Type.FocusIn))
        dialog.reject()
        popups._drop(sheet)
        dialog.deleteLater()
        app.processEvents()
        assert not focused
    finally:
        if sheet in popups._modal:
            dialog.reject()
        w.close()


def test_destroying_a_sheet_releases_pending_callbacks(app):
    import gc
    import weakref
    from PySide6.QtCore import QCoreApplication, QEvent

    w = QMainWindow()
    w.show()
    try:
        dialog = QDialog(w)
        sheet = popups.show(dialog, modal=True)
        reference = weakref.ref(sheet)
        popups._guard.eventFilter(w, QEvent(QEvent.Type.FocusIn))
        dialog.reject()
        popups._drop(sheet)
        dialog.deleteLater()
        # Force destruction before the next timer tick.
        QCoreApplication.sendPostedEvents(sheet, QEvent.Type.DeferredDelete)
        del sheet
        app.processEvents()
        gc.collect()
        assert reference() is None
    finally:
        w.close()


def test_closed_host_can_go_before_the_next_dialog_opens():
    """Run in a child process so a native Qt teardown failure reports a single failed test."""
    import subprocess
    import sys
    from textwrap import dedent

    script = dedent("""
        import weakref
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox
        from qmdesk import popups, theme

        app = QApplication([])
        app.setStyleSheet(theme.STYLE)

        def close_host():
            w = QMainWindow()
            w.show()
            dialog = QDialog(w)
            QTimer.singleShot(5, dialog.reject)
            assert popups.run(dialog) == QDialog.DialogCode.Rejected
            dialog.deleteLater()
            app.processEvents()
            w.close()
            return weakref.ref(w)

        for _ in range(5):
            host = close_host()
            # The next modal loop delivers the previous card's deferred deletion.
            box = QMessageBox(QMessageBox.Icon.Question, "Test", "Continue?",
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            QTimer.singleShot(5, lambda: box.button(QMessageBox.StandardButton.Yes).click())
            assert popups.answer(box) == QMessageBox.StandardButton.Yes
            assert host() is None
    """)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QMDESK_WINDOW_POPUPS="0")
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", script], cwd=HERE, env=env,
                            capture_output=True, text=True, errors="replace", timeout=30)
    assert result.returncode == 0, result.stderr


def test_closing_host_ends_waiting_dialog(app):
    w = QMainWindow()
    w.show()
    dialog = QDialog(w)
    rescue = QTimer()
    rescue.setSingleShot(True)
    rescue.timeout.connect(dialog.reject)
    rescue.start(2000)
    try:
        QTimer.singleShot(5, w.close)
        assert popups.run(dialog) == QDialog.DialogCode.Rejected
        assert rescue.isActive(), "run() needed the timeout to close the hidden dialog"
        assert not popups._modal and popups._guard is None
    finally:
        rescue.stop()
        w.close()


def test_destroying_host_cancels_pending_question(app):
    w = QMainWindow()
    w.show()
    QTimer.singleShot(5, w.deleteLater)
    assert popups.ask(w, "Test", "Continue?") == QMessageBox.StandardButton.Cancel
    assert not popups._modal and popups._guard is None


@pytest.mark.parametrize("delete_host", [True, False])
def test_destroyed_modal_releases_shortcuts(app, delete_host):
    from PySide6.QtCore import QCoreApplication, QEvent
    w = QMainWindow()
    w.show()
    dialog = QDialog(w)
    popups.show(dialog, modal=True)
    assert popups._modal and popups._guard is not None
    target = w if delete_host else dialog
    target.deleteLater()
    QCoreApplication.sendPostedEvents(target, QEvent.Type.DeferredDelete)
    assert not popups._modal and popups._guard is None
    if not delete_host:
        w.close()


def test_closed_summary_does_not_keep_its_window_alive(app):
    import weakref
    from types import SimpleNamespace
    from qmdesk.drivesummary import DriveSummary

    w = QMainWindow()
    w.ctl = SimpleNamespace(cfg={}, prefs={})
    pages = []
    w.open_page = pages.append
    w.show()
    summary = DriveSummary(w, {}, 0, 0)
    popups.show(summary)
    summary._logs()
    assert pages == ["Logs"]
    owner = weakref.ref(w)
    w.close()
    del w
    assert owner() is None


def test_drive_summary_and_shortcuts_card_sit_in_the_window(app, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent
    w = window_for(tmp_path)
    try:
        w.show_keys()
        pump(app, 0.1)
        keys = w._keys
        assert not keys.isWindow() and w.isAncestorOf(keys) and keys.isVisible()
        keys.close()
        assert not keys.isVisible()
        w.show_keys()                       # F1 again opens the same card
        assert w._keys is keys and keys.isVisible()
        keys.close()

        st = {"wifi": 12, "ble": 3, "rows": 40, "elapsed": 600, "log": ""}
        w.show_drive_summary(st, 4200.0, 5)
        pump(app, 0.1)
        s = w.summary
        assert not s.isWindow() and w.isAncestorOf(s) and s.isVisible()
        sheet = s._sheet
        assert sheet.card.geometry().width() <= w.width() and sheet.height() <= w.height()
        w.resize(600, 960)                  # the screen turned: the card follows and still fits
        pump(app, 0.1)
        assert sheet.geometry().right() <= w.width() and sheet.geometry().bottom() <= w.height()
        w.show_drive_summary(st, 4200.0, 5)   # a newer one takes its place
        pump(app, 0.05)
        assert w.summary is not s and w.summary.isVisible()
        w.summary.close()
        assert w.summary is None
        for _ in range(2):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert w.findChildren(popups.Sheet) == [keys._sheet]
    finally:
        w.close()


def test_no_popup_opens_as_a_window_of_its_own():
    """Every dialog and message box in the app goes through popups. A new .exec() or static QMessageBox call
    would open a separate window again over the full-screen app."""
    bad = []
    pattern = re.compile(r"\.exec\(\)|QMessageBox\.(question|information|warning|critical)\(|"
                         r"QFileDialog\.get(Open|Save|Existing)")
    for path in sorted((HERE / "qmdesk").glob("*.py")):
        if path.name == "popups.py":
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#")[0]
            if pattern.search(code) and "menu" not in code.lower() and "app.exec()" not in code:
                bad.append("%s:%d: %s" % (path.name, n, line.strip()))
    assert not bad, "\n".join(bad)


def test_without_a_window_a_popup_still_works(app):
    box = QMessageBox(QMessageBox.Icon.Question, "Sure?", "Really?",
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    QTimer.singleShot(50, lambda: box.button(QMessageBox.StandardButton.Yes).click())
    assert popups.answer(box) == QMessageBox.StandardButton.Yes


def test_the_compositor_hint_is_harmless_off_x11(app):
    w = QMainWindow()
    assert popups.keep_composited(w) is False       # offscreen here: nothing to ask


# The boot animation plays in full

def test_boot_waits_and_never_skips_frames(app, tmp_path):
    from qmdesk import boot
    w = window_for(tmp_path, splash=True)
    try:
        b = w.boot
        assert b is not None and not w.timer.isActive()        # the page refresh waits under the boot screen
        end = time.time() + 8
        while not b.clock.isValid() and time.time() < end:     # on screen: a slow machine can take a moment
            app.processEvents()
            time.sleep(0.01)
        assert b.clock.isValid()
        before = b.played
        time.sleep(1.0)                                         # the app is busy for a second...
        b._step()
        assert b.played - before <= boot.STEP + 1e-6                    # ...and the animation waits instead of jumping
        b.skip()                                                # the click that opened the app does not skip it
        assert not b.done
        done = []
        b.finished.connect(lambda: done.append(time.time()))
        end = time.time() + boot.SECONDS + 4
        while not done and time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        assert done and b.played >= boot.SECONDS - 0.001        # every part of it was shown
        pump(app, 0.05)
        assert w.boot is None and w.timer.isActive()            # and then the pages come alive
    finally:
        w.close()


def test_a_click_skips_the_boot_once_it_has_been_seen(app, tmp_path):
    from qmdesk import boot
    w = window_for(tmp_path, splash=True)
    try:
        b = w.boot
        pump(app, 0.1)
        b.played = boot.NO_SKIP + 0.1
        b.skip()
        assert b.done
        pump(app, 0.05)
        assert w.boot is None
    finally:
        w.close()
