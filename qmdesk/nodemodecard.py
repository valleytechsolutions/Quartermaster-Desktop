"""The 6 GHz node part of the Nodes page: a Biscuit node and a JCMK node side by side."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from quartermaster import biscuit, jcmk

from . import theme
from .nodemode import BISCUIT, JCMK, LINUX_ONLY
from .pages import cell, filling, fit_columns, table
from .widgets import EmptyHint, button, card, label, stack

ASSETS = Path(jcmk.__file__).resolve().parent / "assets"
HELP = {
    BISCUIT: "Set your Biscuit, Biscuit Pro or Biscuit Ultra to Extended node mode and press Start node. Then search "
             "for nodes in the Biscuit manager app and add this one. It shows on the Biscuit as a Pager.",
    JCMK: "Set your Dual Band Wardriver to Core mode with ESP-NOW encryption off and press Start node. Quartermaster "
          "joins it as an external 6 GHz node, as JCMK's Pager node does.",
}
LOOKING = "Looking for cores on channel 6. Set the Dual Band Wardriver to Core mode with ESP-NOW encryption off."
COUNTS = (("6 GHz heard", "heard", "GOLD"), ("Sent", "sent", "GREEN"), ("Updates", "updates", "BLUE"),
          ("Waiting", "queued", "MUTED"))


def logo_art(name, side=40):
    """The logo, which is white art, in the text colour of the theme. None when it is missing."""
    pix = QPixmap(str(ASSETS / name))
    if pix.isNull():
        return None
    pix = pix.scaled(QSize(side, side), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(pix)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pix.rect(), QColor(theme.TEXT))
    painter.end()
    return pix


def clock(seconds):
    return "%d:%02d:%02d" % (seconds // 3600, seconds // 60 % 60, seconds % 60)


class ModeCard(QWidget):
    """One node mode: what it does, what it is doing, its counts and its button."""

    def __init__(self, page, kind, title, logo):
        super().__init__()
        self.page, self.ctl, self.kind = page, page.ctl, kind
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, lay = card()
        outer.addWidget(frame)
        head = QHBoxLayout()
        picture = QLabel()
        pix = logo_art(logo)
        if pix is not None:
            picture.setPixmap(pix)
        head.addWidget(picture)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label(title, None, 12, QFont.Weight.Bold))
        self.word = label("", None, 10.5, QFont.Weight.DemiBold)
        names.addWidget(self.word)
        head.addLayout(names, 1)
        self.b_run = button("Start node", "primary", self.toggle)
        head.addWidget(self.b_run)
        lay.addLayout(head)
        self.detail = label("", None, 10, wrap=True)
        lay.addWidget(self.detail)
        self.notice = label("", None, 9.5, wrap=True)
        self.notice.setStyleSheet("color: %s;" % theme.AMBER)
        lay.addWidget(self.notice)
        self.counts = QWidget()
        grid = QGridLayout(self.counts)
        grid.setContentsMargins(0, 0, 0, 0)
        self.values = {}
        for i, (text, key, color) in enumerate(COUNTS):
            value = label("0", None, 15, QFont.Weight.Bold)
            value.setStyleSheet("color: %s;" % getattr(theme, color))
            grid.addWidget(value, 0, i)
            grid.addWidget(label(text, "muted", 9), 1, i)
            grid.setColumnStretch(i, 1)
            self.values[key] = value
        lay.addWidget(self.counts)
        self.extra = QVBoxLayout()
        lay.addLayout(self.extra)
        self.facts = label("", "muted", 9, wrap=True)
        lay.addWidget(self.facts)
        lay.addStretch(1)

    def toggle(self):
        modes = self.ctl.node_modes
        if modes.links[self.kind].running:
            modes.stop(self.kind)
        else:
            why = modes.start(self.kind)
            if why:
                self.page._toast(why, theme.AMBER)
        self.page.node_modes.refresh()

    def refresh(self):
        from .hwpages import TONE
        modes = self.ctl.node_modes
        s = modes.status(self.kind)
        running = s["running"]
        self.word.setText(s["word"])
        self.word.setStyleSheet("color: %s;" % TONE[s["tone"]])
        failed = s["state"] == biscuit.FAILED
        self.detail.setText(s["detail"] if running or failed else HELP[self.kind])
        self.detail.setStyleSheet("color: %s;" % theme.RED if failed else "")
        self.notice.setText(s["notice"])
        self.notice.setVisible(bool(s["notice"]))
        counting = running and s["state"] != jcmk.PAIRING
        self.counts.setVisible(counting)
        if counting:
            for key, value in self.values.items():
                value.setText(format(s.get(key) or 0, ","))
        self.b_run.setText("Stop node" if running else "Start node")
        self.b_run.setEnabled(not modes.windows and s["state"] != biscuit.STOPPING)
        facts = []
        if running:
            if s["adapter"]:
                facts.append("Adapter %s" % s["adapter"])
            if s.get("channel"):
                facts.append("6 GHz channel %d" % s["channel"])
            facts.append("On for %s" % clock(s["seconds"]))
        self.facts.setText("  ·  ".join(self.about(s) + facts))
        return s

    def about(self, status):
        return []


class BiscuitCard(ModeCard):
    def __init__(self, page):
        super().__init__(page, BISCUIT, "Biscuit node", "biscuitshop-logo.png")
        self.longer = QCheckBox("Add QUARTERMASTER to its name")
        self.longer.setToolTip("The Biscuit knows this node as Pager:v1.1.0, which is the tested name. This adds "
                               "QUARTERMASTER after it. Stop the node to change it.")
        self.longer.clicked.connect(self._name)
        self.extra.addWidget(self.longer)

    def _name(self, on):
        self.ctl.change("biscuit_name", "quartermaster" if on else "pager")
        self.refresh()

    def refresh(self):
        s = super().refresh()
        self.longer.setChecked(self.ctl.cfg.get("biscuit_name") == "quartermaster")
        self.longer.setVisible(not s["running"])
        return s

    def about(self, status):
        name = [status.get("name") or "No Biscuit yet"] if status["running"] else []
        return name + ["Reports as %s" % self.ctl.node_modes.reports_as()]


class JcmkCard(ModeCard):
    def __init__(self, page):
        super().__init__(page, JCMK, "JCMK node", "jcmk-logo.png")
        self.picker = QWidget()
        lay = QVBoxLayout(self.picker)
        lay.setContentsMargins(0, 0, 0, 0)
        self.cores = table(("Core", "Signal"))
        self.cores.setSelectionMode(self.cores.SelectionMode.SingleSelection)
        fit_columns(self.cores, (0, 1))
        self.cores.setFixedHeight(130)
        EmptyHint(self.cores, LOOKING)
        self.cores.itemSelectionChanged.connect(self._picked)
        self.cores.cellDoubleClicked.connect(lambda _r, _c: self.pair())
        lay.addWidget(self.cores)
        row = QHBoxLayout()
        row.addWidget(label("A core shows its own address on its Nodes screen.", "help", 9, wrap=True), 1)
        self.b_pair = button("Pair", "primary", self.pair)
        row.addWidget(self.b_pair)
        lay.addLayout(row)
        self.extra.addWidget(self.picker)
        self.b_forget = button("Pick another core", None, self.forget)
        self.extra.addWidget(self.b_forget, 0, Qt.AlignmentFlag.AlignLeft)
        self.chosen, self._shown, self._filling = "", [], False

    def _picked(self):
        row = self.cores.currentRow()
        if not self._filling and 0 <= row < len(self._shown):
            self.chosen = self._shown[row][0]

    def pair(self):
        """Pair with the core that is selected, if it still answers: never with one that took its place."""
        link = self.ctl.node_modes.links[JCMK]
        if not self.chosen:
            return
        if self.chosen not in [address for address, _ in link.cores()]:
            self.page._toast("That core stopped answering. Pick one again.", theme.AMBER)
        elif self.ctl.node_modes.pair(self.chosen):
            self.ctl.change("jcmk_core", jcmk.core_address(self.chosen))
            self.page._toast("Paired with core %s" % self.chosen.upper(), theme.GREEN)
        self.refresh()

    def forget(self):
        self.ctl.change("jcmk_core", "")
        self.page._toast("The next start lists the cores to pick from.")
        self.refresh()

    def refresh(self):
        s = super().refresh()
        pairing = s["state"] == jcmk.PAIRING
        self.picker.setVisible(pairing)
        self.b_forget.setVisible(not s["running"] and bool(self.ctl.cfg.get("jcmk_core")))
        cores = self.ctl.node_modes.links[JCMK].cores() if pairing else []
        addresses = [address for address, _ in cores]
        if self.chosen not in addresses:
            self.chosen = addresses[0] if len(addresses) == 1 else ""
        self._filling = True
        try:
            self._shown = cores
            self.cores.setRowCount(len(cores))
            with filling(self.cores):
                for i, (address, level) in enumerate(cores):
                    self.cores.setItem(i, 0, cell(address.upper(), theme.TEXT, mono=True))
                    self.cores.setItem(i, 1, cell("%d dBm" % level if level is not None else "—"))
            if self.chosen:
                self.cores.selectRow(addresses.index(self.chosen))
            else:
                self.cores.clearSelection()
                self.cores.setCurrentCell(-1, -1)
        finally:
            self._filling = False
        self.b_pair.setEnabled(bool(self.chosen))
        return s

    def about(self, status):
        core = self.ctl.node_modes.links[JCMK].core if status["running"] else self.ctl.cfg.get("jcmk_core")
        if core:
            return ["Core %s" % core.upper()]
        return [] if status["running"] else ["The first start lists the cores to pick from"]


class NodeModeSection(QWidget):
    def __init__(self, page):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(label("BE A 6 GHZ NODE", "section", 9.5))
        self.help = label(LINUX_ONLY if page.ctl.node_modes.windows else
                          "This computer scans 6 GHz for another wardriver, which logs it with its own GPS. It needs a "
                          "USB adapter with an MT7921AU or MT7925U chip. A wardrive and Recon wait while a node runs.",
                          "help", 9.5, wrap=True)
        lay.addWidget(self.help)
        self.row = QHBoxLayout()
        self.cards = {BISCUIT: BiscuitCard(page), JCMK: JcmkCard(page)}
        for widget in self.cards.values():
            self.row.addWidget(widget, 1)
        lay.addLayout(self.row)

    def set_narrow(self, narrow):
        stack(self.row, narrow)

    def refresh(self):
        for widget in self.cards.values():
            widget.refresh()
