"""Stats: your own standing on WiGLE, WDGWars and Wardrift, side by side.

At the top, a profile strip sums you up across the three sites. Below, one card per site: its own icon, who you are
there, the main number counting up to its new value, how it grew this week, your ranks, the bar that matters most on
that site, six more numbers and a growth chart you can switch between a week, a month and everything. Each card's
menu copies its numbers as text; Share saves the whole page as a picture to post.
"""

import json
from pathlib import Path
import time

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, QSize, Qt, QUrl, QVariantAnimation
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QMenu, QScrollArea,
                               QSizePolicy,
                               QStackedWidget, QToolButton, QToolTip, QVBoxLayout, QWidget)

from . import popups, siteart, stats, theme
from .pages import page_layout
from .widgets import Chip, ElideLabel, Page, button, label, stack

COLORS = {"wigle": theme.BLUE, "wdgwars": theme.GREEN, "wardrift": theme.VIOLET}
WHAT = {"wigle": "Wi-Fi networks", "wdgwars": "Total found", "wardrift": "Networks"}
RANGES = (("7D", 7), ("30D", 30), ("All", 0))
HINTS = {"wigle": "Add your WiGLE API name and token in Settings > API Keys. The same key sends your logs.",
         "wdgwars": "Add your WDGWars API key in Settings > API Keys. The same key sends your logs."}
WARDRIFT_INTRO = "Sign in with your Wardrift account to see your networks, level, coin, routes and streak."
TIPS = {
    "Bluetooth": "Bluetooth devices you found", "Cell towers": "Cell towers you found",
    "Month uploads": "Uploads WiGLE counted this month", "Last month": "Uploads WiGLE counted last month",
    "Wi-Fi": "Wi-Fi networks WDGWars credits to you", "Aircraft": "Aircraft heard by your ADS-B logs",
    "Mesh nodes": "Mesh nodes you placed on the map", "Badges": "Badges earned on WDGWars",
    "Routes": "Drives Wardrift logged", "Threats": "Threats Wardrift flagged in your drives",
    "Streak": "Days in a row with a drive", "Coin": "Wardrift coin in your purse",
    "Sightings": "Every time WiGLE placed a network from your logs", "Rank": "Your place on the leaderboard",
}


def fmt(value):
    return "—" if value is None else "{:,}".format(value)


def short(value):
    """48,211 as 48.2K: for the strip at the top."""
    if value is None:
        return "—"
    for size, unit in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if abs(value) >= size:
            return ("%.1f" % (value / size)).rstrip("0").rstrip(".") + unit
    return str(value)


def rank(value):
    return "—" if value is None else "#{:,}".format(value)


def tiles(service, n):
    """The six small numbers under the big one: (name, text)."""
    if service == "wigle":
        return [("Bluetooth", fmt(n.get("bluetooth"))), ("Cell towers", fmt(n.get("cell"))),
                ("Month uploads", fmt(n.get("month"))), ("Last month", fmt(n.get("last_month"))),
                ("Sightings", short(n.get("locations"))), ("All Wi-Fi", fmt(n.get("wifi_all")))]
    if service == "wdgwars":
        return [("Wi-Fi", fmt(n.get("wifi"))), ("Bluetooth", fmt(n.get("ble"))),
                ("Aircraft", fmt(n.get("aircraft"))), ("Mesh nodes", fmt(n.get("mesh"))),
                ("Badges", fmt(n.get("badges"))), ("Rank", rank(n.get("rank")))]
    streak = n.get("streak")
    return [("Routes", fmt(n.get("routes"))), ("Threats", fmt(n.get("threats"))),
            ("Streak", "%s day%s" % (fmt(streak), "" if streak == 1 else "s") if streak is not None else "—"),
            ("Level", fmt(n.get("level"))), ("Coin", fmt(n.get("coin"))), ("To next level", fmt(n.get("to_next")))]


def trend(now, before):
    """A rank against the one before: (text, colour). A smaller number is a better place."""
    if now is None or before is None or now == before:
        return "", theme.MUTED
    return ("▲%s" % fmt(before - now), theme.GREEN) if now < before else ("▼%s" % fmt(now - before), theme.RED)


def badges(service, n):
    """The pills under the big number: (text, colour, tooltip)."""
    out = []
    if service == "wigle":
        if n.get("rank") is not None:
            arrow, _ = trend(n.get("rank"), n.get("prev_rank"))
            out.append(("World %s %s" % (rank(n["rank"]), arrow), theme.GOLD, "Your place among every WiGLE user"))
        if n.get("month_rank") is not None:
            arrow, _ = trend(n.get("month_rank"), n.get("prev_month_rank"))
            out.append(("Month %s %s" % (rank(n["month_rank"]), arrow), theme.CYAN, "Your place this month"))
    elif service == "wdgwars":
        if n.get("gang"):
            out.append(("⚑ " + n["gang"], theme.GREEN, "Your gang"))
        if n.get("level") is not None:
            out.append(("Level %s" % n["level"], theme.GOLD, ""))
        elif n.get("badges"):
            out.append(("★ %s badges" % fmt(n["badges"]), theme.GOLD, "Badges earned"))
    else:
        if n.get("level") is not None:
            out.append(("Lv %s %s" % (n["level"], n.get("class") or ""), theme.GOLD, "Your character's level and class"))
        if n.get("faction"):
            out.append((n["faction"], theme.VIOLET, "Your faction"))
    return [(t.strip(), c, tip) for t, c, tip in out]


def meter(service, n):
    """The one bar that matters most on each site: (title, value text, fraction 0..1, colour, tooltip) or None."""
    if service == "wigle":
        month, last = n.get("month"), n.get("last_month")
        if month is None:
            return None
        goal = max(last or 0, month, 1)
        return ("This month vs last", "%s / %s uploads" % (fmt(month), fmt(last or 0)), month / goal,
                theme.BLUE, "Uploads this month, against all of last month")
    if service == "wdgwars":
        used, cap = n.get("new_used"), n.get("new_cap")
        if used is None or not cap:
            return None
        part = used / cap
        return ("New APs today", "%s / %s" % (fmt(used), fmt(cap)), part,
                theme.AMBER if part >= 0.8 else theme.GREEN, "WDGWars credits this many new access points a day")
    exp, left = n.get("exp"), n.get("to_next")
    if left is None:
        return None
    level = n.get("level")
    nxt = "Level %s" % (level + 1) if level is not None else "Next level"
    if exp is not None and exp + left > 0:
        return ("To %s" % nxt, "%s exp to go" % fmt(left), exp / (exp + left), theme.VIOLET,
                "%s of %s exp" % (fmt(exp), fmt(exp + left)))
    return ("To %s" % nxt, "%s exp to go" % fmt(left), None, theme.VIOLET, "")


def subline(service, n, signed_in=""):
    """Who you are on the site, under its name."""
    who = n.get("user") or signed_in
    if service == "wardrift" and n.get("hero"):
        who = "%s · %s" % (n["hero"], who) if who and who != n["hero"] else n["hero"]
    since = n.get("first") or n.get("since")
    return "  ·  ".join(p for p in (who, "since %s" % since[:4] if since else "") if p)


def as_text(view, signed_in=""):
    """A card's numbers as plain lines, to paste anywhere."""
    n, service = view["numbers"], view["service"]
    lines = ["%s%s" % (view["name"], " (%s)" % (n.get("user") or signed_in) if (n.get("user") or signed_in) else "")]
    lines.append("%s: %s" % (WHAT[service], fmt(n.get(stats.HEADLINE[service]))))
    g = view.get("growth")
    if g and g[0] > 0:
        lines.append("This week: +%s" % fmt(g[0]))
    for text, _, _ in badges(service, n):
        lines.append(text)
    m = meter(service, n)
    if m:
        lines.append("%s: %s" % (m[0], m[1]))
    for name, value in tiles(service, n):
        if value != "—":
            lines.append("%s: %s" % (name, value))
    if view.get("time"):
        lines.append("Read %s" % time.strftime("%Y-%m-%d %H:%M", time.localtime(view["time"])))
    return "\n".join(lines)


def rounded(pixmap, size, radius):
    """A picture scaled into a rounded square."""
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)
    wide = max(pixmap.width(), 1) / max(pixmap.height(), 1)
    # A square-ish picture fills the badge; a wordmark is fitted inside it whole, never cut off.
    mode = (Qt.AspectRatioMode.KeepAspectRatioByExpanding if 0.8 <= wide <= 1.25
            else Qt.AspectRatioMode.KeepAspectRatio)
    scaled = pixmap.scaled(size, size, mode, Qt.TransformationMode.SmoothTransformation)
    p.drawPixmap((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    p.end()
    return out


class Badge(QWidget):
    """A round or rounded-square picture: a site's icon or a profile picture, or letters in a colour until one comes."""

    def __init__(self, size, color, letters="", round_=False, parent=None):
        super().__init__(parent)
        self.size_, self.color, self.letters, self.round = size, color, letters, round_
        self.pixmap = None
        self._source = None
        self.on_click = None
        self.setFixedSize(size, size)

    def set_click(self, call, tip=""):
        self.on_click = call
        self.setCursor(Qt.CursorShape.PointingHandCursor if call else Qt.CursorShape.ArrowCursor)
        if tip:
            self.setToolTip(tip)

    def mousePressEvent(self, event):
        if self.on_click and event.button() == Qt.MouseButton.LeftButton:
            self.on_click()
            return
        super().mousePressEvent(event)

    def set_letters(self, letters):
        if letters != self.letters:
            self.letters = letters
            self.update()

    def set_file(self, path):
        source = str(path) if path else None
        if source == self._source:
            return
        self._source = source
        image = QPixmap(source) if source else QPixmap()
        self.pixmap = None if image.isNull() else rounded(image, self.size_ * 2, self.size_ if self.round
                                                          else self.size_ * 0.5)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.size_, self.size_)
        radius = self.size_ / 2 if self.round else self.size_ * 0.25
        if self.pixmap is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#ffffff") if not self.round else Qt.BrushStyle.NoBrush)
            if not self.round:
                p.drawRoundedRect(r, radius, radius)
            p.drawPixmap(r.toRect(), self.pixmap)
            return
        shade = QLinearGradient(0, 0, self.size_, self.size_)
        shade.setColorAt(0, QColor(self.color))
        shade.setColorAt(1, QColor(self.color).darker(170))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shade)
        p.drawRoundedRect(r, radius, radius)
        p.setPen(QColor("#ffffff"))
        p.setFont(theme.ui_font(self.size_ * 0.32, QFont.Weight.Bold))
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), self.letters[:2].upper())


class Pill(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.text, self.color = "", theme.MUTED
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set(self, text, color, tip=""):
        self.text, self.color = text, color
        self.setToolTip(tip)
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        return QSize(QFontMetrics(theme.ui_font(8, QFont.Weight.DemiBold)).horizontalAdvance(self.text) + 18, 20)

    def minimumSizeHint(self):
        return QSize(24, 20)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(theme.qcolor(self.color, 110), 1))
        p.setBrush(theme.qcolor(self.color, 30))
        p.drawRoundedRect(r, 10, 10)
        p.setPen(QColor(self.color))
        p.setFont(theme.ui_font(8, QFont.Weight.DemiBold))
        text = p.fontMetrics().elidedText(self.text, Qt.TextElideMode.ElideRight, int(r.width()) - 12)
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), text)


class Meter(QWidget):
    """A titled bar: what it measures on the left, the numbers on the right, the bar beneath."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.title = self.value = ""
        self.part, self.color = None, theme.GOLD
        self.setFixedHeight(28)

    def set(self, data):
        self.setVisible(data is not None)
        if data:
            self.title, self.value, self.part, self.color, tip = data
            self.setToolTip(tip)
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        p.setFont(theme.ui_font(8, QFont.Weight.Bold))
        room = w - p.fontMetrics().horizontalAdvance(self.value) - 8
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(0, 0, w, 14), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), self.value)
        p.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRectF(0, 0, max(0, room), 14), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   p.fontMetrics().elidedText(self.title.upper(), Qt.TextElideMode.ElideRight, max(0, int(room))))
        if self.part is None:
            return
        track = QRectF(0, 18, w, 7)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.LINE))
        p.drawRoundedRect(track, 3.5, 3.5)
        if True:
            fill = QRectF(track.left(), track.top(), max(7.0, track.width() * min(1.0, max(0.0, self.part))), 7)
            shade = QLinearGradient(fill.left(), 0, fill.right(), 0)
            shade.setColorAt(0, QColor(self.color).darker(140))
            shade.setColorAt(1, QColor(self.color))
            p.setBrush(shade)
            p.drawRoundedRect(fill, 3.5, 3.5)


class Growth(QWidget):
    """The main number over a week, a month or everything, as a filled line with a dot on each day you hover."""

    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.color = color
        self.all_points, self.points = [], []
        self.days = 30
        self.hover = None
        self.setMouseTracking(True)
        self.setMinimumHeight(50)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set(self, points, days=None):
        if days is not None:
            self.days = days
        now = time.time()
        pts = sorted((p for p in points if not self.days or now - p[0] <= self.days * 86400), key=lambda p: p[0])
        if pts != self.points or points != self.all_points:
            self.all_points, self.points = list(points), pts
            self.update()

    def _xy(self, r):
        t0, t1 = self.points[0][0], self.points[-1][0]
        lo = min(v for _, v in self.points)
        hi = max(v for _, v in self.points)
        span_t, span_v = max(1.0, t1 - t0), max(1, hi - lo)
        return [QPointF(r.left() + (t - t0) / span_t * r.width(), r.bottom() - (v - lo) / span_v * (r.height() - 6))
                for t, v in self.points]

    def _area(self):
        return QRectF(self.rect()).adjusted(2, 6, -2, -14)

    def mouseMoveEvent(self, event):
        if len(self.points) < 2:
            return
        xy = self._xy(self._area())
        x = event.position().x()
        i = min(range(len(xy)), key=lambda k: abs(xy[k].x() - x))
        if i != self.hover:
            self.hover = i
            self.update()
        t, v = self.points[i]
        before = self.points[i - 1][1] if i else None
        gain = "  (+%s)" % fmt(v - before) if before is not None and v > before else ""
        QToolTip.showText(event.globalPosition().toPoint(),
                          "%s\n%s%s" % (time.strftime("%a %b %d", time.localtime(t)), fmt(v), gain), self)

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._area()
        p.setPen(QPen(QColor(theme.LINE), 1, Qt.PenStyle.DashLine))
        for k in (0.0, 0.5):
            y = r.top() + r.height() * k
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        p.setFont(theme.ui_font(7.5))
        p.setPen(QColor(theme.FAINT))
        foot = QRectF(r.left(), r.bottom() + 1, r.width(), 13)
        if len(self.points) < 2:
            p.drawText(QRectF(r), int(Qt.AlignmentFlag.AlignCenter),
                       "The growth line starts\non your second day")
            return
        p.drawText(foot, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   time.strftime("%b %d", time.localtime(self.points[0][0])))
        p.drawText(foot, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "today")
        lo = min(v for _, v in self.points)
        hi = max(v for _, v in self.points)
        p.setPen(QColor(theme.FAINT))
        p.drawText(QRectF(r.left() + 2, r.top() - 1, r.width() * 0.6, 12),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), short(hi))
        if hi != lo:
            p.drawText(QRectF(r.right() - r.width() * 0.6, r.bottom() - 13, r.width() * 0.6 - 2, 12),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), short(lo))
        xy = self._xy(r)
        line = QPainterPath(xy[0])
        for a, b in zip(xy, xy[1:]):
            mid = (a.x() + b.x()) / 2
            line.cubicTo(QPointF(mid, a.y()), QPointF(mid, b.y()), b)
        fill = QPainterPath(line)
        fill.lineTo(xy[-1].x(), r.bottom())
        fill.lineTo(xy[0].x(), r.bottom())
        fill.closeSubpath()
        shade = QLinearGradient(0, r.top(), 0, r.bottom())
        shade.setColorAt(0, theme.qcolor(self.color, 110))
        shade.setColorAt(1, theme.qcolor(self.color, 0))
        p.fillPath(fill, shade)
        p.setPen(QPen(QColor(self.color), 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        if self.hover is not None and self.hover < len(xy):
            h = xy[self.hover]
            p.setPen(QPen(theme.qcolor(theme.TEXT, 70), 1))
            p.drawLine(QPointF(h.x(), r.top()), QPointF(h.x(), r.bottom()))
            p.setPen(QPen(QColor(theme.BG), 2))
            p.setBrush(QColor(self.color))
            p.drawEllipse(h, 4.5, 4.5)
        p.setPen(QPen(QColor(theme.BG), 2))
        p.setBrush(QColor(self.color))
        p.drawEllipse(xy[-1], 4, 4)


class CountUp(QVariantAnimation):
    """Counts a label up from its old number to the new one."""

    def __init__(self, target, parent=None):
        super().__init__(parent)
        self.target = target
        self.shown = None
        self.setDuration(700)
        self.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.valueChanged.connect(lambda v: self.target.setText(fmt(int(v))))

    def go(self, value):
        if value == self.shown:
            return
        start = self.shown
        self.shown = value
        if value is None or start is None or not self.target.isVisible():
            self.stop()
            self.target.setText(fmt(value))
            return
        self.stop()
        self.setStartValue(float(start))
        self.setEndValue(float(value))
        self.start()


class Tile(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.name = label("", "statLabel", 7.5, QFont.Weight.DemiBold)
        self.value = label("—", None, 12, QFont.Weight.Bold)
        lay.addWidget(self.name)
        lay.addWidget(self.value)

    def set(self, name, value):
        self.name.setText(name.upper())
        self.value.setText(value)
        self.value.setStyleSheet("color: %s;" % (theme.FAINT if value == "—" else theme.TEXT))
        self.setToolTip(TIPS.get(name, ""))


class ServiceCard(QFrame):
    """One site: its icon and who you are there, the big number and its growth, your ranks, one bar, six more
    numbers and the growth chart. With no key it says where to add one, and Wardrift shows its sign-in."""

    def __init__(self, page, service):
        super().__init__()
        self.page, self.service, self.color = page, service, COLORS[service]
        self.error = ""
        self.view = None
        self.setObjectName("card")
        self.setMinimumWidth(214)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        accent = QFrame()
        accent.setFixedHeight(3)
        accent.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 %s, stop:1 %s); border: none;"
                             " border-top-left-radius: 11px; border-top-right-radius: 11px;"
                             % (self.color, QColor(self.color).darker(160).name()))
        outer.addWidget(accent)
        lay = QVBoxLayout()
        lay.setContentsMargins(12, 9, 12, 8)
        lay.setSpacing(6)
        outer.addLayout(lay, 1)

        # Head: the site's icon, its name and who you are there, the state
        head = QHBoxLayout()
        head.setSpacing(9)
        self.logo = Badge(32, self.color, stats.NAMES[service][:2])
        self.logo.setToolTip(stats.SITES[service])
        head.addWidget(self.logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(6)
        name = label(stats.NAMES[service], None, 11.5, QFont.Weight.Bold)
        top.addWidget(name)
        top.addStretch(1)
        self.chip = Chip("")
        top.addWidget(self.chip)
        names.addLayout(top)
        who = QHBoxLayout()
        who.setSpacing(5)
        self.avatar = Badge(16, self.color, "", round_=True)
        self.avatar.hide()
        who.addWidget(self.avatar)
        self.user = label("", "muted", 8.5)
        who.addWidget(self.user, 1)
        names.addLayout(who)
        head.addLayout(names, 1)
        lay.addLayout(head)

        self.body = QStackedWidget()
        lay.addWidget(self.body, 1)

        # Numbers
        shown = QWidget()
        sl = QVBoxLayout(shown)
        sl.setContentsMargins(0, 2, 0, 0)
        sl.setSpacing(4)
        sl.addWidget(label(WHAT[service].upper(), "statLabel", 7.5, QFont.Weight.DemiBold))
        big = QHBoxLayout()
        big.setSpacing(8)
        self.value = label("—", "statValue", 23, QFont.Weight.Bold)
        big.addWidget(self.value, 0, Qt.AlignmentFlag.AlignBottom)
        big.addStretch(1)
        sl.addLayout(big)
        self.counter = CountUp(self.value, self)
        self.gain = label("", None, 8.5, QFont.Weight.Bold)
        sl.addWidget(self.gain)
        pills = QHBoxLayout()
        pills.setSpacing(5)
        self.pills = [Pill(), Pill()]
        for pill in self.pills:
            pills.addWidget(pill)
        pills.addStretch(1)
        self.pill_row = QWidget()
        self.pill_row.setLayout(pills)
        pills.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.pill_row)
        self.meter = Meter()
        sl.addWidget(self.meter)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.tiles = []
        for i in range(6):
            t = Tile()
            grid.addWidget(t, i // 2, i % 2)
            self.tiles.append(t)
        sl.addLayout(grid)
        bar = QHBoxLayout()
        bar.setSpacing(2)
        bar.addWidget(label("GROWTH", "statLabel", 7.5, QFont.Weight.DemiBold))
        bar.addStretch(1)
        self.ranges = {}
        for text, days in RANGES:
            b = button(text, "filter", lambda _=False, d=days: self.set_range(d), checkable=True)
            b.setStyleSheet("QPushButton { padding: 1px 7px; font-size: 8pt; border-radius: 8px; }")
            b.setToolTip({7: "The last 7 days", 30: "The last 30 days", 0: "Everything kept"}[days])
            bar.addWidget(b)
            self.ranges[days] = b
        self.ranges[30].setChecked(True)
        sl.addLayout(bar)
        self.chart = Growth(self.color)
        sl.addWidget(self.chart, 1)
        self.body.addWidget(shown)

        # Nothing to show yet: what to do about it
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setContentsMargins(0, 6, 0, 0)
        el.setSpacing(8)
        self.why = label("", None, 10, wrap=True)
        el.addWidget(self.why)
        self.fix = button("Add a key in Settings", None, lambda: page.open_uploads())
        el.addWidget(self.fix, 0, Qt.AlignmentFlag.AlignLeft)
        if service == "wardrift":
            self.username = QLineEdit()
            self.username.setPlaceholderText("Wardrift username")
            self.password = QLineEdit()
            self.password.setPlaceholderText("Password")
            self.password.setEchoMode(QLineEdit.EchoMode.Password)
            self.password.returnPressed.connect(self.sign_in)
            self.username.returnPressed.connect(self.password.setFocus)
            self.b_sign = button("Sign in", "primary", self.sign_in)
            for w in (self.username, self.password):
                el.addWidget(w)
            el.addWidget(self.b_sign, 0, Qt.AlignmentFlag.AlignLeft)
            el.addWidget(label("Wardrift's upload key cannot read your stats, so this signs in once. Your password "
                               "goes to Wardrift only and is never saved.", "help", 8.5, wrap=True))
        el.addStretch(1)
        self.body.addWidget(empty)

        # Foot: when it was read, and the card's menu
        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.when = label("", "muted", 8)
        foot.addWidget(self.when, 1)
        self.more = QToolButton()
        self.more.setText("⋯")
        self.more.setToolTip("Copy, refresh, open the site")
        self.more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more.setStyleSheet("QToolButton { background: %s; border: 1px solid %s; border-radius: 8px; "
                                "padding: 1px 9px; font-weight: 700; color: %s; }"
                                "QToolButton:hover { border-color: %s; color: %s; }"
                                "QToolButton::menu-indicator { image: none; width: 0; }"
                                % (theme.RAISED, theme.LINE, theme.MUTED, theme.FAINT, theme.TEXT))
        menu = QMenu(self.more)
        menu.setStyleSheet("QMenu { background: %s; border: 1px solid %s; padding: 4px; }"
                           "QMenu::item { padding: 6px 18px; border-radius: 6px; }"
                           "QMenu::item:selected { background: %s; color: %s; }"
                           "QMenu::separator { height: 1px; background: %s; margin: 4px 6px; }"
                           % (theme.RAISED, theme.LINE, theme.ACCENT_TINT, theme.GOLD, theme.LINE))
        self.a_copy = menu.addAction("Copy these numbers", self.copy)
        self.a_refresh = menu.addAction("Read %s again" % stats.NAMES[service],
                                        lambda: page.refresh_one(service))
        menu.addAction("Open %s" % stats.SITES[service].split("//")[1].split("/")[0],
                       lambda: page.open_site(service))
        menu.addSeparator()
        self.a_layout = menu.addAction("Copy the answer's layout (for a bug report)", self.copy_layout)
        menu.addAction("Choose a picture for this logo…", self.choose_logo)
        self.a_logo_back = menu.addAction("Use %s's own logo again" % stats.NAMES[service], self.reset_logo)
        menu.aboutToShow.connect(lambda: self.a_logo_back.setVisible(siteart.own_logo(service) is not None))
        if service == "wardrift":
            self.a_hero = menu.addAction("Show my character", self.show_character)
            self.a_out = menu.addAction("Sign out of Wardrift", page.sign_out)
            self.avatar.set_click(self.show_character, "Show your character")
        self.more.setMenu(menu)
        foot.addWidget(self.more)
        lay.addLayout(foot)

    def set_range(self, days):
        for d, b in self.ranges.items():
            b.setChecked(d == days)
        self.chart.set(self.chart.all_points, days)

    def copy(self):
        if self.view and self.view["numbers"]:
            QGuiApplication.clipboard().setText(as_text(self.view, self.page.ctl.stats.signed_in()))
            self.page.toast("%s numbers copied" % stats.NAMES[self.service], theme.GREEN)

    def copy_layout(self):
        found = self.page.ctl.stats.shapes.get(self.service)
        if not found:
            self.page.toast("Nothing read from %s yet in this session" % stats.NAMES[self.service], theme.MUTED)
            return
        QGuiApplication.clipboard().setText(json.dumps({stats.NAMES[self.service]: found}, indent=1))
        self.page.toast("Copied: field names only, none of your numbers", theme.GREEN)

    def sign_in(self):
        user, word = self.username.text().strip(), self.password.text()
        if not user or not word:
            (self.username if not user else self.password).setFocus()
            return
        self.error = ""
        self.b_sign.setEnabled(False)
        self.b_sign.setText("Signing in…")
        self.page.sign_in(user, word)
        self.password.clear()

    def signed(self, answer):
        self.b_sign.setEnabled(True)
        self.b_sign.setText("Sign in")
        self.error = "" if answer.state == stats.OK else answer.detail

    def show_art(self, art):
        self.logo.set_file(art.logo(self.service))
        n = (self.view or {}).get("numbers") or {}
        url = n.get("hero_art") or n.get("avatar") if self.service == "wardrift" else n.get("avatar")
        path = art.avatar(url) if url else None
        self.avatar.set_file(path)
        hero = self.service == "wardrift" and bool(n.get("hero"))
        if hero:
            self.avatar.set_letters(initials(n["hero"]))
        self.avatar.setVisible(path is not None or hero)

    def choose_logo(self):
        path, _ = popups.open_file(self, "Choose a picture for the %s logo" % stats.NAMES[self.service],
                                    str(Path.home()), "Pictures (*.png *.svg *.jpg *.jpeg *.webp *.ico *.gif)")
        if not path:
            return
        try:
            siteart.set_own_logo(self.service, path)
        except (OSError, ValueError):
            self.page.toast("That file isn't a picture the app can use", theme.RED)
            return
        self.logo._source = None
        self.show_art(self.page.art)
        self.page.toast("%s logo set" % stats.NAMES[self.service], theme.GREEN)

    def reset_logo(self):
        siteart.set_own_logo(self.service, None)
        self.logo._source = None
        self.show_art(self.page.art)
        self.page.toast("Using %s's own logo" % stats.NAMES[self.service], theme.GREEN)

    def show_character(self):
        n = (self.view or {}).get("numbers") or {}
        if not n.get("hero"):
            self.page.toast("Wardrift hasn't named a character for you yet", theme.MUTED)
            return
        url = n.get("hero_art") or ""
        popups.run(CharacterCard(n, self.page.art.avatar(url) if url else None, self.window()))

    def show_view(self, v, now):
        self.view = v
        n = v["numbers"]
        signed = self.page.ctl.stats.signed_in() if self.service == "wardrift" else ""
        self.user.setText(subline(self.service, n, signed) or ("Not connected" if not v["ready"] else ""))
        state = v["state"]
        if v["busy"]:
            chip = ("Reading…", "warn")
        elif state == stats.OK:
            chip = ("● Live", "ok")
        elif state == stats.AUTH:
            chip = ("Key refused", "bad")
        elif state in (stats.BUSY, stats.OFFLINE, stats.ERROR):
            chip = ("Saved", "warn") if n else ("No answer", "bad")
        else:
            chip = None
        self.chip.setVisible(chip is not None)
        if chip:
            self.chip.set(*chip)
            self.chip.setToolTip(v["detail"] or "")
        self.a_copy.setEnabled(bool(n))
        self.a_refresh.setEnabled(v["ready"] and not v["busy"])
        if self.service == "wardrift":
            self.a_out.setVisible(v["ready"])
            self.a_hero.setEnabled(bool(n.get("hero")))

        if n:
            self.body.setCurrentIndex(0)
            self.counter.go(n.get(stats.HEADLINE[self.service]))
            g = v["growth"]
            if g and g[0] > 0:
                days = max(1, round(g[1] / 86400))
                self.gain.setText("▲ %s %s" % (fmt(g[0]), "this week" if days >= 6 else "in %d day%s"
                                               % (days, "" if days == 1 else "s")))
                self.gain.setStyleSheet("color: %s;" % theme.GREEN)
            elif v["last_find"]:
                self.gain.setText("Last new find %s" % stats.ago(now - v["last_find"]))
                self.gain.setStyleSheet("color: %s;" % theme.MUTED)
            else:
                self.gain.setText("")
            self.gain.setVisible(bool(self.gain.text()))
            found = badges(self.service, n)
            for pill, item in zip(self.pills, found + [None] * 2):
                pill.setVisible(item is not None)
                if item:
                    pill.set(*item)
            self.pill_row.setVisible(bool(found))
            self.meter.set(meter(self.service, n))
            for tile, (name, text) in zip(self.tiles, tiles(self.service, n)):
                tile.set(name, text)
            self.chart.set(v["history"])
            when = "↻ %s" % stats.ago(now - v["time"]) if v["time"] else ""
            if state not in (stats.OK, "") and v["detail"] and not v["busy"]:
                when = v["detail"]
            self.when.setText(when)
            self.when.setToolTip(("Read %s" % time.strftime("%Y-%m-%d %H:%M", time.localtime(v["time"])))
                                 if v["time"] else "")
            return

        self.body.setCurrentIndex(1)
        self.counter.shown = None
        self.when.setText("")
        wardrift = self.service == "wardrift"
        if not v["ready"]:
            text, color = (WARDRIFT_INTRO if wardrift else HINTS[self.service]), theme.TEXT
        elif v["busy"] or not state:
            text, color = "Reading your stats from %s…" % v["name"], theme.MUTED
        else:
            text, color = v["detail"] or "No answer yet", theme.RED
        if self.error and wardrift and not v["ready"]:
            text, color = self.error, theme.RED
        self.why.setText(text)
        self.why.setStyleSheet("color: %s;" % color)
        self.fix.setVisible((not v["ready"] and not wardrift) or (state == stats.AUTH and not wardrift))
        if wardrift:
            for w in (self.username, self.password, self.b_sign):
                w.setVisible(not v["ready"])


def initials(name):
    words = [w for w in str(name).replace("_", " ").split() if w]
    return ("".join(w[0] for w in words[:2]) if len(words) > 1 else str(name)[:2]) or "?"


def hero_lines(n):
    """What the character card lists: (name, value) pairs, the main ones first."""
    out = []
    for name, key in (("Level", "level"), ("Class", "class"), ("Faction", "faction"), ("Coin", "coin"),
                      ("Exp", "exp"), ("To next level", "to_next")):
        value = n.get(key)
        if value not in (None, ""):
            out.append((name, fmt(value) if isinstance(value, int) else str(value)))
    if (n.get("heroes") or 0) > 1:
        out.append(("Characters", fmt(n["heroes"])))
    seen = {name for name, _ in out}
    for pair in n.get("character") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0] not in seen:
            out.append((str(pair[0]), str(pair[1])))
            seen.add(pair[0])
    return out


class CharacterCard(QDialog):
    """Your Wardrift character: its picture when Wardrift has one, its name, level, class and faction, the exp bar
    and every other number the character carries."""

    def __init__(self, n, picture=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Your Wardrift character")
        self.setObjectName("heroCard")
        self.setStyleSheet("#heroCard { background: %s; }" % theme.BG)
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(14)
        self.picture = Badge(96, theme.VIOLET, initials(n.get("hero", "")))
        self.picture.set_file(picture)
        head.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(n.get("hero", ""), None, 17, QFont.Weight.Bold))
        what = " ".join(str(x) for x in ("Level %s" % n["level"] if n.get("level") is not None else "",
                                          n.get("class") or "") if x)
        if what:
            words.addWidget(label(what, None, 10.5, QFont.Weight.DemiBold))
        if n.get("faction"):
            words.addWidget(label(n["faction"], "muted", 9.5))
        who = n.get("user")
        if who:
            words.addWidget(label("Played by %s" % who, "muted", 8.5))
        words.addStretch(1)
        self.meter = Meter()
        bar = meter("wardrift", n)
        self.meter.set(bar)
        self.meter.setVisible(bar is not None)
        words.addWidget(self.meter)
        head.addLayout(words, 1)
        lay.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.lines = hero_lines(n)
        for i, (name, value) in enumerate(self.lines[:18]):
            tile = Tile()
            tile.set(name, value)
            grid.addWidget(tile, i // 3, i % 3)
        lay.addLayout(grid)
        if picture is None:
            lay.addWidget(label("Wardrift didn't send a picture of this character, so its initials stand in.",
                                "muted", 8, wrap=True))
        close = button("Close", "primary", self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)


class Profile(QFrame):
    """You across the three sites: a picture, your name, and four numbers that sum you up."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 14, 6)
        lay.setSpacing(12)
        self.picture = Badge(36, theme.GOLD, "QM", round_=True)
        lay.addWidget(self.picture)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name = ElideLabel("Your wardriving", shrink=2)     # a long user name gets a little smaller, then …
        self.name.setFont(theme.ui_font(13, QFont.Weight.Bold))
        self.sub = ElideLabel("")       # ends in … on a narrow screen rather than pushing the numbers off
        self.sub.setObjectName("muted")
        self.sub.setFont(theme.ui_font(8.5))
        names.addWidget(self.name)
        names.addWidget(self.sub)
        lay.addLayout(names, 1)
        self.kpis = []
        for title in ("This week", "Best rank", "Platforms", "Streak"):
            box = QVBoxLayout()
            box.setSpacing(0)
            value = label("—", None, 13, QFont.Weight.Bold)
            name = label(title.upper(), "statLabel", 7, QFont.Weight.DemiBold)
            box.addWidget(value, 0, Qt.AlignmentFlag.AlignRight)
            box.addWidget(name, 0, Qt.AlignmentFlag.AlignRight)
            holder = QWidget()
            holder.setLayout(box)
            box.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(holder)
            self.kpis.append((holder, value))

    def update_from(self, views, art, now):
        names = [v["numbers"].get("user") for v in views if v["numbers"].get("user")]
        user = max(set(names), key=names.count) if names else ""
        self.name.setText(user or "Your wardriving")
        self.picture.set_letters((user or "QM")[:2])
        avatar = next((v["numbers"].get("avatar") for v in views if v["numbers"].get("avatar")), "")
        self.picture.set_file(art.avatar(avatar) if avatar else None)
        connected = [v for v in views if v["ready"]]
        latest = max((v["time"] for v in views if v["time"]), default=0)
        self.sub.setText("%d of 3 platforms connected%s" % (
            len(connected), "  ·  updated %s" % stats.ago(now - latest) if latest else ""))
        week = sum(v["growth"][0] for v in views if v["growth"] and v["growth"][0] > 0)
        ranks = []
        for v in views:
            n = v["numbers"]
            for key, where in (("rank", ""), ("month_rank", " month")):
                if n.get(key) is not None:
                    ranks.append((n[key], "%s%s" % (v["name"], where)))
        best = min(ranks) if ranks else None
        wardrift = next((v for v in views if v["service"] == "wardrift"), None)
        streak = wardrift["numbers"].get("streak") if wardrift else None
        values = [("+" + short(week) if week else "—", theme.GREEN if week else theme.FAINT,
                   "New finds this week, all sites together"),
                  (rank(best[0]) if best else "—", theme.GOLD if best else theme.FAINT,
                   ("On %s" % best[1]) if best else "No rank yet"),
                  ("%d/3" % len(connected), theme.TEXT, ", ".join(v["name"] for v in connected) or "None yet"),
                  ("%sd" % streak if streak is not None else "—", theme.VIOLET if streak else theme.FAINT,
                   "Days in a row with a drive, from Wardrift")]
        for (holder, label_), (text, color, tip) in zip(self.kpis, values):
            label_.setText(text)
            label_.setStyleSheet("color: %s;" % color)
            holder.setToolTip(tip)


def page_call(page, name):
    return lambda: getattr(page, name)()


class StatsPage(Page):
    title = "Stats"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.art = getattr(ctl, "art", None) or siteart.Art(None if getattr(ctl, "demo", False) else siteart.CACHE)
        self._art_changed = False
        self.art.on_change = self._art_ready
        lay = page_layout(self)
        lay.setSpacing(10)
        self.holder = QWidget()
        self.holder.setObjectName("statsHolder")
        col = QVBoxLayout(self.holder)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        self.profile = Profile()
        col.addWidget(self.profile)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.cards = {}
        for service in stats.SERVICES:
            c = ServiceCard(self, service)
            self.cards[service] = c
            row.addWidget(c, 1)
        self.card_row = row
        col.addLayout(row, 1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setWidget(self.holder)
        area.viewport().setObjectName("statsViewport")
        area.setStyleSheet("#statsViewport, #statsHolder { background: transparent; }")
        lay.addWidget(area, 1)
        self.area = area

    def _art_ready(self):
        self._art_changed = True      # picked up on the window's thread by the next refresh

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # A very narrow screen keeps the two numbers that matter most beside your name.
        for holder, _value in self.profile.kpis[2:]:
            holder.setVisible(event.size().width() >= 560)
        self._fit_cards()

    def _cards_fit(self):
        """Whether the three sites fit side by side in the room there is, without scrolling sideways."""
        need = sum(max(c.minimumWidth(), c.minimumSizeHint().width()) for c in self.cards.values())
        need += self.card_row.spacing() * (len(self.cards) - 1)
        return need <= self.area.width() - 14         # less the scroll bar down the side

    def _fit_cards(self):
        narrow = self.shape == "narrow" or (self.shape == "short" and not self._cards_fit())
        if narrow != getattr(self, "_cards_stacked", None):
            self._stack_cards(narrow)

    def set_shape(self, shape):
        """Portrait: the three sites under each other, scrolling down, instead of side by side. So are they on a short
        landscape page too narrow for the three (800 x 480 with the side bar)."""
        super().set_shape(shape)
        self._stack_cards(shape == "narrow" or (shape == "short" and not self._cards_fit()))

    def _stack_cards(self, narrow):
        self._cards_stacked = narrow
        stack(self.card_row, narrow)
        for c in self.cards.values():
            c.setMinimumHeight(390 if narrow else 0)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if narrow
                                               else Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def actions(self):
        self.b_share = button("⇪  Share", None, self.share)
        self.b_share.setToolTip("Save this page as a picture and copy it, ready to post")
        self.b_refresh = button("↻  Refresh", "primary", self.refresh_now)
        self.b_refresh.setToolTip("Read your stats from every site now")
        return [self.b_share, self.b_refresh]

    def toast(self, text, color=theme.GOLD):
        win = self.window()
        if hasattr(win, "toast"):
            win.toast(text, color)

    def refresh_now(self):
        asked = self.ctl.stats.refresh(manual=True)
        if not asked:
            self.toast("Just read. Each site is asked at most once a minute.", theme.MUTED)
        self.refresh(ask=False)

    def refresh_one(self, service):
        if not self.ctl.stats.refresh(manual=True, services=(service,)):
            self.toast("%s was just read. Try again in a minute." % stats.NAMES[service], theme.MUTED)
        self.refresh(ask=False)

    def share(self):
        """The cards and the profile strip as one picture, at twice the screen's size, saved and copied."""
        size = self.holder.size()
        image = QImage(size * 2, QImage.Format.Format_ARGB32)
        image.setDevicePixelRatio(2)
        image.fill(QColor(theme.BG))
        p = QPainter(image)
        self.holder.render(p, QPoint(0, 0))
        p.setPen(QColor(theme.FAINT))
        p.setFont(theme.ui_font(7.5))
        p.drawText(QRectF(0, size.height() - 14, size.width() - 6, 14),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                   "Quartermaster Desktop  ·  %s" % time.strftime("%Y-%m-%d %H:%M"))
        p.end()
        folder = self.ctl.root / "reports"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / time.strftime("stats-%Y%m%d-%H%M%S.png")
            saved = image.save(str(path))
        except OSError:
            saved, path = False, None
        QGuiApplication.clipboard().setImage(image)
        self.last_share = path if saved else None
        self.toast("Copied, and saved to %s" % path if saved else "Copied to the clipboard", theme.GREEN)

    def open_uploads(self):
        win = self.window()
        if hasattr(win, "open_api_keys"):
            win.open_api_keys()

    def open_site(self, service):
        if not QDesktopServices.openUrl(QUrl(stats.SITES[service])):
            self.toast(stats.SITES[service])

    def sign_in(self, username, password):
        def done(answer):
            win = self.window()
            call = (lambda: self._signed(answer))
            if hasattr(win, "later"):
                win.later(call)
            else:
                call()
        self.ctl.stats.sign_in(username, password, done)

    def _signed(self, answer):
        self.cards["wardrift"].signed(answer)
        if answer.state == stats.OK:
            self.toast(answer.detail, theme.GREEN)
        self.refresh(ask=False)

    def sign_out(self):
        self.ctl.stats.sign_out()
        self.toast("Signed out of Wardrift", theme.MUTED)
        self.refresh(ask=False)

    def refresh(self, ask=True):
        if ask:
            self.ctl.stats.refresh()
        now = time.time()
        busy = self.ctl.stats.busy()
        if hasattr(self, "b_refresh"):
            self.b_refresh.setEnabled(not busy)
            self.b_refresh.setText("↻  Reading…" if busy else "↻  Refresh")
        views = []
        for service, c in self.cards.items():
            v = self.ctl.stats.view(service)
            views.append(v)
            c.show_view(v, now)
            c.show_art(self.art)
        self._art_changed = False
        self.profile.update_from(views, self.art, now)
        if hasattr(self, "b_share"):
            self.b_share.setEnabled(any(v["numbers"] for v in views))
