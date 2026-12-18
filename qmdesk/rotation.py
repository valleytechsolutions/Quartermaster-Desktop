"""The window's side of turning the screen: the choice kept in the prefs, putting it back when the app opens,
following the accelerometer in Automatic, and the "Keep this?" card after a turn picked by hand, which turns the
screen back by itself when nobody answers (a turn can leave the buttons where you cannot find them).

The turning itself is in display.py."""

import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout

from . import display, theme
from .widgets import button, label

CONFIRM_SECONDS = 15
SETTLE = 1.2            # seconds the device must stay at a new angle before Automatic turns the screen


class SensorProxy:
    """iio-sensor-proxy on the system bus: which edge of the screen points up."""

    SERVICE, PATH = "net.hadess.SensorProxy", "/net/hadess/SensorProxy"

    def __init__(self):
        self.iface = self.props = None
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusInterface
            bus = QDBusConnection.systemBus()
            if not bus.isConnected() or not bus.interface().isServiceRegistered(self.SERVICE).value():
                return
            iface = QDBusInterface(self.SERVICE, self.PATH, self.SERVICE, bus)
            props = QDBusInterface(self.SERVICE, self.PATH, "org.freedesktop.DBus.Properties", bus)
            if not iface.isValid() or not props.isValid():
                return
            self.iface, self.props = iface, props
            if not self._get("HasAccelerometer"):
                self.iface = self.props = None
                return
            self.iface.call("ClaimAccelerometer")
        except Exception:
            self.iface = self.props = None

    def __bool__(self):
        return self.iface is not None

    def _get(self, name):
        try:
            reply = self.props.call("Get", self.SERVICE, name)
            values = reply.arguments() if reply is not None else []
            value = values[0] if values else None
            return value.variant() if hasattr(value, "variant") else value
        except Exception:
            return None

    def angle(self):
        return display.SENSOR.get(str(self._get("AccelerometerOrientation") or ""), None)

    def release(self):
        if self.iface is not None:
            try:
                self.iface.call("ReleaseAccelerometer")
            except Exception:
                pass
            self.iface = None


class Rotation(QObject):
    """Owned by the window. `changed` tells Settings what the screen is at now."""
    changed = Signal()

    def __init__(self, window, prefs, screen_display=None):
        super().__init__(window)
        self.prefs = prefs
        self.display = screen_display if screen_display is not None else display.Display()
        self.angle = None           # the turn the screen has, when known
        self.message = ""
        self.sensor = None
        self.accel = None
        self._seen, self._since = None, 0.0
        self.confirm = None
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self._follow)
        # A turned screen is fitted to a moment later, by a timer of this object's own: it goes with the window.
        self.fit_timer = QTimer(self)
        self.fit_timer.setSingleShot(True)
        self.fit_timer.setInterval(300)
        self.fit_timer.timeout.connect(lambda: self.fit_window())
        # However the screen turned (here, the desktop's own auto-rotate, or its settings), keep the window on it.
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None:
            for screen in app.screens():
                self._watch(screen)
            app.screenAdded.connect(self._watch)

    @property
    def window(self):
        # Qt owns this child. Keeping the parent alive through a Python reference can
        # destroy the parent recursively while Qt is disposing of this child.
        return self.parent()

    def _watch(self, screen):
        # Connected to a method of this object, not a lambda: the screens outlive the window, and Qt drops a
        # connection to an object once it is deleted, where a lambda would still be called and reach a deleted one.
        screen.geometryChanged.connect(self._screen_changed)

    def _screen_changed(self, *_):
        self.fit_timer.start()

    # The choice
    @property
    def choice(self):
        return display.normalize(self.prefs.get("rotation", "system"))

    def hint(self):
        """The output the window is on, as the display tool names it."""
        try:
            handle = self.window.windowHandle()
            screen = handle.screen() if handle is not None else self.window.screen()
            return screen.name() if screen is not None else None
        except Exception:
            return None

    def read(self):
        try:
            self.angle = self.display.current(self.hint())
        except Exception:
            self.angle = None
        return self.angle

    def start(self):
        """When the app opens: put back a turn picked before, or start following the device."""
        choice = self.choice
        if choice == "auto":
            self.set_auto(True)
        elif choice != "system" and self.display.can_rotate:
            self.turn(int(choice), ask=False, keep=False)
        else:
            self.read()
            self.changed.emit()

    def choose(self, choice, ask=True):
        """From Settings: "system", "auto" or an angle."""
        choice = display.normalize(choice)
        if choice == "auto":
            self.prefs.set("rotation", "auto")
            self.set_auto(True)
            return True
        self.set_auto(False)
        if choice == "system":
            self.prefs.set("rotation", "system")
            self.changed.emit()
            return True
        return self.turn(int(choice), ask=ask)

    def step(self, by=90):
        """Turn a further quarter clockwise (Ctrl+Shift+R), from wherever the screen is now."""
        now = self.read()
        if now is None:
            now = int(self.choice) if self.choice.isdigit() else 0
        self.set_auto(False)
        return self.turn(display.turned(now, by), ask=True)

    def turn(self, angle, ask=True, keep=True):
        before, choice = self.read(), self.choice
        ok, message, name = self.display.rotate(angle, self.hint())
        self.message = message
        if not ok:
            self.changed.emit()
            if ask:
                self.window.toast("Could not turn the screen: %s" % _short(message), theme.AMBER, 7)
            return False
        self.angle = angle
        if keep:
            self.prefs.set("rotation", str(angle))
        self.changed.emit()
        QTimer.singleShot(400, self.fit_window)
        QTimer.singleShot(1500, self.fit_window)
        if ask and before is not None and before != angle:
            self._ask(before, angle, choice)
        return True

    # After a turn
    def fit_window(self):
        """Keep the window on the screen after it turned: full screen stays full screen, a window shrinks to fit."""
        w = self.window
        handle = w.windowHandle()
        screen = handle.screen() if handle is not None else None
        if screen is None:
            return
        if w.isFullScreen():
            if w.size() != screen.geometry().size():
                w.showFullScreen()      # asks the window manager again for the whole of the turned screen
            return
        if w.isMaximized():
            return
        room = screen.availableGeometry()
        frame = w.frameGeometry()
        width, height = min(w.width(), room.width() - 8), min(w.height(), room.height() - 40)
        if (width, height) != (w.width(), w.height()):
            w.resize(max(w.minimumWidth(), width), max(w.minimumHeight(), height))
            frame = w.frameGeometry()
        x = min(max(frame.x(), room.x()), room.right() - frame.width() + 1)
        y = min(max(frame.y(), room.y()), room.bottom() - frame.height() + 1)
        if (x, y) != (frame.x(), frame.y()):
            w.move(x, y)

    def _ask(self, before, angle, choice):
        if self.confirm is not None:
            self.confirm.close()
        self.confirm = KeepCard(self.window, angle)
        self.confirm.answered.connect(lambda keep: self._answered(keep, before, choice))
        QTimer.singleShot(600, self._show_confirm)

    def _show_confirm(self):
        if self.confirm is not None and self.window.isVisible():
            from . import popups
            if popups.show(self.confirm, modal=True) is None:
                self.confirm.place()

    def _answered(self, keep, before, choice):
        self.confirm = None
        if keep:
            self.window.toast("Screen kept at %s" % display.describe(self.angle), theme.GREEN)
            return
        self.turn(before, ask=False, keep=False)
        self.prefs.set("rotation", choice)
        if choice == "auto":
            self.set_auto(True)
        self.window.toast("Screen turned back to %s" % display.describe(before))

    # Automatic
    def set_auto(self, on):
        if not on:
            self.auto_timer.stop()
            if self.sensor is not None:
                self.sensor.release()
            self.sensor = self.accel = None
            return True
        if self.sensor is None and self.accel is None:
            sensor = SensorProxy()
            if sensor:
                self.sensor = sensor
            else:
                accel = display.Accelerometer()
                self.accel = accel if accel else None
        self._seen, self._since = None, 0.0
        self.read()
        self.changed.emit()
        if self.sensor is None and self.accel is None:
            return False
        self.auto_timer.start(500)
        return True

    @property
    def has_sensor(self):
        if self.sensor is not None or self.accel is not None:
            return True
        return bool(SensorProxy()) or bool(display.Accelerometer())

    def _follow(self):
        if self.confirm is not None:
            return
        if self.sensor is not None:
            want = self.sensor.angle()
        else:
            reading = self.accel.reading() if self.accel is not None else None
            want = display.orientation_from(*reading, last=self._seen) if reading else None
        now = time.monotonic()
        if want is None or want != self._seen:
            self._seen, self._since = want, now
            return
        if want != self.angle and now - self._since >= SETTLE:
            self.turn(want, ask=False, keep=False)

    def stop(self):
        self.set_auto(False)
        if self.confirm is not None:        # a closed window must not leave a modal card behind
            card, self.confirm = self.confirm, None
            card.timer.stop()
            card._done = True
            card.done(QDialog.DialogCode.Rejected.value)


def screen_icon(angle, size=40, color=None, lit=False):
    """A small screen turned to `angle`, with a gold edge where the top of the picture is."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
    ratio = 2.0
    pix = QPixmap(int(size * ratio), int(size * ratio))
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(size / 2, size / 2)
    p.rotate(angle)
    w, h = size * 0.78, size * 0.5
    body = QRectF(-w / 2, -h / 2, w, h)
    p.setPen(QPen(QColor(color or (theme.GOLD if lit else theme.MUTED)), 1.6))
    p.setBrush(QColor(theme.RAISED))
    p.drawRoundedRect(body, 3, 3)
    p.setPen(QPen(QColor(theme.GOLD), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(body.left() + 5, body.top() + 3.5, body.right() - 5, body.top() + 3.5)
    # An arrow from the middle towards the top of the picture.
    p.setPen(QPen(QColor(color or (theme.TEXT if lit else theme.MUTED)), 1.6, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(0, int(h * 0.28), 0, int(-h * 0.12))
    p.drawLine(-4, int(-h * 0.12) + 4, 0, int(-h * 0.12))
    p.drawLine(4, int(-h * 0.12) + 4, 0, int(-h * 0.12))
    p.end()
    return QIcon(pix)


def _short(message):
    message = " ".join(str(message).split())
    return message if len(message) <= 120 else message[:117] + "…"


class KeepCard(QDialog):
    """"Keep this screen turn?" Turns back by itself after CONFIRM_SECONDS."""
    answered = Signal(bool)

    def __init__(self, window, angle):
        super().__init__(window)
        self.setWindowTitle("Keep this screen turn?")
        self.setProperty("sheetTitle", False)
        self.setObjectName("keepCard")
        self.setStyleSheet("#keepCard { background: %s; border: 1px solid %s; border-radius: 12px; }"
                           % (theme.RAISED, theme.GOLD))
        self.setModal(True)
        self.finished.connect(self.deleteLater)
        self._done = False
        self.left = CONFIRM_SECONDS
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(8)
        lay.addWidget(label("Keep %s?" % display.describe(angle), None, 13, QFont.Weight.Bold))
        self.note = label("", "muted", 10, wrap=True)
        lay.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch(1)
        self.b_back = button("Turn back", None, lambda: self._answer(False))
        self.b_keep = button("Keep", "primary", lambda: self._answer(True))
        self.b_keep.setDefault(True)
        row.addWidget(self.b_back)
        row.addWidget(self.b_keep)
        lay.addLayout(row)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)
        self._say()

    def place(self):
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            g = parent.geometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + (g.height() - self.height()) // 2)

    def _say(self):
        self.note.setText("The screen turns back by itself in %d second%s." % (self.left, "" if self.left == 1 else "s"))

    def _tick(self):
        self.left -= 1
        if self.left <= 0:
            self._answer(False)
            return
        self._say()

    def _answer(self, keep):
        if self._done:
            return
        self._done = True
        self.timer.stop()
        self.answered.emit(keep)
        self.accept()

    def reject(self):
        self._answer(False)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._answer(True)
            return
        super().keyPressEvent(event)
