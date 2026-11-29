"""LoRa: the Meshtastic and MeshCore nodes a LoRa radio on USB hears, on a map and in a list, with every packet.

Each node sits where it says it is. A node that never gave its position sits, dimmed and ringed, where you heard it
strongest, which says where you were, not where it is. Picking a node draws a line to every place you heard it from,
coloured by signal, so its reach shows at a glance. The page lays itself out side by side on a wide screen and
stacked on a tall one, so it works at 960x600 and turned to portrait.
"""

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLineEdit, QSplitter, QTabWidget, QVBoxLayout,
                               QWidget)

from . import theme, units
from .locate import bearing_distance
from .pages import cell, fit_columns, table
from .tilemap import TileMap
from .widgets import EmptyHint, Chip, Page, button, card, label

MESHTASTIC_COLOR, MESHCORE_COLOR = theme.MESHTASTIC, theme.MESHCORE
NETWORK_COLORS = theme.Tokens({"meshtastic": "MESHTASTIC", "meshcore": "MESHCORE"})
NETWORK_SHORT = {"meshtastic": "MT", "meshcore": "MC"}
RELAYS = {"ROUTER", "ROUTER_LATE", "ROUTER_CLIENT", "REPEATER", "ROOM_SERVER", "CLIENT_BASE"}
TRACKERS = {"TRACKER", "TAK_TRACKER", "LOST_AND_FOUND"}
SENSORS = {"SENSOR"}
ROLE_WORDS = {"CLIENT": "Client", "CLIENT_MUTE": "Client (quiet)", "CLIENT_HIDDEN": "Client (hidden)",
              "CLIENT_BASE": "Base", "ROUTER": "Router", "ROUTER_LATE": "Router (late)", "ROUTER_CLIENT": "Router",
              "REPEATER": "Repeater", "TRACKER": "Tracker", "TAK": "TAK", "TAK_TRACKER": "TAK tracker",
              "SENSOR": "Sensor", "LOST_AND_FOUND": "Lost and found", "COMPANION": "Companion",
              "ROOM_SERVER": "Room server"}
KIND_WORDS = {"nodeinfo": "Node info", "position": "Position", "text": "Text message", "telemetry": "Telemetry",
              "routing": "Routing", "traceroute": "Traceroute", "neighbors": "Neighbours", "waypoint": "Waypoint",
              "range_test": "Range test", "store_forward": "Store and forward", "map_report": "Map report",
              "admin": "Admin", "encrypted": "Encrypted", "advert": "Advert", "ack": "Ack", "path": "Path",
              "group_text": "Channel message", "group_data": "Channel data", "request": "Request",
              "response": "Response", "trace": "Trace", "multipart": "Multipart", "detection": "Detection sensor",
              "alert": "Alert", "paxcounter": "People counter", "serial": "Serial", "reply": "Reply",
              "other": "Other"}
NODE_COLUMNS = ("Name", "Net", "Role", "Signal", "SNR", "Hops", "Heard", "Away")
NODE_PRIORITY = (0, 3, 6, 1, 5, 2, 7, 4)       # which columns stay as the list narrows, first to last
PACKET_COLUMNS = ("Time", "From", "Type", "Signal", "SNR", "Hops")
PACKET_PRIORITY = (1, 2, 3, 0, 4, 5)


def signal_color(rssi):
    """LoRa is heard far below Wi-Fi: -120 dBm is still a fine packet. Green, gold, amber, then red."""
    if rssi is None:
        return theme.FAINT
    if rssi >= -95:
        return theme.GREEN
    if rssi >= -108:
        return theme.GOLD
    if rssi >= -118:
        return theme.AMBER
    return theme.RED


def ago(seconds):
    if seconds is None:
        return "—"
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 86400:
        return "%dh" % (seconds // 3600)
    return "%dd" % (seconds // 86400)


def distance_words(metres, units="metric"):
    if metres is None:
        return "—"
    if units == "imperial":
        feet = metres * 3.28084
        return "%d ft" % feet if feet < 1000 else "%.1f mi" % (metres / 1609.344)
    return "%d m" % metres if metres < 1000 else "%.1f km" % (metres / 1000.0)


def units_for(ctl):
    """Miles and feet where people drive by them, as everywhere else in the app (Settings, Distance units)."""
    return "imperial" if units.imperial(ctl.cfg, getattr(ctl, "prefs", None)) else "metric"


def display_name(row):
    return row["name"] or row["short"] or ("!" + row["id"] if row["network"] == "meshtastic" else row["id"][:8])


def place_of(row):
    """(lat, lon, exact): where a node is drawn. exact is False when only where it was heard is known."""
    if row["position"] is not None:
        return row["position"][0], row["position"][1], True
    if row["strongest"] is not None:
        return row["strongest"][0], row["strongest"][1], False
    return None


def shape(role, size):
    """A relay is a diamond, a tracker a triangle, a sensor a square, anything else a circle."""
    path = QPainterPath()
    if role in RELAYS:
        path.moveTo(0, -size)
        path.lineTo(size, 0)
        path.lineTo(0, size)
        path.lineTo(-size, 0)
        path.closeSubpath()
    elif role in TRACKERS:
        path.moveTo(0, -size)
        path.lineTo(size * 0.95, size * 0.75)
        path.lineTo(-size * 0.95, size * 0.75)
        path.closeSubpath()
    elif role in SENSORS:
        s = size * 0.8
        path.addRect(QRectF(-s, -s, 2 * s, 2 * s))
    else:
        path.addEllipse(QPointF(0, 0), size * 0.85, size * 0.85)
    return path


class MeshMap(TileMap):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.zoom = 14
        self.rows = []
        self.selected = None
        self.labels = True
        self.empty = ""           # what to say while there is nothing to show

    def pick(self, lat, lon, reach=18):
        """The node drawn nearest a click, within reach pixels."""
        at = self.to_screen(lat, lon)
        best, key = reach * reach, None
        for row in self.rows:
            spot = place_of(row)
            if spot is None:
                continue
            pt = self.to_screen(spot[0], spot[1])
            d = (pt.x() - at.x()) ** 2 + (pt.y() - at.y()) ** 2
            if d <= best:
                best, key = d, row["key"]
        return key

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = next((r for r in self.rows if r["key"] == self.selected), None)
        if chosen is not None:
            self._draw_reach(p, chosen)
        order = sorted(self.rows, key=lambda r: (r["key"] == self.selected, r["live"], r["position"] is not None))
        drawn = []
        for row in order:
            spot = place_of(row)
            if spot is not None:
                self._draw_node(p, row, spot)
        # Labels last, the chosen node's first, and never one over another.
        for row in reversed(order):
            spot = place_of(row)
            if spot is not None:
                self._draw_label(p, row, spot, drawn)
        if self.empty and not any(place_of(r) for r in self.rows):
            self._draw_empty(p)
        p.end()

    def _draw_empty(self, p):
        p.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        width = min(self.width() - 40, 380)
        rect = p.fontMetrics().boundingRect(0, 0, width - 28, 400, Qt.TextFlag.TextWordWrap, self.empty)
        box = QRectF((self.width() - width) / 2, (self.height() - rect.height()) / 2 - 14, width, rect.height() + 28)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(theme.qcolor(theme.PANEL, 225))
        p.drawRoundedRect(box, 10, 10)
        p.setPen(QColor(theme.TEXT))
        p.drawText(box.adjusted(14, 14, -14, -14), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.empty)

    def _draw_reach(self, p, row):
        spot = place_of(row)
        for lat, lon, rssi, _when in row["heard"]:
            at = self.to_screen(lat, lon)
            color = theme.qcolor(signal_color(rssi), 150)
            if spot is not None and spot[2]:
                p.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(self.to_screen(spot[0], spot[1]), at)
            p.setPen(QPen(QColor(0, 0, 0, 180), 1))
            p.setBrush(QColor(signal_color(rssi)))
            p.drawEllipse(at, 3.5, 3.5)

    def _draw_node(self, p, row, spot):
        lat, lon, exact = spot
        pt = self.to_screen(lat, lon)
        color = QColor(NETWORK_COLORS.get(row["network"], theme.TEXT))
        selected = row["key"] == self.selected
        size = 9.0 if row["role"] in RELAYS else 7.5
        if selected:
            size += 2
        p.save()
        p.translate(pt)
        if not row["live"]:
            color.setAlpha(120)
        if exact:
            p.setPen(QPen(QColor(0, 0, 0, 220), 1.6))
            p.setBrush(color)
        else:
            dim = QColor(color)
            dim.setAlpha(60)
            p.setPen(QPen(color, 1.6, Qt.PenStyle.DashLine))
            p.setBrush(dim)
        p.drawPath(shape(row["role"], size))
        if selected:
            p.setPen(QPen(QColor(theme.TEXT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(0, 0), size + 7, size + 7)
        p.restore()

    def _draw_label(self, p, row, spot, drawn):
        selected = row["key"] == self.selected
        if not self.labels or not (selected or self.zoom >= 13):
            return
        pt = self.to_screen(spot[0], spot[1])
        text = row["short"] or display_name(row)
        if len(text) > 14:
            text = text[:13] + "…"
        p.setFont(theme.ui_font(8.5, QFont.Weight.Bold))
        box = p.fontMetrics().boundingRect(text).translated(int(pt.x() + 15), int(pt.y() + 3)).adjusted(-2, -1, 2, 1)
        if not selected and any(box.intersects(other) for other in drawn):
            return
        drawn.append(box)
        p.setPen(theme.qcolor(theme.MAP["halo"], 220))
        p.drawText(QPointF(pt.x() + 16, pt.y() + 4), text)
        p.setPen(QColor(theme.TEXT) if row["live"] else QColor(theme.MUTED))
        p.drawText(QPointF(pt.x() + 15, pt.y() + 3), text)


class LoraPage(Page):
    title = "LoRa"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.state = Chip("Looking for a LoRa radio")
        top.addWidget(self.state)
        self.counts = label("", "muted", 9.5)
        top.addWidget(self.counts, 1)
        self.legend = QWidget()
        legend = QHBoxLayout(self.legend)
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(10)
        for name, color in (("● Meshtastic", MESHTASTIC_COLOR), ("● MeshCore", MESHCORE_COLOR)):
            key = label(name, None, 8.5, QFont.Weight.Bold)
            key.setStyleSheet("color: %s;" % color)
            legend.addWidget(key)
        legend.addWidget(label("◆ relay  ▲ tracker  ■ sensor  ◌ position unknown", "muted", 8.5))
        top.addWidget(self.legend)
        root.addLayout(top)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.map = MeshMap()
        self.map.clicked.connect(self._map_clicked)
        self.split.addWidget(self.map)

        side, sl = card(margins=(10, 8, 10, 8), spacing=6)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        nodes = QWidget()
        nl = QVBoxLayout(nodes)
        nl.setContentsMargins(0, 6, 0, 0)
        nl.setSpacing(6)
        filters = QHBoxLayout()
        filters.setSpacing(6)
        self.network = QComboBox()
        self.network.addItems(["All", "Meshtastic", "MeshCore"])
        self.network.setToolTip("Which mesh network to list")
        self.network.currentIndexChanged.connect(lambda _: self._fill(force=True))
        filters.addWidget(self.network)
        self.scope = QComboBox()
        self.scope.addItems(["Heard here", "+ radio's list"])
        self.scope.setToolTip("The radio's own list holds nodes it heard before it was plugged in here")
        self.scope.currentIndexChanged.connect(lambda _: self._fill(force=True))
        filters.addWidget(self.scope)
        for combo in (self.network, self.scope):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            combo.setMinimumWidth(combo.sizeHint().width())   # never cut a choice short; the search box gives way
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a node")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self._fill(force=True))
        self.search.setMinimumWidth(60)
        filters.addWidget(self.search, 1)
        nl.addLayout(filters)
        self.table = table(NODE_COLUMNS)
        self.table_hint = EmptyHint(self.table, "No LoRa nodes heard yet. Plug in a Meshtastic or MeshCore radio; nodes show here as they are heard.")
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.cellClicked.connect(self._picked)
        self.table.cellDoubleClicked.connect(self._zoom_to)
        self.table.setToolTip("Click a node to show where it was heard from. Double-click to zoom to it.")
        nl.addWidget(self.table, 1)
        self.tabs.addTab(nodes, "Nodes")

        packets = QWidget()
        pl = QVBoxLayout(packets)
        pl.setContentsMargins(0, 6, 0, 0)
        self.packets = table(PACKET_COLUMNS, stretch=1)
        self.packets_hint = EmptyHint(self.packets, "Every LoRa packet heard shows here, newest first.")
        self.packets.cellClicked.connect(self._packet_picked)
        pl.addWidget(self.packets, 1)
        self.log_note = label("", "muted", 8.5, wrap=True)
        pl.addWidget(self.log_note)
        self.tabs.addTab(packets, "Packets")

        radios = QWidget()
        rl = QVBoxLayout(radios)
        rl.setContentsMargins(2, 8, 2, 0)
        self.radio_text = label("", None, 9.5, wrap=True)
        self.radio_text.setTextFormat(Qt.TextFormat.RichText)
        rl.addWidget(self.radio_text)
        rl.addStretch(1)
        self.tabs.addTab(radios, "Radio")
        self.tabs.currentChanged.connect(lambda _: self._fill(force=True))
        sl.addWidget(self.tabs, 1)

        self.detail = label("Pick a node on the map or in the list.", "help", 9, wrap=True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        sl.addWidget(self.detail)
        side.setMinimumWidth(300)
        self.split.addWidget(side)
        self.split.splitterMoved.connect(self._dragged)
        self._user_split = False
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        root.addWidget(self.split, 1)

        self.keys = []
        self.packet_keys = []
        self._sig = None
        self._fitted = False
        self._layout = None
        # The least needed columns step aside as the lists narrow, so they never scroll sideways.
        fit_columns(self.table, NODE_PRIORITY)
        fit_columns(self.packets, PACKET_PRIORITY)
        self._arrange()

    # Layout: side by side when wide, stacked when tall or narrow
    def set_shape(self, shape):
        super().set_shape(shape)
        self._arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self):
        w, h = max(1, self.width()), max(1, self.height())
        tall = self.shape == "narrow" or h > w * 0.95 or w < 640
        layout = "tall" if tall else "wide"
        self.legend.setVisible(w >= 900)
        if layout != self._layout:
            self._layout = layout
            self._user_split = False
            self.split.setOrientation(Qt.Orientation.Vertical if tall else Qt.Orientation.Horizontal)
        if not self._user_split:
            # Until the divider is dragged, the map gets just over half, and the list keeps room for its columns.
            if tall:
                self.split.setSizes([int(h * 0.48), int(h * 0.52)])
            else:
                side = max(300, min(int(w * 0.42), 460))
                self.split.setSizes([w - side, side])

    def _dragged(self, *_):
        self._user_split = True

    # Actions
    def actions(self):
        self.b_listen = button("Listening", "primary", self.toggle)
        self.b_listen.setToolTip("Turn LoRa listening off to let go of the radio (for the Meshtastic app, say)")
        self.b_fit = button("Fit map", None, self.fit_map)
        return [self.b_fit, self.b_listen]

    def toggle(self):
        hub = self.ctl.lora
        if hub is None:
            return
        on = not hub.enabled
        hub.set_enabled(on)
        self.ctl.prefs.set("lora", on)
        self.refresh()

    def fit_map(self):
        spots = [place_of(r) for r in self.map.rows]
        spots = [(s[0], s[1]) for s in spots if s is not None]
        if self.map.position is not None:
            spots.append(self.map.position[:2])
        if spots:
            self.map.follow(False)
            self.map.fit(spots, max_zoom=16)

    # Picking
    def _map_clicked(self, lat, lon):
        key = self.map.pick(lat, lon)
        if key is not None:
            self.select(key)

    def _picked(self, row, _col):
        if 0 <= row < len(self.keys):
            self.select(self.keys[row], center=True)

    def _zoom_to(self, row, _col):
        if 0 <= row < len(self.keys):
            self.select(self.keys[row], center=True)
            self.map.zoom = max(self.map.zoom, 15)
            self.map.update()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.map.selected is not None:
            self.map.selected = None
            self._fill(force=True)
            self.map.update()
            return
        super().keyPressEvent(event)

    def _packet_picked(self, row, _col):
        if 0 <= row < len(self.packet_keys) and self.packet_keys[row] is not None:
            self.select(self.packet_keys[row], center=True)

    def select(self, key, center=False):
        self.map.selected = tuple(key)
        if center:
            row = self.ctl.lora.node(key) if self.ctl.lora is not None else None
            spot = place_of(row) if row else None
            if spot is not None:
                self.map.follow(False)
                self.map.center = (spot[0], spot[1])
        self._fill(force=True)
        self.map.update()

    # Filling
    def _visible(self, rows):
        network = (None, "meshtastic", "meshcore")[self.network.currentIndex()]
        everything = self.scope.currentIndex() == 1
        words = self.search.text().strip().lower()
        out = []
        for row in rows:
            if network and row["network"] != network:
                continue
            if not everything and not row["live"]:
                continue
            if words and words not in " ".join((row["name"], row["short"], row["id"], row["role"],
                                                 row["hw"])).lower():
                continue
            out.append(row)
        return out

    def refresh(self):
        self._fill()

    def _fill(self, force=False):
        ctl, hub = self.ctl, self.ctl.lora
        if hasattr(self, "b_listen"):
            on = hub is not None and hub.enabled
            self.b_listen.setText("Listening" if on else "Listen")
            self.b_listen.setObjectName("primary" if not on else "")
            self.b_listen.setToolTip("Stop listening and let go of the radio" if on else
                                     "Listen with any LoRa radio plugged in")
            self.b_listen.style().unpolish(self.b_listen)
            self.b_listen.style().polish(self.b_listen)
        fix = ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        if here is not None:
            self.map.set_position(here[0], here[1], ctl.heading(), center=self.map.following)
        if hub is None:
            self.state.set("LoRa is not available")
            return
        st = hub.status()
        self._state(st)
        rows = hub.rows()
        self.map.rows = [r for r in rows if r["live"] or self.scope.currentIndex() == 1]
        self.map.update()
        if not self._fitted and self.map.rows and self.map.isVisible() and self.map.width() > 200:
            self._fitted = True
            self.fit_map()
        unit = units_for(ctl)
        now = time.time()
        if self.tabs.currentIndex() == 0 or force:
            self._fill_nodes(self._visible(rows), here, now, unit)
        if self.tabs.currentIndex() == 1 or force:
            self._fill_packets(hub.recent(300), now, st)
        if self.tabs.currentIndex() == 2 or force:
            self._fill_radios(st)
        self._detail(hub, here, now, unit)

    def _state(self, st):
        radios = st["radios"]
        if not st["enabled"]:
            self.map.empty = "LoRa is off.\nPress Listen to use a LoRa radio."
        elif not radios and not st["nodes"]:
            self.map.empty = ("Plug in a Meshtastic or MeshCore radio over USB.\nIt is found by itself in a few "
                              "seconds, and every node it hears shows here.")
        elif not st["live"] and self.scope.currentIndex() == 0:
            self.map.empty = "Listening. Nodes show here as soon as they are heard."
        else:
            self.map.empty = "No node heard here has a place on the map yet." if not st["placed"] else ""
        if not st["enabled"]:
            self.state.set("LoRa off. Press Listen to use a LoRa radio.")
        elif not radios:
            self.state.set("No LoRa radio. Plug in a Meshtastic or MeshCore radio.")
        else:
            r = radios[0]
            more = "  +%d more" % (len(radios) - 1) if len(radios) > 1 else ""
            words = "%s · %s%s" % (r["label"], r["settings"] or r["network"], more)
            self.state.set("● " + words, "ok" if r["state"] == "listening" else "warn")
        self.counts.setText("%d heard  ·  %d on the map  ·  %d packets%s" % (
            st["live"], st["placed"], st["packets"], "  ·  logging" if st["lines"] else ""))

    def _fill_nodes(self, rows, here, now, units):
        def away(row):
            spot = place_of(row)
            if here is None or spot is None or not spot[2]:
                return None
            return bearing_distance(here, (spot[0], spot[1]))[1]

        rows.sort(key=lambda r: (not r["live"], -(r["last"] or r["known"] or 0)))
        sig = (tuple((r["key"], r["packets"], r["rssi"], r["name"], int((now - (r["last"] or now)) // 10))
                     for r in rows), self.map.selected, here and (round(here[0], 4), round(here[1], 4)))
        if sig == self._sig:
            return
        self._sig = sig
        self.keys = [r["key"] for r in rows]
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            chosen = r["key"] == self.map.selected
            name = cell(display_name(r), theme.GOLD if chosen else (theme.TEXT if r["live"] else theme.MUTED))
            if r["position"] is None:
                name.setToolTip("This node has not said where it is")
            self.table.setItem(i, 0, name)
            self.table.setItem(i, 1, cell(NETWORK_SHORT[r["network"]], NETWORK_COLORS[r["network"]]))
            self.table.setItem(i, 2, cell(ROLE_WORDS.get(r["role"], r["role"].title() or "—")))
            self.table.setItem(i, 3, cell("%d dBm" % r["rssi"] if r["rssi"] is not None else "—",
                                          signal_color(r["rssi"]) if r["rssi"] is not None else None))
            self.table.setItem(i, 4, cell("%.1f" % r["snr"] if r["snr"] is not None else "—"))
            hops = r["min_hops"] if r["min_hops"] is not None else r["hops"]
            self.table.setItem(i, 5, cell("direct" if hops == 0 else (str(hops) if hops is not None else "—")))
            when = r["last"] or r["known"]
            self.table.setItem(i, 6, cell(ago(now - when) if when else "—", None if r["live"] else theme.FAINT))
            self.table.setItem(i, 7, cell(distance_words(away(r), units)))

    def _fill_packets(self, packets, now, st):
        self.packet_keys = []
        self.packets.setRowCount(len(packets))
        for i, pk in enumerate(packets):
            node = pk.get("node") or ""
            key = (pk["network"], node) if node else None
            self.packet_keys.append(key)
            who = pk.get("name") or pk.get("short") or (node and ("!" + node if pk["network"] == "meshtastic"
                                                                  else node[:8])) or "(unnamed)"
            self.packets.setItem(i, 0, cell(time.strftime("%H:%M:%S", time.localtime(pk["t"])), theme.MUTED,
                                            mono=True))
            self.packets.setItem(i, 1, cell(who, NETWORK_COLORS.get(pk["network"])))
            kind = KIND_WORDS.get(pk.get("kind"), pk.get("kind") or "")
            if pk.get("to") not in ("broadcast", "", None):
                kind += " → !%s" % pk["to"] if pk["network"] == "meshtastic" else ""
            self.packets.setItem(i, 2, cell(kind))
            self.packets.setItem(i, 3, cell("%d dBm" % pk["rssi"], signal_color(pk["rssi"])))
            self.packets.setItem(i, 4, cell("%.1f" % pk["snr"] if pk.get("snr") is not None else "—"))
            hops = pk.get("hops")
            self.packets.setItem(i, 5, cell("direct" if hops == 0 else (str(hops) if hops is not None else "—")))
        self.log_note.setText("Every packet is logged to %s.lora.jsonl in the logs folder. Message text is never "
                              "saved." % st["logging"] if st["logging"] else
                              "Packets are logged once one is heard. Message text is never saved.")

    def _fill_radios(self, st):
        if not st["radios"]:
            self.radio_text.setText(
                "<b>No LoRa radio plugged in.</b><br><br>Plug in a Meshtastic node (Heltec, LILYGO T-Beam or "
                "T-Echo, RAK WisBlock, Station G2, SenseCAP T1000-E and others) or a MeshCore companion radio over "
                "USB. It is found by itself in a few seconds.<br><br>Quartermaster only listens. It never sends "
                "anything over the air and never changes the radio's settings.")
            return
        parts = []
        for r in st["radios"]:
            lines = ["<b>%s</b> &nbsp;<span style='color:%s'>%s</span>" % (
                _html(r["label"]), NETWORK_COLORS[r["kind"]], r["network"])]
            if r["name"]:
                lines.append("Name: %s" % _html(r["name"]))
            lines.append("Port: %s" % _html(r["port"]))
            if r["settings"]:
                lines.append("Listening on: %s" % _html(r["settings"]))
            if r["firmware"]:
                lines.append("Firmware: %s" % _html(r["firmware"]))
            lines.append("Packets heard: %d" % r["packets"])
            if r["transmit"] is False:
                lines.append("<span style='color:%s'>Transmit is off in the radio's settings: fully silent."
                             "</span>" % theme.GREEN)
            elif r["transmit"] is True or r["kind"] == "meshtastic":
                lines.append("<span style='color:%s'>Quartermaster sends nothing over the air, but this radio may "
                             "still announce itself by its own settings. Set it to CLIENT_MUTE or turn its transmit "
                             "off in the Meshtastic app for a silent radio.</span>" % theme.AMBER)
            else:
                lines.append("<span style='color:%s'>Quartermaster sends nothing over the air. The radio adverts "
                             "only if its own settings say so.</span>" % theme.MUTED)
            if r["state"] != "listening":
                lines.append("<span style='color:%s'>%s</span>" % (theme.AMBER, _html(r["error"] or r["state"])))
            parts.append("<br>".join(lines))
        if st["mqtt"]:
            parts.append("<span style='color:%s'>%d packets that came through the internet (MQTT) were left out."
                         "</span>" % (theme.MUTED, st["mqtt"]))
        self.radio_text.setText("<br><br>".join(parts))

    def _detail(self, hub, here, now, units):
        key = self.map.selected
        row = hub.node(key) if key is not None else None
        if row is None:
            self.detail.setText("Pick a node on the map or in the list to see where it was heard from.")
            return
        bits = ["<b style='color:%s'>%s</b>" % (NETWORK_COLORS[row["network"]], _html(display_name(row)))]
        ident = "!" + row["id"] if row["network"] == "meshtastic" else row["id"]
        facts = [ident, ROLE_WORDS.get(row["role"], row["role"].title())]
        if row["hw"]:
            facts.append(row["hw"])
        bits.append(" · ".join(_html(f) for f in facts if f))
        if row["live"]:
            heard = "Heard %d× · last %s ago · best %s dBm / %.1f dB" % (
                row["packets"], ago(now - row["last"]), "%d" % row["best_rssi"] if row["best_rssi"] is not None
                else "?", row["best_snr"] or 0.0)
            bits.append(heard)
        elif row["known"]:
            bits.append("Only in the radio's list · it last heard it %s ago" % ago(now - row["known"]))
        if row["position"] is not None:
            lat, lon = row["position"][:2]
            where = "Says it is at %.5f, %.5f" % (lat, lon)
            if here is not None:
                bearing, metres = bearing_distance(here, (lat, lon))
                where += " · %s away, %03d°" % (distance_words(metres, units), bearing)
            bits.append(where)
        elif row["strongest"] is not None:
            bits.append("Has not said where it is: drawn where you heard it strongest")
        extra = []
        if row["battery"] is not None:
            extra.append("battery %d%%" % row["battery"])
        if row["voltage"] is not None:
            extra.append("%.2f V" % row["voltage"])
        if row["temperature"] is not None:
            extra.append("%.1f °C" % row["temperature"])
        if row["kinds"]:
            extra.append(", ".join("%s %d" % (KIND_WORDS.get(k, k).lower(), n)
                                   for k, n in sorted(row["kinds"].items(), key=lambda kv: -kv[1])[:4]))
        if extra:
            bits.append(" · ".join(extra))
        if row["heard"]:
            bits.append("Heard from %d place%s (dots on the map, coloured by signal)" % (
                len(row["heard"]), "" if len(row["heard"]) == 1 else "s"))
        if self.height() < 640 and self._layout == "wide":
            # A short screen: three lines, so the list keeps its room.
            bits = [bits[0] + " · " + bits[1]] + bits[2:4]
        self.detail.setText("<br>".join(bits))


def _html(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

