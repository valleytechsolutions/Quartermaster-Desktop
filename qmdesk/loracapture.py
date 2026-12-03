"""The LoRa page's Capture tab: raw LoRa capture the way Kismet's lorapipe source does it, with LORA Tunnel's views.

What is listened to: the region, then hop every Meshtastic and MeshCore channel of it (Kismet's list), only one
protocol's presets, or stay on one channel. Each channel's packets, decoded share and best signal build up in the
survey, so you can see which presets the people around you actually use. The activity graph is the last two minutes,
a bar a second, coloured by the strongest signal in it. Keys: the channel keys tried on every frame, besides the
public defaults and the channels of the radios plugged in. Exports: nodes.csv, packets.csv and a Google Earth KML;
every frame is in the drive's .lora.pcap already (LoRaTAP, for Wireshark).
"""

import os
import time

from PySide6.QtCore import QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QScrollArea, QSpinBox, QVBoxLayout,
                               QWidget)

from . import lorapipe, meshdecode, theme
from .widgets import button, card, label

KEY_KINDS = (("meshtastic", "Meshtastic channel"), ("meshcore", "MeshCore channel"), ("hashtag", "MeshCore #hashtag"))


def _html(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _ago(seconds):
    if seconds is None:
        return "—"
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%d s" % seconds
    if seconds < 3600:
        return "%d min" % (seconds // 60)
    return "%d h" % (seconds // 3600)


class Activity(QWidget):
    """The last two minutes of packets, a bar a second: height for how many, colour for the strongest signal, a
    pale top for the share that did not decode."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bars = []
        self.setMinimumHeight(54)

    def sizeHint(self):
        return QSize(240, 64)

    def set_bars(self, bars):
        if bars != self.bars:
            self.bars = bars
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        r = self.rect().adjusted(0, 2, 0, -12)
        p.setPen(QColor(theme.LINE))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        bars = self.bars or []
        top = max([b[1] for b in bars] + [3])
        if bars:
            step = r.width() / float(len(bars))
            for i, (rssi, count, decoded) in enumerate(bars):
                if not count:
                    continue
                h = max(2.0, r.height() * count / float(top))
                x = r.left() + i * step
                color = QColor(theme.rssi_color(rssi))
                p.fillRect(QRectF(x, r.bottom() - h, max(1.0, step - 1), h), color)
                if decoded < count:
                    faded = QColor(color)
                    faded.setAlpha(90)
                    lost = h * (count - decoded) / float(count)
                    p.fillRect(QRectF(x, r.bottom() - h, max(1.0, step - 1), lost), faded)
        p.setPen(QColor(theme.FAINT))
        p.setFont(theme.ui_font(7.5))
        p.drawText(QRectF(r.left(), r.bottom() + 1, r.width(), 11), Qt.AlignmentFlag.AlignLeft, "2 min ago")
        p.drawText(QRectF(r.left(), r.bottom() + 1, r.width(), 11), Qt.AlignmentFlag.AlignRight, "now")
        if not any(b[1] for b in bars):
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "No packets in the last two minutes")
        p.end()


class CaptureTab(QWidget):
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

        # Now
        self.now_card, nl = card(margins=(10, 8, 10, 10), spacing=6)
        head = QHBoxLayout()
        head.addWidget(label("LISTENING NOW", "section", 8.5, QFont.Weight.Bold))
        head.addStretch(1)
        self.b_back = button("◀", None, lambda: self._hop(-1))
        self.b_back.setToolTip("Hop to the channel before")
        self.b_next = button("▶", None, lambda: self._hop(1))
        self.b_next.setToolTip("Hop to the next channel now")
        head.addWidget(self.b_back)
        head.addWidget(self.b_next)
        nl.addLayout(head)
        self.now_text = label("", None, 9.5, wrap=True)
        self.now_text.setTextFormat(Qt.TextFormat.RichText)
        nl.addWidget(self.now_text)
        self.activity = Activity()
        nl.addWidget(self.activity)
        self.stats = label("", "muted", 8.5, wrap=True)
        nl.addWidget(self.stats)
        lay.addWidget(self.now_card)

        # How to listen
        plan, pl = card(margins=(10, 8, 10, 10), spacing=6)
        pl.addWidget(label("WHERE TO LISTEN", "section", 8.5, QFont.Weight.Bold))
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.region = QComboBox()
        self.region.addItem("Pick your region", "")
        for code, region in sorted(lorapipe.REGIONS.items(), key=lambda kv: kv[1].label):
            self.region.addItem("%s (%s)" % (region.label, code), code)
        self.region.setToolTip("Where you are: it sets the frequencies Meshtastic and MeshCore use there")
        self.mode = QComboBox()
        for code in lorapipe.MODES:
            self.mode.addItem(lorapipe.MODE_WORDS[code], code)
        self.mode.setToolTip("One radio hears one channel at a time. Hopping finds what is used around you; staying "
                             "on the busy one misses nothing on it.")
        self.channel = QComboBox()
        self.channel.setToolTip("The channel to stay on (Kismet's names)")
        self.dwell = QSpinBox()
        self.dwell.setRange(lorapipe.MIN_DWELL, lorapipe.MAX_DWELL)
        self.dwell.setSuffix(" s on each")
        self.dwell.setToolTip("How long to listen on each channel before hopping. Kismet uses 30 s: mesh traffic is "
                              "sparse and a channel change takes about 2 s.")
        for combo in (self.region, self.mode, self.channel):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        form.addRow("Region", self.region)
        form.addRow("Mode", self.mode)
        form.addRow("Channel", self.channel)
        form.addRow("Hop", self.dwell)
        pl.addLayout(form)
        custom = QHBoxLayout()
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("Or settings: 906.875-250-11-5-2b")
        self.custom.setToolTip("Kismet's raw form: MHz-kHz-SF-CR-sync word (hex), or meshcore-MHz-kHz-SF-CR")
        self.custom.returnPressed.connect(self._custom)
        custom.addWidget(self.custom, 1)
        custom.addWidget(button("Listen", None, self._custom))
        pl.addLayout(custom)
        self.plan_note = label("", "muted", 8.5, wrap=True)
        pl.addWidget(self.plan_note)
        for combo in (self.region, self.mode, self.channel):
            combo.currentIndexChanged.connect(lambda _=0: self._changed())
        self.dwell.valueChanged.connect(lambda _=0: self._changed())
        lay.addWidget(plan)

        # The survey
        survey, sl = card(margins=(10, 8, 10, 10), spacing=6)
        sl.addWidget(label("CHANNELS HEARD", "section", 8.5, QFont.Weight.Bold))
        self.survey = label("", None, 9, wrap=True)
        self.survey.setTextFormat(Qt.TextFormat.RichText)
        sl.addWidget(self.survey)
        lay.addWidget(survey)

        # Keys
        keys, kl = card(margins=(10, 8, 10, 10), spacing=6)
        kl.addWidget(label("CHANNEL KEYS", "section", 8.5, QFont.Weight.Bold))
        kl.addWidget(label("Frames on these channels are decoded too, besides each preset's public default channel, "
                           "MeshCore's Public channel and the channels of every radio plugged in. Keys stay on this "
                           "computer and are never written to a log.", "muted", 8.5, wrap=True))
        self.key_list = label("", None, 9, wrap=True)
        self.key_list.setTextFormat(Qt.TextFormat.RichText)
        self.key_list.linkActivated.connect(self._forget_key)
        kl.addWidget(self.key_list)
        add = QFormLayout()
        add.setContentsMargins(0, 0, 0, 0)
        add.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.key_kind = QComboBox()
        for code, words in KEY_KINDS:
            self.key_kind.addItem(words, code)
        self.key_kind.currentIndexChanged.connect(lambda _=0: self._key_kind())
        self.key_name = QLineEdit()
        self.key_name.setPlaceholderText("Channel name, exactly as set")
        self.key_text = QLineEdit()
        self.key_text.setPlaceholderText("Key (base64, as the apps share it)")
        add.addRow("Kind", self.key_kind)
        add.addRow("Name", self.key_name)
        add.addRow("Key", self.key_text)
        kl.addLayout(add)
        krow = QHBoxLayout()
        self.key_note = label("", "muted", 8.5, wrap=True)
        krow.addWidget(self.key_note, 1)
        krow.addWidget(button("Add key", None, self.add_key), 0, Qt.AlignmentFlag.AlignTop)
        kl.addLayout(krow)
        lay.addWidget(keys)

        # Logs and exports
        files, fl = card(margins=(10, 8, 10, 10), spacing=6)
        fl.addWidget(label("CAPTURE FILES", "section", 8.5, QFont.Weight.Bold))
        self.files_text = label("", None, 9, wrap=True)
        self.files_text.setTextFormat(Qt.TextFormat.RichText)
        self.files_text.linkActivated.connect(self._open)
        fl.addWidget(self.files_text)
        frow = QHBoxLayout()
        frow.addStretch(1)
        frow.addWidget(button("Export CSV + KML", "primary", self.export))
        fl.addLayout(frow)
        lay.addWidget(files)
        lay.addStretch(1)

        self._loading = False
        self._loaded = None
        self._exported = []
        self._key_kind()
        self._load()

    # Settings
    def _load(self):
        hub = self.ctl.lora
        if hub is None:
            return
        cap = dict(hub.capture)
        key = tuple(sorted(cap.items()))
        if key == self._loaded:
            return
        self._loaded = key
        self._loading = True
        try:
            self.region.setCurrentIndex(max(0, self.region.findData(cap["region"])))
            self.mode.setCurrentIndex(max(0, self.mode.findData(cap["mode"])))
            self._channels(cap["region"], cap["channel"])
            self.dwell.setValue(int(cap["dwell"]))
        finally:
            self._loading = False

    def _channels(self, region, chosen=""):
        self.channel.blockSignals(True)
        self.channel.clear()
        for c in lorapipe.channels(region):
            self.channel.addItem("%s  ·  %.3f MHz" % (c.id, c.mhz), c.id)
            self.channel.setItemData(self.channel.count() - 1, c.settings, Qt.ItemDataRole.ToolTipRole)
        if chosen and self.channel.findData(chosen) < 0:
            self.channel.addItem(chosen, chosen)
        default = lorapipe.default_channel(region)
        want = chosen or (default.id if default else "")
        self.channel.setCurrentIndex(max(0, self.channel.findData(want)))
        self.channel.blockSignals(False)

    def _changed(self):
        if self._loading:
            return
        hub = self.ctl.lora
        if hub is None:
            return
        region = self.region.currentData() or ""
        if region != hub.capture.get("region"):
            self._channels(region)
        settings = {"region": region, "mode": self.mode.currentData(), "channel": self.channel.currentData() or "",
                    "dwell": self.dwell.value()}
        ok, why = hub.set_capture(**settings)
        self.plan_note.setStyleSheet("" if ok else "color: %s;" % theme.RED)
        if ok:
            self._save()
        else:
            self.plan_note.setText(why)
        self._loaded = tuple(sorted(hub.capture.items()))

    def _custom(self):
        hub = self.ctl.lora
        text = self.custom.text().strip()
        if hub is None or not text:
            return
        try:
            channel = lorapipe.parse(text, hub.capture.get("region", ""))
        except ValueError as exc:
            self.plan_note.setText(str(exc))
            self.plan_note.setStyleSheet("color: %s;" % theme.RED)
            return
        ok, why = hub.set_capture(mode="lock", channel=channel.id)
        if ok:
            self.custom.clear()
            self._save()
            self._loaded = None
            self._load()
        self.plan_note.setText("" if ok else why)

    def _save(self):
        cap = self.ctl.lora.capture
        for key in ("region", "mode", "channel", "dwell"):
            self.ctl.prefs.set("lorapipe_" + key, cap[key])

    def _hop(self, step):
        hub = self.ctl.lora
        if hub is not None:
            hub.hop(step)

    # Keys
    def _key_kind(self):
        hashtag = self.key_kind.currentData() == "hashtag"
        self.key_text.setEnabled(not hashtag)
        self.key_name.setPlaceholderText("#channel (its key comes from its name)" if hashtag else
                                         "Channel name, exactly as set")
        self.key_text.setPlaceholderText("Not needed for a hashtag channel" if hashtag else
                                         "Key (base64, as the apps share it)")

    def _keys(self):
        return [dict(k) for k in self.ctl.prefs.get("lora_keys", []) if isinstance(k, dict)]

    def add_key(self):
        kind = self.key_kind.currentData()
        name = self.key_name.text().strip()
        protocol = "meshcore" if kind in ("meshcore", "hashtag") else "meshtastic"
        if kind == "hashtag" and name and not name.startswith("#"):
            name = "#" + name
        if not name or len(name) > 32:
            self._key_said("Give the channel's name, up to 32 letters, exactly as it is set on the radios.", True)
            return False
        entry = {"protocol": protocol, "name": name}
        if kind == "hashtag":
            entry["hashtag"] = True
        else:
            try:
                meshdecode.key_bytes(self.key_text.text(), protocol)
            except ValueError as exc:
                self._key_said(str(exc), True)
                return False
            entry["key"] = self.key_text.text().strip()
        keys = [k for k in self._keys() if not (k.get("protocol") == protocol and k.get("name") == name)]
        keys.append(entry)
        self.ctl.prefs.set("lora_keys", keys[-meshdecode.MAX_KEYS:])
        if self.ctl.lora is not None:
            self.ctl.lora.keys_changed(self.ctl.prefs["lora_keys"])
        self.key_name.clear()
        self.key_text.clear()
        self._key_said("Added. New frames on %s are decoded from now on." % name)
        self._fill_keys()
        return True

    def _key_said(self, words, bad=False):
        self.key_note.setText(words)
        self.key_note.setStyleSheet("color: %s;" % theme.RED if bad else "")

    def _forget_key(self, link):
        if not link.startswith("forget:"):
            return
        index = int(link[7:])
        keys = self._keys()
        if 0 <= index < len(keys):
            del keys[index]
            self.ctl.prefs.set("lora_keys", keys)
            if self.ctl.lora is not None:
                self.ctl.lora.keys_changed(keys)
        self._fill_keys()

    def _fill_keys(self):
        rows = []
        for i, k in enumerate(self._keys()):
            color = theme.MESHTASTIC if k.get("protocol") == "meshtastic" else theme.MESHCORE
            kind = "hashtag" if k.get("hashtag") else ("Meshtastic" if k.get("protocol") == "meshtastic"
                                                       else "MeshCore")
            rows.append("<span style='color:%s'>●</span> <b>%s</b> &nbsp;<span style='color:%s'>%s</span> &nbsp;"
                        "<a href='forget:%d' style='color:%s'>Remove</a>" % (color, _html(k.get("name", "")),
                                                                              theme.MUTED, kind, i, theme.GOLD))
        hub = self.ctl.lora
        radio = sum(len(ring) for ring in hub.keyring().values()) - len(rows) if hub is not None else 0
        tail = ("<span style='color:%s'>+ %d from your radios' channels</span>" % (theme.MUTED, radio)
                if radio > 0 else "")
        self.key_list.setText("<br>".join(rows + ([tail] if tail else [])) or
                              "<span style='color:%s'>No keys of your own yet.</span>" % theme.MUTED)

    # Files
    def export(self):
        hub = self.ctl.lora
        if hub is None:
            return []
        try:
            self._exported = hub.export()
        except OSError as exc:
            self._exported = []
            self.files_text.setText("<span style='color:%s'>Could not export: %s</span>" % (
                theme.RED, _html(getattr(exc, "strerror", None) or exc)))
            return []
        self._fill_files(hub.status())
        return self._exported

    def _open(self, link):
        if link.startswith("open:"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(link[5:]))

    def _fill_files(self, st):
        hub = self.ctl.lora
        lines = []
        if st["logging"]:
            lines.append("Now: <b>%s</b> · .lora.jsonl (every packet), .lora.pcap (every frame, LoRaTAP for "
                         "Wireshark) and .mesh.json.gz (the nodes, for WDGWars and Wardrift)." % _html(st["logging"]))
        else:
            lines.append("Logging starts with the first packet: .lora.jsonl, .lora.pcap for Wireshark and the mesh "
                         "file for uploads, named after the wardrive when one runs.")
        if self._exported:
            folder = os.path.dirname(str(self._exported[0]))
            lines.append("<span style='color:%s'>Exported %s</span> · <a href='open:%s' style='color:%s'>Open the "
                         "folder</a>" % (theme.GREEN, ", ".join(os.path.basename(str(p)) for p in self._exported),
                                         _html(folder), theme.GOLD))
        lines.append("<a href='open:%s' style='color:%s'>Open the logs folder</a>" % (_html(str(hub.logs)),
                                                                                    theme.GOLD))
        self.files_text.setText("<br>".join(lines))

    # Filling, once a second while the tab is in view
    def refresh(self, st):
        hub = self.ctl.lora
        if hub is None:
            return
        self._load()
        pipes = [r for r in st["radios"] if r["kind"] == "lorapipe"]
        companions = [r for r in st["radios"] if r["kind"] == "meshcore"]
        cap = hub.capture
        hopping = cap["mode"] != "lock"
        self.channel.setEnabled(not hopping)
        self.b_back.setVisible(bool(pipes) and hopping)
        self.b_next.setVisible(bool(pipes) and hopping)
        if not cap["region"]:
            self.plan_note.setText("Pick your region: it sets the channels a LoRaPipe radio listens on.")
        elif hopping:
            plan = hub.capture_plan()
            count = len(plan[0]) if plan else 0
            self.plan_note.setText("%d channels, %d s each: about %d s round. A channel that differs from another "
                                   "only in coding rate hears the same frames, so it is listened to once." % (
                                       count, cap["dwell"], count * (cap["dwell"] + 2)))
        else:
            self.plan_note.setText("Staying on one channel: nothing on it is missed, nothing elsewhere is heard.")
        self.plan_note.setStyleSheet("")
        if pipes:
            parts = []
            for r in pipes:
                where = r.get("channel_label") or "tuning…"
                left = r.get("hop_in")
                line = "<b>%s</b> on <span style='color:%s'>%s</span> · %s" % (
                    _html(r["label"]), theme.GOLD, _html(where), _html(r.get("channel_settings", "")))
                if left is not None:
                    line += " · next hop in %d s" % left
                if r["state"] != "listening":
                    line += "<br><span style='color:%s'>%s</span>" % (theme.AMBER, _html(r["error"] or r["state"]))
                parts.append(line)
            self.now_text.setText("<br>".join(parts))
        elif companions:
            self.now_text.setText("Raw frames from your MeshCore radio on %s are decoded here with every key you hold. "
                                  "For Kismet-style capture across channels, plug in a LoRaPipe radio." % _html(
                                      companions[0]["settings"] or "its channel"))
        else:
            self.now_text.setText(
                "<b>No LoRaPipe radio.</b> LoRaPipe is the sniffer firmware Kismet captures with: flash it onto any "
                "board that runs Meshtastic or MeshCore (Heltec V3/V4, RAK4631, T-Beam, Station G2) from the MeshCore "
                "web flasher or DataParty's MeshTNC releases, plug it in, and it is found by itself. It hears every "
                "frame on a channel, not only those for you, and never transmits.")
        self.activity.set_bars(hub.activity())
        decoded = hub.decoded
        total = sum(decoded.values())
        bits = ["%d frames" % total]
        if total:
            bits.append("%d%% decoded" % round(100.0 * decoded.get("decoded", 0) / total))
            if decoded.get("encrypted"):
                bits.append("%d on channels without a key" % decoded["encrypted"])
        if hub.forged:
            bits.append("<span style='color:%s'>%d forged MeshCore advert%s</span>" % (
                theme.RED, hub.forged, "" if hub.forged == 1 else "s"))
        if pipes:
            bits.append("%d retunes" % sum(r.get("retunes", 0) for r in pipes))
        self.stats.setTextFormat(Qt.TextFormat.RichText)
        self.stats.setText(" · ".join(bits))
        self._fill_survey(pipes, cap)
        self._fill_keys()
        self._fill_files(st)

    def _fill_survey(self, pipes, cap):
        counts = {}
        for r in pipes:
            for ident, c in (r.get("counts") or {}).items():
                mine = counts.setdefault(ident, {"packets": 0, "decoded": 0, "last": None, "best": None})
                mine["packets"] += c["packets"]
                mine["decoded"] += c["decoded"]
                mine["last"] = max(filter(None, (mine["last"], c["last"])), default=None)
                if c["best"] is not None:
                    mine["best"] = c["best"] if mine["best"] is None else max(mine["best"], c["best"])
        plan = self.ctl.lora.capture_plan()
        listed = [c.id for c in plan[0]] if plan else []
        names = listed + sorted(i for i in counts if i not in listed)
        if not names:
            self.survey.setText("<span style='color:%s'>Pick your region to see its channels.</span>" % theme.MUTED)
            return
        now = time.time()
        rows = []
        current = {r.get("channel") for r in pipes}
        for ident in names:
            c = counts.get(ident)
            color = theme.MESHTASTIC if ident.startswith("meshtastic") else theme.MESHCORE if \
                ident.startswith("meshcore") else theme.MUTED
            mark = "▶ " if ident in current else ""
            if c and c["packets"]:
                words = "%d packets · %d decoded · best %d dBm · %s ago" % (
                    c["packets"], c["decoded"], c["best"] or 0, _ago(now - c["last"]) if c["last"] else "—")
            else:
                words = "nothing heard yet" if pipes else "—"
            rows.append("<span style='color:%s'>%s%s</span> <span style='color:%s'>%s</span>" % (
                color, mark, _html(ident), theme.MUTED if not c else theme.TEXT, words))
        self.survey.setText("<br>".join(rows))
