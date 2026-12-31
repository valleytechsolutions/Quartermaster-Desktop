"""The LoRa page's Messages tab: chat over Meshtastic and MeshCore the way their own apps do, from any radio plugged in.

Chats: every channel of each radio, the nodes you message directly, and the channels a LoRaPipe radio overheard (read
only: it never transmits), newest first, with what each last said and how many you have not read. On a wide side
panel the list and the chat sit side by side; on a narrow one the chat opens over the list with a way back.

You: how the mesh knows you on each radio. Meshtastic: your long name (39 bytes) and short name (4), the region (by
law, the frequencies you may use), the modem preset (every node you talk to must be on the same one) and transmit.
MeshCore: your name (31 bytes), an advert when you ask so that others can message you, and the regional preset.

Channels: each radio's channels, how private each is, its key to copy and share, and new ones: Meshtastic with the
default key, a new random AES-128 or AES-256 key or one you were given; MeshCore as a #hashtag channel (its key comes
from its name, as the MeshCore apps make them), a new random key or one you were given.

Nothing here opens a window of its own: whatever changes a radio asks once, in place, on the button you pressed.
"""

import time

from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QScrollArea, QStackedWidget,
                               QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from . import lora, lorapipe, meshdecode, theme
from .loratabs import ChatView
from .widgets import ConfirmButton, ElideLabel, button, card, label

CONV = Qt.ItemDataRole.UserRole
INFO = Qt.ItemDataRole.UserRole + 1
HEADER = Qt.ItemDataRole.UserRole + 2
SECTIONS = (("channel", "CHANNELS"), ("direct", "DIRECT"), ("heard", "OVERHEARD (LISTEN ONLY)"))
SINGLE_BELOW = 600            # narrower than this, the list and the chat take turns
MT_KEYS = (("default", "Default key (anyone on the preset can read it)"), ("random16", "New random key, AES-128"),
           ("random32", "New random key, AES-256"), ("paste", "A key you were given"))
MC_KEYS = (("hashtag", "#hashtag channel (its key comes from its name)"), ("random16", "New random key"),
           ("paste", "A key you were given"))


def _html(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _size(text):
    return len((text or "").strip().encode("utf-8"))


def _when(t, now):
    if not t:
        return ""
    if now - t < 60:
        return "now"
    same_day = time.localtime(t)[:3] == time.localtime(now)[:3]
    return time.strftime("%H:%M" if same_day else "%d %b", time.localtime(t))


def _network_color(network):
    return theme.MESHTASTIC if network == lora.MESHTASTIC else theme.MESHCORE


class ConvDelegate(QStyledItemDelegate):
    """One conversation: the network's dot, its name and when it last spoke, then who said what last and how many
    you have not read. Section headings between."""

    ROW, HEAD = 48, 24

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), self.HEAD if index.data(HEADER) else self.ROW)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect
        head = index.data(HEADER)
        if head:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(7.5, QFont.Weight.Bold))
            p.drawText(r.adjusted(6, 0, -6, -3), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, head)
            p.restore()
            return
        c = index.data(INFO) or {}
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.ACCENT_TINT if selected else theme.RAISED))
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 7, 7)
        live = c.get("live", True)
        dot = QColor(_network_color(c.get("network")))
        if not live:
            dot.setAlpha(110)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot)
        p.drawEllipse(r.left() + 10, r.top() + 12, 8, 8)
        now = time.time()
        when = _when(c.get("last"), now)
        title_font = theme.ui_font(9.5, QFont.Weight.DemiBold if c.get("unread") else QFont.Weight.Medium)
        small = theme.ui_font(8)
        fs = QFontMetrics(small)
        p.setFont(small)
        p.setPen(QColor(theme.GOLD if c.get("unread") else theme.FAINT))
        when_w = fs.horizontalAdvance(when) + 2 if when else 0
        p.drawText(QRect(r.right() - 8 - when_w, r.top() + 6, when_w, 18),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, when)
        p.setFont(title_font)
        p.setPen(QColor(theme.GOLD if selected else (theme.TEXT if live else theme.MUTED)))
        left = r.left() + 26
        width = r.right() - 12 - when_w - left
        title = QFontMetrics(title_font).elidedText(c.get("label", ""), Qt.TextElideMode.ElideRight, max(20, width))
        p.drawText(QRect(left, r.top() + 5, width, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   title)
        badge_w = 0
        unread = c.get("unread") or 0
        if unread:
            text = str(min(unread, 99))
            badge_w = max(18, fs.horizontalAdvance(text) + 10)
            box = QRect(r.right() - 8 - badge_w, r.top() + 26, badge_w, 16)
            p.setBrush(QColor(theme.GOLD))
            p.drawRoundedRect(box, 8, 8)
            p.setPen(QColor(theme.ON_ACCENT))
            p.setFont(theme.ui_font(7.5, QFont.Weight.Bold))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        preview = c.get("preview")
        if preview:
            who, text, _ = preview
            line = "%s: %s" % (who, text) if who else text
        else:
            line = c.get("radio", "") if c.get("kind") != "direct" else "No messages yet"
            if c.get("kind") == "channel":
                line = "No messages yet · %s" % c.get("radio", "")
        p.setFont(small)
        p.setPen(QColor(theme.MUTED))
        width = r.right() - 12 - (badge_w + 6 if badge_w else 0) - left
        p.drawText(QRect(left, r.top() + 25, width, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fs.elidedText(line, Qt.TextElideMode.ElideRight, max(20, width)))
        p.restore()


class MessagesTab(QWidget):
    """Chats, You and Channels."""

    opened = Signal()

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(6)
        seg = QHBoxLayout()
        seg.setSpacing(4)
        self.group = QButtonGroup(self)
        self.b_chats = button("Chats", "filter", lambda: self.show_page(0), checkable=True)
        self.b_you = button("You", "filter", lambda: self.show_page(1), checkable=True)
        self.b_channels = button("Channels", "filter", lambda: self.show_page(2), checkable=True)
        self.b_chats.setToolTip("Your conversations")
        self.b_you.setToolTip("Your name, short name, region and preset on each radio")
        self.b_channels.setToolTip("Your radios' channels: add one, share its key, remove it")
        for i, b in enumerate((self.b_chats, self.b_you, self.b_channels)):
            self.group.addButton(b, i)
            seg.addWidget(b)
        self.b_chats.setChecked(True)
        seg.addStretch(1)
        lay.addLayout(seg)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        # Chats: the list, and the chat
        chats = QWidget()
        cl = QHBoxLayout(chats)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)
        self.list_pane = QWidget()
        ll = QVBoxLayout(self.list_pane)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a chat")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda _: self._refresh_chats(force=True))
        ll.addWidget(self.find)
        self.convs = QListWidget()
        self.convs.setItemDelegate(ConvDelegate(self.convs))
        self.convs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.convs.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.convs.setMouseTracking(True)
        self.convs.setFrameShape(QListWidget.Shape.NoFrame)
        self.convs.setStyleSheet("QListWidget { background: transparent; border: none; }"
                                 "QListWidget::item { border: none; }")
        self.convs.itemClicked.connect(self._item_clicked)
        self.convs.itemActivated.connect(self._item_clicked)
        ll.addWidget(self.convs, 1)
        self.list_note = label("To message a node, pick it on the map or the Nodes tab and press Message.", "muted",
                               8.5, wrap=True)
        ll.addWidget(self.list_note)
        cl.addWidget(self.list_pane)

        self.chat_pane = QWidget()
        pl = QVBoxLayout(self.chat_pane)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.b_back = button("‹ Chats", None, self.back)
        self.b_back.setToolTip("Back to every conversation")
        head.addWidget(self.b_back)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.title = ElideLabel("")
        self.title.setFont(theme.ui_font(10.5, QFont.Weight.Bold))
        self.subtitle = ElideLabel("")
        self.subtitle.setObjectName("muted")
        self.subtitle.setFont(theme.ui_font(8.5))
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.b_forget = ConfirmButton("Delete", "Delete chat?", self.forget, "ghostDanger")
        self.b_forget.setToolTip("Delete this conversation from this computer")
        head.addWidget(self.b_forget)
        pl.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.chat = ChatView()
        self.chat.menu_wanted.connect(self._menu)
        self.scroll.setWidget(self.chat)
        pl.addWidget(self.scroll, 1)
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
        # clicked(bool) is not the optional text argument used when resending a message.
        self.b_send = button("Send", "primary", lambda: self.send())
        row.addWidget(self.b_send)
        pl.addLayout(row)
        self.note = label("", "muted", 8.5, wrap=True)
        pl.addWidget(self.note)
        cl.addWidget(self.chat_pane, 1)
        self.stack.addWidget(chats)

        self.you = YouPanel(ctl)
        self.stack.addWidget(self.you)
        self.channels = ChannelsPanel(ctl, self._channel_opened)
        self.stack.addWidget(self.channels)

        self.conv = None
        self._info = {}
        self._error = ""
        self._sig = None
        self._list_sig = None
        self._single = None
        self._showing = "list"        # in the narrow layout: the list or the chat
        self._arrange()

    # Layout
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self):
        single = self.width() < SINGLE_BELOW
        if single != self._single:
            self._single = single
            self.list_pane.setMaximumWidth(16777215 if single else max(220, min(300, int(self.width() * 0.38))))
        if not single:
            self.list_pane.setMaximumWidth(max(220, min(300, int(self.width() * 0.38))))
            if self.conv is None:
                first = self._first_conv()
                if first is not None:
                    self.conv = first
                    self._sig = None
        self.list_pane.setVisible(not single or self._showing == "list")
        self.chat_pane.setVisible(not single or self._showing == "chat")
        self.b_back.setVisible(single)

    def show_page(self, index):
        self.stack.setCurrentIndex(index)
        self.group.button(index).setChecked(True)
        self.refresh()

    def chat_open(self):
        """Whether a conversation is on the screen now, so that it counts as read."""
        return self.isVisible() and self.stack.currentIndex() == 0 and self.chat_pane.isVisible() and \
            self.conv is not None

    # The conversation
    def current(self):
        return self.conv

    def choose(self, conv):
        """Show one conversation (from a node's Message link, or a channel just added)."""
        self.conv = conv
        self._showing = "chat"
        self._error = ""
        self._sig = self._list_sig = None
        self.stack.setCurrentIndex(0)
        self.b_chats.setChecked(True)
        self._arrange()
        self.refresh()

    def back(self):
        self._showing = "list"
        self._arrange()
        self._list_sig = None
        self.refresh()

    def _item_clicked(self, item):
        conv = item.data(CONV)
        if conv:
            self.choose(conv)
            self.entry.setFocus()

    def _channel_opened(self, conv):
        if conv:
            self.choose(conv)

    def _first_conv(self):
        hub = self.ctl.lora
        if hub is None:
            return None
        convs = hub.conversations()
        return convs[0]["id"] if convs else None

    def forget(self):
        hub = self.ctl.lora
        if hub is None or self.conv is None or self._info.get("kind") == "channel":
            return
        hub.forget_conversation(self.conv)
        self.conv = None
        self._showing = "list"
        self._sig = self._list_sig = None
        self._arrange()
        self.refresh()

    # Filling
    def refresh(self):
        hub = self.ctl.lora
        if hub is None:
            return
        page = self.stack.currentIndex()
        if page == 0:
            self._refresh_chats()
        elif page == 1:
            self.you.refresh()
        else:
            self.channels.refresh()
        unread = hub.unread_count() if page != 0 else 0
        self.b_chats.setText("Chats  ● %d" % unread if unread else "Chats")

    def _refresh_chats(self, force=False):
        hub = self.ctl.lora
        if hub is None:
            return
        convs = hub.conversations()
        ids = [c["id"] for c in convs]
        if self.conv is not None and self.conv not in ids:
            self.conv = None
            self._showing = "list"
        if self.conv is None and not self._single and convs:
            self.conv = convs[0]["id"]
        self._arrange()
        self._info = next((c for c in convs if c["id"] == self.conv), {})
        reading = self.chat_open()
        if reading:
            hub.mark_read(self.conv)
            for c in convs:
                if c["id"] == self.conv:
                    c["unread"] = 0
        words = self.find.text().strip().lower()
        shown = [c for c in convs if not words or words in (c["label"] + " " + c["radio"] + " " +
                                                           " ".join((c.get("preview") or ("", "", 0))[:2])).lower()]
        sig = (tuple((c["id"], c["label"], c["live"], c["unread"], c["preview"], c["radio"]) for c in shown),
               self.conv, words)
        if force or sig != self._list_sig:
            self._list_sig = sig
            self._fill_list(shown)
        if not convs:
            self.list_note.setText("Plug in a Meshtastic or MeshCore radio to message over LoRa. Its channels show "
                                   "here." if not hub.identities() else "Your radio has no channels yet: add one "
                                   "under Channels.")
        elif words and not shown:
            self.list_note.setText("No chat matches “%s”." % self.find.text().strip())
        else:
            self.list_note.setText("To message a node, pick it on the map or the Nodes tab and press Message.")
        self._fill_chat(hub)

    def _fill_list(self, convs):
        self.convs.blockSignals(True)
        self.convs.clear()
        for kind, heading in SECTIONS:
            group = [c for c in convs if c["kind"] == kind]
            if not group:
                continue
            head = QListWidgetItem()
            head.setData(HEADER, heading)
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            self.convs.addItem(head)
            for c in group:
                item = QListWidgetItem(c["label"])
                item.setData(CONV, c["id"])
                item.setData(INFO, c)
                item.setToolTip("%s · %s%s" % (c["label"], c["radio"], "" if c["can_send"] else "\n" + c["why"]))
                self.convs.addItem(item)
                if c["id"] == self.conv:
                    item.setSelected(True)
                    self.convs.setCurrentItem(item)
        self.convs.blockSignals(False)

    def _fill_chat(self, hub):
        info = self._info
        if not info:
            self.title.setText("No chat open")
            self.title.setStyleSheet("")
            self.subtitle.setText("")
            self.b_forget.setVisible(False)
        else:
            self.title.setText(info["label"])
            self.title.setStyleSheet("color: %s;" % _network_color(info["network"]))
            network = lora.NETWORK_NAMES.get(info["network"], "")
            if info["kind"] == "heard":
                where = "%s · overheard by %s" % (network, info["radio"])
            else:
                where = "%s · from your %s" % (network, info["radio"])
            if info.get("real") and info["kind"] == "channel":
                privacy = hub.channel_security(info["real"], info["index"])
                if privacy:
                    where += " · " + privacy.split(" (")[0]
            self.subtitle.setText(where)
            self.b_forget.setVisible(info["kind"] != "channel")
        messages = hub.thread(self.conv) if self.conv else []
        st = hub.status()
        thread_sig = (self.conv, tuple((m["id"], m["status"], m["detail"]) for m in messages))
        if thread_sig != self._sig:
            bar = self.scroll.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 8
            self._sig = thread_sig
            if not st["radios"] and not messages:
                empty = "Plug in a Meshtastic or MeshCore radio to message over LoRa."
            elif not info:
                empty = "Pick a chat."
            elif info.get("kind") == "direct":
                empty = "No messages with %s yet." % info.get("label", "this node")[2:]
            elif info.get("kind") == "heard":
                empty = "Nothing overheard on %s yet." % info.get("label", "this channel")
            else:
                empty = "No messages on %s yet. Say hello." % info.get("label", "this channel")
            self.chat.set_messages(messages, empty, info.get("network", "meshtastic"))
            if at_end or (messages and messages[-1]["dir"] == "out"):
                QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))
        self._count()

    def _room(self):
        return self._info.get("room") or lora.MT_TEXT_BYTES

    def _count(self):
        size, room = _size(self.entry.text()), self._room()
        self.counter.setText("%d/%d" % (size, room))
        self.counter.setStyleSheet("color: %s;" % (theme.RED if size > room else
                                                   theme.AMBER if size > room * 0.9 else theme.MUTED))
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
            if size > room:
                words = "Too long: %d of %d bytes. LoRa packets are small; split it in two." % (size, room)
            elif ok:
                words = "Goes out over the air from your %s. Messages stay on this computer, never in a log or an " \
                        "upload." % self._info.get("radio", "radio")
            else:
                words = why or ""
            self.note.setText(words)
            self.note.setStyleSheet("color: %s;" % theme.RED if size > room else "")
        else:
            self.note.setText("")

    def send(self, text=None):
        hub = self.ctl.lora
        text = self.entry.text() if text is None else text
        if hub is None or not text.strip() or self.conv is None:
            return False
        ok, why = hub.send(self.conv, text)
        if ok and text == self.entry.text():
            self.entry.clear()
        self._error = "" if ok else why
        self._sig = None
        self.refresh()
        return ok

    # A message's menu: copy it, send it again, message who wrote it
    def _menu(self, message, where):
        menu = QMenu(self)
        menu.addAction("Copy text", lambda: QGuiApplication.clipboard().setText(message["text"]))
        if message["dir"] == "out" and message["status"] in ("failed", "unconfirmed"):
            menu.addAction("Send again", lambda: self.send(message["text"]))
        if message["dir"] == "in" and message.get("from") and self._info.get("kind") in ("channel", "heard"):
            name = message.get("name") or message["from"][:8]
            menu.addAction("Message %s directly" % name, lambda: self._direct(message["from"]))
        if message["dir"] == "in" and message.get("from"):
            ident = message["from"]
            menu.addAction("Copy node id", lambda: QGuiApplication.clipboard().setText(
                "!" + ident if self._info.get("network") == lora.MESHTASTIC else ident))
        menu.popup(where)
        self._open_menu = menu
        return menu

    def _direct(self, node_id):
        hub = self.ctl.lora
        if hub is None:
            return
        conv, why = hub.open_direct(self._info.get("network", lora.MESHTASTIC), node_id)
        if conv is None:
            self._error = why
            self._count()
            return
        self.choose(conv)


def _form():
    form = QFormLayout()
    form.setContentsMargins(0, 0, 0, 0)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setHorizontalSpacing(8)
    form.setVerticalSpacing(6)
    return form


def _combo(items=()):
    combo = QComboBox()
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(8)
    for text, data in items:
        combo.addItem(text, data)
    return combo


class _Scroller(QWidget):
    """A page that scrolls up and down only, with a card for each radio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(self.scroll)
        self.body = QWidget()
        self.scroll.setWidget(self.body)
        self.lay = QVBoxLayout(self.body)
        self.lay.setContentsMargins(2, 2, 6, 4)
        self.lay.setSpacing(10)
        self.empty = label("", "muted", 9, wrap=True)
        self.empty.setTextFormat(Qt.TextFormat.RichText)
        self.lay.addWidget(self.empty)
        self.cards = {}
        self._reals = None
        self.lay.addStretch(1)

    def _rebuild(self, idents, build):
        reals = tuple((i["real"], i["kind"]) for i in idents)
        if reals == self._reals:
            return False
        self._reals = reals
        for c in self.cards.values():
            c["frame"].setParent(None)
            c["frame"].deleteLater()
        self.cards = {}
        for i, ident in enumerate(idents):
            self.cards[ident["real"]] = build(ident)
            self.lay.insertWidget(1 + i, self.cards[ident["real"]]["frame"])
        return True

    @staticmethod
    def _head(layout, ident):
        row = QHBoxLayout()
        row.setSpacing(8)
        net = label(lora.NETWORK_NAMES[ident["kind"]].upper(), None, 8.5, QFont.Weight.Bold)
        net.setStyleSheet("color: %s;" % _network_color(ident["kind"]))
        row.addWidget(net)
        what = label(ident["label"], "muted", 8.5)
        what.setMinimumWidth(10)
        row.addWidget(what, 1)
        layout.addLayout(row)

    @staticmethod
    def _say(note, words, bad=False):
        note.setText(words)
        note.setStyleSheet("color: %s;" % theme.RED if bad else "")


class YouPanel(_Scroller):
    """How the mesh knows you on each radio, and the settings everyone you talk to must share."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.empty.setText("<b>No radio to message from.</b><br>Plug in a Meshtastic node, a MeshCore companion "
                           "radio or a USB stick meshtasticd runs. Here you then set the name the mesh knows you "
                           "by, your region and your preset.")

    def refresh(self):
        hub = self.ctl.lora
        idents = hub.identities() if hub is not None else []
        self.empty.setVisible(not idents)
        self._rebuild(idents, self._build)
        for ident in idents:
            c = self.cards.get(ident["real"])
            if c is not None:
                self._load(c, ident)

    def _build(self, ident):
        frame, lay = card(margins=(10, 8, 10, 10), spacing=6)
        self._head(lay, ident)
        c = {"frame": frame, "real": ident["real"], "kind": ident["kind"], "loaded": None, "dirty": set()}
        c["who"] = label("", None, 9, wrap=True)
        c["who"].setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(c["who"])
        form = _form()
        c["long"] = QLineEdit()
        c["long"].textEdited.connect(lambda _=0, c=c: self._edited(c, "long"))
        if ident["kind"] == lora.MESHTASTIC:
            c["long"].setPlaceholderText("Your name on the mesh")
            c["long"].setToolTip("What every Meshtastic app shows for you, up to %d bytes" % lora.MT_LONG_NAME_BYTES)
            c["short"] = QLineEdit()
            c["short"].setPlaceholderText("4 letters")
            c["short"].setMaxLength(4)
            c["short"].setToolTip("Up to 4 letters (or an emoji): what maps and node screens show")
            c["short"].textEdited.connect(lambda _=0, c=c: self._edited(c, "short"))
            form.addRow("Name", c["long"])
            form.addRow("Short", c["short"])
        else:
            c["long"].setPlaceholderText("Your name on MeshCore")
            c["long"].setToolTip("What MeshCore apps show for you and put before your channel messages, up to %d "
                                 "bytes" % lora.MC_NAME_BYTES)
            form.addRow("Name", c["long"])
        lay.addLayout(form)
        # The note takes the full width above the buttons, so that two buttons still fit a narrow side panel.
        c["name_note"] = label("", "muted", 8.5, wrap=True)
        lay.addWidget(c["name_note"])
        row = QHBoxLayout()
        row.addStretch(1)
        if ident["kind"] == lora.MESHCORE:
            c["b_announce"] = button("Announce me", None, lambda _=0, c=c: self.announce(c))
            c["b_announce"].setToolTip("Send your advert now (over the air), so that nodes in reach learn your name "
                                       "and key and can message you")
            row.addWidget(c["b_announce"])
        c["b_name"] = button("Save name", "primary", lambda _=0, c=c: self.save_name(c))
        row.addWidget(c["b_name"])
        lay.addLayout(row)

        lay.addWidget(label("REGION AND PRESET", "section", 8, QFont.Weight.Bold))
        form = _form()
        if ident["kind"] == lora.MESHTASTIC:
            c["region"] = _combo((name if code else "Unset (cannot send)", code) for code, name in
                                 sorted(lora.REGIONS.items(), key=lambda kv: (kv[0] != 0, kv[1])))
            c["region"].setToolTip("Where you are: it sets the frequencies the radio may use by law")
            c["preset"] = _combo((name, code) for code, name, _ in lora.PRESET_CHOICES)
            for i, (_, _, about) in enumerate(lora.PRESET_CHOICES):
                c["preset"].setItemData(i, about, Qt.ItemDataRole.ToolTipRole)
            c["transmit"] = QCheckBox("Transmit")
            c["transmit"].setToolTip("On to send messages. Off keeps the radio silent: it only listens.")
            for w, key in ((c["region"], "region"), (c["preset"], "preset")):
                w.activated.connect(lambda _=0, c=c, key=key: self._edited(c, key))
            c["transmit"].clicked.connect(lambda _=0, c=c: self._edited(c, "transmit"))
            form.addRow("Region", c["region"])
            form.addRow("Preset", c["preset"])
            form.addRow("", c["transmit"])
        else:
            c["preset"] = _combo()
            c["preset"].addItem("Custom (as the radio is set)", None)
            for region, name, mhz, khz, sf, cr, _ in lorapipe.MESHCORE:
                words = "%s %s · %.3f MHz · %g kHz · SF%d · CR4/%d" % (
                    lorapipe.REGIONS[region].label.split(" ")[0], name.replace("_", " ").title(), mhz, khz, sf, cr)
                c["preset"].addItem(words, (mhz, khz, sf, cr))
            c["preset"].setToolTip("The MeshCore apps' regional presets. Every radio in a MeshCore mesh must use the "
                                   "same values: ask the people near you which they use.")
            c["preset"].activated.connect(lambda _=0, c=c: self._edited(c, "preset"))
            form.addRow("Preset", c["preset"])
        lay.addLayout(form)
        row = QHBoxLayout()
        c["radio_note"] = label("", "muted", 8.5, wrap=True)
        row.addWidget(c["radio_note"], 1)
        c["b_radio"] = ConfirmButton("Apply", "Apply: the radio may restart", lambda c=c: self.apply(c), "primary")
        row.addWidget(c["b_radio"], 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(row)
        return c

    def _edited(self, c, key):
        c["dirty"].add(key)
        self._check(c)

    def _check(self, c):
        """Byte counts and what is still to apply."""
        hub = self.ctl.lora
        ident = next((i for i in hub.identities() if i["real"] == c["real"]), None) if hub is not None else None
        if ident is None:
            return
        size, room = _size(c["long"].text()), ident["max_name"]
        short = _size(c["short"].text()) if "short" in c else 1
        bad = size > room or not size or not 0 < short <= lora.MT_SHORT_NAME_BYTES
        c["b_name"].setEnabled(ident["ready"] and not bad and bool({"long", "short"} & c["dirty"]))
        if size > room:
            self._say(c["name_note"], "Too long: %d of %d bytes." % (size, room), True)
        elif {"long", "short"} & c["dirty"]:
            self._say(c["name_note"], "%d of %d bytes. Not saved yet." % (size, room))

    def _load(self, c, ident):
        sig = (ident["name"], ident["short"], ident["region_code"], ident["preset_code"], ident["transmit"],
               ident["settings"], ident["ready"], ident["notice"])
        if sig == c["loaded"]:
            return
        c["loaded"] = sig
        if ident["kind"] == lora.MESHTASTIC:
            who = "You are <b>%s</b> <span style='color:%s'>(%s)</span> · !%s" % (
                _html(ident["name"] or "unnamed"), theme.MUTED, _html(ident["short"] or "—"), _html(ident["own"]))
        else:
            who = "You are <b>%s</b> · key %s…" % (_html(ident["name"] or "unnamed"), _html(ident["own"][:12]))
        if not ident["ready"]:
            who = "<span style='color:%s'>Reading the radio's settings…</span>" % theme.MUTED
        c["who"].setText(who)
        if "long" not in c["dirty"]:
            c["long"].setText(ident["name"])
        if "short" in c and "short" not in c["dirty"]:
            c["short"].setText(ident["short"])
        if ident["kind"] == lora.MESHTASTIC:
            if "region" not in c["dirty"]:
                c["region"].setCurrentIndex(max(0, c["region"].findData(ident["region_code"] or 0)))
            if "preset" not in c["dirty"]:
                index = c["preset"].findData(ident["preset_code"]) if ident["preset_code"] is not None else -1
                c["preset"].setCurrentIndex(max(0, index))
            if "transmit" not in c["dirty"]:
                c["transmit"].setChecked(bool(ident["transmit"]))
            if not ident["region_code"]:
                self._say(c["radio_note"], "Set your region to send: until then the radio may not transmit.", True)
            elif not ident["transmit"]:
                self._say(c["radio_note"], "Transmit is off: the radio only listens.")
            else:
                self._say(c["radio_note"], ident["notice"] or "Everyone you talk to must be on the same preset.")
        else:
            if "preset" not in c["dirty"]:
                radio = self.ctl.lora.radio(c["real"])
                values = getattr(radio, "radio", None) or {}
                index = 0
                for i in range(1, c["preset"].count()):
                    mhz, khz, sf, cr = c["preset"].itemData(i)
                    if values and abs(values.get("freq", 0) - mhz) < 0.002 and abs(values.get("bw", 0) - khz) < 0.1 \
                            and values.get("sf") == sf and values.get("cr") == cr:
                        index = i
                        break
                c["preset"].setCurrentIndex(index)
            self._say(c["radio_note"], ident["notice"] or "On %s. Every radio in a MeshCore mesh must use the same "
                      "values." % (ident["settings"] or "its own settings"))
        for w in [c["long"], c.get("short"), c.get("region"), c["preset"], c.get("transmit"), c["b_radio"],
                  c.get("b_announce")]:
            if w is not None:
                w.setEnabled(ident["ready"])
        self._check(c)

    def save_name(self, c):
        hub = self.ctl.lora
        if hub is None:
            return False
        ok, why = hub.set_identity(c["real"], c["long"].text(), c["short"].text() if "short" in c else "")
        if ok:
            c["dirty"] -= {"long", "short"}
            c["loaded"] = None
            self._say(c["name_note"], "Saved on the radio. %s" % (
                "The mesh learns it when the radio next announces itself." if c["kind"] == lora.MESHTASTIC else
                "An advert went out, so nodes in reach know you by it now."))
        else:
            self._say(c["name_note"], why, True)
        self._check(c)
        return ok

    def announce(self, c):
        hub = self.ctl.lora
        if hub is None:
            return False
        ok, why = hub.announce(c["real"])
        self._say(c["name_note"], "Advert sent: nodes in reach can message you now." if ok else why, not ok)
        return ok

    def apply(self, c):
        hub = self.ctl.lora
        radio = hub.radio(c["real"]) if hub is not None else None
        if radio is None:
            self._say(c["radio_note"], "That radio is not plugged in.", True)
            return False
        if c["kind"] == lora.MESHTASTIC:
            cfg = getattr(radio, "lora", None) or {}
            settings = {}
            if c["region"].currentData() != cfg.get("region_code"):
                settings["region"] = c["region"].currentData()
            if c["preset"].currentData() != cfg.get("preset_code"):
                settings["preset"] = c["preset"].currentData()
            if c["transmit"].isChecked() != bool(cfg.get("transmit")):
                settings["transmit"] = c["transmit"].isChecked()
        else:
            values = c["preset"].currentData()
            if values is None:
                self._say(c["radio_note"], "Pick a preset first, or set exact values on the Radio tab.")
                return False
            settings = dict(zip(("freq", "bw", "sf", "cr"), values))
        if not settings:
            self._say(c["radio_note"], "Nothing changed.")
            return False
        ok, why = hub.apply(c["real"], **settings)
        if ok:
            c["dirty"] -= {"region", "preset", "transmit"}
            c["loaded"] = None
        self._say(c["radio_note"], (radio.notice or "Sent to the radio.") if ok else why, not ok)
        return ok


class ChannelsPanel(_Scroller):
    """Each radio's channels: how private each is, its key to share, and new ones."""

    def __init__(self, ctl, on_open=None, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.on_open = on_open or (lambda conv: None)
        self._confirm = None          # (real, index, until): a Remove waiting for its second press
        self.empty.setText("<b>No radio plugged in.</b><br>Channels live on your radio. Plug in a Meshtastic or "
                           "MeshCore radio to add one, share its key or remove it.")

    def refresh(self):
        hub = self.ctl.lora
        idents = hub.identities() if hub is not None else []
        self.empty.setVisible(not idents)
        self._rebuild(idents, self._build)
        if self._confirm and time.monotonic() > self._confirm[2]:
            self._confirm = None
        for ident in idents:
            c = self.cards.get(ident["real"])
            if c is not None:
                self._fill(c, ident)

    def _build(self, ident):
        frame, lay = card(margins=(10, 8, 10, 10), spacing=6)
        self._head(lay, ident)
        c = {"frame": frame, "real": ident["real"], "kind": ident["kind"], "sig": None}
        c["list"] = label("", None, 9, wrap=True)
        c["list"].setTextFormat(Qt.TextFormat.RichText)
        c["list"].linkActivated.connect(lambda link, c=c: self._link(c, link))
        lay.addWidget(c["list"])
        lay.addWidget(label("ADD A CHANNEL", "section", 8, QFont.Weight.Bold))
        form = _form()
        c["name"] = QLineEdit()
        mt = ident["kind"] == lora.MESHTASTIC
        c["name"].setPlaceholderText("Name, as the others have it" if mt else "#name, or the channel's name")
        c["name"].setToolTip("Up to %d bytes. It must match the other radios' exactly, capitals too." % (
            lora.MT_CHANNEL_NAME_BYTES if mt else lora.MC_CHANNEL_NAME_BYTES))
        c["name"].textEdited.connect(lambda _=0, c=c: self._typed(c))
        c["how"] = _combo((words, code) for code, words in (MT_KEYS if mt else MC_KEYS))
        c["how"].currentIndexChanged.connect(lambda _=0, c=c: self._typed(c))
        c["key"] = QLineEdit()
        c["key"].setPlaceholderText("The key, base64 as the apps share it")
        c["key"].textEdited.connect(lambda _=0, c=c: self._typed(c))
        form.addRow("Name", c["name"])
        form.addRow("Key", c["how"])
        form.addRow("", c["key"])
        lay.addLayout(form)
        row = QHBoxLayout()
        c["note"] = label("", "muted", 8.5, wrap=True)
        c["note"].setTextFormat(Qt.TextFormat.RichText)
        c["note"].linkActivated.connect(lambda link, c=c: self._link(c, link))
        row.addWidget(c["note"], 1)
        c["b_add"] = button("Add channel", "primary", lambda _=0, c=c: self.add(c))
        row.addWidget(c["b_add"], 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(row)
        self._check(c)
        return c

    def _fill(self, c, ident):
        hub = self.ctl.lora
        confirm = self._confirm if self._confirm and self._confirm[0] == c["real"] else None
        sig = (tuple((ch["index"], ch["name"]) for ch in ident["channels"]), confirm and confirm[1], ident["ready"],
               ident["free"])
        if sig == c["sig"]:
            return
        c["sig"] = sig
        color = _network_color(ident["kind"])
        rows = []
        for ch in ident["channels"]:
            index = ch["index"]
            privacy = hub.channel_security(c["real"], index)
            first = index == 0
            line = "<span style='color:%s'>#%d</span> <b>%s</b>%s<br><span style='color:%s'>%s</span>" % (
                color, index, _html(ch["name"] or "(unnamed)"),
                " <span style='color:%s'>· primary</span>" % theme.MUTED if first else "", theme.MUTED,
                _html(privacy or "key not read yet"))
            links = ["<a href='open:%d' style='color:%s'>Chat</a>" % (index, theme.GOLD)]
            if hub.channel_key(c["real"], index):
                links.append("<a href='copy:%d' style='color:%s'>Copy key</a>" % (index, theme.GOLD))
            if not first:
                if confirm and confirm[1] == index:
                    links.append("<span style='color:%s'>Remove it from the radio?</span> <a href='yes:%d' "
                                 "style='color:%s'><b>Remove</b></a> <a href='no' style='color:%s'>Keep</a>" % (
                                     theme.RED, index, theme.RED, theme.GOLD))
                else:
                    links.append("<a href='remove:%d' style='color:%s'>Remove</a>" % (index, theme.MUTED))
            rows.append(line + "<br>" + " &nbsp;·&nbsp; ".join(links))
        c["list"].setText("<br><br>".join(rows) if rows else
                          "<span style='color:%s'>%s</span>" % (theme.MUTED, "Reading the radio's channels…"
                                                               if not ident["ready"] else "No channels."))
        c["free"] = ident["free"]
        c["ready"] = ident["ready"]
        self._check(c)

    def _typed(self, c):
        c["hint_shown"] = True        # what you type next replaces the last result with the hint
        self._check(c)

    def _check(self, c):
        mt = c["kind"] == lora.MESHTASTIC
        how = c["how"].currentData()
        c["key"].setVisible(how == "paste")
        name = c["name"].text().strip()
        if how == "hashtag" and name and not name.startswith("#"):
            name = "#" + name
        room = lora.MT_CHANNEL_NAME_BYTES if mt else lora.MC_CHANNEL_NAME_BYTES
        ok = bool(name) and _size(name) <= room and c.get("ready", False) and c.get("free") is not None
        if how == "paste":
            try:
                meshdecode.key_bytes(c["key"].text(), c["kind"])
            except ValueError:
                ok = False
        c["b_add"].setEnabled(ok)
        if c.get("free") is None and c.get("ready"):
            c["b_add"].setToolTip("Every channel slot of this radio is taken: remove one first")
        else:
            c["b_add"].setToolTip("Save the channel on the radio (slot %s)" % c.get("free"))
        if _size(name) > room:
            self._say(c["note"], "Too long: %d of %d bytes." % (_size(name), room), True)
        elif not c["note"].text() or c.get("hint_shown"):
            hint = {"default": "Anyone with the same preset can read a channel on the default key.",
                    "random16": "A new key is made on this computer. Share it only with the people on the channel.",
                    "random32": "A new key is made on this computer. Share it only with the people on the channel.",
                    "paste": "Paste the key exactly as it was shared (base64).",
                    "hashtag": "Anyone who knows the name can read a #hashtag channel: like #wardrive or #test."}
            self._say(c["note"], hint.get(how, ""))
            c["hint_shown"] = True

    def _key(self, c, name):
        how = c["how"].currentData()
        if how == "default":
            return b"\x01"
        if how == "random16":
            return meshdecode.new_key(16)
        if how == "random32":
            return meshdecode.new_key(32)
        if how == "hashtag":
            return meshdecode.hashtag_secret(name)
        return meshdecode.key_bytes(c["key"].text(), c["kind"])

    def add(self, c):
        hub = self.ctl.lora
        if hub is None:
            return False
        name = c["name"].text().strip()
        if c["how"].currentData() == "hashtag" and not name.startswith("#"):
            name = "#" + name
        try:
            key = self._key(c, name)
        except ValueError as exc:
            self._say(c["note"], str(exc), True)
            c["hint_shown"] = False
            return False
        slot = next((i["free"] for i in hub.identities() if i["real"] == c["real"]), None)
        if slot is None:
            self._say(c["note"], "Every channel slot of this radio is taken: remove one first.", True)
            return False
        ok, why = hub.set_radio_channel(c["real"], slot, name, key)
        c["hint_shown"] = False
        if not ok:
            self._say(c["note"], why, True)
            return False
        c["name"].clear()
        c["key"].clear()
        share = ""
        if c["how"].currentData() in ("random16", "random32"):
            share = " <a href='copy:%d' style='color:%s'>Copy its key</a> to share it." % (slot, theme.GOLD)
        self._say(c["note"], "Added %s in slot %d.%s" % (_html(name), slot, share))
        c["note"].setStyleSheet("color: %s;" % theme.GREEN)
        c["sig"] = None
        self.refresh()
        return True

    def _link(self, c, link):
        hub = self.ctl.lora
        if hub is None:
            return
        what, _, arg = link.partition(":")
        if what == "copy":
            key = hub.channel_key(c["real"], int(arg))
            if key:
                QGuiApplication.clipboard().setText(key)
                self._say(c["note"], "Key copied. Share it only with the people who should read this channel.")
                c["hint_shown"] = False
        elif what == "open":
            radio = hub.radio(c["real"])
            if radio is not None:
                self.on_open(hub.conv_id(radio, "channel", int(arg)))
        elif what == "remove":
            self._confirm = (c["real"], int(arg), time.monotonic() + 8.0)
            self.refresh()
        elif what == "yes":
            self._confirm = None
            ok, why = hub.remove_radio_channel(c["real"], int(arg))
            self._say(c["note"], "Removed from the radio." if ok else why, not ok)
            c["hint_shown"] = False
            c["sig"] = None
            self.refresh()
        elif what == "no":
            self._confirm = None
            c["sig"] = None
            self.refresh()
