"""Stats: your own numbers on WiGLE, WDGWars and Wardrift, side by side, with how each one grew."""

import subprocess
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy,
                               QStackedWidget, QToolTip, QVBoxLayout, QWidget)

from . import stats, theme
from .pages import page_layout
from .widgets import Chip, Page, button, label, stack

COLORS = {"wigle": theme.BLUE, "wdgwars": theme.GREEN, "wardrift": theme.VIOLET}
WHAT = {"wigle": "Wi-Fi networks", "wdgwars": "Total found", "wardrift": "Networks"}
CHART_DAYS = 30
HINTS = {"wigle": "Add your WiGLE API name and token on the Uploads page. The same key sends your logs.",
         "wdgwars": "Add your WDGWars API key on the Uploads page. The same key sends your logs."}
WARDRIFT_INTRO = "Sign in with your Wardrift account to see your networks, level, coin, routes and streak."


def fmt(value):
    return "—" if value is None else "{:,}".format(value)


def rank(value):
    return "—" if value is None else "#{:,}".format(value)


def tiles(service, n):
    """The six small numbers under the big one: (name, text)."""
    if service == "wigle":
        return [("Bluetooth", fmt(n.get("bluetooth"))), ("Cell towers", fmt(n.get("cell"))),
                ("Rank", rank(n.get("rank"))), ("Month rank", rank(n.get("month_rank"))),
                ("Month uploads", fmt(n.get("month"))), ("Last month", fmt(n.get("last_month")))]
    if service == "wdgwars":
        today = ("%s / %s" % (fmt(n.get("new_used")), fmt(n.get("new_cap")))
                 if n.get("new_cap") is not None else None)
        return [("Wi-Fi", fmt(n.get("wifi"))), ("Bluetooth", fmt(n.get("ble"))),
                ("Aircraft", fmt(n.get("aircraft"))), ("Mesh nodes", fmt(n.get("mesh"))),
                ("Badges", fmt(n.get("badges"))),
                ("New APs today", today) if today else ("Rank", rank(n.get("rank")))]
    return [("Routes", fmt(n.get("routes"))), ("Threats", fmt(n.get("threats"))),
            ("Streak", "%s day%s" % (fmt(n.get("streak")), "" if n.get("streak") == 1 else "s")
             if n.get("streak") is not None else "—"),
            ("Level", fmt(n.get("level"))), ("Coin", fmt(n.get("coin"))), ("To next level", fmt(n.get("to_next")))]


def tagline(service, n):
    """One line under the big number: who you are on the site."""
    if service == "wigle":
        parts = ["Since %s" % n["first"]] if n.get("first") else []
        if n.get("locations"):
            parts.append("%s sightings" % fmt(n["locations"]))
        return "  ·  ".join(parts)
    if service == "wdgwars":
        return "  ·  ".join(p for p in (("Gang " + n["gang"]) if n.get("gang") else "",
                                         ("Level %s" % n["level"]) if n.get("level") is not None else "") if p)
    who = n.get("hero") or ""
    more = "  ·  ".join(p for p in (("Level %s %s" % (n["level"], n.get("class") or "")).strip()
                                    if n.get("level") is not None else n.get("class", ""), n.get("faction", "")) if p)
    return "  ·  ".join(p for p in (who, more) if p)


class Growth(QWidget):
    """The main number over the last 30 days, as a filled line."""

    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.color = color
        self.points = []
        self.setMouseTracking(True)
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def mouseMoveEvent(self, event):
        if len(self.points) < 2:
            return
        x = event.position().x() / max(1, self.width())
        t0, t1 = self.points[0][0], self.points[-1][0]
        when = t0 + x * (t1 - t0)
        t, v = min(self.points, key=lambda p: abs(p[0] - when))
        QToolTip.showText(event.globalPosition().toPoint(),
                          "%s  ·  %s" % (time.strftime("%b %d", time.localtime(t)), fmt(v)), self)

    def set(self, points):
        now = time.time()
        points = sorted((p for p in points if now - p[0] <= CHART_DAYS * 86400), key=lambda p: p[0])
        if points != self.points:
            self.points = points
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 4, -1, -14)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        p.setFont(theme.ui_font(7.5))
        p.setPen(QColor(theme.FAINT))
        foot = QRectF(r.left(), r.bottom() + 1, r.width(), 13)
        if len(self.points) < 2:
            p.drawText(foot, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       "Growth draws itself from the second day")
            return
        p.drawText(foot, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   time.strftime("%b %d", time.localtime(self.points[0][0])))
        p.drawText(foot, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "today")
        t0, t1 = self.points[0][0], self.points[-1][0]
        lo = min(v for _, v in self.points)
        hi = max(v for _, v in self.points)
        span_t, span_v = max(1.0, t1 - t0), max(1, hi - lo)
        xy = [QPointF(r.left() + (t - t0) / span_t * r.width(), r.bottom() - (v - lo) / span_v * (r.height() - 4))
              for t, v in self.points]
        line = QPainterPath(xy[0])
        for point in xy[1:]:
            line.lineTo(point)
        fill = QPainterPath(line)
        fill.lineTo(xy[-1].x(), r.bottom())
        fill.lineTo(xy[0].x(), r.bottom())
        fill.closeSubpath()
        shade = QLinearGradient(0, r.top(), 0, r.bottom())
        shade.setColorAt(0, theme.qcolor(self.color, 90))
        shade.setColorAt(1, theme.qcolor(self.color, 0))
        p.fillPath(fill, shade)
        p.setPen(QPen(QColor(self.color), 2))
        p.drawPath(line)
        p.setBrush(QColor(self.color))
        p.drawEllipse(xy[-1], 3, 3)


class Tile(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.name = label("", "statLabel", 7.5, QFont.Weight.DemiBold)
        self.value = label("—", None, 12.5, QFont.Weight.Bold)
        lay.addWidget(self.name)
        lay.addWidget(self.value)

    def set(self, name, value):
        self.name.setText(name.upper())
        self.value.setText(value)
        self.value.setStyleSheet("color: %s;" % (theme.FAINT if value == "—" else theme.TEXT))


class ServiceCard(QFrame):
    """One site: its name and state, the big number and its growth, six small numbers, and when it was read.
    With no key it says where to add one, and Wardrift shows its sign-in."""

    def __init__(self, page, service):
        super().__init__()
        self.page, self.service, self.color = page, service, COLORS[service]
        self.error = ""
        self.setObjectName("card")
        self.setMinimumWidth(214)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        accent = QFrame()
        accent.setFixedHeight(3)
        accent.setStyleSheet("background: %s; border: none; border-top-left-radius: 11px; "
                             "border-top-right-radius: 11px;" % self.color)
        outer.addWidget(accent)
        lay = QVBoxLayout()
        lay.setContentsMargins(13, 8, 13, 9)
        lay.setSpacing(6)
        outer.addLayout(lay, 1)

        head = QHBoxLayout()
        head.setSpacing(6)
        name = label(stats.NAMES[service], None, 12, QFont.Weight.Bold)
        name.setStyleSheet("color: %s;" % self.color)
        head.addWidget(name)
        self.user = label("", "muted", 9)
        head.addWidget(self.user, 1)
        self.chip = Chip("")
        head.addWidget(self.chip)
        lay.addLayout(head)

        self.body = QStackedWidget()
        lay.addWidget(self.body, 1)

        # Numbers
        shown = QWidget()
        sl = QVBoxLayout(shown)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(4)
        sl.addWidget(label(WHAT[service].upper(), "statLabel", 8, QFont.Weight.DemiBold))
        big = QHBoxLayout()
        big.setSpacing(8)
        self.value = label("—", "statValue", 22, QFont.Weight.Bold)
        big.addWidget(self.value, 0, Qt.AlignmentFlag.AlignBottom)
        big.addStretch(1)
        sl.addLayout(big)
        self.gain = label("", None, 9, QFont.Weight.Bold)
        sl.addWidget(self.gain)
        self.tag = label("", "muted", 8.5)
        self.tag.setWordWrap(True)
        sl.addWidget(self.tag)
        sl.addSpacing(4)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.tiles = []
        for i in range(6):
            t = Tile()
            grid.addWidget(t, i // 2, i % 2)
            self.tiles.append(t)
        sl.addLayout(grid)
        sl.addSpacing(6)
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
        self.fix = button("Add a key on Uploads", None, lambda: page.open_uploads())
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

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.when = label("", "muted", 8.5)
        foot.addWidget(self.when, 1)
        if service == "wardrift":
            self.b_out = button("Sign out", "filter", page_call(page, "sign_out"))
            self.b_out.setToolTip("Forget the Wardrift sign-in on this computer")
            foot.addWidget(self.b_out)
        # Wardrift's foot also holds Sign out, so its link is the arrow alone.
        site = button("↗" if service == "wardrift" else "Open ↗", "filter", lambda: page.open_site(service))
        site.setToolTip("Open %s" % stats.SITES[service])
        foot.addWidget(site)
        lay.addLayout(foot)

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

    def show_view(self, v, now):
        n = v["numbers"]
        user = n.get("user") or (self.page.ctl.stats.signed_in() if self.service == "wardrift" else "")
        self.user.setText(user)
        state = v["state"]
        if v["busy"]:
            chip = ("Reading…", "warn")
        elif state == stats.OK:
            chip = ("Live", "ok")
        elif state == stats.AUTH:
            chip = ("Key refused", "bad")
        elif state in (stats.BUSY, stats.OFFLINE, stats.ERROR):
            chip = ("Saved", "warn") if n else ("No answer", "bad")
        else:
            chip = None
        self.chip.setVisible(chip is not None)
        if chip:
            self.chip.set(*chip)
        if self.service == "wardrift":
            self.b_out.setVisible(v["ready"])

        if n:
            self.body.setCurrentIndex(0)
            self.value.setText(fmt(n.get(stats.HEADLINE[self.service])))
            self.value.setStyleSheet("color: %s;" % theme.TEXT)
            g = v["growth"]
            if g and g[0] > 0:
                days = max(1, round(g[1] / 86400))
                self.gain.setText("▲ %s %s" % (fmt(g[0]), "this week" if days >= 6 else "in %d day%s"
                                               % (days, "" if days == 1 else "s")))
                self.gain.setStyleSheet("color: %s;" % theme.GREEN)
            else:
                self.gain.setText("")
            self.gain.setVisible(bool(self.gain.text()))
            self.tag.setText(tagline(self.service, n))
            self.tag.setVisible(bool(self.tag.text()))
            for tile, (name, text) in zip(self.tiles, tiles(self.service, n)):
                tile.set(name, text)
            self.chart.set(v["history"])
            when = "↻ %s" % stats.ago(now - v["time"]) if v["time"] else ""
            if state not in (stats.OK, "") and v["detail"] and not v["busy"]:
                when = v["detail"]
            self.when.setText(when)
            self.when.setToolTip(v["detail"] or "")
            return

        self.body.setCurrentIndex(1)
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


def page_call(page, name):
    return lambda: getattr(page, name)()


class StatsPage(Page):
    title = "Stats"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        top = QHBoxLayout()
        top.addWidget(label("Your own numbers on each site, read with your keys. They refresh by themselves while "
                            "this page is open.", "help", 9.5, wrap=True), 1)
        lay.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.cards = {}
        for service in stats.SERVICES:
            c = ServiceCard(self, service)
            self.cards[service] = c
            row.addWidget(c, 1)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.card_row = row
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setWidget(holder)
        holder.setObjectName("statsHolder")
        area.viewport().setObjectName("statsViewport")
        area.setStyleSheet("#statsViewport, #statsHolder { background: transparent; }")
        lay.addWidget(area, 1)
        self.area = area
        self._sig = None

    def fit(self, shape):
        """Portrait: the three sites under each other, scrolling down, instead of side by side."""
        super().fit(shape)
        narrow = shape == "narrow"
        stack(self.card_row, narrow)
        for c in self.cards.values():
            c.setMinimumHeight(390 if narrow else 0)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff if narrow
                                               else Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def actions(self):
        self.b_refresh = button("↻  Refresh", "primary", self.refresh_now)
        self.b_refresh.setToolTip("Read your stats from every site now")
        return [self.b_refresh]

    def refresh_now(self):
        asked = self.ctl.stats.refresh(manual=True)
        win = self.window()
        if not asked and hasattr(win, "toast"):
            win.toast("Just read. Each site is asked at most once a minute.", theme.MUTED)
        self.refresh(ask=False)

    def open_uploads(self):
        win = self.window()
        if hasattr(win, "open_page"):
            win.open_page("Uploads")

    def open_site(self, service):
        try:
            subprocess.Popen(["xdg-open", stats.SITES[service]], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError:
            win = self.window()
            if hasattr(win, "toast"):
                win.toast(stats.SITES[service])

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
        win = self.window()
        if answer.state == stats.OK and hasattr(win, "toast"):
            win.toast(answer.detail, theme.GREEN)
        self.refresh(ask=False)

    def sign_out(self):
        self.ctl.stats.sign_out()
        self.refresh(ask=False)

    def refresh(self, ask=True):
        if ask:
            self.ctl.stats.refresh()
        now = time.time()
        busy = self.ctl.stats.busy()
        if hasattr(self, "b_refresh"):
            self.b_refresh.setEnabled(not busy)
            self.b_refresh.setText("↻  Reading…" if busy else "↻  Refresh")
        for service, c in self.cards.items():
            c.show_view(self.ctl.stats.view(service), now)
