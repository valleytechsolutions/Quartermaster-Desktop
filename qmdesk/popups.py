"""Popups drawn inside the app's own window.

A dialog or message box used to be a window of its own. Over a full-screen app, a desktop's compositor (Marco on
Parrot's MATE, xfwm4, picom...) hands the screen straight to the full-screen window and takes it back whenever
another window opens on top, so a popup could flicker between showing and not, look half see-through, or show
stale pieces of what was behind it. Here every popup is a card in the main window instead, over a dimmed page:
the compositor never sees a second window, so there is nothing for it to get wrong. It also follows the screen
when it turns, and keeps the theme's look on every desktop.

    popups.run(dialog)                 modal: waits for an answer and returns dialog.result(), like exec()
    popups.show(dialog)                not modal: the app keeps running behind it (drive summary, shortcuts)
    popups.show(dialog, modal=True)    modal without waiting (answers through the dialog's own signals)
    popups.ask(parent, title, text)    a question; returns the QMessageBox.StandardButton pressed
    popups.tell(parent, title, text)   a note with OK
    popups.open_file / open_files / save_file   the file picker, in the window too

With no main window to go in (a test that builds a dialog alone, or QMDESK_WINDOW_POPUPS=1 in the
environment), each falls back to an ordinary dialog window."""

import os
import weakref

from PySide6.QtCore import QEvent, QEventLoop, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QMessageBox, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from . import theme

MARGIN = 16         # the least room left around a card at each edge of the window
DIM = 130           # how dark the page behind a modal card goes (0-255)

_modal = []         # the open modal sheets, newest last
_guard = None


def host(parent):
    """The main window a popup for parent goes in, or None."""
    if os.environ.get("QMDESK_WINDOW_POPUPS") == "1" or parent is None:
        return None
    try:
        win = parent.window()
    except RuntimeError:
        return None
    return win if isinstance(win, QMainWindow) and win.isVisible() else None


class _Guard(QObject):
    """While a modal card is open, the page behind it takes no keys or shortcuts, and focus stays on the card."""

    def eventFilter(self, obj, event):
        if not _modal:
            return False
        kind = event.type()
        if kind not in (QEvent.Type.Shortcut, QEvent.Type.ShortcutOverride, QEvent.Type.FocusIn,
                        QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False
        top = _modal[-1]
        if _inside(obj, top):
            return False
        if kind == QEvent.Type.Shortcut:
            return True                 # F5, Ctrl+B and the rest wait until the card is answered
        if not isinstance(obj, QWidget) or obj.window() is not top.window():
            return False                # another window: a menu or list the card itself opened
        if kind == QEvent.Type.FocusIn:
            top.refocus_timer.start(0)
            return False
        return True                     # keys meant for the page behind


def _inside(obj, sheet):
    while obj is not None:
        if obj is sheet:
            return True
        obj = obj.parent()
    return False


def _guarding(on):
    global _guard
    app = QApplication.instance()
    if app is None:
        return
    if on and _guard is None:
        _guard = _Guard()
        app.installEventFilter(_guard)
    elif not on and _guard is not None:
        app.removeEventFilter(_guard)
        _guard = None


def _unregister(sheet):
    """A window or dialog can be destroyed without emitting QDialog.finished."""
    if sheet in _modal:
        _modal.remove(sheet)
        if not _modal:
            _guarding(False)


class Sheet(QWidget):
    """Covers the main window (dimming it when modal) and holds one dialog on a card in the middle."""

    def __init__(self, window, dialog, modal):
        super().__init__(window)
        # Qt owns this child. A strong reference back to the window can release its last
        # Python owner in the middle of QWidget destruction when deleteLater is delivered.
        self.dialog = dialog
        self.modal = modal
        self.setObjectName("sheet")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)

        self.card = QFrame(self)
        self.card.setObjectName("sheetCard")
        self.card.setStyleSheet(
            "#sheetCard { background: %s; border: 1px solid %s; border-radius: 12px; }"
            "#sheetTitle { color: %s; }"
            "#sheetClose { background: transparent; border: none; border-radius: 6px; color: %s; padding: 2px 6px; }"
            "#sheetClose:hover { background: %s; color: %s; }"
            % (theme.BG, theme.GOLD_DIM if modal else theme.LINE, theme.TEXT, theme.MUTED, theme.RAISED, theme.TEXT))
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(1, 1, 1, 1)
        lay.setSpacing(0)
        self.head = None
        title = dialog.windowTitle()
        if title and dialog.property("sheetTitle") is not False:
            self.head = QWidget()
            hl = QHBoxLayout(self.head)
            hl.setContentsMargins(18, 12, 8, 0)
            name = QLabel(title)
            name.setObjectName("sheetTitle")
            name.setFont(theme.ui_font(11, QFont.Weight.Bold))
            hl.addWidget(name, 1)
            close = QToolButton()
            close.setObjectName("sheetClose")
            close.setText("✕")
            close.setToolTip("Close (Esc)")
            close.setCursor(Qt.CursorShape.PointingHandCursor)
            close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            close.clicked.connect(dialog.reject)
            hl.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
            lay.addWidget(self.head)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("sheetScroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        lay.addWidget(self.scroll)

        dialog.setParent(None)
        dialog.setWindowFlags(Qt.WindowType.Widget)
        dialog.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.scroll.setWidget(dialog)
        dialog._sheet = self
        dialog.finished.connect(self._finished)
        dialog.destroyed.connect(self._dialog_destroyed)
        if modal:
            ref = weakref.ref(self)
            self.destroyed.connect(lambda: _unregister(ref()))
        # Child timers coalesce requests and drop their callbacks when the card is destroyed.
        # A queued Python method can otherwise outlive both the card and its dialog.
        self.refocus_timer = self._timer(self._refocus)
        self._raise_timer = self._timer(self._keep_on_top)
        self._settle_timer = self._timer(self._settle)
        window.installEventFilter(self)

    def _timer(self, callback):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        return timer

    # Size and place
    def want(self):
        d = self.dialog
        hint = d.sizeHint().expandedTo(d.minimumSizeHint()).expandedTo(d.minimumSize())
        if d.maximumWidth() < hint.width():
            hint.setWidth(d.maximumWidth())
        head = self.head.sizeHint().height() if self.head is not None else 0
        return QSize(hint.width() + 2, hint.height() + head + 2)

    def place(self):
        r = self.parentWidget().rect()
        want = self.want()
        room = QSize(max(120, r.width() - 2 * MARGIN), max(120, r.height() - 2 * MARGIN))
        w, h = min(want.width(), room.width()), min(want.height(), room.height())
        # Scroll bars only when the window is really too small for the card (a tall card on a short screen).
        on, off = Qt.ScrollBarPolicy.ScrollBarAsNeeded, Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self.scroll.setHorizontalScrollBarPolicy(on if want.width() > room.width() else off)
        self.scroll.setVerticalScrollBarPolicy(on if want.height() > room.height() else off)
        x, y = (r.width() - w) // 2, (r.height() - h) // 2
        if self.modal:
            self.setGeometry(r)
            self.card.setGeometry(x, y, w, h)
        else:
            self.setGeometry(x, y, w, h)
            self.card.setGeometry(0, 0, w, h)
        self.raise_()

    def eventFilter(self, obj, event):
        if obj is not self.parentWidget():
            return False
        if event.type() == QEvent.Type.Hide and self in _modal and not obj.isVisible():
            # Closing the host must also let a waiting run() return.
            self.dialog.reject()
        elif event.type() == QEvent.Type.Resize and self.isVisible():
            self.place()
        elif event.type() == QEvent.Type.ChildAdded and self.isVisible() and self.modal:
            self._raise_timer.start(0)
        return False

    def _keep_on_top(self):
        if self.isVisible():
            self.raise_()
            for sheet in _modal:          # a newer modal card stays over this one
                if sheet is not self:
                    sheet.raise_()

    # Show and hide
    def open(self):
        self.place()
        self.show()
        self.dialog.show()
        self.place()
        self._settle_timer.start(0)  # a message box settles its own size once shown
        if self.modal:
            if self not in _modal:
                _modal.append(self)
            _guarding(True)
        self.focus()

    def _settle(self):
        if self.isVisible():
            self.place()

    def _refocus(self):
        # Hiding a dialog gives the window focus. By the next tick the dialog may have been
        # detached and destroyed, or a different modal may have opened over this one.
        if _modal and _modal[-1] is self and self.isVisible():
            self.focus()

    def focus(self):
        d = self.dialog
        target = None
        for b in d.findChildren(QWidget):
            if getattr(b, "isDefault", None) is not None and b.isDefault() and b.isVisible():
                target = b
                break
        (target or d).setFocus(Qt.FocusReason.PopupFocusReason)

    def _finished(self, _result=0):
        was_top = bool(_modal) and _modal[-1] is self
        _unregister(self)
        self.hide()
        self.refocus_timer.stop()
        self._raise_timer.stop()
        self._settle_timer.stop()
        if was_top and _modal:
            _modal[-1].focus()

    def _dialog_destroyed(self):
        self._finished()
        self.deleteLater()

    def paintEvent(self, event):
        if self.modal:
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(0, 0, 0, DIM))
            p.end()

    def mousePressEvent(self, event):
        event.accept()          # a tap on the dimmed page does nothing, as with any modal dialog

    def wheelEvent(self, event):
        event.accept()


def _sheet(dialog, modal):
    sheet = getattr(dialog, "_sheet", None)
    try:
        if sheet is not None and sheet.modal == modal:
            return sheet
    except RuntimeError:
        pass
    win = host(dialog.parentWidget())
    if win is None:
        return None
    return Sheet(win, dialog, modal)


def show(dialog, modal=False):
    """Shows dialog on a card in its main window; the app keeps running. Returns the sheet, or None when it fell
    back to a window of its own."""
    sheet = _sheet(dialog, modal)
    if sheet is None:
        dialog.setModal(modal)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return None
    sheet.open()
    return sheet


def run(dialog):
    """Shows dialog on a modal card in its main window and waits for it to be answered. Returns
    dialog.result() (QDialog.Accepted/Rejected, or for a message box the standard button pressed)."""
    sheet = _sheet(dialog, True)
    if sheet is None:
        return dialog.exec()
    loop = QEventLoop()
    dialog.finished.connect(loop.quit)
    dialog.destroyed.connect(loop.quit)
    sheet.destroyed.connect(loop.quit)
    sheet.open()
    if dialog.isVisible():
        loop.exec()
    try:
        result = dialog.result()
        dialog.finished.disconnect(loop.quit)
    except (RuntimeError, TypeError):
        return 0
    sheet.hide()
    _drop(sheet)
    return result


def _drop(sheet):
    """Takes the dialog off its card (it stays usable to read its answers) and lets the card go."""
    d = sheet.dialog
    try:
        sheet.parentWidget().removeEventFilter(sheet)
        d.finished.disconnect(sheet._finished)
        d.destroyed.disconnect(sheet._dialog_destroyed)
        sheet.scroll.takeWidget()
        d.setParent(None)
        d._sheet = None
        sheet.dialog = None          # the dialog can itself hold a reference to the window
        sheet.deleteLater()
    except RuntimeError:
        pass


def message(parent, title, text, icon=QMessageBox.Icon.Information, buttons=QMessageBox.StandardButton.Ok,
            default=None):
    box = QMessageBox(icon, title, text, buttons, parent)
    if default is not None:
        box.setDefaultButton(default)
    return box


def ask(parent, title, text, buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        default=None, icon=QMessageBox.Icon.Question):
    """A question. Returns the QMessageBox.StandardButton pressed (Esc gives No or Cancel)."""
    box = message(parent, title, text, icon, buttons, default)
    return answer(box)


def answer(box):
    """Runs a message box made by the caller and returns the standard button pressed."""
    run(box)
    try:
        pressed = box.clickedButton()
    except RuntimeError:      # the host was destroyed while the question was open
        return QMessageBox.StandardButton.Cancel
    if pressed is not None:
        return box.standardButton(pressed)
    S = QMessageBox.StandardButton           # closed without a button (Esc, the ✕): the box's "no" answer
    for std in (S.Cancel, S.No, S.Close, S.Abort):
        if box.button(std) is not None:
            return std
    return S.Cancel


def tell(parent, title, text, icon=QMessageBox.Icon.Information):
    run(message(parent, title, text, icon))


def _files(parent, caption, start, filters, mode, accept_mode):
    dialog = QFileDialog(parent, caption, start, filters)
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setFileMode(mode)
    dialog.setAcceptMode(accept_mode)
    dialog.setMinimumSize(0, 0)
    win = host(parent)
    if win is not None:
        dialog.resize(min(760, win.width() - 2 * MARGIN), min(520, win.height() - 2 * MARGIN - 40))
    run(dialog)
    ok = run_ok(dialog)
    return (dialog.selectedFiles() if ok else []), (dialog.selectedNameFilter() if ok else "")


def run_ok(dialog):
    try:
        return dialog.result() == QDialog.DialogCode.Accepted.value
    except RuntimeError:
        return False


def open_file(parent, caption, start="", filters=""):
    files, chosen = _files(parent, caption, start, filters, QFileDialog.FileMode.ExistingFile,
                           QFileDialog.AcceptMode.AcceptOpen)
    return (files[0] if files else ""), chosen


def open_files(parent, caption, start="", filters=""):
    return _files(parent, caption, start, filters, QFileDialog.FileMode.ExistingFiles,
                  QFileDialog.AcceptMode.AcceptOpen)


def open_folder(parent, caption, start=""):
    """A folder to read, or "" when the person backs out."""
    files, _ = _files(parent, caption, start, "", QFileDialog.FileMode.Directory, QFileDialog.AcceptMode.AcceptOpen)
    return files[0] if files else ""


def save_file(parent, caption, start="", filters=""):
    files, chosen = _files(parent, caption, start, filters, QFileDialog.FileMode.AnyFile,
                           QFileDialog.AcceptMode.AcceptSave)
    return (files[0] if files else ""), chosen


def keep_composited(window):
    """Asks an X11 compositor to keep compositing the full-screen window (_NET_WM_BYPASS_COMPOSITOR = 2) rather
    than handing it the screen directly. Menus, lists and tips are still small windows of their own; without this
    some compositors switch in and out of that direct mode as each one opens, and the screen flickers.
    Returns True when the hint was set. Does nothing on Wayland or without libX11."""
    app = QApplication.instance()
    if app is None or app.platformName() != "xcb":
        return False
    try:
        import ctypes
        import ctypes.util
        name = ctypes.util.find_library("X11") or "libX11.so.6"
        x11 = ctypes.cdll.LoadLibrary(name)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        display = x11.XOpenDisplay(None)
        if not display:
            return False
        try:
            atom = x11.XInternAtom(display, b"_NET_WM_BYPASS_COMPOSITOR", 0)
            value = ctypes.c_long(2)        # 2: please do not bypass the compositor
            xa_cardinal, prop_mode_replace = 6, 0
            x11.XChangeProperty(display, int(window.winId()), atom, xa_cardinal, 32, prop_mode_replace,
                                ctypes.byref(value), 1)
            x11.XFlush(display)
        finally:
            x11.XCloseDisplay(display)
        return True
    except (OSError, AttributeError, ValueError):
        return False
