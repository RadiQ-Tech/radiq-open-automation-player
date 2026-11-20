"""Tools › RadiQ Online ads (and the status bar's RadiQ Online menu): every ad RadiQ Online lists for the station, as kept
on this PC (GET /api/online/ads), like RadiQ Bridge's Ads window: a search, the types, whether each is downloaded (or
why not), its client, length, size and when it came, how often it is booked this week and when it plays next. The
selected one's details, Listen on the headphones (never on air), View script for a mention, Open the folder; Sync now
and the sync's state at the bottom, kept up to date while the window is open."""
import html
import os
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

import theme

TYPES = {"jingle": "Jingle", "mention": "Mention", "program": "Program"}
FILTERS = [("", "All"), ("jingle", "Jingles"), ("mention", "Mentions"), ("program", "Programs"), ("booked", "Booked this week"),
           ("not_ready", "Not ready")]
AD_ROLE = Qt.ItemDataRole.UserRole


def length_text(seconds):
    if seconds is None:
        return "—"
    seconds = int(seconds + 0.5)   # 12.5 s is 0:13 (round() would give 0:12)
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds < 3600 else f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def size_text(size):
    if not size:
        return "—"
    return f"{size / (1024 * 1024):.1f} MB" if size >= 1024 * 1024 else f"{max(1, size // 1024)} KB"


def when_text(stamp):
    """"Today 16:00", "Tomorrow 08:00", "Mon 23 Nov 08:00"."""
    try:
        at = datetime.fromisoformat((stamp or "")[:19])
    except ValueError:
        return "—"
    days = (at.date() - datetime.now().date()).days
    day = "Today" if days == 0 else "Tomorrow" if days == 1 else "Yesterday" if days == -1 else at.strftime("%a %d %b")
    return f"{day} {at.strftime('%H:%M')}"


def state_text(ad):
    """(short text, colour, the reason in words) for an ad's state."""
    state = ad.get("state")
    if state == "ready":
        return "✓ Downloaded" if ad.get("category") != "program" else "✓ Found", theme.GREEN, (
            "On this PC: it airs even without internet." if ad.get("category") != "program" else "Its recording is on this PC.")
    if state == "problem":
        return "⚠ Not downloaded", theme.RED, f"It couldn't be downloaded: {ad.get('problem')}. It is tried again at each sync."
    if state == "waiting":
        return "⟳ To download", theme.AMBER, "Booked this week: it downloads with the next sync."
    if state == "missing":
        return "⚠ Not found", theme.RED, ("Its recording isn't where RadiQ Online says it is on this PC: "
                                         f"{ad.get('file') or '—'}")
    return "Not booked", theme.TEXT_DIM, "Not booked this week: it downloads once it is booked in a break."


class OnlineAdsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.ads = []
        self.shown = []
        self.category = ""
        self.listening = None
        self.setWindowTitle("RadiQ Online ads")
        self.resize(1100, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        names = QVBoxLayout()
        title = QLabel("RadiQ Online ads")
        title.setStyleSheet(f"font-size: 15pt; font-weight: 600; color: {theme.TEXT_STRONG};")
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        names.addWidget(title)
        names.addWidget(self.summary)
        top.addLayout(names, 1)
        tools = QVBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search title or client")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(260)
        self.search.textChanged.connect(lambda _t: self.fill())
        tools.addWidget(self.search, 0, Qt.AlignmentFlag.AlignRight)
        chips = QHBoxLayout()
        chips.setSpacing(4)
        self.chips = QButtonGroup(self)
        for key, label in FILTERS:
            chip = QPushButton(label)
            chip.setCheckable(True)
            chip.setChecked(key == "")
            chip.setStyleSheet(f"QPushButton {{ padding: 4px 12px; border-radius: 12px; }}"
                               f"QPushButton:checked {{ background-color: {theme.BLUE}; color: #FFFFFF; border-color: {theme.BLUE}; }}")
            chip.clicked.connect(lambda _c, key=key: self.choose_filter(key))
            self.chips.addButton(chip)
            chips.addWidget(chip)
        tools.addLayout(chips)
        top.addLayout(tools)
        layout.addLayout(top)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Ad", "Type", "Length", "On this PC", "Booked", "Next"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 80), (2, 60), (3, 130), (4, 70), (5, 120)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self.show_selected)
        self.table.doubleClicked.connect(lambda _i: self.open_selected())
        self.empty = QLabel("")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("muted")
        self.list_stack = QStackedWidget()
        self.list_stack.addWidget(self.table)
        self.list_stack.addWidget(self.empty)

        self.details = QStackedWidget()
        self.details.setMinimumWidth(300)
        pick = QLabel("Select an ad to see its details,\nlisten to it or view its script.")
        pick.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pick.setObjectName("muted")
        self.details.addWidget(pick)
        page = QWidget()
        side = QVBoxLayout(page)
        side.setContentsMargins(18, 8, 8, 8)
        self.ad_title = QLabel()
        self.ad_title.setWordWrap(True)
        self.ad_title.setStyleSheet(f"font-size: 13pt; font-weight: 600; color: {theme.TEXT_STRONG};")
        self.ad_client = QLabel()
        self.ad_client.setObjectName("muted")
        side.addWidget(self.ad_title)
        side.addWidget(self.ad_client)
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {theme.BORDER}; border: none;")
        side.addSpacing(4)
        side.addWidget(line)
        side.addSpacing(4)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        self.fields = {}
        for key, label in (("type", "Type"), ("length", "Length"), ("state", "On this PC"), ("size", "Size"),
                           ("downloaded", "Came"), ("booked", "Booked"), ("next", "Plays next"), ("file", "File")):
            value = QLabel()
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.fields[key] = value
            form.addRow(label, value)
        side.addLayout(form)
        side.addStretch(1)
        self.listen_note = QLabel("")
        self.listen_note.setWordWrap(True)
        self.listen_note.setOpenExternalLinks(False)
        self.listen_note.linkActivated.connect(lambda _l: self.window.show_options("Output"))
        self.listen_note.hide()
        side.addWidget(self.listen_note)
        row = QHBoxLayout()
        self.listen_button = QPushButton("Listen")
        self.listen_button.setToolTip("Plays it on the headphones output (Options › Output), never on air")
        self.listen_button.clicked.connect(self.toggle_listen)
        self.script_button = QPushButton("View script")
        self.script_button.clicked.connect(self.open_selected)
        self.folder_button = QPushButton("Show the file")
        self.folder_button.clicked.connect(self.show_file)
        row.addWidget(self.listen_button)
        row.addWidget(self.script_button)
        row.addStretch(1)
        row.addWidget(self.folder_button)
        side.addLayout(row)
        self.details.addWidget(page)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.list_stack)
        splitter.addWidget(self.details)
        splitter.setSizes([760, 320])
        layout.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.sync_line = QLabel("")
        self.sync_line.setWordWrap(True)
        bottom.addWidget(self.sync_line, 1)
        self.sync_button = QPushButton("Sync now")
        self.sync_button.setToolTip("Ask RadiQ Online now for new ads and bookings (the player asks every few minutes by itself)")
        self.sync_button.clicked.connect(self.sync_now)
        open_folder = QPushButton("Open the ads folder")
        open_folder.clicked.connect(self.open_folder)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for widget in (self.sync_button, open_folder, close):
            bottom.addWidget(widget)
        layout.addLayout(bottom)

        self.folder = ""
        self.syncing_seen = False
        self.timer = QTimer(self)   # the sync's state, and the list again after a sync
        self.timer.timeout.connect(self.watch)
        self.timer.start(1500)
        self.load()
        self.watch()

    # --- the list ---

    def load(self):
        self.window.api.call("GET", "/online/ads", done=self.loaded)

    def loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.ads = []
            if "no GET" in str(error):   # an engine older than this window (the ads list came in 0.19.1)
                self.empty.setText("The engine running is older than this window and can't list the ads." + chr(10) +
                                   "Close the player and open it again (or update it).")
            else:
                self.empty.setText(f"The engine didn't answer: {error or 'no answer'}")
            self.list_stack.setCurrentIndex(1)
            return
        self.ads = answer.get("ads") or []
        self.folder = answer.get("folder") or ""
        booked = [a for a in self.ads if a.get("booked_week")]
        ready = [a for a in booked if a.get("state") == "ready"]
        kinds = {}
        for ad in self.ads:
            kinds[ad.get("category")] = kinds.get(ad.get("category"), 0) + 1
        parts = [f"{len(self.ads)} ad{'s' if len(self.ads) != 1 else ''}"]
        parts += [f"{kinds[k]} {TYPES[k].lower()}{'s' if kinds[k] != 1 else ''}" for k in TYPES if kinds.get(k)]
        colour = theme.GREEN if len(ready) == len(booked) else theme.AMBER
        parts.append(f"<span style='color:{colour}'>{len(ready)} of {len(booked)} booked this week on this PC</span>")
        self.summary.setText("  ·  ".join(parts))
        self.fill()

    def choose_filter(self, key):
        self.category = key
        self.fill()

    def wanted(self, ad):
        word = self.search.text().strip().lower()
        if word and word not in (ad.get("title") or "").lower() and word not in (ad.get("client") or "").lower():
            return False
        if self.category == "booked":
            return bool(ad.get("booked_week"))
        if self.category == "not_ready":
            return ad.get("state") in ("problem", "waiting", "missing")
        return not self.category or ad.get("category") == self.category

    def fill(self):
        chosen = self.selected()
        chosen_id = chosen.get("id") if chosen else None
        # booked ones first (the soonest to play at the top), then the rest by title
        self.shown = sorted((a for a in self.ads if self.wanted(a)),
                            key=lambda a: (a.get("next") is None, a.get("next") or "", (a.get("title") or "").lower()))
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.shown))
        again = None
        for row, ad in enumerate(self.shown):
            text, colour, why = state_text(ad)
            client = f"  ·  {ad['client']}" if ad.get("client") else ""
            cells = [(f"{ad.get('title')}{client}", None), (TYPES.get(ad.get("category"), ad.get("category") or ""), None),
                     (length_text(ad.get("seconds")), None), (text, colour),
                     (f"{ad['booked_week']}×" if ad.get("booked_week") else "—", None),
                     (when_text(ad.get("next")) if ad.get("next") else "—", None)]
            for column, (value, cell_colour) in enumerate(cells):
                item = QTableWidgetItem(value)
                item.setData(AD_ROLE, ad.get("id"))
                if cell_colour:
                    item.setForeground(QColor(cell_colour))
                if column == 0:
                    item.setToolTip(value)   # the whole name, when the column cuts it short
                elif column == 3:
                    item.setToolTip(why)
                elif column == 4:
                    item.setToolTip("Times it is booked in this week's breaks")
                self.table.setItem(row, column, item)
            if ad.get("id") == chosen_id:
                again = row
        self.table.blockSignals(False)
        if again is not None:
            self.table.selectRow(again)
        else:
            self.table.clearSelection()
            self.show_selected()
        if self.shown:
            self.list_stack.setCurrentIndex(0)
        else:
            self.empty.setText("No ads match this search." if self.ads else
                               "No ads yet.\nThey come from RadiQ Online with the next sync.")
            self.list_stack.setCurrentIndex(1)

    def selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.shown[rows[0].row()] if rows and rows[0].row() < len(self.shown) else None

    # --- the selected ad ---

    def show_selected(self):
        ad = self.selected()
        if ad is None:
            self.details.setCurrentIndex(0)
            return
        self.ad_title.setText(ad.get("title") or "")
        self.ad_client.setText(ad.get("client") or "No client named")
        text, colour, why = state_text(ad)
        self.fields["type"].setText(TYPES.get(ad.get("category"), ad.get("category") or ""))
        self.fields["length"].setText(length_text(ad.get("seconds")))
        self.fields["state"].setText(f"<span style='color:{colour}'>{html.escape(text)}</span><br>{html.escape(why)}")
        self.fields["size"].setText(size_text(ad.get("size")))
        self.fields["downloaded"].setText(when_text(ad.get("downloaded")) if ad.get("downloaded") else "—")
        self.fields["booked"].setText(f"{ad['booked_week']} time{'s' if ad['booked_week'] != 1 else ''} this week"
                                      if ad.get("booked_week") else "Not this week")
        self.fields["next"].setText(when_text(ad.get("next")) if ad.get("next") else "—")
        file = ad.get("file") or ""
        self.fields["file"].setText(os.path.basename(file) or "—")
        self.fields["file"].setToolTip(file)
        here = ad.get("state") == "ready"
        sound = here and Path(file).suffix.lower() not in (".pdf", ".txt")
        self.listen_button.setVisible(sound)
        self.script_button.setVisible(here and not sound)
        self.folder_button.setEnabled(here)
        self.stop_listening()
        self.details.setCurrentIndex(1)

    def open_selected(self):
        ad = self.selected()
        if not ad or ad.get("state") != "ready":
            return
        if Path(ad.get("file") or "").suffix.lower() in (".pdf", ".txt"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(ad["file"]))
        else:
            self.toggle_listen()

    def toggle_listen(self):
        ad = self.selected()
        if self.listening:
            self.stop_listening()
            return
        if not ad:
            return

        def started(answer, error):
            if error:
                if "headphones" in str(error):
                    self.tell(f"<span style='color:{theme.AMBER}'>⚠ No headphones output is set. Listening plays on a "
                              "second sound output, so nothing goes on air.</span> "
                              f"<a href='options' style='color:{theme.CYAN}'>Choose headphones…</a>")
                else:
                    self.tell(f"<span style='color:{theme.AMBER}'>⚠ {html.escape(str(error))}</span>")
                return
            self.tell("")
            self.listening = ad.get("file")
            self.listen_button.setText("■  Stop")

        self.window.api.call("POST", "/preview", {"file": ad.get("file"), "from": 0, "raw": True}, started)

    def stop_listening(self):
        if self.listening:
            self.window.api.call("POST", "/preview/stop", {})
        self.listening = None
        self.listen_button.setText("Listen")

    def tell(self, text):
        self.listen_note.setText(text)
        self.listen_note.setVisible(bool(text))

    def show_file(self):
        ad = self.selected()
        file = (ad or {}).get("file") or ""
        if Path(file).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(file).parent)))

    def open_folder(self):
        if self.folder and Path(self.folder).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder))

    # --- the sync ---

    def sync_now(self):
        self.window.api.call("POST", "/online/sync", {})
        self.sync_line.setText(f"<span style='color:{theme.CYAN}'>⟳ Syncing with RadiQ Online…</span>")

    def watch(self):
        def got(answer, error):
            state = (answer or {}).get("state") if isinstance(answer, dict) else None
            if error or not state:
                return
            if not state.get("enabled"):
                self.sync_line.setText(f"<span style='color:{theme.TEXT_DIM}'>○ RadiQ Online isn't linked to this player "
                                       "(Options › RadiQ Online).</span>")
                self.sync_button.setEnabled(False)
                return
            self.sync_button.setEnabled(not state.get("syncing"))
            self.sync_line.setText(sync_text(state))
            if state.get("syncing"):
                self.syncing_seen = True
            elif self.syncing_seen:   # a sync just ended: the list as it left it
                self.syncing_seen = False
                self.load()

        self.window.api.call("GET", "/online", done=got)

    def done(self, result):
        self.timer.stop()
        self.stop_listening()
        super().done(result)


STEP_TEXT = {"profile": "the station's profile", "clients": "the clients", "ads": "the ads", "week": "this week's breaks",
             "programs": "the programs timetable", "downloads": "downloading the ads"}


def sync_text(state, short=False):
    """The sync in a line: what it is doing now, or when it last synced and what it brought (the status bar: short)."""
    if state.get("syncing"):
        step = STEP_TEXT.get(state.get("step") or "", "")
        downloads = state.get("downloads")
        if state.get("step") == "downloads" and downloads:
            step = f"downloading ads {min(downloads[0] + 1, downloads[1])} of {downloads[1]}"
        text = f"⟳ Syncing RadiQ Online{': ' + step if step else '…'}"
        return text if short else f"<span style='color:{theme.CYAN}'>{html.escape(text)}</span>"
    when = (state.get("last_sync") or "")[11:16]
    if state.get("error"):
        text = f"⚠ RadiQ Online: {state['error']}"
        if short:
            return "⚠ RadiQ Online: not synced" + (f" since {when}" if when else "")
        return (f"<span style='color:{theme.AMBER}'>{html.escape(text)}</span>"
                + (f" The breaks from the last sync ({when}) still air." if when else ""))
    if not when:
        return "○ RadiQ Online: not synced yet" if short else f"<span style='color:{theme.TEXT_DIM}'>○ Not synced yet</span>"
    new = fresh_news(state)
    if short:
        return f"● RadiQ Online · synced {when}" + (f" · {len(new)} new" if new else "")
    line = f"<span style='color:{theme.GREEN}'>● Synced {when}</span>"
    if state.get("message"):
        line += f" — {html.escape(state['message'])}"
    return line


def fresh_news(state, minutes=10):
    """The new events the last sync brought, if it brought them in the last `minutes`."""
    try:
        at = datetime.fromisoformat(state.get("new_at") or "").replace(tzinfo=None)
    except ValueError:
        return []
    return state.get("new_events") or [] if (datetime.now() - at).total_seconds() < minutes * 60 else []
