"""RadiQ Player studio window: what's on air, the queue, timed events and the play log.

It only talks to the engine's local API; the audio never depends on this window, so closing it (or
a crash) doesn't stop the music.

    python window/radiq_player_window.py [--api http://127.0.0.1:9310]

The engine's address and key are read from its config.json (listen, password) unless given. When the
engine isn't running, the window starts it under its watchdog (radiq-engine --supervise), detached:
it goes on when the window closes.
"""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QByteArray, Qt, QTimer, QUrl
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                             QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSlider, QTabWidget,
                             QTableWidget, QTableWidgetItem, QTimeEdit, QVBoxLayout, QWidget)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_API = "http://127.0.0.1:9310"
AUDIO_FILTER = "Audio and playlists (*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.mp4 *.aiff *.aif *.m3u *.m3u8 *.pls);;All files (*)"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
ENGINE_NAME = "radiq-engine.exe" if sys.platform == "win32" else "radiq-engine"


def engine_data_dir():
    # the engine's default data folder (engine/src/config.rs default_data_dir)
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "RadiQ Player"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RadiQ Player"
    return Path.home() / ".local" / "share" / "radiq-player"


def engine_config():
    try:
        return json.loads((engine_data_dir() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def engine_exe():
    # next to this window (the package), else the development builds
    for candidate in (Path(sys.executable).parent / ENGINE_NAME, ROOT / "engine" / "target" / "release" / ENGINE_NAME,
                      ROOT / "engine" / "target" / "debug" / ENGINE_NAME):
        if candidate.exists():
            return candidate
    return None


def run_quietly(args):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, capture_output=True, text=True, creationflags=flags, timeout=15)

STYLE = """
QWidget { background: #14171c; color: #e6e9ef; font-family: 'Segoe UI', sans-serif; font-size: 10pt; }
QPushButton { background: #232831; border: 1px solid #2f3540; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #2b313c; }
QPushButton#play { background: #2563eb; border-color: #2563eb; font-weight: bold; }
QPushButton#stop { color: #f87171; }
QTabWidget::pane { border: 1px solid #2a2f38; border-radius: 6px; }
QTabBar::tab { background: #1b1f26; padding: 7px 16px; border-top-left-radius: 6px; border-top-right-radius: 6px; }
QTabBar::tab:selected { background: #232831; }
QTableWidget, QListWidget { background: #181b21; alternate-background-color: #1c2027; border: none; }
QHeaderView::section { background: #1f242c; border: none; padding: 5px; color: #9aa3b2; }
QProgressBar { background: #232831; border: none; border-radius: 4px; height: 8px; }
QProgressBar::chunk { border-radius: 4px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #00c8f5, stop:1 #7c3aed); }
QLabel#title { font-size: 20pt; font-weight: 600; }
QLabel#clock { font-size: 22pt; font-weight: 300; color: #9aa3b2; }
QLabel#muted { color: #8b93a1; }
QLabel#badge { background: #232831; border-radius: 9px; padding: 2px 10px; }
"""


def clock_text(seconds):
    seconds = max(0, int(round(seconds or 0)))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


class Api:
    """The engine's API, asynchronously: callbacks get the parsed JSON (or None and the error)."""

    def __init__(self, base, key=None):
        self.base = base.rstrip("/") + "/api"
        self.key = key
        self.net = QNetworkAccessManager()

    def call(self, method, path, body=None, done=None):
        request = QNetworkRequest(QUrl(self.base + path))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setTransferTimeout(3000)
        if self.key:
            request.setRawHeader(b"X-RadiQ-Key", self.key.encode())
        data = QByteArray(json.dumps(body).encode()) if body is not None else QByteArray()
        reply = self.net.sendCustomRequest(request, method.encode(), data)

        def finished():
            payload, error = None, None
            raw = bytes(reply.readAll())
            try:
                payload = json.loads(raw) if raw else None
            except ValueError:
                error = "the engine sent something unreadable"
            if reply.error() != QNetworkReply.NetworkError.NoError and payload is None:
                error = reply.errorString()
            elif isinstance(payload, dict) and "error" in payload:
                error = payload["error"]
            reply.deleteLater()
            if done:
                done(payload, error)

        reply.finished.connect(finished)


class FoldersDialog(QDialog):
    """The music library's folders."""

    def __init__(self, folders, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Music folders")
        self.resize(560, 320)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("The library holds the audio files in these folders and their subfolders."))
        self.list = QListWidget()
        self.list.addItems(folders)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        add = QPushButton("Add folder…")
        add.clicked.connect(self.add)
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a music folder")
        if folder:
            self.list.addItem(os.path.normpath(folder))

    def folders(self):
        return [self.list.item(i).text() for i in range(self.list.count())]


class EventDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New timed event")
        self.files = []
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.time = QTimeEdit()
        self.time.setDisplayFormat("HH:mm:ss")
        self.time.setTime(datetime.now().replace(second=0, microsecond=0).time())
        self.day_boxes = [QCheckBox(day) for day in DAYS]
        days = QHBoxLayout()
        for box in self.day_boxes:
            box.setChecked(True)
            days.addWidget(box)
        self.hard = QCheckBox("Start exactly on time (fade out what's playing)")
        self.hard.setChecked(True)
        self.files_label = QLabel("No files")
        self.files_label.setObjectName("muted")
        pick = QPushButton("Choose files…")
        pick.clicked.connect(self.pick)
        form.addRow("Name", self.name)
        form.addRow("Time", self.time)
        form.addRow("Days", days)
        form.addRow("", self.hard)
        form.addRow("Plays", pick)
        form.addRow("", self.files_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def pick(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Files to play", "", AUDIO_FILTER)
        if files:
            self.files = [os.path.normpath(f) for f in files]
            self.files_label.setText("\n".join(Path(f).name for f in self.files))
            if not self.name.text():
                self.name.setText(Path(self.files[0]).stem)

    def event(self):
        return {
            "name": self.name.text().strip() or "Event",
            "time": self.time.time().toString("HH:mm:ss"),
            "days": [i + 1 for i, box in enumerate(self.day_boxes) if box.isChecked()],
            "files": self.files,
            "hard": self.hard.isChecked(),
        }


class StudioWindow(QMainWindow):
    def __init__(self, api_base, key=None):
        super().__init__()
        self.api = Api(api_base, key)
        self.engine_process = None
        self.tried_start = False
        self.status = {}
        self.setWindowTitle("RadiQ Player")
        self.resize(1100, 720)
        self.build()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        self.timer.start(250)
        self.lists_timer = QTimer(self)
        self.lists_timer.timeout.connect(self.refresh_lists)
        self.lists_timer.start(2000)
        self.refresh_status()
        self.refresh_lists()

    # --- layout ---

    def build(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 14, 18, 14)

        top = QHBoxLayout()
        left = QVBoxLayout()
        self.state = QLabel("…")
        self.state.setObjectName("badge")
        self.title = QLabel("Nothing on air")
        self.title.setObjectName("title")
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("muted")
        state_row = QHBoxLayout()
        state_row.addWidget(self.state)
        state_row.addStretch()
        left.addLayout(state_row)
        left.addWidget(self.title)
        left.addWidget(self.subtitle)
        top.addLayout(left, 1)
        right = QVBoxLayout()
        self.clock = QLabel("")
        self.clock.setObjectName("clock")
        self.clock.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.next_event = QLabel("")
        self.next_event.setObjectName("muted")
        self.next_event.setAlignment(Qt.AlignmentFlag.AlignRight)
        right.addWidget(self.clock)
        right.addWidget(self.next_event)
        top.addLayout(right)
        layout.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        layout.addWidget(self.progress)
        times = QHBoxLayout()
        self.elapsed = QLabel("0:00")
        self.remaining = QLabel("-0:00")
        self.next_label = QLabel("")
        self.next_label.setObjectName("muted")
        times.addWidget(self.elapsed)
        times.addStretch()
        times.addWidget(self.next_label)
        times.addStretch()
        times.addWidget(self.remaining)
        layout.addLayout(times)

        controls = QHBoxLayout()
        for text, name, slot in (("▶  Play", "play", self.play), ("❚❚  Pause", "pause", self.pause),
                                 ("■  Stop", "stop", self.stop), ("⏭  Next", "next", self.next)):
            button = QPushButton(text)
            button.setObjectName(name)
            button.clicked.connect(slot)
            controls.addWidget(button)
        controls.addStretch()
        controls.addWidget(QLabel("Crossfade"))
        self.crossfade = QDoubleSpinBox()
        self.crossfade.setRange(0.0, 6.0)
        self.crossfade.setSingleStep(0.5)
        self.crossfade.setSuffix(" s")
        self.crossfade.editingFinished.connect(lambda: self.api.call("POST", "/crossfade", {"value": self.crossfade.value()}, self.after))
        controls.addWidget(self.crossfade)
        controls.addSpacing(12)
        controls.addWidget(QLabel("Volume"))
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(140)
        self.volume.sliderReleased.connect(lambda: self.api.call("POST", "/volume", {"value": self.volume.value()}, self.after))
        controls.addWidget(self.volume)
        layout.addLayout(controls)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_queue(), "Queue")
        self.tabs.addTab(self.build_library(), "Library")
        self.tabs.addTab(self.build_events(), "Timed events")
        self.tabs.addTab(self.build_played(), "Played")
        layout.addWidget(self.tabs, 1)
        bottom = QHBoxLayout()
        self.footer = QLabel("")
        self.footer.setObjectName("muted")
        bottom.addWidget(self.footer, 1)
        label = "Start with Windows" if sys.platform == "win32" else "Start when I log in"
        self.start_with_windows = QCheckBox(label)
        self.start_with_windows.setToolTip("Start the engine (with its watchdog) when you log in, so it plays without this window")
        self.start_with_windows.toggled.connect(self.set_start_with_windows)
        bottom.addWidget(self.start_with_windows)
        layout.addLayout(bottom)
        self.setCentralWidget(root)
        self.show_start_with_windows()
        self.tabs.currentChanged.connect(lambda _: self.library_tab_shown())

    def build_queue(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.queue_list = QListWidget()
        self.queue_list.setAlternatingRowColors(True)
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.queue_list)
        row = QHBoxLayout()
        for text, slot in (("Add files…", lambda: self.add_files(False)), ("Play next…", lambda: self.add_files(True)),
                           ("Remove", self.remove_queued), ("Clear", self.clear_queue)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        return page

    def build_library(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        self.library_search = QLineEdit()
        self.library_search.setPlaceholderText("Search artist, title, album or file…")
        self.library_search.setClearButtonEnabled(True)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self.refresh_library)
        self.library_search.textChanged.connect(lambda _: self.search_timer.start())
        top.addWidget(self.library_search, 1)
        self.library_info = QLabel("")
        self.library_info.setObjectName("muted")
        top.addWidget(self.library_info)
        layout.addLayout(top)
        self.library_table = QTableWidget(0, 4)
        self.library_table.setHorizontalHeaderLabels(["Artist", "Title", "Length", "File"])
        header = self.library_table.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.library_table.setColumnWidth(0, 220)
        self.library_table.setColumnWidth(1, 300)
        self.library_table.setColumnWidth(2, 70)
        self.library_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.library_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.library_table.verticalHeader().hide()
        self.library_table.setAlternatingRowColors(True)
        self.library_table.doubleClicked.connect(lambda _: self.queue_from_library(False))
        layout.addWidget(self.library_table)
        row = QHBoxLayout()
        for text, slot in (("Add to queue", lambda: self.queue_from_library(False)), ("Play next", lambda: self.queue_from_library(True)),
                           ("Music folders…", self.edit_folders), ("Rescan", self.rescan_library)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        self.library_loaded = False
        self.library_scanning = False
        return page

    def build_events(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.events_table = QTableWidget(0, 5)
        self.events_table.setHorizontalHeaderLabels(["Time", "Days", "Name", "Start", "Plays"])
        self.events_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.events_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.events_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.events_table.verticalHeader().hide()
        self.events_table.setAlternatingRowColors(True)
        layout.addWidget(self.events_table)
        row = QHBoxLayout()
        for text, slot in (("New event…", self.new_event), ("Run now", self.run_event), ("Delete", self.delete_event)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        return page

    def build_played(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.played_table = QTableWidget(0, 3)
        self.played_table.setHorizontalHeaderLabels(["Started", "Title", "Event"])
        self.played_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.played_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.played_table.verticalHeader().hide()
        self.played_table.setAlternatingRowColors(True)
        layout.addWidget(self.played_table)
        return page

    # --- engine ---

    def start_engine(self):
        # under its watchdog and detached from this window, so it goes on when the window closes
        self.tried_start = True
        exe = engine_exe()
        if exe is None:
            self.footer.setText("The engine isn't running and wasn't found next to this window.")
            return
        options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        if sys.platform == "win32":
            detached = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                self.engine_process = subprocess.Popen([str(exe), "--supervise"], creationflags=detached | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
            except OSError:
                self.engine_process = subprocess.Popen([str(exe), "--supervise"], creationflags=detached, **options)
        else:
            self.engine_process = subprocess.Popen([str(exe), "--supervise"], start_new_session=True, **options)
        self.footer.setText(f"Started the engine: {exe}")

    def set_start_with_windows(self, on):
        exe = engine_exe()
        if exe is None:
            return
        result = run_quietly([str(exe), "service", "install" if on else "uninstall"])
        if result.returncode != 0:
            QMessageBox.warning(self, "Start with Windows", result.stderr.strip() or "It couldn't be changed.")
        self.show_start_with_windows()

    def show_start_with_windows(self):
        exe = engine_exe()
        try:
            installed = exe is not None and run_quietly([str(exe), "service", "status"]).stdout.strip() == "installed"
        except (OSError, subprocess.SubprocessError):
            installed = False
        self.start_with_windows.blockSignals(True)
        self.start_with_windows.setChecked(installed)
        self.start_with_windows.setEnabled(exe is not None)
        self.start_with_windows.blockSignals(False)

    def after(self, _payload, error):
        if error:
            self.footer.setText(f"⚠ {error}")
        self.refresh_status()
        self.refresh_lists()

    def refresh_status(self):
        self.clock.setText(datetime.now().strftime("%H:%M:%S"))
        self.api.call("GET", "/status", done=self.show_status)

    def show_status(self, status, error):
        if error or not status:
            self.state.setText("ENGINE OFFLINE")
            self.state.setStyleSheet("background:#7f1d1d;")
            if not self.tried_start:
                self.start_engine()
            return
        self.status = status
        state = status.get("state", "")
        self.state.setText(state.upper())
        self.state.setStyleSheet({"playing": "background:#14532d;", "paused": "background:#78350f;"}.get(state, "background:#232831;"))
        now = status.get("now_playing")
        if now:
            self.title.setText(now.get("title") or "")
            event = f"  ·  {now['event_name']}" if now.get("event_name") else ""
            self.subtitle.setText(f"{now.get('file', '')}{event}")
            duration = now.get("duration") or 0
            self.progress.setValue(int(1000 * (now.get("position") or 0) / duration) if duration else 0)
            self.elapsed.setText(clock_text(now.get("position")))
            self.remaining.setText("-" + clock_text(now.get("remaining")))
        else:
            self.title.setText("Nothing on air")
            self.subtitle.setText("")
            self.progress.setValue(0)
            self.elapsed.setText("0:00")
            self.remaining.setText("-0:00")
        upcoming = status.get("next")
        self.next_label.setText(f"Next: {upcoming['title']}" if upcoming else "")
        event = status.get("next_event")
        self.next_event.setText(f"{'Hard' if event['hard'] else 'Soft'} event \"{event['name']}\" in {clock_text(event['in_seconds'])}"
                                if event else "No timed events")
        if not self.volume.isSliderDown():
            self.volume.setValue(int(status.get("volume") or 0))
        if not self.crossfade.hasFocus():
            self.crossfade.setValue(float(status.get("crossfade_seconds") or 0))
        problems = []
        if status.get("last_error"):
            problems.append(f"⚠ {status['last_error']}")
        if status.get("underruns"):
            problems.append(f"{status['underruns']} frames played late")
        self.footer.setText("   ".join(problems) or f"Output: {status.get('output')}  ·  {status.get('sample_rate')} Hz  ·  engine {status.get('version')}")

    def library_tab_shown(self):
        if self.tabs.currentIndex() == 1 and not self.library_loaded:
            self.refresh_library()

    def refresh_library(self):
        search = self.library_search.text().strip()
        path = "/library?limit=2000" + (f"&search={QUrl.toPercentEncoding(search).data().decode()}" if search else "")
        self.api.call("GET", path, done=self.show_library)

    def show_library(self, library, error):
        if error or not library:
            if error:
                self.library_info.setText(f"⚠ {error}")
            return
        self.library_loaded = True
        self.library_scanning = library.get("scanning", False)
        tracks = library.get("tracks", [])
        self.library_table.setRowCount(len(tracks))
        for row, track in enumerate(tracks):
            artist = track.get("artist") or ""
            title = track.get("title") or (track["display"] if not artist else "")
            seconds = track.get("seconds")
            cells = [artist, title, clock_text(seconds) if seconds else "", track["path"]]
            for column, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, track["path"])
                self.library_table.setItem(row, column, cell)
        shown = f"{library['total']} of {library['count']}" if library["total"] != library["count"] else f"{library['count']}"
        text = f"{shown} tracks" + (f"  ·  scanning… {library.get('scanned', 0)} files" if self.library_scanning else "")
        if not library.get("folders"):
            text = "No music folders yet: add them with Music folders…"
        missing = (library.get("last_scan") or {}).get("missing_folders") or []
        if missing:
            text += "  ·  ⚠ not found: " + ", ".join(missing)
        if library["total"] > len(tracks):
            text += f"  ·  first {len(tracks)} shown, search to narrow"
        self.library_info.setText(text)

    def selected_library_files(self):
        rows = sorted({index.row() for index in self.library_table.selectedIndexes()})
        return [self.library_table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in rows]

    def queue_from_library(self, next_up):
        files = self.selected_library_files()
        if files:
            self.api.call("POST", "/queue", {"files": files, "next": next_up}, self.after)
            self.footer.setText(f"{len(files)} added {'to play next' if next_up else 'to the queue'}")

    def edit_folders(self):
        def got(folders, error):
            if error:
                QMessageBox.warning(self, "Music folders", error)
                return
            dialog = FoldersDialog(folders or [], self)
            if dialog.exec():
                self.api.call("POST", "/library/folders", {"folders": dialog.folders()}, lambda *_: self.refresh_library())
        self.api.call("GET", "/library/folders", done=got)

    def rescan_library(self):
        self.api.call("POST", "/library/scan", {}, lambda *_: self.refresh_library())

    def refresh_lists(self):
        if self.library_scanning:
            self.refresh_library()
        self.api.call("GET", "/queue", done=self.show_queue)
        self.api.call("GET", "/events", done=self.show_events)
        self.api.call("GET", "/played?limit=200", done=self.show_played)

    def show_queue(self, queue, error):
        if error or queue is None:
            return
        selected = {item.data(Qt.ItemDataRole.UserRole) for item in self.queue_list.selectedItems()}
        self.queue_list.clear()
        for entry in queue:
            item = QListWidgetItem(entry["title"] + (f"   ·  {entry['event_name']}" if entry.get("event_name") else ""))
            item.setToolTip(entry["file"])
            item.setData(Qt.ItemDataRole.UserRole, entry["id"])
            self.queue_list.addItem(item)
            item.setSelected(entry["id"] in selected)

    def show_events(self, events, error):
        if error or events is None:
            return
        self.events = events
        table = self.events_table
        table.setRowCount(len(events))
        for row, event in enumerate(sorted(events, key=lambda e: e["time"])):
            days = event.get("days") or []
            cells = [event["time"], "Every day" if not days or len(days) == 7 else " ".join(DAYS[d - 1] for d in days),
                     event["name"], "Exactly" if event.get("hard", True) else "After the song",
                     ", ".join(Path(f).name for f in event.get("files", []))]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, event["id"])
                table.setItem(row, column, item)

    def show_played(self, played, error):
        if error or played is None:
            return
        table = self.played_table
        table.setRowCount(len(played))
        for row, play in enumerate(played):
            started = play["start_time"].replace("T", " ")
            for column, text in enumerate((started, play["title"], play.get("event_name") or "")):
                item = QTableWidgetItem(text)
                item.setToolTip(play["file"])
                table.setItem(row, column, item)

    # --- actions ---

    def play(self):
        self.api.call("POST", "/play", {}, self.after)

    def pause(self):
        self.api.call("POST", "/pause", {}, self.after)

    def stop(self):
        if QMessageBox.question(self, "Stop", "Stop playing? The station goes silent.") == QMessageBox.StandardButton.Yes:
            self.api.call("POST", "/stop", {}, self.after)

    def next(self):
        self.api.call("POST", "/next", {}, self.after)

    def add_files(self, next_up):
        files, _ = QFileDialog.getOpenFileNames(self, "Add to the queue", "", AUDIO_FILTER)
        if files:
            self.api.call("POST", "/queue", {"files": [os.path.normpath(f) for f in files], "next": next_up}, self.after)

    def remove_queued(self):
        for item in self.queue_list.selectedItems():
            self.api.call("DELETE", f"/queue/{item.data(Qt.ItemDataRole.UserRole)}", None, self.after)

    def clear_queue(self):
        if QMessageBox.question(self, "Clear the queue", "Remove everything waiting in the queue?") == QMessageBox.StandardButton.Yes:
            self.api.call("POST", "/queue/clear", {}, self.after)

    def selected_event(self):
        items = self.events_table.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None

    def new_event(self):
        dialog = EventDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            event = dialog.event()
            if not event["files"]:
                QMessageBox.warning(self, "New timed event", "Choose at least one file to play.")
                return
            self.api.call("POST", "/events", event, self.after)

    def run_event(self):
        event_id = self.selected_event()
        if event_id is not None:
            self.api.call("POST", f"/events/{event_id}/run", {}, self.after)

    def delete_event(self):
        event_id = self.selected_event()
        if event_id is not None and QMessageBox.question(self, "Delete event", "Delete this timed event?") == QMessageBox.StandardButton.Yes:
            self.api.call("DELETE", f"/events/{event_id}", None, self.after)


def main():
    args = sys.argv[1:]
    config = engine_config()
    listen = (config.get("listen") or "").replace("0.0.0.0", "127.0.0.1")
    configured = f"http://{listen}" if listen else DEFAULT_API
    api = args[args.index("--api") + 1] if "--api" in args else os.environ.get("RADIQ_PLAYER_API", configured)
    key = os.environ.get("RADIQ_PLAYER_KEY") or config.get("password") or None
    app = QApplication(sys.argv)
    app.setApplicationName("RadiQ Player")
    app.setStyleSheet(STYLE)
    window = StudioWindow(api, key)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
