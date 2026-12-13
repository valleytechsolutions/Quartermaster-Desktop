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
            x = min(max(x, 34.0), self.width() - 34.0)       # the first and last labels stay whole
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


SECURITY_COLORS = theme.Tokens({"Open": "RED", "WEP": "ORANGE", "WPA": "AMBER", "WPA2": "YELLOW",
                                 "WPA2/WPA3": "LIME", "WPA3": "GREEN", "OWE": "CYAN", "Enterprise": "BLUE"})
CATEGORY_COLORS = theme.Tokens({"flock": "RED", "axon": "RED", "alpr": "RED", "mine": "GOLD",
                                 "glasses": "PINK", "skimmer": "ORANGE", "raven": "AMBER", "airtag": "VIOLET",
                                 "samsung_tag": "VIOLET", "google_tag": "VIOLET", "tile": "VIOLET", "drone": "CYAN",
                                 "camera": "AMBER", "ring": "AMBER", "deauth": "RED", "eviltwin": "RED",
                                 "hacker": "PINK", "lorawan": "BLUE", "ibeacon": "BLUE", "listener": "CYAN",
                                 "adult": "PINK"})


def category_color(category):
    return CATEGORY_COLORS.get(category, theme.AMBER)


GRADE_COLORS = theme.Tokens({"A": "GREEN", "B": "LIME", "C": "YELLOW", "D": "ORANGE", "F": "RED"})


def grade_color(grade):
    """A security grade's colour in the theme that is on (the grade itself carries the original one)."""
    return GRADE_COLORS.get(grade.get("letter"), grade.get("color") or theme.MUTED)


def security_color(security):
    return SECURITY_COLORS.get(security, theme.MUTED)


class GradeBadge(QWidget):
    """The security grade of a drive: a big letter in a ring that fills to the score, with the verdict beside it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grade = None
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(104)

    def set(self, grade):
        self.grade = grade
        self.setToolTip("" if not grade else
                        "Each network scores what its security is worth (WPA3 and Enterprise 100, WPA2 70, WPA 25, "
                        "WEP 5, Open 0), less a little for WPS or TKIP. The grade is the average over %d networks."
                        % grade["networks"])
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = self.grade
        d = min(self.height() - 8, 92)
        box = QRectF(4, (self.height() - d) / 2, d, d)
        thick = 8.0
        inner = box.adjusted(thick / 2, thick / 2, -thick / 2, -thick / 2)
        p.setPen(QPen(QColor(theme.LINE), thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(inner)
        if not g:
            _text(p, box, "—", theme.FAINT, 26, QFont.Weight.Bold, Qt.AlignmentFlag.AlignHCenter)
            _text(p, QRectF(box.right() + 16, 0, self.width() - box.right() - 16, self.height()),
                  "No Wi-Fi to grade", theme.FAINT, 10)
            p.end()
            return
        color = QColor(grade_color(g))
        glow = QColor(color)
        glow.setAlpha(40)
        p.setPen(QPen(glow, thick + 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(inner, 90 * 16, -int(360 * 16 * g["score"] / 100.0))
        p.setPen(QPen(color, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(inner, 90 * 16, -int(360 * 16 * max(1, g["score"]) / 100.0))
        _text(p, box.adjusted(0, -6, 0, -6), g["letter"], grade_color(g), 30, QFont.Weight.Black,
              Qt.AlignmentFlag.AlignHCenter)
        _text(p, QRectF(box.left(), box.center().y() + 14, box.width(), 14), "%d / 100" % g["score"], theme.MUTED,
              7.5, QFont.Weight.DemiBold, Qt.AlignmentFlag.AlignHCenter)
        x = box.right() + 16
        w = self.width() - x - 4
        _text(p, QRectF(x, box.top() + 4, w, 16), "SECURITY GRADE", theme.MUTED, 7.5, QFont.Weight.Bold)
        p.setPen(QColor(theme.TEXT))
        p.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        p.drawText(QRectF(x, box.top() + 22, w, box.height() - 22),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                   g["verdict"])
        p.end()


class RouteSketch(QWidget):
    """The shape of the drive in a small box, coloured by how much was new along the way, with start and end."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pieces = []
        self.bounds = None
        self.heat = []
        self.pins = []
        self.setMinimumSize(120, 90)

    def set(self, route, heat=(), pins=()):
        self.pieces = [[(lat, lon) for lat, lon, *_ in piece] for piece in route]
        self.heat = [h[2] for h in heat]
        self.pins = [(a["lat"], a["lon"], category_color(a["category"]), a["alert"]) for a in pins
                     if a.get("lat") is not None]
        self.bounds = None
        # The bounds are fixed until the report changes. Recomputing them in xy()
        # scans the entire route twice per point on every repaint.
        lats = [lat for piece in self.pieces for lat, _ in piece]
        if len(lats) >= 2:
            lons = [lon for piece in self.pieces for _, lon in piece]
            lats.extend(a[0] for a in self.pins)
            lons.extend(a[1] for a in self.pins)
            k = math.cos(math.radians(sum(lats) / len(lats)))
            west, north = min(lons), max(lats)
            self.bounds = west, north, k, max(1e-7, (max(lons) - west) * k), max(1e-7, north - min(lats))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(QColor(theme.MAP_BG))
        p.drawRoundedRect(r, 10, 10)
        # A faint grid, like a chart plotter.
        p.setPen(QPen(theme.qcolor(theme.LINE, 120), 1))
        for k in range(1, 4):
            x = r.left() + r.width() * k / 4
            y = r.top() + r.height() * k / 4
            p.drawLine(QPointF(x, r.top() + 4), QPointF(x, r.bottom() - 4))
            p.drawLine(QPointF(r.left() + 4, y), QPointF(r.right() - 4, y))
        if self.bounds is None:
            _text(p, r, "No route in this log", theme.FAINT, 8.5, align=Qt.AlignmentFlag.AlignHCenter)
            p.end()
            return
        west, north, k, w, h = self.bounds
        pad = 12
        scale = min((r.width() - 2 * pad) / w, (r.height() - 2 * pad) / h)
        ox = r.left() + (r.width() - w * scale) / 2
        oy = r.top() + (r.height() - h * scale) / 2

        def xy(lat, lon):
            return QPointF(ox + (lon - west) * k * scale, oy + (north - lat) * scale)

        i = 0
        for piece in self.pieces:
            screen = [xy(*pt) for pt in piece]
            p.setPen(QPen(QColor(0, 0, 0, 160), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            for a, b in zip(screen, screen[1:]):
                p.drawLine(a, b)
            previous = None
            for a, b in zip(screen, screen[1:]):
                v = self.heat[i] if i < len(self.heat) else 0.0
                if v != previous:
                    p.setPen(QPen(QColor(heat_color(v)), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    previous = v
                p.drawLine(a, b)
                i += 1
            i += 1
        for lat, lon, color, strong in self.pins:
            p.setPen(QPen(QColor(0, 0, 0, 200), 1.2))
            p.setBrush(QColor(color))
            p.drawEllipse(xy(lat, lon), 3.6 if strong else 2.6, 3.6 if strong else 2.6)
        start, end = xy(*self.pieces[0][0]), xy(*self.pieces[-1][-1])
        for pt, color in ((start, theme.GREEN), (end, theme.RED)):
            p.setPen(QPen(QColor(theme.BG), 2))
            p.setBrush(QColor(color))
            p.drawEllipse(pt, 4.5, 4.5)
        p.end()


def heat_color(v):
    """The map's own route colours, so the sketch and the map agree: quiet stretches cool, busy ones hot."""
    from .tilemap import ramp
    return ramp(v).name()


class Curve(QWidget):
    """Devices found so far against time, as two filled lines (Wi-Fi and Bluetooth). points: [(t, wifi, bt)]."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = []
        self.setMinimumHeight(150)
        self.setMouseTracking(True)
        self.hover = None

    def set(self, points):
        self.points = points
        self.hover = None
        self.update()

    def _area(self):
        return QRectF(46, 10, self.width() - 58, self.height() - 10 - 22)

    def paintEvent(self, event):
        from PySide6.QtGui import QLinearGradient, QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self._area()
        if len(self.points) < 2:
            _text(p, QRectF(self.rect()), "Not enough times in this log", theme.FAINT, 9.5,
                  align=Qt.AlignmentFlag.AlignHCenter)
            p.end()
            return
        t0, t1 = self.points[0][0], self.points[-1][0]
        top = max(1, max(w + b for _, w, b in self.points))
        span = max(1e-6, t1 - t0)

        def xy(t, v):
            return QPointF(area.left() + area.width() * (t - t0) / span, area.bottom() - area.height() * v / top)

        p.setPen(QPen(QColor(theme.LINE), 1, Qt.PenStyle.DashLine))
        for f in (0.25, 0.5, 0.75, 1.0):
            y = area.bottom() - area.height() * f
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            _text(p, QRectF(0, y - 8, 40, 16), "{:,}".format(int(round(top * f))), theme.FAINT, 7.5,
                  align=Qt.AlignmentFlag.AlignRight)
        for values, color in (([w + b for _, w, b in self.points], theme.BLE_COLOR),
                              ([w for _, w, _ in self.points], theme.WIFI_COLOR)):
            line = QPainterPath(xy(self.points[0][0], values[0]))
            for (t, _, _), v in zip(self.points[1:], values[1:]):
                line.lineTo(xy(t, v))
            fill = QPainterPath(line)
            fill.lineTo(QPointF(area.right(), area.bottom()))
            fill.lineTo(QPointF(area.left(), area.bottom()))
            fill.closeSubpath()
            grad = QLinearGradient(0, area.top(), 0, area.bottom())
            grad.setColorAt(0, theme.qcolor(color, 110))
            grad.setColorAt(1, theme.qcolor(color, 15))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawPath(fill)
            p.setPen(QPen(QColor(color), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(line)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(area.left(), area.bottom()), QPointF(area.right(), area.bottom()))
        fmt = "%H:%M:%S" if span < 600 else ("%H:%M" if span < 86400 * 0.9 else "%d %b %H:%M")
        n = max(2, min(6, int(area.width() // 90)))
        for k in range(n):
            t = t0 + span * k / (n - 1)
            x = area.left() + area.width() * k / (n - 1)
            x = min(max(x, area.left() + 30), self.width() - 38)     # the first and last label stay whole
            _text(p, QRectF(x - 36, area.bottom() + 4, 72, 16), time.strftime(fmt, time.localtime(t)), theme.FAINT,
                  7.5, align=Qt.AlignmentFlag.AlignHCenter)
        if self.hover is not None:
            t, w, b = self.points[self.hover]
            x = xy(t, 0).x()
            p.setPen(QPen(QColor(theme.GOLD), 1.2))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            for v, color in ((w, theme.WIFI_COLOR), (w + b, theme.BLE_COLOR)):
                p.setPen(QPen(QColor(theme.BG), 2))
                p.setBrush(QColor(color))
                p.drawEllipse(xy(t, v), 4, 4)
        p.end()

    def mouseMoveEvent(self, event):
        area = self._area()
        if len(self.points) < 2:
            return
        f = (event.position().x() - area.left()) / max(1.0, area.width())
        i = min(len(self.points) - 1, max(0, int(round(f * (len(self.points) - 1)))))
        self.hover = i
        t, w, b = self.points[i]
        QToolTip.showText(event.globalPosition().toPoint(), "%s\n%s Wi-Fi · %s Bluetooth found so far" % (
            time.strftime("%H:%M:%S", time.localtime(t)), "{:,}".format(w), "{:,}".format(b)), self)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()


class Punchcard(QWidget):
    """A week of hours as a grid, Monday at the top and midnight on the left: each cell as bright as the number
    of devices heard in that hour. grid: 7 rows of 24 counts."""

    DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.grid = [[0] * 24 for _ in range(7)]
        self.what = "device"
        self.setMinimumSize(260, 120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMouseTracking(True)
        self.hover = None

    def set(self, grid, what="device"):
        self.grid = [list(row) for row in grid]
        self.what = what
        self.update()

    def sizeHint(self):
        return QSize(420, 170)

    def _cells(self):
        left, top, bottom = 34.0, 4.0, 18.0
        cell = max(4.0, min((self.width() - left - 4) / 24.0, (self.height() - top - bottom) / 7.0))
        width = cell * 24
        left = max(left, (self.width() - width + left - 4) / 2.0)
        return left, top, cell

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, top, cell = self._cells()
        most = max((max(row) for row in self.grid), default=0)
        gap = 2.0 if cell >= 10 else 1.0
        p.setFont(theme.ui_font(7.5))
        for d, row in enumerate(self.grid):
            y = top + d * cell
            _text(p, QRectF(0, y, left - 6, cell), self.DAYS[d], theme.MUTED, 7.5, align=Qt.AlignmentFlag.AlignRight)
            for h, n in enumerate(row):
                box = QRectF(left + h * cell + gap / 2, y + gap / 2, cell - gap, cell - gap)
                p.setPen(Qt.PenStyle.NoPen)
                if n and most:
                    # A square root, so one busy hour does not leave every other one looking empty.
                    k = math.sqrt(n / float(most))
                    p.setBrush(theme.qcolor(theme.GOLD, int(45 + 210 * k)))
                else:
                    p.setBrush(theme.qcolor(theme.LINE, 150))
                p.drawRoundedRect(box, min(3.0, cell / 4), min(3.0, cell / 4))
                if self.hover == (d, h):
                    p.setPen(QPen(QColor(theme.TEXT), 1.4))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(box, min(3.0, cell / 4), min(3.0, cell / 4))
        y = top + 7 * cell + 2
        for h in (0, 6, 12, 18):
            x = left + h * cell
            _text(p, QRectF(x - 2, y, 40, 14), "%02d:00" % h, theme.FAINT, 7.5)
        p.end()

    def _at(self, pos):
        left, top, cell = self._cells()
        h, d = int((pos.x() - left) // cell), int((pos.y() - top) // cell)
        return (d, h) if 0 <= d < 7 and 0 <= h < 24 else None

    def mouseMoveEvent(self, event):
        at = self._at(event.position())
        if at != self.hover:
            self.hover = at
            self.update()
        if at is not None:
            d, h = at
            n = self.grid[d][h]
            QToolTip.showText(event.globalPosition().toPoint(), "%s %02d:00–%02d:00\n%s" % (
                self.DAYS[d], h, (h + 1) % 24, "%d %s%s" % (n, self.what, "" if n == 1 else "s") if n
                else "Nothing heard"), self)

    def leaveEvent(self, event):
        self.hover = None
        self.update()


class SignalTrace(QWidget):
    """One device's signal over time: a line that climbs as it comes closer, coloured from red (far) to green
    (close), on bands for the same four ranges as the live bars. A gap of more than ten minutes breaks the line,
    so separate visits read as separate strokes. points: [(time, dBm)]."""

    LOW, HIGH = -100.0, -30.0
    GAP = 600.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = []
        self.setMinimumHeight(120)
        self.setMouseTracking(True)
        self.hover = None

    def set(self, points):
        self.points = sorted(points)
        self.hover = None
        self.update()

    def _area(self):
        return QRectF(46, 8, max(10.0, self.width() - 56), max(10.0, self.height() - 8 - 22))

    def _xy(self, area, t, v):
        t0, t1 = self.points[0][0], self.points[-1][0]
        span = max(1.0, t1 - t0)
        f = 0.5 if t1 == t0 else (t - t0) / span
        k = (min(self.HIGH, max(self.LOW, v)) - self.LOW) / (self.HIGH - self.LOW)
        return QPointF(area.left() + area.width() * f, area.bottom() - area.height() * k)

    def paintEvent(self, event):
        from PySide6.QtGui import QLinearGradient, QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self._area()
        if not self.points:
            _text(p, QRectF(self.rect()), "No signal readings for this device", theme.FAINT, 9.5,
                  align=Qt.AlignmentFlag.AlignHCenter)
            p.end()
            return
        # The bands: very close, close, nearby, far.
        for top_dbm, low_dbm, color in ((-30, -55, theme.GREEN), (-55, -67, theme.SIG_MID), (-67, -78, theme.AMBER),
                                        (-78, -100, theme.RED)):
            y0 = self._xy(area, self.points[0][0], top_dbm).y()
            y1 = self._xy(area, self.points[0][0], low_dbm).y()
            p.fillRect(QRectF(area.left(), y0, area.width(), y1 - y0), theme.qcolor(color, 18))
            if low_dbm in (-55, -100) or area.height() >= 110:      # every band's edge only when there is room
                _text(p, QRectF(0, y1 - 8, 42, 16), "%d" % low_dbm, theme.FAINT, 7.5,
                      align=Qt.AlignmentFlag.AlignRight)
        grad = QLinearGradient(0, area.top(), 0, area.bottom())
        grad.setColorAt(0.0, QColor(theme.GREEN))
        grad.setColorAt((self.HIGH + 61) / (self.HIGH - self.LOW), QColor(theme.SIG_MID))
        grad.setColorAt((self.HIGH + 72) / (self.HIGH - self.LOW), QColor(theme.AMBER))
        grad.setColorAt(1.0, QColor(theme.RED))
        strokes, line = [], None
        last = None
        for t, v in self.points:
            pt = self._xy(area, t, v)
            if line is None or t - last > self.GAP:
                line = QPainterPath(pt)
                strokes.append(line)
            else:
                line.lineTo(pt)
            last = t
        pen = QPen(grad, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for stroke in strokes:
            if stroke.elementCount() == 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(grad)
                p.drawEllipse(stroke.currentPosition(), 2.5, 2.5)
                p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.setPen(pen)
                p.drawPath(stroke)
        best = max(self.points, key=lambda pt: pt[1])
        at = self._xy(area, *best)
        p.setPen(QPen(QColor(theme.BG), 2))
        p.setBrush(QColor(theme.rssi_color(best[1])))
        p.drawEllipse(at, 4.5, 4.5)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(area.left(), area.bottom()), QPointF(area.right(), area.bottom()))
        t0, t1 = self.points[0][0], self.points[-1][0]
        span = t1 - t0
        fmt = "%H:%M:%S" if span < 600 else ("%H:%M" if span < 86400 * 0.9 else "%d %b")
        n = 1 if span <= 0 else max(2, min(5, int(area.width() // 90)))
        for k in range(n):
            t = t0 + (span * k / (n - 1) if n > 1 else 0)
            x = area.left() + (area.width() * k / (n - 1) if n > 1 else area.width() / 2)
            x = min(max(x, area.left() + 30), self.width() - 38)
            _text(p, QRectF(x - 36, area.bottom() + 4, 72, 16), time.strftime(fmt, time.localtime(t)), theme.FAINT,
                  7.5, align=Qt.AlignmentFlag.AlignHCenter)
        if self.hover is not None:
            t, v = self.points[self.hover]
            pt = self._xy(area, t, v)
            p.setPen(QPen(QColor(theme.GOLD), 1.2))
            p.drawLine(QPointF(pt.x(), area.top()), QPointF(pt.x(), area.bottom()))
            p.setPen(QPen(QColor(theme.BG), 2))
            p.setBrush(QColor(theme.rssi_color(v)))
            p.drawEllipse(pt, 4, 4)
        p.end()

    def mouseMoveEvent(self, event):
        if not self.points:
            return
        area = self._area()
        x = event.position().x()
        i = min(range(len(self.points)), key=lambda j: abs(self._xy(area, *self.points[j]).x() - x))
        self.hover = i
        t, v = self.points[i]
        QToolTip.showText(event.globalPosition().toPoint(), "%s\n%d dBm" % (
            time.strftime("%d %b %H:%M:%S", time.localtime(t)), v), self)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()
