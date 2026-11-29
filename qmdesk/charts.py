"""Small charts drawn with QPainter, in the app's colours: a ring, bar lists, columns and a timeline."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme


def _text(p, rect, text, color=theme.TEXT, size=9, weight=QFont.Weight.Normal, align=Qt.AlignmentFlag.AlignLeft):
    p.setPen(QColor(color))
    p.setFont(theme.ui_font(size, weight))
    p.drawText(rect, int(align | Qt.AlignmentFlag.AlignVCenter), text)


class Ring(QWidget):
    """A ring chart with its legend beside it. segments: [(label, value, colour)]."""

    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments = []
        self.center_text, self.center_sub = "", ""
        self.setMinimumSize(240, 170)
        self.setMouseTracking(True)
        self._legend = []

    def set(self, segments, center_text="", center_sub=""):
        self.segments = [s for s in segments if s[1] > 0]
        self.center_text, self.center_sub = center_text, center_sub
        self.update()

    def sizeHint(self):
        return QSize(340, 190)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        p.setFont(theme.ui_font(9.5))
        names = max((p.fontMetrics().horizontalAdvance(s[0]) for s in self.segments), default=60)
        legend = 16 + names + 12 + 92
        d = max(90.0, min(h - 16, self.width() - legend - 26, self.width() * 0.5))
        box = QRectF(8, (h - d) / 2, d, d)
        total = sum(s[1] for s in self.segments)
        thick = max(12.0, d * 0.16)
        inner = box.adjusted(thick / 2, thick / 2, -thick / 2, -thick / 2)
        if not total:
            p.setPen(QPen(QColor(theme.LINE), thick))
            p.drawEllipse(inner)
        else:
            start = 90 * 16
            for label, value, color in self.segments:
                span = -int(round(360 * 16 * value / total))
                p.setPen(QPen(QColor(color), thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                p.drawArc(inner, start, span)
                start += span
        _text(p, QRectF(box.left(), box.center().y() - 18, box.width(), 24), self.center_text, theme.TEXT, 15,
              QFont.Weight.Bold, Qt.AlignmentFlag.AlignHCenter)
        _text(p, QRectF(box.left(), box.center().y() + 4, box.width(), 16), self.center_sub, theme.MUTED, 8,
              align=Qt.AlignmentFlag.AlignHCenter)
        # Legend
        x = box.right() + 18
        rows = len(self.segments)
        line = min(22.0, (h - 8) / max(1, rows))
        y = (h - line * rows) / 2
        self._legend = []
        for label, value, color in self.segments:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, y + line / 2 - 5, 10, 10), 3, 3)
            share = 100.0 * value / total if total else 0
            p.setFont(theme.ui_font(9.5))
            shown = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(self.width() - x - 108))
            _text(p, QRectF(x + 16, y, self.width() - x - 108, line), shown, theme.TEXT, 9.5)
            _text(p, QRectF(self.width() - 92, y, 88, line), "{:,}  ·  {:.0f}%".format(value, share), theme.MUTED, 9,
                  align=Qt.AlignmentFlag.AlignRight)
            self._legend.append((QRectF(x, y, self.width() - x, line), label))
            y += line
        p.end()

    def mousePressEvent(self, event):
        for rect, label in self._legend:
            if rect.contains(event.position()):
                self.picked.emit(label)


class Bars(QWidget):
    """A list of horizontal bars, biggest first. rows: [(label, value, colour, detail)]. Click picks a row."""

    picked = Signal(int)

    def __init__(self, parent=None, row_height=24, label_width=0.38, empty="Nothing yet"):
        super().__init__(parent)
        self.rows = []
        self.row_height = row_height
        self.label_width = label_width
        self.empty = empty
        self.setMouseTracking(True)
        self._hover = -1
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(40)

    def set(self, rows):
        """rows: [(label, value, colour, tooltip, shown value)]; the last two can be left out."""
        self.rows = rows
        self.setFixedHeight(max(40, len(rows) * self.row_height + 8))
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        return QSize(320, max(40, len(self.rows) * self.row_height + 8))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.rows:
            _text(p, QRectF(0, 0, self.width(), 32), self.empty, theme.FAINT, 9.5)
            p.end()
            return
        top = max((r[1] for r in self.rows), default=1) or 1
        lw = self.width() * self.label_width
        vw = 64
        bar_w = max(10.0, self.width() - lw - vw - 12)
        for i, row in enumerate(self.rows):
            label, value, color = row[:3]
            y = 4 + i * self.row_height
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(theme.RAISED))
                p.drawRoundedRect(QRectF(0, y, self.width(), self.row_height - 2), 5, 5)
            elided = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(lw - 10))
            _text(p, QRectF(6, y, lw - 8, self.row_height - 2), elided, theme.TEXT, 9.5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.LINE))
            track = QRectF(lw, y + self.row_height / 2 - 5, bar_w, 9)
            p.drawRoundedRect(track, 4, 4)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(track.left(), track.top(), max(4.0, bar_w * value / top), 9), 4, 4)
            shown = row[4] if len(row) > 4 else "{:,}".format(value)
            _text(p, QRectF(lw + bar_w + 6, y, vw, self.row_height - 2), shown, theme.MUTED, 9,
                  QFont.Weight.DemiBold, Qt.AlignmentFlag.AlignRight)
        p.end()

    def _row_at(self, pos):
        i = int((pos.y() - 4) // self.row_height)
        return i if 0 <= i < len(self.rows) else -1

    def mouseMoveEvent(self, event):
        i = self._row_at(event.position())
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()
        if i >= 0 and len(self.rows[i]) > 3 and self.rows[i][3]:
            QToolTip.showText(event.globalPosition().toPoint(), self.rows[i][3], self)

    def leaveEvent(self, event):
        self._hover = -1
        self.update()

    def mousePressEvent(self, event):
        i = self._row_at(event.position())
        if i >= 0:
            self.picked.emit(i)


class Columns(QWidget):
    """Vertical bars with a label under each: channels, hours. columns: [(label, value, colour)]."""

    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.title = title
        self.columns = []
        self.setMinimumHeight(130)
        self.setMouseTracking(True)

    def set(self, columns):
        self.columns = columns
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        _text(p, QRectF(4, 0, self.width(), 18), self.title, theme.MUTED, 8.5, QFont.Weight.DemiBold)
        if not self.columns:
            _text(p, QRectF(4, 20, self.width(), 30), "None found", theme.FAINT, 9)
            p.end()
            return
        top = max(c[1] for c in self.columns) or 1
        area = QRectF(4, 22, self.width() - 8, self.height() - 22 - 18)
        n = len(self.columns)
        step = area.width() / n
        bw = max(3.0, min(26.0, step * 0.7))
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(area.left(), area.bottom()), QPointF(area.right(), area.bottom()))
        label_every = max(1, int(math.ceil(n / max(1, area.width() / 26))))
        for i, (label, value, color) in enumerate(self.columns):
            x = area.left() + i * step + (step - bw) / 2
            h = max(2.0, area.height() * value / top)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, area.bottom() - h, bw, h), 2, 2)
            if i % label_every == 0:
                _text(p, QRectF(x - 10, area.bottom() + 2, bw + 20, 16), str(label), theme.FAINT, 7.5,
                      align=Qt.AlignmentFlag.AlignHCenter)
        p.end()

    def mouseMoveEvent(self, event):
        if not self.columns:
            return
        n = len(self.columns)
        i = int((event.position().x() - 4) / max(1.0, (self.width() - 8) / n))
        if 0 <= i < n:
            label, value, _ = self.columns[i]
            QToolTip.showText(event.globalPosition().toPoint(), "%s %s: %s" % (self.title.split(" ")[0], label,
                                                                               "{:,}".format(value)), self)


class Timeline(QWidget):
    """New devices per bar as stacked columns (Wi-Fi under Bluetooth), with alerts as red marks on top.
    Click a bar to see where you were then."""

    picked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bins = []
        self.setMinimumHeight(150)
        self.setMouseTracking(True)
        self.cursor_at = None
        self.step = 60

    def set(self, bins, step=60):
        self.bins = bins
        self.step = step
        self.cursor_at = None
        self.update()

    def _fmt(self):
        multi_day = len(self.bins) > 1 and time.localtime(self.bins[0][0]).tm_yday != \
            time.localtime(self.bins[-1][0]).tm_yday
        if self.step >= 86400:
            return "%d %b"
        if self.step >= 3600:
            return "%d %b %H:00" if multi_day else "%H:00"
        if self.step < 60:
            return "%H:%M:%S"
        return "%d %b %H:%M" if multi_day else "%H:%M"

    def _area(self):
        return QRectF(44, 12, self.width() - 56, self.height() - 12 - 24)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self._area()
        if not self.bins:
            _text(p, QRectF(0, 0, self.width(), self.height()), "No times in this log", theme.FAINT, 9.5,
                  align=Qt.AlignmentFlag.AlignHCenter)
            p.end()
            return
        top = max(b[1] + b[2] for b in self.bins) or 1
        p.setPen(QPen(QColor(theme.LINE), 1, Qt.PenStyle.DashLine))
        for f in (0.5, 1.0):
            y = area.bottom() - area.height() * f
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            _text(p, QRectF(0, y - 8, 40, 16), "{:,}".format(int(top * f)), theme.FAINT, 7.5,
                  align=Qt.AlignmentFlag.AlignRight)
        n = len(self.bins)
        step = area.width() / n
        bw = max(1.0, step * 0.8)
        for i, (t, wifi, bt, alerts) in enumerate(self.bins):
            x = area.left() + i * step
            hw = area.height() * wifi / top
            hb = area.height() * bt / top
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.WIFI_COLOR))
            p.drawRect(QRectF(x, area.bottom() - hw, bw, hw))
            p.setBrush(QColor(theme.BLE_COLOR))
            p.drawRect(QRectF(x, area.bottom() - hw - hb, bw, hb))
            if alerts:
                p.setBrush(QColor(theme.RED))
                p.drawEllipse(QPointF(x + bw / 2, area.top() + 2), 3.5, 3.5)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(area.left(), area.bottom()), QPointF(area.right(), area.bottom()))
        fmt = self._fmt()
        labels = max(2, min(n, int(area.width() // 80)))
        for k in range(labels):
            i = min(n - 1, int(round(k * (n - 1) / max(1, labels - 1))))
            x = area.left() + i * step + bw / 2
            _text(p, QRectF(x - 34, area.bottom() + 4, 68, 16), time.strftime(fmt, time.localtime(self.bins[i][0])),
                  theme.FAINT, 7.5, align=Qt.AlignmentFlag.AlignHCenter)
        if self.cursor_at is not None and 0 <= self.cursor_at < n:
            x = area.left() + self.cursor_at * step + bw / 2
            p.setPen(QPen(QColor(theme.GOLD), 1.5))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        p.end()

    def _index(self, pos):
        area = self._area()
        if not self.bins or not area.contains(QPointF(pos.x(), area.center().y())):
            return None
        return min(len(self.bins) - 1, max(0, int((pos.x() - area.left()) / (area.width() / len(self.bins)))))

    def mouseMoveEvent(self, event):
        i = self._index(event.position())
        if i is None:
            return
        t, wifi, bt, alerts = self.bins[i]
        fmt = self._fmt()
        QToolTip.showText(event.globalPosition().toPoint(), "%s – %s\n%d new Wi-Fi · %d new Bluetooth%s" % (
            time.strftime(fmt, time.localtime(t)), time.strftime(fmt, time.localtime(t + self.step)), wifi, bt,
            " · %d alert%s" % (alerts, "" if alerts == 1 else "s") if alerts else ""), self)

    def mousePressEvent(self, event):
        i = self._index(event.position())
        if i is not None:
            self.cursor_at = i
            self.update()
            self.picked.emit(float(self.bins[i][0]))


SECURITY_COLORS = {"Open": theme.RED, "WEP": theme.ORANGE, "WPA": theme.AMBER, "WPA2": theme.YELLOW,
                   "WPA2/WPA3": theme.LIME, "WPA3": theme.GREEN, "OWE": theme.CYAN, "Enterprise": theme.BLUE}
CATEGORY_COLORS = {"flock": theme.RED, "axon": theme.RED, "alpr": theme.RED, "mine": theme.GOLD,
                   "glasses": theme.PINK, "skimmer": theme.ORANGE, "raven": theme.AMBER, "airtag": theme.VIOLET,
                   "samsung_tag": theme.VIOLET, "google_tag": theme.VIOLET, "tile": theme.VIOLET, "drone": theme.CYAN,
                   "camera": theme.AMBER, "ring": theme.AMBER, "deauth": theme.RED, "eviltwin": theme.RED,
                   "hacker": theme.PINK, "lorawan": theme.BLUE, "ibeacon": theme.BLUE, "listener": theme.CYAN}


def category_color(category):
    return CATEGORY_COLORS.get(category, theme.AMBER)


def security_color(security):
    return SECURITY_COLORS.get(security, theme.MUTED)
