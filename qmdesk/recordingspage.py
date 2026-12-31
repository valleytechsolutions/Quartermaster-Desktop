"""Recordings: what Radio and the Waterfall kept, on a tab of its own. A list to search and sort, a picture of the
one that is chosen, and playing it. recordings.py does the work. No radio is needed."""

from pathlib import Path
import shutil
import threading
import time

import numpy as np

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QApplication, QBoxLayout, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from . import dsp, popups, recordings, theme
from .waterfall import color_stops, hz_text
from .widgets import (BackgroundRead, ConfirmButton, ElideLabel, EmptyHint, FitLabel, Page, WorkerInbox, button,
                      fmt_size, fmt_time, label)

ORDERS = (("Newest first", lambda r: -r["began"]), ("Oldest first", lambda r: r["began"]),
          ("Longest first", lambda r: -r["seconds"]), ("Largest first", lambda r: -r["size"]),
          ("By frequency", lambda r: (r["hz"] or 1e12, -r["began"])))
SHOW = (("All", lambda r: True), ("Sound", lambda r: r["kind"] == recordings.SOUND),
        ("Everything (IQ)", lambda r: r["kind"] == recordings.IQ), ("Starred", lambda r: r["star"]))
SKIP = 10.0


def length(seconds):
    return fmt_time(max(1, round(seconds)))


class Picture(QWidget):
    """The recording from start to end: how loud the sound is, or the waterfall of an IQ recording. Tap or drag on it
    to play from there."""

    sought = Signal(float)          # 0 to 1

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(84)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.levels = self.image = None
        self.at = 0.0
        self.words = ""
        self.can_seek = False

    def show_nothing(self, words=""):
        self.levels = self.image = None
        self.words, self.at = words, 0.0
        self.update()

    def show_sound(self, levels):
        self.levels, self.image, self.words = levels, None, ""
        self.update()

    def show_waterfall(self, power):
        floor = float(np.median(power))
        low, high = floor - 4.0, max(floor + 25.0, float(np.percentile(power, 99.7)))
        # The same colours as the Waterfall itself, over this recording's own range.
        steps = np.clip((power - low) / (high - low) * 255.0, 0, 255).astype(np.uint8)
        lines, columns = steps.shape
        data = np.zeros((lines, (columns + 3) // 4 * 4), dtype=np.uint8)
        data[:, :columns] = steps
        image = QImage(data.tobytes(), columns, lines, data.shape[1], QImage.Format.Format_Indexed8)
        image.setColorTable([QColor(c).rgb() for c in self._ramp()])
        self.image, self.levels, self.words = image.copy(), None, ""
        self.update()

    @staticmethod
    def _ramp():
        stops, out = color_stops("theme"), []
        for i in range(256):
            t = i / 255.0
            after = next(n for n, (at, _c) in enumerate(stops) if at >= t)
            if not after:
                out.append(stops[0][1])
                continue
            (a, first), (b, second) = stops[after - 1], stops[after]
            out.append(theme.mix(second, first, (t - a) / (b - a)))
        return out

    def set_at(self, at):
        if abs(at - self.at) * self.width() >= 0.5:
            self.at = at
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        area = QRectF(self.rect())
        p.fillRect(area, QColor(theme.BG))
        if self.image is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(area, self.image)
        elif self.levels is not None and len(self.levels):
            count = max(1, self.width() // 3)
            levels = self.levels
            edges = np.linspace(0, len(levels), count + 1).astype(int)
            bars = np.array([levels[a:max(b, a + 1)].max() for a, b in zip(edges[:-1], edges[1:])])
            top = max(0.05, float(bars.max()))
            middle, most = area.height() / 2.0, area.height() / 2.0 - 6.0
            played, ahead = QColor(theme.GOLD), QColor(theme.FAINT)
            here = self.at * self.width()
            for i, level in enumerate(bars):
                tall = max(1.0, float(level) / top * most)
                p.fillRect(QRectF(i * 3.0, middle - tall, 2.0, tall * 2.0), played if i * 3 < here else ahead)
        elif self.words:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(9.5))
            p.drawText(area.adjusted(12, 6, -12, -6), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                       self.words)
        if self.can_seek and self.levels is not None:
            p.fillRect(QRectF(self.at * self.width() - 1.0, 0, 2.0, area.height()), QColor(theme.TEXT))
        p.end()

    def _pressed_at(self, event):
        if self.can_seek and event.buttons() & Qt.MouseButton.LeftButton:
            self.sought.emit(max(0.0, min(1.0, event.position().x() / max(1, self.width()))))

    mousePressEvent = mouseMoveEvent = _pressed_at


class RecordingsPage(Page):
    title = "Recordings"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.library = ctl.recordings
        self.rows, self.row, self.player = [], None, None
        self._shown_key = None
        self._filling = False
        self._pictures = {}
        self._drawing = threading.Event()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(8)

        # What is being recorded right now, on whichever tab it runs.
        self.now = QFrame()
        self.now.setObjectName("card")
        line = QHBoxLayout(self.now)
        line.setContentsMargins(12, 6, 8, 6)
        self.now_words = ElideLabel("")
        self.now_words.setFont(theme.ui_font(10))
        self.now_words.setStyleSheet("color: %s;" % theme.RED)
        line.addWidget(self.now_words, 1)
        self.b_end = button("Stop recording", "danger", self.end_recording)
        line.addWidget(self.b_end)
        self.now.hide()
        lay.addWidget(self.now)

        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.setSpacing(8)
        lay.addLayout(self.body, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        tools = QGridLayout()
        tools.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search name, note or MHz")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill)
        tools.addWidget(self.search, 0, 0, 1, 2)
        self.show_box, self.order_box = QComboBox(), QComboBox()
        for box, choices, key in ((self.show_box, SHOW, "rec_show"), (self.order_box, ORDERS, "rec_order")):
            box.addItems([text for text, _ in choices])
            box.setCurrentIndex(max(0, box.findText(str(ctl.prefs.get(key) or ""))))
            box.setMinimumWidth(60)
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            box.currentTextChanged.connect(lambda text, k=key: (ctl.prefs.set(k, text), self._fill()))
        tools.addWidget(self.show_box, 1, 0)
        tools.addWidget(self.order_box, 1, 1)
        left.addLayout(tools)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setMinimumHeight(70)
        self.list.currentItemChanged.connect(self._picked)
        self.list.itemDoubleClicked.connect(lambda _item: self.play())
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self.list)
        space.setContext(Qt.ShortcutContext.WidgetShortcut)
        space.activated.connect(lambda: self.row is not None and self.row["kind"] == recordings.SOUND and self.play())
        self.hint = EmptyHint(self.list, self._nothing)
        left.addWidget(self.list, 1)
        self.total = ElideLabel("")
        self.total.setObjectName("muted")
        self.total.setFont(theme.ui_font(9))
        left.addWidget(self.total)
        self.body.addLayout(left, 5)

        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setStyleSheet(
            "QCheckBox::indicator { border: 1px solid %s; border-radius: 4px; background: %s; }"
            "QCheckBox::indicator:checked { border-color: %s; background: %s; }" % (
                theme.FAINT, theme.RAISED, theme.GOLD, theme.GOLD))
        self.body.addWidget(self.card, 6)
        col = QVBoxLayout(self.card)
        col.setContentsMargins(12, 10, 12, 10)
        col.setSpacing(6)
        head = QHBoxLayout()
        self.name = FitLabel("", 19)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.name.setStyleSheet("color: %s;" % theme.GOLD)
        head.addWidget(self.name, 1)
        self.b_star = button("☆", None, self.toggle_star)
        self.b_star.setToolTip("Star it, to find it under Starred")
        head.addWidget(self.b_star)
        col.addLayout(head)
        self.about = ElideLabel("")
        self.about.setObjectName("muted")
        self.about.setFont(theme.ui_font(9.5))
        col.addWidget(self.about)
        self.picture = Picture()
        self.picture.sought.connect(self._sought)
        col.addWidget(self.picture, 1)

        self.controls = QWidget()
        keys = QHBoxLayout(self.controls)
        keys.setContentsMargins(0, 0, 0, 0)
        keys.setSpacing(6)
        self.b_back = button("−10 s", None, lambda: self.skip(-SKIP))
        self.b_play = button("Play", "primary", self.play)
        self.b_next = button("+10 s", None, lambda: self.skip(SKIP))
        for b in (self.b_back, self.b_play, self.b_next):
            keys.addWidget(b)
        self.clock = label("", "muted", 9.5)
        keys.addWidget(self.clock)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setMinimumWidth(40)
        self.volume.setMinimumHeight(28)
        self.volume.setToolTip("Volume")
        self.volume.setValue(int(ctl.prefs.get("rec_volume", 70)))
        self.volume.valueChanged.connect(self._volume)
        self.volume.sliderReleased.connect(lambda: ctl.prefs.set("rec_volume", self.volume.value()))
        keys.addWidget(self.volume, 1)
        col.addWidget(self.controls)
        self.quiet = QCheckBox("Skip the silence")
        self.quiet.setFont(theme.ui_font(9.5))
        self.quiet.setChecked(bool(ctl.prefs.get("rec_skip_quiet")))
        self.quiet.toggled.connect(self._quiet)
        col.addWidget(self.quiet)

        self.edit_name, self.edit_note = QLineEdit(), QLineEdit()
        self.edit_name.setPlaceholderText("Give it a name")
        self.edit_note.setPlaceholderText("Add a note")
        self.edit_name.setMaxLength(60)
        self.edit_note.setMaxLength(300)
        self.edit_name.editingFinished.connect(lambda: self._write(title=self.edit_name.text().strip()))
        self.edit_note.editingFinished.connect(lambda: self._write(text=self.edit_note.text().strip()))
        self.words = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.words.setSpacing(6)
        self.words.addWidget(self.edit_name, 2)
        self.words.addWidget(self.edit_note, 3)
        col.addLayout(self.words)
        self.buttons = QGridLayout()
        self.buttons.setSpacing(6)
        self.b_tune = button("Tune to it", None, self.tune)
        self.b_tune.setToolTip("Hear this frequency live, on the Waterfall tab")
        self.b_copy = button("Copy to…", None, self.save_copy)
        self.b_folder = button("Folder", None, self.open_folder)
        self.b_folder.setToolTip("Show the recordings in the file manager")
        self.b_delete = ConfirmButton("Delete", "Delete it?", self.delete)
        for i, b in enumerate((self.b_tune, self.b_copy, self.b_folder, self.b_delete)):
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            b.setStyleSheet("padding: 6px 4px;")
            self.buttons.addWidget(b, 0, i)
        col.addLayout(self.buttons)

        self.reader = BackgroundRead(self)
        self.reader.ready.connect(self._read)
        self.inbox = WorkerInbox(self, self._pictured)
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self._tick)
        self._show_row()

    # What there is
    def _marks(self):
        try:
            return self.window().pages["Waterfall"].marks.items
        except (AttributeError, KeyError):
            return ()

    def headline(self, row):
        """(what to call it, what kind of thing it is)."""
        place = row["scan"] or (hz_text(row["hz"]) if row["hz"] else "")
        what = row["station"] or recordings.called(row["hz"], row["mode"], self._marks())
        if row["title"]:
            return row["title"], "  ·  ".join(w for w in (place, what) if w)
        return place or Path(row["name"]).stem, "Scan" if row["scan"] else what

    def _nothing(self):
        if self.rows:
            return "Nothing matches."
        return "Nothing is recorded yet.\n\nPress Record on Radio or Waterfall, and it shows here."

    def busy(self):
        """The files being written now."""
        found = []
        for tool in (self.ctl.listener, self.ctl.receiver):
            if tool is not None:
                found.append(tool.recording)
                iq = getattr(tool, "iq", None)
                found.append(iq.path if iq is not None else None)
        return [str(path) for path in found if path]

    def shown(self):
        super().shown()
        focus = QApplication.focusWidget()
        if focus is None or not self.isAncestorOf(focus):
            self.list.setFocus()            # the arrow keys choose and the space bar plays

    def refresh(self):
        self._show_now()
        busy = self.busy()
        self.reader.start(lambda: self.library.rows(busy))

    def _read(self, rows):
        if rows != self.rows:
            self.rows = rows
            self._fill()

    def _show_now(self):
        ctl, words = self.ctl, []
        if ctl.listening() and ctl.listener.recording:
            words.append("Recording Radio, %s" % ctl.listener.label)
        live = ctl.receiver if ctl.receiving() else None
        if live is not None and live.recording:
            words.append("Recording each signal, %d so far" % live.made if live.split else
                         "Recording %s" % hz_text(live.vfo))
        if live is not None and live.iq is not None:
            words.append("Recording everything around %s, %s" % (hz_text(live.center), fmt_size(live.iq.bytes)))
        self.now.setVisible(bool(words))
        self.now_words.setText("●  " + "  ·  ".join(words))

    def end_recording(self):
        ctl = self.ctl
        if ctl.listener is not None:
            ctl.listener.stop_recording()
        if ctl.receiver is not None:
            ctl.receiver.stop_recording()
            ctl.receiver.stop_iq()
        self.refresh()

    # The list
    def _fill(self, *_args):
        chosen = self.row["name"] if self.row is not None else None
        wanted = self.search.text().strip().casefold()
        test, order = SHOW[self.show_box.currentIndex()][1], ORDERS[self.order_box.currentIndex()][1]
        kept = []
        for row in self.rows:
            top, under = self.headline(row)
            if test(row) and (not wanted or wanted in " ".join((top, under, row["text"], row["name"])).casefold()):
                kept.append((row, top, under))
        kept.sort(key=lambda k: order(k[0]))
        self._filling = True
        self.list.clear()
        again = None
        for row, top, under in kept:
            when = time.localtime(row["began"])
            stamp = time.strftime("%d %b %H:%M" if when.tm_year == time.localtime().tm_year else "%d %b %Y %H:%M", when)
            item = QListWidgetItem("%s%s%s\n%s  ·  %s  ·  %s" % (
                "★ " if row["star"] else "", top, "  ·  " + under if under else "", stamp, length(row["seconds"]),
                "IQ, " + fmt_size(row["size"]) if row["kind"] == recordings.IQ else fmt_size(row["size"])))
            item.setData(Qt.ItemDataRole.UserRole, row["name"])
            item.setToolTip(row["text"] or row["name"])
            self.list.addItem(item)
            if row["name"] == chosen:
                again = item
        self._filling = False
        if again is None and self.list.count() and (self.player is None or chosen is None):
            again = self.list.item(0)
        if again is not None:
            self.list.setCurrentItem(again)
        self._picked()
        self.hint.check()
        count = len(kept)
        self.total.setText("%d recording%s  ·  %s  ·  %s" % (
            count, "" if count == 1 else "s", length(sum(k[0]["seconds"] for k in kept)),
            fmt_size(sum(k[0]["size"] for k in kept))) if count else "")

    def _picked(self, *_args):
        if self._filling:
            return
        item = self.list.currentItem()
        name = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        row = next((r for r in self.rows if r["name"] == name), None)
        if self.player is not None and (row is None or str(self.player.path) != row["path"]):
            self.stop()
        self.row = row
        self._show_row()

    def _show_row(self):
        row = self.row
        on = row is not None
        sound = on and row["kind"] == recordings.SOUND
        for w in (self.b_star, self.b_play, self.edit_name, self.edit_note, self.b_copy, self.b_delete):
            w.setEnabled(on)
        for w in (self.b_back, self.b_next, self.volume, self.quiet):
            w.setEnabled(sound)
        self.b_tune.setEnabled(on and bool(row["hz"]))
        self.picture.can_seek = sound
        key = (row["name"], row["size"], row["ended"]) if on else None
        if key != self._shown_key:
            self._shown_key = key
            self.b_delete.disarm()
            self.edit_name.setText(row["title"] if on else "")
            self.edit_note.setText(row["text"] if on else "")
            self._draw(row, key)
        if not on:
            self.name.setText("Recordings")
            self.about.setText("Pick one in the list to see and hear it." if self.rows else "")
            self._controls()
            return
        top, under = self.headline(row)
        self.name.setText(top)
        words = [under, dsp.MODES[row["mode"]][0] if row["mode"] in dsp.MODES else "",
                 time.strftime("%a %d %b %Y %H:%M:%S", time.localtime(row["began"]))]
        if row["kind"] == recordings.IQ:
            words.append("%g MHz wide" % (row["rate"] / 1e6))
        if row["lat"] is not None and row["lon"] is not None:
            words.append("at %.5f, %.5f" % (row["lat"], row["lon"]))
        self.about.setText("  ·  ".join(w for w in words if w))
        self.b_star.setText("★" if row["star"] else "☆")
        self._controls()

    def _draw(self, row, key):
        self._drawing.set()                 # the picture of another one is not needed any more, and holds its file
        if row is None:
            self.picture.show_nothing()
            return
        done = self._pictures.get(key)
        if done is not None:
            self._put(row["kind"], done)
            return
        self.picture.show_nothing("Drawing…")
        send, path, stop = self.inbox.begin(), row["path"], threading.Event()
        self._drawing = stop
        make = recordings.waterfall if row["kind"] == recordings.IQ else recordings.loudness

        def work():
            try:
                send(key, row["kind"], make(path, stopped=stop.is_set))
            except Exception:               # whatever is wrong with the file, the page says so
                send(key, row["kind"], None)
        threading.Thread(target=work, daemon=True, name="recording-picture").start()

    def _pictured(self, key, kind, picture):
        if picture is not None:
            if len(self._pictures) > 40:
                self._pictures.clear()
            self._pictures[key] = picture
        if key == self._shown_key:
            if picture is None:
                self.picture.show_nothing("This recording could not be read.")
            else:
                self._put(kind, picture)

    def _put(self, kind, picture):
        (self.picture.show_waterfall if kind == recordings.IQ else self.picture.show_sound)(picture)

    # Playing
    def playing(self):
        return self.player is not None and self.player.state == "playing"

    def play(self):
        row = self.row
        if row is None:
            return
        if row["kind"] == recordings.IQ:
            window = self.window()
            window.open_page("Waterfall")
            page = window.pages["Waterfall"]
            if row["hz"]:
                page.tune(row["hz"])
            page.play(row["path"])
            return
        if self.player is not None and self.player.running:
            (self.player.pause if self.player.state == "playing" else self.player.resume)()
        else:
            self._start(0.0 if self.picture.at > 0.995 else self.picture.at * row["seconds"])
        self._controls()

    def _start(self, at=0.0):
        self.stop()
        opener = recordings.Silent if self.ctl.demo else None
        try:
            self.player = recordings.Playback(self.row["path"], self.volume.value(), self.quiet.isChecked(), at, opener)
        except Exception as exc:            # no speaker, no player program, or a file that is gone
            self.window().toast("Could not play it: %s" % (getattr(exc, "strerror", None) or exc), theme.AMBER, 7)
            return
        self.timer.start()

    def stop(self):
        player, self.player = self.player, None
        self.timer.stop()
        if player is not None:
            player.stop()
        self.picture.set_at(0.0)
        self._controls()

    def skip(self, seconds):
        if self.row is None or self.row["kind"] != recordings.SOUND:
            return
        at = self.player.position() if self.player is not None else self.picture.at * self.row["seconds"]
        self._sought(max(0.0, min(1.0, (at + seconds) / max(0.01, self.row["seconds"]))))

    def _sought(self, part):
        if self.player is not None and self.player.running:
            self.player.seek(part * self.player.length)
        self.picture.set_at(part)
        self._controls()

    def _tick(self):
        player = self.player
        if player is None:
            self.timer.stop()
            return
        if player.running:
            self.picture.set_at(player.position() / max(0.01, player.length))
        else:
            if player.error:
                self.window().toast(player.error, theme.AMBER, 6)
            self.stop()
        self._controls()

    def _controls(self):
        row = self.row
        iq = row is not None and row["kind"] == recordings.IQ
        going = self.player is not None and self.player.state == "playing"
        text = "Open in Waterfall" if iq else "Pause" if going else "Play"
        if self.b_play.text() != text:
            self.b_play.setText(text)
        for w in (self.b_back, self.b_next, self.volume):
            w.setVisible(not iq)
        self.quiet.setVisible(not iq)
        self.clock.setText("" if row is None else length(row["seconds"]) if iq else "%s / %s" % (
            fmt_time(self.picture.at * row["seconds"]), length(row["seconds"])))

    def _volume(self, value):
        if self.player is not None:
            self.player.volume = value

    def _quiet(self, on):
        self.ctl.prefs.set("rec_skip_quiet", bool(on))
        if self.player is not None:
            self.player.skip_quiet = bool(on)

    # What can be done with it
    def _write(self, **what):
        row = self.row
        if row is None or all(row[k] == v for k, v in what.items()):
            return
        if not self.library.note(row["name"], **what):
            self.window().toast("Could not save that. Is the disk full?", theme.RED, 6)
            return
        row.update(what)
        self._fill()

    def toggle_star(self):
        if self.row is not None:
            self._write(star=not self.row["star"])

    def tune(self):
        row = self.row
        if row is None:
            return
        self.stop()
        window = self.window()
        window.open_page("Waterfall")
        page = window.pages["Waterfall"]
        if page.playing:
            page.stop()                     # a recording was playing there: this is the real thing
        page.listen_to(row["hz"], row["mode"] or page.mode)

    def save_copy(self):
        row = self.row
        if row is None:
            return
        path, _filter = popups.save_file(self, "Save a copy", str(Path.home() / row["name"]), "Recordings (*.wav)")
        if not path or Path(path).resolve() == Path(row["path"]).resolve():
            return
        send = self._copied().begin()

        def work():
            try:
                shutil.copyfile(row["path"], path)
                send("Saved %s" % Path(path).name, theme.GREEN)
            except OSError as exc:
                send("Could not save it: %s" % (exc.strerror or exc), theme.RED)
        threading.Thread(target=work, daemon=True, name="recording-copy").start()

    def _copied(self):
        if not hasattr(self, "_copies"):
            self._copies = WorkerInbox(self, lambda words, color: self.window().toast(words, color, 6))
        return self._copies

    def open_folder(self):
        folder = self.library.folder
        folder.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve()))):
            self.window().toast(str(folder))

    def delete(self):
        row = self.row
        if row is None:
            return
        self.stop()
        self._drawing.set()
        try:
            live = self.window().pages["Waterfall"]
            if live.playing and Path(live.playing) == Path(row["path"]):
                live.stop()
        except (AttributeError, KeyError):
            pass
        try:
            self.library.delete(row["name"])
        except OSError as exc:
            self.window().toast("Could not delete it: %s" % (exc.strerror or exc), theme.RED, 6)
            return
        self.reader.discard = True          # a list read before this still has it
        place = self.list.currentRow()
        self.rows = [r for r in self.rows if r is not row]
        self.row = None
        self._fill()
        if self.list.count():
            self.list.setCurrentRow(min(place, self.list.count() - 1))

    def set_shape(self, shape):
        super().set_shape(shape)
        down = shape == "narrow"
        self.body.setDirection(QBoxLayout.Direction.TopToBottom if down else QBoxLayout.Direction.LeftToRight)
        self.picture.setMinimumHeight(48 if shape == "short" else 84)
