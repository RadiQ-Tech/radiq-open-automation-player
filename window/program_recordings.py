"""Tools › Program recordings: whole shows recorded as they air (the engine's `aircheck` shows: GET/POST
/api/program-recordings). The recordings a day at a time (Listen, Open the folder, what played in each), and the
settings: on or off, the station's own shows (name, start, end, days), RadiQ Online's timetable, what is recorded (what
the player plays, or an input: the desk's program out, with the presenter's mic), the quality and the days kept."""
from html import escape
from pathlib import Path

from datetime import datetime, timedelta

from PyQt6.QtCore import QEvent, QTime, QTimer, Qt, QUrl
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                             QTimeEdit, QVBoxLayout, QWidget)
from PyQt6.QtWidgets import QApplication, QFrame

import studio
import theme

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SPLITS = [(0, "One file for the whole show"), (15, "A file every 15 minutes"), (30, "A file every 30 minutes"),
          (60, "A file every 60 minutes")]
QUALITY = [(64, "64 kbps (30 MB an hour)"), (96, "96 kbps (45 MB an hour)"), (128, "128 kbps (60 MB an hour)")]


def time_text(hhmm):
    """"06:00" -> "6:00 AM"."""
    try:
        h, m = (int(x) for x in str(hhmm)[:5].split(":"))
    except ValueError:
        return str(hhmm)
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def span_text(started, seconds=None, minutes=None):
    """A recording's or show's time: "6:00 AM to 9:00 AM" (from its start and its length)."""
    try:
        start = datetime.fromisoformat(str(started)[:19])
    except ValueError:
        return ""
    if minutes is not None:
        seconds = minutes * 60
    begin = time_text(start.strftime("%H:%M"))
    if seconds is None:
        return begin
    return f"{begin} to {time_text((start + timedelta(seconds=round(float(seconds)))).strftime('%H:%M'))}"


def days_text(days):
    days = sorted(set(days or []))
    if not days or days == list(range(1, 8)):
        return "Every day"
    if days == [1, 2, 3, 4, 5]:
        return "Mon to Fri"
    if days == [6, 7]:
        return "Sat and Sun"
    return ", ".join(DAY_NAMES[d - 1] for d in days if 1 <= d <= 7)


def show_text(show):
    return f"{time_text(show.get('start'))} to {time_text(show.get('end'))}, {days_text(show.get('days')).lower()}"


def button(text, slot, icon=None):
    b = QPushButton(text)
    if icon:
        b.setIcon(theme.icon(icon))
    b.setAutoDefault(False)
    b.clicked.connect(slot)
    return b


class ShowDialog(QDialog):
    """A show of the station's own: its name, start and end (an end before the start runs past midnight), its days."""

    def __init__(self, parent, show=None):
        super().__init__(parent)
        show = show or {}
        self.setWindowTitle("Edit a show" if show else "Add a show")
        self.setMinimumWidth(560)
        form = QFormLayout(self)
        form.setContentsMargins(18, 16, 18, 14)
        form.setVerticalSpacing(12)
        self.name = QLineEdit(show.get("name", ""))
        self.name.setPlaceholderText("e.g. The Morning Show")
        form.addRow("Name", self.name)
        self.start, self.end = QTimeEdit(), QTimeEdit()
        for edit, value, default in ((self.start, show.get("start"), "06:00"), (self.end, show.get("end"), "09:00")):
            edit.setDisplayFormat("h:mm AP")
            edit.setMinimumWidth(130)
            edit.setTime(QTime.fromString((value or default)[:5], "HH:mm"))
        times = QHBoxLayout()
        times.addWidget(self.start)
        times.addSpacing(6)
        times.addWidget(QLabel("to"))
        times.addSpacing(6)
        times.addWidget(self.end)
        times.addStretch()
        form.addRow("Time", times)
        days = QHBoxLayout()
        self.days = []
        ticked = set(show.get("days") or range(1, 8))
        for number, name in enumerate(DAY_NAMES, 1):
            box = QCheckBox(name)
            box.setChecked(number in ticked)
            self.days.append(box)
            days.addWidget(box)
        form.addRow("Days", days)
        note = QLabel("A show ending after midnight (10 PM to 2 AM) is recorded to its end the next morning.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        form.addRow(note)
        self.error = QLabel("")
        self.error.setStyleSheet(f"color:{theme.RED}")
        self.error.hide()
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.check)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def value(self):
        days = [n for n, box in enumerate(self.days, 1) if box.isChecked()]
        return {"name": self.name.text().strip(), "start": self.start.time().toString("HH:mm"),
                "end": self.end.time().toString("HH:mm"), "days": [] if len(days) == 7 else days}

    def check(self):
        v = self.value()
        why = ("Give the show a name" if not v["name"] else "It ends when it starts" if v["start"] == v["end"]
               else "Tick at least one day" if not any(b.isChecked() for b in self.days) else "")
        if why:
            self.error.setText("⚠ " + why)
            self.error.show()
            return
        self.accept()


class ProgramRecordingsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Program recordings")
        screen = (window.screen() if window else None) or QApplication.primaryScreen()
        high = screen.availableGeometry().height() - 60 if screen else 700
        self.resize(900, max(480, min(700, high)))
        self.answer = {}
        self.shows = []
        layout = QVBoxLayout(self)
        self.state = QLabel("")
        self.state.setTextFormat(Qt.TextFormat.RichText)
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_list(), "Recordings")
        self.tabs.addTab(self.build_settings(), "Shows and settings")
        layout.addWidget(self.tabs, 1)
        # the footer: Save (and whether it is saved) on the settings tab only, beside Close at the right
        bottom = QHBoxLayout()
        bottom.addWidget(self.saved_note)
        bottom.addStretch(1)
        bottom.addWidget(self.save_button)
        self.close_button = close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        self.tabs.currentChanged.connect(lambda _: self.footer())
        self.footer()
        self.load(None)
        # today's list kept up to date while it is in view (a show being recorded grows; a new one appears)
        self.refresh = QTimer(self)
        self.refresh.timeout.connect(self.reload_today)
        self.refresh.start(10000)

    def reload_today(self):
        if self.isVisible() and self.tabs.currentIndex() == 0 and self.day.currentData() == datetime.now().date().isoformat():
            self.load(self.day.currentData())

    def footer(self):
        on_settings = self.tabs.currentIndex() == 1
        self.save_button.setVisible(on_settings)
        self.saved_note.setVisible(on_settings)

    # --- the recordings
    def build_list(self):
        page = QWidget()
        column = QVBoxLayout(page)
        top = QHBoxLayout()
        top.addWidget(QLabel("Day"))
        self.day = QComboBox()
        self.day.setMinimumWidth(150)
        self.day.currentIndexChanged.connect(lambda _: self.load(self.day.currentData()))
        top.addWidget(self.day)
        top.addStretch()
        top.addWidget(button("Open the folder", self.open_folder, "folder"))
        column.addLayout(top)
        # each recording has its own Listen at the end of its row
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time", "Show", "Length", "What played", ""])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        for col, width in ((0, 170), (1, 200), (2, 120), (4, 104)):
            self.table.setColumnWidth(col, width)
        self.table.doubleClicked.connect(lambda _: self.listen())
        column.addWidget(self.table, 1)
        self.table_empty = QLabel("", self.table.viewport())
        self.table_empty.setObjectName("muted")
        self.table_empty.setWordWrap(True)
        self.table_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table.viewport().installEventFilter(self)
        self.list_note = QLabel("")
        self.list_note.setObjectName("muted")
        self.list_note.setWordWrap(True)
        column.addWidget(self.list_note)
        return page

    def load(self, day):
        self.window.api.call("GET", "/program-recordings" + (f"?date={day}" if day else ""), done=self.loaded)

    def loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.state.setText(f"⚠ The engine didn't answer: {error or 'no answer'}")
            return
        first = not self.answer
        self.answer = answer
        days = sorted(set(answer.get("days") or []) | {answer.get("date")}, reverse=True)
        self.day.blockSignals(True)
        if [self.day.itemData(i) for i in range(self.day.count())] != days:
            self.day.clear()
            for d in days:
                self.day.addItem(d, d)
        self.day.setCurrentIndex(max(0, self.day.findData(answer.get("date"))))
        self.day.blockSignals(False)
        rows = answer.get("recordings") or []
        chosen = self.chosen_file() if self.table.selectedItems() else None
        self.table.setRowCount(len(rows))
        for r, take in enumerate(rows):
            items = take.get("items") or []
            each = "\n".join(f"{studio.length_text(i.get('at_seconds'))}   {i.get('title') or Path(i.get('file') or '').name}" for i in items)
            seconds = take.get("seconds")
            if take.get("recording"):
                # its .json is written each minute: while it records, its length is from its start to now
                try:
                    seconds = max(seconds or 0, (datetime.now() - datetime.fromisoformat(take.get("started"))).total_seconds())
                except (TypeError, ValueError):
                    pass
            length = studio.length_text(seconds) + ("  ● recording" if take.get("recording") else "  ⚠ cut short" if take.get("cut_short") else "")
            played = f"{len(items)} item{'s' if len(items) != 1 else ''}: " + ", ".join(i.get("title") or "" for i in items[:6]) + (" …" if len(items) > 6 else "") if items else ""
            span = span_text(take.get("started"), take.get("seconds"))
            if take.get("recording"):
                span = span_text(take.get("started")) + " to now"
            for col, text in enumerate([span, take.get("name") or "", length, played]):
                cell = QTableWidgetItem(text)
                cell.setData(Qt.ItemDataRole.UserRole, take.get("file"))
                cell.setToolTip(f"Where each starts in the recording:\n{each}" if col == 3 and each else take.get("file") or "")
                if col == 2 and take.get("recording"):
                    cell.setForeground(QColor(theme.RED))
                elif col == 2 and take.get("cut_short"):
                    cell.setForeground(QColor(theme.AMBER))
                    cell.setToolTip("The player stopped or restarted while this was recording: it ends there. "
                                    "The show went on in a new recording when the player was back.")
                self.table.setItem(r, col, cell)
            # the row's own Listen, in a holder so the button keeps its size inside the cell
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(4, 0, 4, 0)
            play = button("Listen", lambda _=False, f=take.get("file"): self.listen(f), "play")
            play.setToolTip(f"Listen to {take.get('name') or 'this recording'}" + (" (so far)" if take.get("recording") else ""))
            play.setFixedHeight(26)
            line.addWidget(play)
            self.table.setCellWidget(r, 4, holder)
            if chosen and take.get("file") == chosen:
                self.table.selectRow(r)
        s = answer.get("settings") or {}
        self.table_empty.setText(self.empty_text(answer))
        self.table_empty.setGeometry(self.table.viewport().rect().adjusted(24, 0, -24, 0))
        self.table_empty.setVisible(not rows)
        self.list_note.setText(f"{len(rows)} recording{'s' if len(rows) != 1 else ''} that day · kept {s.get('keep_days', 14)} days · "
                               f"saved in {answer.get('folder', '')}\nListen plays a recording; point at what played to see where each starts in it.")
        self.show_state()
        if first:
            self.fill_settings(s)
        elif getattr(self, "timetable", None) is not None:
            self.show_timetable(answer)

    def empty_text(self, a):
        s = a.get("settings") or {}
        if a.get("date") and a["date"] != datetime.now().date().isoformat():
            return "No shows were recorded that day."
        if not s.get("enabled"):
            return ("No recordings yet. Recording is off: tick Record shows as they air in Shows and settings, add the station's "
                    "shows, and press Save.")
        if a.get("now"):
            return f"{a['now'].get('name')} is being recorded: it is listed here in a moment."
        if a.get("next"):
            n = a["next"]
            return (f"No recordings yet today. The next show, {n.get('name')}, is recorded from "
                    f"{time_text((n.get('at') or '')[11:16])} and listed here as it airs.")
        return "No recordings yet. Add the station's shows in Shows and settings."

    def show_state(self):
        a = self.answer
        s = a.get("settings") or {}
        ticked = getattr(self, "enabled", None) is not None and self.enabled.isChecked()
        if not s.get("enabled") and ticked:
            text = f"<span style='color:{theme.AMBER}'>○ Not on yet: press Save (Shows and settings) to start recording shows.</span>"
        elif not s.get("enabled"):
            text = f"<span style='color:{theme.TEXT_DIM}'>○ Off: shows aren't recorded. Turn it on in Shows and settings.</span>"
        elif a.get("now"):
            now = a["now"]
            until = f" to {time_text(now['until'][11:16])}" if now.get("until") else ""
            text = (f"<span style='color:{theme.RED}'>● Recording now: <b>{now.get('name')}</b></span>"
                    f" <span style='color:{theme.TEXT_DIM}'>({time_text((now.get('since') or '')[11:16])}{until})</span>")
        elif a.get("next"):
            n = a["next"]
            text = (f"<span style='color:{theme.GREEN}'>● On.</span> Next: <b>{n.get('name')}</b>, "
                    f"{(n.get('at') or '')[:10]}, {span_text(n.get('at'), minutes=n.get('minutes'))}")
        else:
            text = f"<span style='color:{theme.AMBER}'>● On, but no show to record: add the station's shows in Shows and settings.</span>"
        if a.get("note") and a.get("now"):
            text += f"<br><span style='color:{theme.AMBER}'>⚠ {a['note']}</span>"
        self.state.setText(text)

    def chosen_file(self):
        items = self.table.selectedItems()
        if items:
            return items[0].data(Qt.ItemDataRole.UserRole)
        return self.table.item(0, 0).data(Qt.ItemDataRole.UserRole) if self.table.rowCount() == 1 else None

    def listen(self, file=None):
        file = file or self.chosen_file()
        if file:
            QDesktopServices.openUrl(QUrl.fromLocalFile(file))

    def open_folder(self):
        file = self.chosen_file()
        folder = str(Path(file).parent) if file else self.answer.get("folder")
        if folder and Path(folder).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self.list_note.setText("No recordings yet: the folder is made with the first.")

    # --- the settings
    def build_settings(self):
        # the settings scroll on a small screen; Save is in the dialog's footer, always in view
        page = QWidget()
        outer = QVBoxLayout(page)
        scroll = QScrollArea()
        scroll.setObjectName("plain_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("plain_body")
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 8, 0)
        self.enabled = QCheckBox("Record shows as they air")
        self.enabled.setStyleSheet("font-weight:600")
        column.addWidget(self.enabled)
        intro = QLabel("Each show is recorded from its start to its end as MP3 (one file, or a file every 15 to 60 minutes: "
                       "Save as), with a list of every song, ad and jingle in it and the minute it played: for re-runs, "
                       "podcasts, or a sponsor's proof.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        column.addWidget(intro)
        column.addSpacing(8)
        column.addWidget(QLabel("<b>The station's shows</b>"))
        self.shows_table = QTableWidget(0, 3)
        self.shows_table.setHorizontalHeaderLabels(["Show", "Time", "Days"])
        self.shows_table.verticalHeader().hide()
        self.shows_table.verticalHeader().setDefaultSectionSize(30)
        self.shows_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.shows_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.shows_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.shows_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.shows_table.setColumnWidth(1, 200)
        self.shows_table.setColumnWidth(2, 160)
        self.shows_table.doubleClicked.connect(lambda _: self.edit_show())
        self.shows_table.itemSelectionChanged.connect(self.show_buttons)
        self.shows_table.setMinimumHeight(110)
        self.shows_table.setMaximumHeight(150)
        # an empty list says what goes in it (over the table's empty space)
        self.shows_empty = QLabel("No shows yet. Add the station's shows with their times and days, e.g. The Morning Show, "
                                  "6:00 AM to 9:00 AM, Mon to Fri.", self.shows_table.viewport())
        self.shows_empty.setObjectName("muted")
        self.shows_empty.setWordWrap(True)
        self.shows_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.shows_table.viewport().installEventFilter(self)
        column.addWidget(self.shows_table)
        row = QHBoxLayout()
        row.addWidget(button("Add a show…", self.add_show, "plus"))
        self.edit_button = button("Edit…", self.edit_show, "edit")
        self.remove_button = button("Remove", self.remove_show, "trash")
        row.addWidget(self.edit_button)
        row.addWidget(self.remove_button)
        row.addStretch()
        column.addLayout(row)
        self.timetable = QCheckBox("Also record every program in RadiQ Online's timetable")
        self.timetable_note = QLabel("")
        self.timetable_note.setObjectName("muted")
        self.timetable_note.setWordWrap(True)
        self.timetable_note.setTextFormat(Qt.TextFormat.RichText)
        self.timetable_note.linkActivated.connect(self.online_link)
        column.addWidget(self.timetable)
        column.addWidget(self.timetable_note)
        column.addSpacing(8)
        # what is recorded, where it goes, and how: compact, so the whole page fits without scrolling
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.source = QComboBox()
        self.source.setFixedWidth(420)
        self.source.setToolTip("What the player plays has the music, ads and jingles, and a presenter only if their mic goes through "
                               "this player. A presenter on the desk's mic: record an input fed from the desk's program (or record) out.")
        grid.addWidget(QLabel("Record"), 0, 0)
        grid.addWidget(self.source, 0, 1, Qt.AlignmentFlag.AlignLeft)
        source_note = QLabel("A presenter on the mixing desk's mic isn't in what the player plays: connect the desk's program "
                             "(record) output to the PC's line-in and choose that input.")
        source_note.setObjectName("muted")
        source_note.setWordWrap(True)
        grid.addWidget(source_note, 1, 1)
        # where the recordings go: the data folder's "program recordings", or one the station picks (another drive...)
        self.folder = None
        folder_row = QHBoxLayout()
        self.folder_text = QLineEdit()
        self.folder_text.setReadOnly(True)
        folder_row.addWidget(self.folder_text, 1)
        folder_row.addWidget(button("Choose…", self.choose_folder, "folder"))
        self.default_folder = button("Default", self.use_default_folder)
        self.default_folder.setToolTip("The player's own data folder (program recordings)")
        folder_row.addWidget(self.default_folder)
        grid.addWidget(QLabel("Save in"), 2, 0)
        grid.addLayout(folder_row, 2, 1)
        self.split = QComboBox()
        for minutes, text in SPLITS:
            self.split.addItem(text, minutes)
        self.quality = QComboBox()
        for kbps, text in QUALITY:
            self.quality.addItem(text, kbps)
        self.keep = QSpinBox()
        self.keep.setFixedWidth(120)
        self.keep.setRange(1, 365)
        self.keep.setSuffix(" days")
        how = QHBoxLayout()
        how.addWidget(self.split)
        how.addSpacing(14)
        how.addWidget(QLabel("Quality"))
        how.addSpacing(6)
        how.addWidget(self.quality)
        how.addSpacing(14)
        how.addWidget(QLabel("Keep for"))
        how.addSpacing(6)
        how.addWidget(self.keep)
        how.addStretch()
        grid.addWidget(QLabel("Save as"), 3, 0)
        grid.addLayout(how, 3, 1)
        self.split_note = QLabel("")
        self.split_note.setObjectName("muted")
        self.split_note.setWordWrap(True)
        grid.addWidget(self.split_note, 4, 1)
        self.split.currentIndexChanged.connect(lambda _: self.explain_split())
        column.addLayout(grid)
        column.addStretch(1)
        self.saved_note = QLabel("")
        self.saved_note.setObjectName("muted")
        self.save_button = QPushButton("Save")
        self.save_button.setObjectName("primary")
        self.save_button.setAutoDefault(False)
        self.save_button.clicked.connect(self.save)
        self.show_buttons()
        # a change not saved yet is said, and the line at the top follows the tick
        self.filling = False
        self.enabled.toggled.connect(lambda _: self.changed())
        self.timetable.toggled.connect(lambda _: self.changed())
        for box in (self.source, self.quality, self.split):
            box.currentIndexChanged.connect(lambda _: self.changed())
        self.keep.valueChanged.connect(lambda _: self.changed())
        return page

    def changed(self):
        if self.filling:
            return
        self.saved_note.setStyleSheet(f"color:{theme.AMBER}")
        self.saved_note.setText("Not saved yet: press Save.")
        self.show_state()

    def fill_settings(self, s):
        self.filling = True
        try:
            self.fill(s)
        finally:
            self.filling = False

    def fill(self, s):
        a = self.answer
        self.enabled.setChecked(bool(s.get("enabled")))
        self.timetable.setChecked(s.get("timetable", True) is not False)
        self.show_timetable(a)
        self.source.clear()
        self.source.addItem("What the player plays", "")
        for name in a.get("inputs") or []:
            if name != "test-tone" or s.get("source") == "test-tone":
                self.source.addItem(f"Input: {name}", name)
        if s.get("source") and self.source.findData(s.get("source")) < 0:
            self.source.addItem(f"Input: {s['source']} (not found now)", s["source"])
        self.source.setCurrentIndex(max(0, self.source.findData(s.get("source") or "")))
        self.quality.setCurrentIndex(max(0, self.quality.findData(s.get("kbps", 128))))
        self.keep.setValue(int(s.get("keep_days", 14)))
        minutes = int(s.get("split_minutes") or 0)
        if self.split.findData(minutes) < 0:
            self.split.addItem(f"A file every {minutes} minutes", minutes)
        self.split.setCurrentIndex(max(0, self.split.findData(minutes)))
        self.explain_split()
        self.folder = s.get("folder") or None
        self.show_folder()
        self.shows = [dict(x) for x in s.get("shows") or []]
        self.draw_shows()

    def show_timetable(self, a):
        """The line about RadiQ Online's timetable (read again each time the list is: the player may have been linked
        from its links meanwhile)."""
        linked = bool(a.get("linked"))
        self.timetable.setVisible(linked)   # not linked: only the line saying it comes with the link
        programs = a.get("timetable") or []
        self.timetable_note.setText(
            (f"{len(programs)} program{'s' if len(programs) != 1 else ''} in the timetable: "
             + "; ".join(escape(f"{p.get('name')} ({show_text(p)})") for p in programs[:4]) + (" …" if len(programs) > 4 else ""))
            if linked and programs else "RadiQ Online is linked, but its timetable has no programs yet." if linked
            else "Linked to RadiQ Online, this player can also record every program in its timetable by itself. "
                 f"<a href='link' style='color:{theme.CYAN}'>Link this player…</a> &nbsp;·&nbsp; "
                 f"<a href='join' style='color:{theme.CYAN}'>Join RadiQ Online…</a>")

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            if watched is self.shows_table.viewport():
                self.shows_empty.setGeometry(watched.rect().adjusted(24, 0, -24, 0))
            elif watched is self.table.viewport():
                self.table_empty.setGeometry(watched.rect().adjusted(24, 0, -24, 0))
        return super().eventFilter(watched, event)

    def draw_shows(self):
        self.shows.sort(key=lambda x: (x.get("start", ""), x.get("name", "")))
        self.shows_table.setRowCount(len(self.shows))
        for r, show in enumerate(self.shows):
            for col, text in enumerate([show.get("name", ""), f"{time_text(show.get('start'))} to {time_text(show.get('end'))}",
                                        days_text(show.get("days"))]):
                self.shows_table.setItem(r, col, QTableWidgetItem(text))
        self.shows_empty.setGeometry(self.shows_table.viewport().rect().adjusted(24, 0, -24, 0))
        self.shows_empty.setVisible(not self.shows)
        self.show_buttons()

    def chosen_show(self):
        rows = self.shows_table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def show_buttons(self):
        chosen = self.chosen_show() is not None
        self.edit_button.setEnabled(chosen)
        self.remove_button.setEnabled(chosen)

    def add_show(self):
        dialog = ShowDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.shows.append(dialog.value())
            self.draw_shows()
            self.changed()

    def edit_show(self):
        row = self.chosen_show()
        if row is None:
            return
        dialog = ShowDialog(self, self.shows[row])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.shows[row] = dialog.value()
            self.draw_shows()
            self.changed()

    def remove_show(self):
        row = self.chosen_show()
        if row is not None:
            del self.shows[row]
            self.draw_shows()
            self.changed()

    def online_link(self, which):
        """Not linked: the note's links, like the Schedule's banner: Options › RadiQ Online (an account the station has), or
        Join RadiQ Online (the plans and a request). The settings read again after, for the timetable."""
        if which == "link":
            self.window.show_options("RadiQ Online")
        else:
            self.window.show_join()
        self.load(self.day.currentData())

    def explain_split(self):
        minutes = self.split.currentData() or 0
        if not minutes:
            self.split_note.setText("A 3-hour show is one MP3 (about 180 MB at 128 kbps), growing while it airs, finished at its end.")
        else:
            parts = -(-180 // minutes)
            self.split_note.setText(f"A 3-hour show is {parts} MP3s of {minutes} minutes, named \"(part 1)\", \"(part 2)\"…, one after "
                                    f"the other without a gap; each is finished (ready to use) as the next begins.")

    def show_folder(self):
        self.folder_text.setText(self.folder or self.answer.get("default_folder") or self.answer.get("folder") or "")
        self.folder_text.setToolTip(self.folder_text.text())
        self.folder_text.setCursorPosition(0)
        self.default_folder.setEnabled(bool(self.folder))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Save program recordings in", self.folder_text.text())
        if folder:
            self.folder = str(Path(folder))
            self.show_folder()
            self.changed()

    def use_default_folder(self):
        self.folder = None
        self.show_folder()
        self.changed()

    def body(self):
        return {"enabled": self.enabled.isChecked(), "timetable": self.timetable.isChecked(), "shows": self.shows,
                "source": self.source.currentData() or "", "kbps": self.quality.currentData(), "keep_days": self.keep.value(), "split_minutes": self.split.currentData() or 0,
                "folder": self.folder}

    def save(self):
        def done(answer, error):
            if error or not isinstance(answer, dict):
                self.saved_note.setText(f"⚠ Not saved: {error or 'no answer'}")
                self.saved_note.setStyleSheet(f"color:{theme.RED}")
                return
            self.saved_note.setStyleSheet("")
            self.saved_note.setText("Saved." + (" A show on air now is being recorded." if answer.get("now") else ""))
            self.answer = answer
            self.show_state()
            self.load(self.day.currentData())

        self.window.api.call("POST", "/program-recordings/settings", self.body(), done=done)
