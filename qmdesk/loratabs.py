"""The LoRa page's Messages and Radio tabs.

Messages: every channel of each radio plugged in, and the nodes you message directly, as a chat. What you send goes
over the air from your radio; each message says what became of it (sent, passed on by the mesh, delivered, or why
not). Radio: what each radio is and how it is set, its region, preset and transmit (Meshtastic) or its frequency,
bandwidth, spreading factor and coding rate (MeshCore), the USB-to-SPI sticks meshtasticd runs, and why each USB
serial port is or is not a radio.
"""

import time

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QMessageBox, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from . import lora, theme
from .widgets import button, card, label

STATUS_WORDS = {"sending": ("Sending…", "MUTED"), "sent": ("✓ Sent", "MUTED"),
                "relayed": ("✓ Passed on by the mesh", "MUTED"), "heard": ("✓✓ Heard by the mesh", "GREEN"),
                "delivered": ("✓✓ Delivered", "GREEN"), "unconfirmed": ("No reply yet", "AMBER"),
                "failed": ("✗ Not sent", "RED"), "received": ("", "MUTED")}
MESHCORE_BANDWIDTHS = (7.8, 10.4, 15.6, 20.8, 31.25, 41.7, 62.5, 125.0, 250.0, 500.0)


def _html(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _when(t, now):
    if t is None:
        return ""
    same_day = time.localtime(t)[:3] == time.localtime(now)[:3]
    return time.strftime("%H:%M" if same_day else "%d %b %H:%M", time.localtime(t))


class ChatView(QWidget):
    """Messages as bubbles: theirs on the left with who sent them, yours on the right with what became of them."""

    PAD, GAP, SIDE = 10, 8, 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self.messages = []
        self.empty = ""
        self.network = "meshtastic"
        self._rects = []
        self._height = 80
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())

    def set_messages(self, messages, empty="", network="meshtastic"):
        self.messages, self.empty, self.network = messages, empty, network
        self._relayout(self.width())
        self.update()

    def _fonts(self):
        return theme.ui_font(9.5), theme.ui_font(8, QFont.Weight.Bold), theme.ui_font(7.5)

    def _relayout(self, width):
        body, head, meta = self._fonts()
        from PySide6.QtGui import QFontMetrics
        fb, fh, fm = QFontMetrics(body), QFontMetrics(head), QFontMetrics(meta)
        room = max(120, int(width * 0.8) - 2 * self.PAD)
        y, rects = self.GAP, []
        for m in self.messages:
            text_rect = fb.boundingRect(0, 0, room, 10000, Qt.TextFlag.TextWordWrap, m["text"])
            head_h = fh.height() + 2 if m["dir"] == "in" else 0
            lines = self._meta(m)
            w = max(text_rect.width(), fm.horizontalAdvance(lines[0]),
                    fh.horizontalAdvance(m.get("name") or "") if m["dir"] == "in" else 0) + 2 * self.PAD
            w = min(max(w, 70), room + 2 * self.PAD)
            h = head_h + text_rect.height() + fm.height() + 2 * self.PAD - 2
            x = self.SIDE if m["dir"] == "in" else width - self.SIDE - w
            rects.append((QRectF(x, y, w, h), head_h, text_rect.height()))
            y += h + self.GAP
        self._rects = rects
        self._height = max(80, y + self.GAP)
        self.setMinimumHeight(self._height)
        self.updateGeometry()

    def _meta(self, m):
        now = time.time()
        bits = [_when(m["t"], now)]
        if m["dir"] == "in":
            if m.get("rssi") is not None:
                bits.append("%d dBm" % m["rssi"])
            if m.get("snr") is not None:
                bits.append("SNR %.1f" % m["snr"])
            if m.get("hops") is not None:
                bits.append("direct" if m["hops"] == 0 else "%d hop%s" % (m["hops"], "" if m["hops"] == 1 else "s"))
        else:
            words = STATUS_WORDS.get(m["status"], (m["status"], "MUTED"))[0]
            if m.get("detail") and m["status"] in ("failed", "unconfirmed", "relayed"):
                words += ": " + m["detail"] if m["status"] != "relayed" else ""
            if words:
                bits.append(words)
        return ["  ·  ".join(b for b in bits if b)]

    def sizeHint(self):
        return QSize(300, self._height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._relayout(event.size().width())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body, head, meta = self._fonts()
        if not self.messages:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(9.5))
            p.drawText(self.rect().adjusted(20, 10, -20, -10), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       self.empty)
            p.end()
            return
        color = theme.MESHTASTIC if self.network == "meshtastic" else theme.MESHCORE
        for m, (rect, head_h, text_h) in zip(self.messages, self._rects):
            mine = m["dir"] == "out"
            failed = m["status"] == "failed"
            fill = QColor(theme.ACCENT_TINT if mine else theme.RAISED)
            edge = QColor(theme.RED if failed else (theme.GOLD_DIM if mine else theme.LINE))
            p.setPen(QPen(edge, 1))
            p.setBrush(fill)
            p.drawRoundedRect(rect, 10, 10)
            x, y = rect.x() + self.PAD, rect.y() + self.PAD - 2
            inner = rect.width() - 2 * self.PAD
            if not mine:
                p.setFont(head)
                p.setPen(QColor(color))
                name = m.get("name") or ("!" + m["from"] if self.network == "meshtastic" and m.get("from")
                                         else (m.get("from") or "")[:8]) or "Unknown"
                p.drawText(QRectF(x, y, inner, head_h), Qt.AlignmentFlag.AlignLeft, name)
                y += head_h
            p.setFont(body)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x, y, inner, text_h), Qt.TextFlag.TextWordWrap, m["text"])
            y += text_h
            p.setFont(meta)
            tone = STATUS_WORDS.get(m["status"], ("", "MUTED"))[1] if mine else "MUTED"
            p.setPen(QColor(getattr(theme, tone)))
            p.drawText(QRectF(x, y + 1, inner, rect.bottom() - y), Qt.AlignmentFlag.AlignRight if mine
                       else Qt.AlignmentFlag.AlignLeft, self._meta(m)[0])
        p.end()


class MessagesTab(QWidget):
    """Pick a conversation, read it, write in it."""

    opened = Signal()

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.convs = QComboBox()
        self.convs.setToolTip("A channel of your radio, or a node you message directly. Pick a node on the Nodes "
                              "tab and press Message to start one.")
        self.convs.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.convs.setMinimumContentsLength(12)
        self.convs.currentIndexChanged.connect(lambda _: self._picked())
        top.addWidget(self.convs, 1)
        lay.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.chat = ChatView()
        self.scroll.setWidget(self.chat)
        lay.addWidget(self.scroll, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Write a message")
        self.entry.setClearButtonEnabled(True)
        self.entry.textChanged.connect(lambda _: self._count())
        self.entry.returnPressed.connect(self.send)
        row.addWidget(self.entry, 1)
        self.counter = label("0/200", "muted", 8.5)
        self.counter.setMinimumWidth(self.counter.fontMetrics().horizontalAdvance("000/000") + 4)
        self.counter.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.counter)
        self.b_send = button("Send", "primary", self.send)
        row.addWidget(self.b_send)
        lay.addLayout(row)
        self.note = label("", "muted", 8.5, wrap=True)
        lay.addWidget(self.note)
        self.conv = None
        self._sig = None
        self._list_sig = None
        self._info = {}
        self._error = ""

    # The conversation
    def current(self):
        return self.conv

    def choose(self, conv):
        """Show one conversation (from the Nodes tab's Message)."""
        self.conv = conv
        self._list_sig = None
        self.refresh()

    def _picked(self):
        conv = self.convs.currentData()
        if conv and conv != self.conv:
            self.conv = conv
            self._error = ""
            self._sig = None
            self.refresh()

    def refresh(self):
        hub = self.ctl.lora
        if hub is None:
            return
        convs = hub.conversations()
        if self.conv is None or all(c["id"] != self.conv for c in convs):
            self.conv = convs[0]["id"] if convs else None
        self._info = next((c for c in convs if c["id"] == self.conv), {})
        sig = tuple((c["id"], c["label"], c["radio"], c["unread"] if c["id"] != self.conv else 0) for c in convs)
        if sig != self._list_sig:
            self._list_sig = sig
            self.convs.blockSignals(True)
            self.convs.clear()
            for c in convs:
                text = "%s  ·  %s" % (c["label"], c["radio"])
                if c["unread"] and c["id"] != self.conv:
                    text += "  ● %d" % c["unread"]
                self.convs.addItem(text, c["id"])
                if not c["live"]:
                    self.convs.setItemData(self.convs.count() - 1, QColor(theme.FAINT),
                                           Qt.ItemDataRole.ForegroundRole)
            if self.conv is not None:
                self.convs.setCurrentIndex(max(0, self.convs.findData(self.conv)))
            self.convs.blockSignals(False)
        self.convs.setVisible(bool(convs))
        if self.conv is not None and self.isVisible():
            hub.mark_read(self.conv)
        messages = hub.thread(self.conv) if self.conv else []
        st = hub.status()
        thread_sig = (self.conv, tuple((m["id"], m["status"], m["detail"]) for m in messages))
        if thread_sig != self._sig:
            bar = self.scroll.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 8
            self._sig = thread_sig
            if not st["radios"] and not messages:
                empty = "Plug in a Meshtastic or MeshCore radio to message over LoRa."
            elif self._info.get("kind") == "direct":
                empty = "No messages with %s yet." % self._info.get("label", "this node")[2:]
            else:
                empty = "No messages on %s yet. Say hello." % self._info.get("label", "this channel")
            self.chat.set_messages(messages, empty, self._info.get("network", "meshtastic"))
            if at_end or messages and messages[-1]["dir"] == "out":
                QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))
        self._count()

    def _room(self):
        return self._info.get("room") or lora.MT_TEXT_BYTES

    def _count(self):
        size, room = len(self.entry.text().strip().encode("utf-8")), self._room()
        self.counter.setText("%d/%d" % (size, room))
        self.counter.setStyleSheet("color: %s;" % (theme.RED if size > room else theme.MUTED))
        ok = bool(self._info.get("can_send"))
        self.entry.setEnabled(bool(self._info) and ok)
        self.b_send.setEnabled(ok and 0 < size <= room)
        why = self._info.get("why") if self._info else "Pick a channel or a node to message."
        self.b_send.setToolTip(why or "Send it over the air from your radio (Enter)")
        label_ = self._info.get("label", "")
        self.entry.setPlaceholderText("Message %s" % label_ if ok and label_ else (why or "Write a message"))
        if self._error:
            self.note.setText(self._error)
            self.note.setStyleSheet("color: %s;" % theme.RED)
        elif self._info:
            where = "Goes out from your %s." % self._info.get("radio", "radio") if ok else (why or "")
            self.note.setText(where + " Your messages stay on this computer and are never uploaded.")
            self.note.setStyleSheet("")
        else:
            self.note.setText("")

    def send(self):
        hub = self.ctl.lora
        text = self.entry.text()
        if hub is None or not text.strip() or self.conv is None:
            return
        ok, why = hub.send(self.conv, text)
        if ok:
            self.entry.clear()
            self._error = ""
        else:
            self._error = why
        self._sig = None
        self.refresh()


class RadioTab(QWidget):
    """What each radio is, its settings, the sticks meshtasticd runs, and what each USB serial port is."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(self.scroll)
        body = QWidget()
        self.scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(2, 4, 6, 4)
        lay.setSpacing(10)

        self.radio_text = label("", None, 9.5, wrap=True)
        self.radio_text.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.radio_text)

        # Settings of one radio
        self.settings, sl = card(margins=(10, 8, 10, 10), spacing=6)
        head = QHBoxLayout()
        head.addWidget(label("RADIO SETTINGS", "section", 8.5, QFont.Weight.Bold))
        head.addStretch(1)
        self.which = QComboBox()
        self.which.setToolTip("Which radio to set")
        self.which.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.which.setMinimumContentsLength(10)
        self.which.currentIndexChanged.connect(lambda _: self._load(force=True))
        head.addWidget(self.which)
        sl.addLayout(head)
        self.mt_box = QWidget()
        mf = QFormLayout(self.mt_box)
        mf.setContentsMargins(0, 0, 0, 0)
        mf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.region = QComboBox()
        for code, name in sorted(lora.REGIONS.items(), key=lambda kv: (kv[0] != 0, kv[1])):
            self.region.addItem(name if code else "Unset (cannot send)", code)
        self.region.setToolTip("Where you are: it sets the frequencies the radio may use by law")
        for combo in (self.region,):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        mf.addRow("Region", self.region)
        self.preset = QComboBox()
        for code, name, about in lora.PRESET_CHOICES:
            self.preset.addItem(name, code)
            self.preset.setItemData(self.preset.count() - 1, about, Qt.ItemDataRole.ToolTipRole)
        self.preset.currentIndexChanged.connect(lambda _: self._about())
        self.preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset.setMinimumContentsLength(8)
        mf.addRow("Preset", self.preset)
        self.preset_about = label("", "muted", 8.5, wrap=True)
        mf.addRow("", self.preset_about)
        self.transmit = QCheckBox("Transmit")
        self.transmit.setToolTip("On to send messages. Off keeps the radio fully silent: it only listens.")
        mf.addRow("", self.transmit)
        sl.addWidget(self.mt_box)
        self.mc_box = QWidget()
        cf = QFormLayout(self.mc_box)
        cf.setContentsMargins(0, 0, 0, 0)
        self.freq = QDoubleSpinBox()
        self.freq.setRange(150.0, 2500.0)
        self.freq.setDecimals(3)
        self.freq.setSuffix(" MHz")
        cf.addRow("Frequency", self.freq)
        self.bw = QComboBox()
        for value in MESHCORE_BANDWIDTHS:
            self.bw.addItem("%g kHz" % value, value)
        cf.addRow("Bandwidth", self.bw)
        self.sf = QSpinBox()
        self.sf.setRange(5, 12)
        self.sf.setPrefix("SF")
        cf.addRow("Spreading", self.sf)
        self.cr = QSpinBox()
        self.cr.setRange(5, 8)
        self.cr.setPrefix("4/")
        cf.addRow("Coding rate", self.cr)
        sl.addWidget(self.mc_box)
        row = QHBoxLayout()
        self.notice = label("", "muted", 8.5, wrap=True)
        row.addWidget(self.notice, 1)
        self.b_apply = button("Apply", "primary", lambda: self.apply())
        row.addWidget(self.b_apply, 0, Qt.AlignmentFlag.AlignTop)
        sl.addLayout(row)
        lay.addWidget(self.settings)

        # Sticks meshtasticd runs
        self.sticks, kl = card(margins=(10, 8, 10, 10), spacing=6)
        kl.addWidget(label("USB LORA STICKS (MESHTASTICD)", "section", 8.5, QFont.Weight.Bold))
        self.stick_text = label("", None, 9, wrap=True)
        self.stick_text.setTextFormat(Qt.TextFormat.RichText)
        kl.addWidget(self.stick_text)
        srow = QHBoxLayout()
        srow.addStretch(1)
        self.b_setup = button("Set up meshtasticd", "primary", self.setup)
        srow.addWidget(self.b_setup)
        kl.addLayout(srow)
        lay.addWidget(self.sticks)

        # Ports, and other meshtasticd
        ports, pl = card(margins=(10, 8, 10, 10), spacing=6)
        pl.addWidget(label("USB SERIAL PORTS", "section", 8.5, QFont.Weight.Bold))
        self.port_text = label("", None, 9, wrap=True)
        self.port_text.setTextFormat(Qt.TextFormat.RichText)
        self.port_text.linkActivated.connect(self._ask)
        pl.addWidget(self.port_text)
        pl.addWidget(label("MESHTASTICD ON YOUR NETWORK", "section", 8.5, QFont.Weight.Bold))
        hrow = QHBoxLayout()
        self.host = QLineEdit()
        self.host.setPlaceholderText("host or host:port")
        self.host.setToolTip("Another computer running meshtasticd, such as a Pineapple Pager with its Mesh Mod "
                             "(172.16.52.1)")
        self.host.returnPressed.connect(self.add_host)
        hrow.addWidget(self.host, 1)
        hrow.addWidget(button("Add", None, self.add_host))
        pl.addLayout(hrow)
        self.host_text = label("", "muted", 8.5, wrap=True)
        self.host_text.setTextFormat(Qt.TextFormat.RichText)
        self.host_text.linkActivated.connect(self._forget_host)
        pl.addWidget(self.host_text)
        lay.addWidget(ports)
        lay.addStretch(1)
        self._loaded = None
        self._sig = None

    # Filling
    def refresh(self, st):
        self._fill_radios(st)
        radios = [r for r in st["radios"]]
        sig = tuple((r["real"], r["label"]) for r in radios)
        if sig != self._sig:
            self._sig = sig
            self.which.blockSignals(True)
            keep = self.which.currentData()
            self.which.clear()
            for r in radios:
                self.which.addItem("%s · %s" % (r["label"], r["port"]), r["real"])
            index = self.which.findData(keep)
            self.which.setCurrentIndex(index if index >= 0 else 0)
            self.which.blockSignals(False)
            self._loaded = None
        self.which.setVisible(len(radios) > 1)
        self.settings.setVisible(bool(radios))
        self._load()
        self._fill_sticks(st)
        self._fill_ports(st)

    def _fill_radios(self, st):
        if not st["radios"]:
            self.radio_text.setText(
                "<b>No LoRa radio yet.</b><br>Plug in a Meshtastic node (Heltec, LILYGO, RAK WisBlock, Station G2, "
                "SenseCAP, Elecrow ThinkNode and others) or a MeshCore companion radio over USB, and it is found by "
                "itself. A USB-to-SPI stick (Elecrow MeshStick, MeshToad, Glytch Mesh Mod) runs through meshtasticd: "
                "see below.<br><br>Quartermaster listens. It sends over the air only when you send a message, and "
                "changes a radio's settings only when you apply them here.")
            return
        parts = []
        for r in st["radios"]:
            color = theme.MESHTASTIC if r["kind"] == "meshtastic" else theme.MESHCORE
            lines = ["<b>%s</b> &nbsp;<span style='color:%s'>%s</span>" % (_html(r["label"]), color, r["network"])]
            facts = []
            if r["name"]:
                facts.append("Name: %s" % _html(r["name"]))
            facts.append(("meshtasticd at %s" if r["networked"] else "Port: %s") % _html(r["port"]))
            lines.append(" · ".join(facts))
            if r["settings"]:
                lines.append("On: %s" % _html(r["settings"]))
            more = []
            if r["firmware"]:
                more.append("firmware %s" % _html(r["firmware"]))
            more.append("%d packets heard" % r["packets"])
            if r["channels"]:
                more.append("channels: %s" % _html(", ".join(c["name"] for c in r["channels"])))
            lines.append(" · ".join(more))
            if r["transmit"] is False:
                lines.append("<span style='color:%s'>Transmit is off: the radio is fully silent. Turn it on "
                             "below to send messages.</span>" % theme.GREEN)
            elif r["kind"] == "meshtastic":
                lines.append("<span style='color:%s'>The radio may announce itself by its own settings. "
                             "Quartermaster sends only the messages you send.</span>" % theme.MUTED)
            else:
                lines.append("<span style='color:%s'>Quartermaster sends only the messages you send. The radio "
                             "adverts only if its own settings say so.</span>" % theme.MUTED)
            if r["state"] != "listening":
                lines.append("<span style='color:%s'>%s</span>" % (theme.AMBER, _html(r["error"] or r["state"])))
            parts.append("<br>".join(lines))
        if st["mqtt"]:
            parts.append("<span style='color:%s'>%d packets that came through the internet (MQTT) were left out."
                         "</span>" % (theme.MUTED, st["mqtt"]))
        self.radio_text.setText("<br><br>".join(parts))

    def _current(self):
        hub = self.ctl.lora
        real = self.which.currentData()
        return hub.radio(real) if hub is not None and real else None

    def _load(self, force=False):
        radio = self._current()
        if radio is None:
            return
        info = radio.info()
        key = (radio.real, info["settings"], info["transmit"], getattr(radio, "version", 0))
        self.notice.setText(info["notice"] or ("Changes go to the radio when you press Apply." if radio.kind ==
                                               "meshtastic" else "Changes go to the radio when you press Apply. "
                                               "Every radio in a MeshCore mesh must use the same values."))
        if key == self._loaded and not force:
            return
        self._loaded = key
        meshtastic = radio.kind == lora.MESHTASTIC
        self.mt_box.setVisible(meshtastic)
        self.mc_box.setVisible(not meshtastic)
        if meshtastic:
            cfg = getattr(radio, "lora", None)
            ready = cfg is not None
            self.b_apply.setEnabled(ready)
            if ready:
                self.region.setCurrentIndex(max(0, self.region.findData(cfg["region_code"])))
                index = self.preset.findData(cfg["preset_code"]) if cfg["preset_code"] is not None else -1
                if index < 0 and cfg["preset_code"] is not None:
                    self.preset.addItem(lora.PRESETS.get(cfg["preset_code"], "Preset"), cfg["preset_code"])
                    index = self.preset.count() - 1
                self.preset.setCurrentIndex(max(0, index))
                self.transmit.setChecked(bool(cfg["transmit"]))
            self._about(custom=ready and cfg["preset_code"] is None)
        else:
            values = getattr(radio, "radio", None)
            self.b_apply.setEnabled(values is not None)
            if values:
                self.freq.setValue(values["freq"])
                nearest = min(range(self.bw.count()), key=lambda i: abs(self.bw.itemData(i) - values["bw"]))
                self.bw.setCurrentIndex(nearest)
                self.sf.setValue(values["sf"])
                self.cr.setValue(values["cr"])

    def _about(self, custom=False):
        about = self.preset.currentData(Qt.ItemDataRole.ToolTipRole) or ""
        if custom:
            about = "The radio uses custom LoRa settings now. Picking a preset replaces them."
        self.preset_about.setText(about + " Every node you want to talk to must be on the same preset.")

    def apply(self, confirm=True):
        hub, radio = self.ctl.lora, self._current()
        if hub is None or radio is None:
            return False
        if radio.kind == lora.MESHTASTIC:
            cfg = radio.lora or {}
            settings = {}
            if self.region.currentData() != cfg.get("region_code"):
                settings["region"] = self.region.currentData()
            if self.preset.currentData() != cfg.get("preset_code"):
                settings["preset"] = self.preset.currentData()
            if self.transmit.isChecked() != bool(cfg.get("transmit")):
                settings["transmit"] = self.transmit.isChecked()
            if not settings:
                self.notice.setText("Nothing changed.")
                return False
            words = []
            if "region" in settings:
                words.append("region %s" % lora.REGIONS[settings["region"]])
            if "preset" in settings:
                words.append("preset %s" % lora.PRESETS[settings["preset"]])
            if "transmit" in settings:
                words.append("transmit %s" % ("on" if settings["transmit"] else "off"))
            question = ("Set the %s to %s?\n\nThe radio may restart, and it then talks only with nodes on the "
                        "same region and preset." % (radio.label, ", ".join(words)))
        else:
            settings = {"freq": self.freq.value(), "bw": self.bw.currentData(), "sf": self.sf.value(),
                        "cr": self.cr.value()}
            question = ("Set the %s to %.3f MHz, %g kHz, SF%d, CR4/%d?\n\nIt then talks only with radios on the "
                        "same values." % (radio.label, settings["freq"], settings["bw"], settings["sf"],
                                          settings["cr"]))
        if confirm:
            from . import popups
            answer = popups.ask(self, "Change radio settings", question)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        ok, why = hub.apply(radio.real, **settings)
        self.notice.setText(radio.notice if ok else why)
        self.notice.setStyleSheet("" if ok else "color: %s;" % theme.RED)
        self._loaded = None
        return ok

    def _fill_sticks(self, st):
        sticks = st["sticks"]
        daemon = st["daemon"]
        connected = any(r["networked"] and r["port"] == lora.DAEMON for r in st["radios"])
        self.sticks.setVisible(bool(sticks) or connected)
        if not sticks and not connected:
            return
        names = ", ".join(_html(s["label"]) for s in sticks) or "meshtasticd"
        if connected:
            words = ("<span style='color:%s'>● %s runs through meshtasticd, connected.</span>" % (theme.GREEN, names))
            need = False
        elif daemon.get("installed") is False:
            words = ("<b>%s</b> plugged in. It is a USB-to-SPI bridge with no firmware of its own, so it needs "
                     "meshtasticd, Meshtastic's Linux service, to run its radio. Set up installs it from "
                     "Meshtastic's own repository and starts it." % names)
            need = True
        elif daemon.get("running") is False:
            words = ("<b>%s</b> plugged in, and meshtasticd is installed but not running. Set up turns on the "
                     "stick's settings and starts it." % names)
            need = True
        else:
            words = ("<b>%s</b> plugged in. Waiting for meshtasticd to answer on port 4403. If it does not, Set "
                     "up checks its settings and restarts it." % names)
            why = st["host_errors"].get(lora.DAEMON)
            if why:
                words += "<br><span style='color:%s'>meshtasticd %s.</span>" % (theme.AMBER, _html(why))
            need = True
        unknown = [s for s in sticks if not s["known"]]
        if unknown and need:
            words += ("<br><span style='color:%s'>It names itself “%s”, not one meshtasticd knows by name, so it is "
                      "set up with the MeshToad settings, which suit most SX1262 sticks.</span>" % (
                          theme.MUTED, _html(unknown[0]["product"] or "nothing")))
        self.stick_text.setText(words)
        self.b_setup.setVisible(need and bool(sticks))

    def setup(self):
        hub = self.ctl.lora
        sticks = hub.status()["sticks"] if hub is not None else []
        stick = sticks[0] if sticks else {"label": "LoRa stick", "config": ""}
        config = stick["config"] or "lora-usb-meshtoad-e22.yaml"
        from .meshsetup import SetupDialog
        dialog = SetupDialog(self, config, stick["label"])
        from . import popups
        popups.run(dialog)
        if hub is not None:
            hub.retry_daemons()

    def _fill_ports(self, st):
        rows = []
        for r in st["ports"]:
            color = {"radio": theme.GREEN, "error": theme.RED, "none": theme.AMBER}.get(r["state"], theme.MUTED)
            what = _html(r["product"] or r["usb_id"] or "USB serial")
            line = "<b>%s</b> &nbsp;%s<br><span style='color:%s'>%s</span>" % (_html(r["port"]), what, color,
                                                                              _html(r["words"]))
            if r["state"] in ("other", "none", "error"):
                line += " &nbsp;<a href='ask:%s' style='color:%s'>Ask it now</a>" % (_html(r["real"]), theme.GOLD)
            rows.append(line)
        self.port_text.setText("<br>".join(rows) if rows else
                               "<span style='color:%s'>No USB serial ports.</span>" % theme.MUTED)
        hosts = []
        for name in st["hosts"]:
            connected = any(r["networked"] and r["port"] == name for r in st["radios"])
            state = "connected" if connected else st["host_errors"].get(name, "trying")
            hosts.append("%s · %s &nbsp;<a href='forget:%s' style='color:%s'>Remove</a>" % (
                _html(name), _html(state), _html(name), theme.GOLD))
        self.host_text.setText("<br>".join(hosts) if hosts else
                               "This computer's own meshtasticd (port 4403) is found by itself.")

    def _ask(self, link):
        hub = self.ctl.lora
        if hub is not None and link.startswith("ask:"):
            hub.ask_port(link[4:])

    def add_host(self):
        hub = self.ctl.lora
        if hub is None:
            return
        name = hub.add_host(self.host.text())
        if name is None:
            self.host_text.setText("<span style='color:%s'>That is not a host name or address.</span>" % theme.RED)
            return
        self.host.clear()
        self.ctl.prefs.set("lora_hosts", list(hub.hosts))

    def _forget_host(self, link):
        hub = self.ctl.lora
        if hub is not None and link.startswith("forget:"):
            hub.remove_host(link[7:])
            self.ctl.prefs.set("lora_hosts", list(hub.hosts))
