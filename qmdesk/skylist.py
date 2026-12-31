"""The panel beside the Aircraft map: the kinds of planes heard, which are also the map's key and its filter; the
planes themselves, two lines each; and the head of the plane being followed."""

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem, QPushButton, QSizePolicy, QStyle,
                               QStyledItemDelegate, QWidget)

from . import theme, units

ROW = Qt.ItemDataRole.UserRole + 1
CODE = Qt.ItemDataRole.UserRole
SORTS = (("near", "Nearest"), ("high", "Highest"), ("fast", "Fastest"), ("new", "Newest"), ("name", "Callsign"))


def sorted_rows(rows, how):
    """The planes in the order picked, an emergency always first. One that does not say (no position, no altitude)
    comes after those that do."""
    def number(value):
        return value if isinstance(value, (int, float)) and math.isfinite(value) else None

    def key(r):
        if how == "high":
            value = 0 if r["feet"] == "ground" else number(r["feet"])
        elif how == "fast":
            value = number(r["gs"])
        elif how == "new":
            value = number(r.get("first"))
        elif how == "name":
            return (not r["info"]["emergency"], False, r["info"]["name"])
        else:
            value = number(r["km"])
            return (not r["info"]["emergency"], value is None, value or 0.0)
        return (not r["info"]["emergency"], value is None, -(value or 0.0))
    return sorted(rows, key=key)


def climb_of(rate):
    """1 climbing, -1 descending, 0 level or not said."""
    if not isinstance(rate, (int, float)) or abs(rate) <= 64:
        return 0
    return 1 if rate > 0 else -1


def draw_arrow(p, centre, degrees, size, color):
    """A small arrow pointing along a bearing: which way to look for the plane."""
    path = QPainterPath(QPointF(0, -size))
    path.lineTo(size * 0.72, size * 0.8)
    path.lineTo(0, size * 0.35)
    path.lineTo(-size * 0.72, size * 0.8)
    path.closeSubpath()
    p.save()
    p.translate(centre)
    p.rotate(degrees)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(path)
    p.restore()


def draw_badge(p, centre, radius, color, heading):
    """The plane in its colour on a round tint of it, turned the way it flies."""
    from .skypage import plane_path
    p.save()
    p.translate(centre)
    p.setPen(QPen(theme.qcolor(color, 110), 1))
    p.setBrush(theme.qcolor(color, 34))
    p.drawEllipse(QPointF(0, 0), radius, radius)
    p.rotate(heading or 0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(plane_path(radius * 1.3))
    p.restore()


class KindChips(QWidget):
    """One chip for each kind of plane in the sky now, with its colour and how many. Tap one to see only those, tap
    it again for all of them. They wrap onto as many lines as they need, or keep to one on a short screen."""

    chosen = Signal(str)
    GAP = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self.buttons = {}
        self.order = []
        self.single = False
        self.now = "all"
        self.setMinimumWidth(80)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)

    def show_kinds(self, kinds, now):
        """kinds: [(key, words, colour or None, how many)] in order. now: the one the list is filtered to."""
        self.now = now
        order = []
        for key, words, color, count in kinds:
            b = self.buttons.get(key)
            if b is None:
                b = self.buttons[key] = KindChip(self)
                b.clicked.connect(lambda _=False, k=key: self.chosen.emit("all" if k == self.now else k))
            b.tell(words, color, count)
            b.setChecked(key == now)
            order.append(key)
        changed = order != self.order
        self.order = order
        for key, b in self.buttons.items():
            if key not in order:
                b.hide()
        self._place(changed)

    def set_single(self, on):
        if on != self.single:
            self.single = on
            self._place(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self, _changed=False):
        width = max(80, self.width())
        x = y = high = 0
        for key in self.order:
            b = self.buttons[key]
            size = b.sizeHint()
            if x and x + size.width() > width:
                if self.single:
                    b.hide()
                    continue
                x, y = 0, y + high + self.GAP
            b.setGeometry(x, y, min(size.width(), width), size.height())
            b.show()
            x += size.width() + self.GAP
            high = size.height()
        need = y + high
        if need != self.height() or self.minimumHeight() != need:
            self.setFixedHeight(need)


class KindChip(QPushButton):
    """● Airliner 4"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.words, self.color, self.count = "", None, 0

    def tell(self, words, color, count):
        if (words, color, count) != (self.words, self.color, self.count):
            self.words, self.color, self.count = words, color, count
            self.setAccessibleName("%s, %d" % (words, count))
            self.setToolTip("Show only these. Tap again for every aircraft." if color else "")
            self.updateGeometry()
            self.update()

    def _fonts(self):
        return theme.ui_font(8.5, QFont.Weight.DemiBold), theme.ui_font(8.5, QFont.Weight.Bold)

    def sizeHint(self):
        from PySide6.QtGui import QFontMetrics
        plain, bold = self._fonts()
        wide = QFontMetrics(plain).horizontalAdvance(self.words) + QFontMetrics(bold).horizontalAdvance(str(self.count))
        return QSize(wide + 27 + (13 if self.color else 0), 26)

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(theme.GOLD_DIM if on else theme.FAINT if self.underMouse() or self.hasFocus() else
                             theme.LINE), 1))
        p.setBrush(QColor(theme.ACCENT_TINT if on else theme.RAISED))
        p.drawRoundedRect(box, 13, 13)
        x = 11.0
        if self.color:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self.color))
            p.drawEllipse(QPointF(x + 3.5, self.height() / 2.0), 3.6, 3.6)
            x += 13
        plain, bold = self._fonts()
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        p.setFont(plain)
        p.setPen(QColor(theme.GOLD if on else theme.MUTED))
        p.drawText(QRectF(x, 0, self.width(), self.height()), flags, self.words)
        x += p.fontMetrics().horizontalAdvance(self.words) + 5
        p.setFont(bold)
        p.setPen(QColor(theme.GOLD if on else theme.TEXT))
        p.drawText(QRectF(x, 0, self.width(), self.height()), flags, str(self.count))
        p.end()


class PlaneList(QListWidget):
    """The planes heard, two lines each: who it is and what it is, and how far, how high and how fast."""

    ROW_HEIGHT = 50
    planePicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(PlaneRow(self))
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QListWidget { border: none; padding: 0; background: transparent; }")
        self.itemClicked.connect(self._pick)
        self.itemActivated.connect(self._pick)      # Enter on the keyboard

    def _pick(self, item):
        self.planePicked.emit(item.data(CODE))

    def show_rows(self, rows):
        """The same rows keep their items, so the list never jumps under a finger as it is filled each second."""
        while self.count() > len(rows):
            self.takeItem(self.count() - 1)
        for i, row in enumerate(rows):
            item = self.item(i)
            if item is None:
                item = QListWidgetItem()
                self.addItem(item)
            if item.data(ROW) != row:
                item.setData(ROW, row)
                item.setToolTip(row["tip"])
                item.setText(row["name"])           # for a screen reader, and typing a callsign to jump to it
            if item.data(CODE) != row["code"]:
                item.setData(CODE, row["code"])

    def codes(self):
        return [self.item(i).data(CODE) for i in range(self.count())]

    def names(self):
        return [self.item(i).text() for i in range(self.count())]


def list_row(r, miles, color, altitude, tip=""):
    """What the list draws of a plane (a drivefeeds.sky_planes row)."""
    info, feet = r["info"], r["feet"]
    kind = info["model"] or info["type_code"] or info["what"] or info["kind"] or "Type not sent"
    who = info["military"] or info["operator"] or info["owner"] or info["country"] or ""
    if feet == "ground":
        high = "On the ground"
    elif isinstance(feet, (int, float)) and math.isfinite(feet):
        high = "{:,} ft".format(int(feet))
    else:
        high = "—"
    return {"code": r["code"], "name": ("★ " if info["military"] else "") + info["name"], "color": color,
            "alarm": info["emergency"], "what": "  ·  ".join(w for w in (kind, who) if w),
            "far": units.distance(r["km"] * 1000.0, miles) if r["km"] is not None else
            ("" if r["lat"] is not None else "no position yet"),
            "bearing": round(r["bearing"]) if r.get("bearing") is not None and r["lat"] is not None else None,
            "heading": round(r["heading"]) if r["heading"] is not None else None, "high": high,
            "high_color": altitude, "climb": climb_of(r["rate"]),
            "speed": "%d kt" % r["gs"] if r["gs"] is not None else "", "tip": tip}


class PlaneRow(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(self.parent().viewport().width(), PlaneList.ROW_HEIGHT)

    def paint(self, p, option, index):
        row = index.data(ROW)
        if row is None:
            return
        rect = QRectF(option.rect)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = rect.adjusted(0, 1, -4, -1)
        p.setPen(Qt.PenStyle.NoPen)
        if row["alarm"]:
            p.setBrush(theme.qcolor(theme.RED, 40))
            p.drawRoundedRect(body, 8, 8)
        elif option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_HasFocus):
            p.setBrush(QColor(theme.RAISED))
            p.drawRoundedRect(body, 8, 8)
        p.setPen(QPen(theme.qcolor(theme.LINE, 150), 1))
        p.drawLine(QPointF(rect.x() + 46, rect.bottom()), QPointF(rect.right() - 6, rect.bottom()))
        draw_badge(p, QPointF(rect.x() + 22, rect.center().y()), 15, row["color"], row["heading"])
        left, right = rect.x() + 46, rect.right() - 12
        top, low = QRectF(left, rect.y() + 7, right - left, 18), QRectF(left, rect.y() + 26, right - left, 16)
        rside = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        lside = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        # First line: who, and how far with the way to look.
        p.setFont(theme.ui_font(9.5 if row["bearing"] is not None else 8, QFont.Weight.DemiBold))
        p.setPen(QColor(theme.TEXT if row["bearing"] is not None else theme.FAINT))
        far = p.fontMetrics().horizontalAdvance(row["far"]) if row["far"] else 0
        if row["bearing"] is not None:
            draw_arrow(p, QPointF(right - 5, top.center().y()), row["bearing"], 5.5, theme.GOLD)
            p.drawText(top.adjusted(0, 0, -16, 0), rside, row["far"])
            far += 16
        elif row["far"]:
            p.drawText(top, rside, row["far"])
        p.setFont(theme.ui_font(10, QFont.Weight.Bold))
        p.setPen(QColor(theme.RED if row["alarm"] else row["color"] if row["name"].startswith("★") else theme.TEXT))
        name = row["name"] + ("  " + row["alarm"].upper() if row["alarm"] else "")
        p.drawText(top, lside, p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight,
                                                          max(0, int(top.width() - far - 8))))
        # Second line: what it is, and how high and fast.
        p.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        used = 0
        if row["speed"] and low.width() > 230:
            wide = fm.horizontalAdvance("888 kt")
            p.setPen(QColor(theme.MUTED))
            p.drawText(low, rside, row["speed"])
            used = wide + 12
        p.setPen(QColor(row["high_color"] or theme.MUTED))
        p.drawText(low.adjusted(0, 0, -used, 0), rside, row["high"])
        used += fm.horizontalAdvance(row["high"])
        if row["climb"]:
            draw_arrow(p, QPointF(low.right() - used - 8, low.center().y()), 0 if row["climb"] > 0 else 180, 3.6,
                       theme.GREEN if row["climb"] > 0 else theme.ORANGE)
        used += 14
        p.setFont(theme.ui_font(8.5))
        p.setPen(QColor(theme.MUTED))
        p.drawText(low, lside, p.fontMetrics().elidedText(row["what"], Qt.TextElideMode.ElideRight,
                                                          max(0, int(low.width() - used - 6))))
        p.restore()


class PlaneHead(QWidget):
    """The followed plane at a glance: who and what it is, its route when known, and four numbers."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.row, self.route, self.facts = None, "", ()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(120)
        self.short = False
        self.setFixedHeight(self._need())

    def _need(self):
        return 50 + (20 if self.route else 0) + (0 if self.short else 58)

    def set_short(self, on):
        self.short = on
        self._fit()

    def _fit(self):
        if self.height() != self._need():
            self.setFixedHeight(self._need())
        self.update()

    def tell(self, row, route, facts):
        """row: list_row(). facts: [(name, value, colour or None)], four of them."""
        if (row, route, facts) != (self.row, self.route, self.facts):
            self.row, self.route, self.facts = row, route, facts
            self._fit()

    def paintEvent(self, _event):
        row = self.row
        if row is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color, w = QColor(row["color"]), self.width()
        draw_badge(p, QPointF(23, 24), 21, row["color"], row["heading"])
        p.setFont(theme.ui_font(15, QFont.Weight.Bold))
        p.setPen(QColor(theme.RED) if row["alarm"] else QColor(theme.TEXT))
        room = w - 58
        name = row["name"] + ("  " + row["alarm"].upper() if row["alarm"] else "")
        p.drawText(QRectF(56, 2, room, 26), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, room))
        p.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        p.setPen(color)
        p.drawText(QRectF(56, 28, room, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(row["what"], Qt.TextElideMode.ElideRight, room))
        y = 50
        if self.route:
            p.setPen(QColor(theme.GOLD))
            p.drawText(QRectF(2, y, w - 4, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       p.fontMetrics().elidedText(self.route, Qt.TextElideMode.ElideRight, w - 4))
            y += 20
        if not self.short and self.facts:
            gap, y = 6, y + 6
            wide = (w - gap * (len(self.facts) - 1)) / len(self.facts)
            for i, (title, value, tint) in enumerate(self.facts):
                box = QRectF(i * (wide + gap), y, wide, 48)
                p.setPen(QPen(QColor(theme.LINE), 1))
                p.setBrush(QColor(theme.RAISED))
                p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
                p.setFont(theme.ui_font(7, QFont.Weight.DemiBold))
                p.setPen(QColor(theme.MUTED))
                inner = box.adjusted(7, 6, -4, -5)
                p.drawText(inner, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                           p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, int(inner.width())))
                size = 11.0
                while True:                         # the number shrinks rather than being cut
                    p.setFont(theme.ui_font(size, QFont.Weight.Bold))
                    if size <= 7 or p.fontMetrics().horizontalAdvance(value) <= inner.width():
                        break
                    size -= 0.5
                p.setPen(QColor(tint or theme.TEXT))
                p.drawText(inner, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, value)
        p.end()
