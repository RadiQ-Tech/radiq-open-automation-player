"""RadiQ Player studio window: what's on air, the queue, the library, music scheduling, jingle
buttons, timed events and the play log.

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
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                             QGridLayout, QMenu,
                             QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
                             QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar,
                             QPushButton, QSlider, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QTimeEdit,
                             QVBoxLayout, QWidget)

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
QPushButton#play, QPushButton#primary { background: #2563eb; border-color: #2563eb; font-weight: bold; }
QGroupBox { border: 1px solid #2a2f38; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; color: #9aa3b2; }
QComboBox { background: #232831; border: 1px solid #2f3540; border-radius: 4px; padding: 3px 6px; }
QPushButton#stop { color: #f87171; }
QPushButton#mic:checked { background: #b91c1c; border-color: #ef4444; font-weight: bold; }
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
QProgressBar#meter { height: 6px; }
QProgressBar#meter::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22c55e, stop:0.8 #eab308, stop:1 #ef4444); }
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
        # replies waiting, with their callbacks: held here so Python's garbage collector can't free a
        # callback (it and its reply refer to each other) before Qt calls it, which crashed the window
        self.pending = {}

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
            self.pending.pop(id(reply), None)
            reply.deleteLater()
            if done:
                done(payload, error)

        self.pending[id(reply)] = (reply, finished)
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


class CategoryDialog(FoldersDialog):
    """A music category: a name and its folders (inside the music folders)."""

    def __init__(self, name="", folders=(), parent=None):
        super().__init__(list(folders), parent)
        self.setWindowTitle("Music category")
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("e.g. Bongo, Gospel, Jingles")
        layout = self.layout()
        layout.insertWidget(0, QLabel("Name"))
        layout.insertWidget(1, self.name)
        layout.itemAt(2).widget().setText("Its songs are the library's files in these folders (they must be inside the music folders).")

    def accept(self):
        if self.name.text().strip():
            super().accept()


class InputDialog(QDialog):
    """The mic/line input."""

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mic / line input")
        self.resize(520, 220)
        form = QFormLayout(self)
        self.device = QComboBox()
        self.device.addItem("No input", None)
        self.device.addItem("Default input", "")
        for name in info.get("devices", []):
            self.device.addItem(name, name)
        current = info.get("device")
        index = self.device.findData(current) if current is not None else 0
        if current and index < 0:
            self.device.addItem(current, current)
            index = self.device.count() - 1
        self.device.setCurrentIndex(max(index, 0))
        form.addRow("Input", self.device)
        self.gain = QSpinBox()
        self.gain.setRange(-20, 40)
        self.gain.setSuffix(" dB")
        self.gain.setMinimumWidth(100)
        self.gain.setValue(int(info.get("gain_db", 0)))
        form.addRow("Gain", self.gain)
        self.duck = QSpinBox()
        self.duck.setRange(0, 60)
        self.duck.setSuffix(" dB")
        self.duck.setMinimumWidth(100)
        self.duck.setValue(int(round(-info.get("duck_db", -12))))
        form.addRow("Music dips by (mic open)", self.duck)
        error = (info.get("state") or {}).get("error")
        if error:
            note = QLabel(f"⚠ {error}")
            note.setWordWrap(True)
            form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def config(self):
        return {"device": self.device.currentData(), "gain_db": self.gain.value(), "duck_db": -self.duck.value()}


class VoiceTrackDialog(QDialog):
    """Records voice tracks from the input and puts one between two songs."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.api = window.api
        self.setWindowTitle("Voice tracks")
        self.resize(640, 460)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name (e.g. Link into the news)")
        row.addWidget(self.name, 1)
        self.record = QPushButton("●  Record")
        self.record.setObjectName("mic")
        self.record.setCheckable(True)
        self.record.clicked.connect(self.toggle)
        row.addWidget(self.record)
        self.timer_label = QLabel("0:00")
        self.timer_label.setMinimumWidth(50)
        row.addWidget(self.timer_label)
        self.meter = QProgressBar()
        self.meter.setObjectName("meter")
        self.meter.setRange(0, 600)
        self.meter.setTextVisible(False)
        self.meter.setFixedSize(90, 8)
        row.addWidget(self.meter)
        layout.addLayout(row)
        note = QLabel("Recorded from the input set in Mic/line… (the mic doesn't have to be open on air).")
        note.setObjectName("muted")
        layout.addWidget(note)
        self.files = QListWidget()
        self.files.setAlternatingRowColors(True)
        layout.addWidget(self.files, 1)
        form = QHBoxLayout()
        form.addWidget(QLabel("Starts before the song ends"))
        self.before = QDoubleSpinBox()
        self.before.setRange(0, 30)
        self.before.setMinimumWidth(90)
        self.before.setSingleStep(0.5)
        self.before.setSuffix(" s")
        self.before.setValue(2.0)
        form.addWidget(self.before)
        form.addSpacing(12)
        form.addWidget(QLabel("Next song starts before it ends"))
        self.after = QDoubleSpinBox()
        self.after.setRange(0, 30)
        self.after.setMinimumWidth(90)
        self.after.setSingleStep(0.5)
        self.after.setSuffix(" s")
        form.addWidget(self.after)
        form.addStretch()
        layout.addLayout(form)
        row = QHBoxLayout()
        self.place = QLabel("")
        self.place.setObjectName("muted")
        row.addWidget(self.place, 1)
        insert = QPushButton("Put after")
        insert.setObjectName("primary")
        insert.clicked.connect(self.insert)
        row.addWidget(insert)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self.started = None
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(250)
        self.load()
        self.refresh()

    def target(self):
        """The queue item (or the song on air) the voice track goes after: (id, title)."""
        items = self.window.queue_list.selectedItems()
        if items:
            item = items[0]
            return item.data(Qt.ItemDataRole.UserRole), item.text().split("   ·  ")[0]
        now = self.window.status.get("now_playing") or {}
        return now.get("id"), now.get("title")

    def refresh(self):
        mic = self.window.status.get("mic") or {}
        self.meter.setValue(int(max(0, min(600, ((mic.get("level_db") or -100) + 60) * 10))))
        if self.started is not None:
            seconds = (datetime.now() - self.started).total_seconds()
            self.timer_label.setText(clock_text(seconds))
        _, title = self.target()
        self.place.setText(f"Goes after: {title}" if title else "Select a song in the queue (or play one) to put it after")

    def load(self):
        def got(answer, error):
            if error or not answer:
                return
            self.files.clear()
            for track in answer.get("files", []):
                seconds = track.get("seconds")
                item = QListWidgetItem(f"{track.get('name')}   ·  {clock_text(seconds) if seconds else '?'}")
                item.setData(Qt.ItemDataRole.UserRole, track["file"])
                self.files.addItem(item)
            if self.files.count():
                self.files.setCurrentRow(0)
        self.api.call("GET", "/voicetracks", done=got)

    def toggle(self, on):
        if on:
            def started(_answer, error):
                if error:
                    self.record.setChecked(False)
                    QMessageBox.warning(self, "Voice tracks", error)
                    return
                self.started = datetime.now()
                self.record.setText("■  Stop")
            self.api.call("POST", "/voicetracks/record", {"name": self.name.text().strip()}, started)
        else:
            def stopped(_answer, error):
                self.started = None
                self.record.setText("●  Record")
                if error:
                    QMessageBox.warning(self, "Voice tracks", error)
                self.load()
            self.api.call("POST", "/voicetracks/stop", {}, stopped)

    def insert(self):
        item = self.files.currentItem()
        after, title = self.target()
        if not item or after is None:
            return
        body = {"files": [item.data(Qt.ItemDataRole.UserRole)], "after": after,
                "voice_track": {"overlap_before": self.before.value(), "overlap_after": self.after.value()}}

        def done(_answer, error):
            if error:
                QMessageBox.warning(self, "Voice tracks", error)
            else:
                self.window.footer.setText(f"Voice track put after {title}")
            self.window.refresh_lists()
        self.api.call("POST", "/queue", body, done)

    def closeEvent(self, event):
        if self.record.isChecked():
            self.api.call("POST", "/voicetracks/stop", {})
        self.poll.stop()
        super().closeEvent(event)


class StreamDialog(QDialog):
    """Streaming to an Icecast or Shoutcast server."""

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Streaming")
        self.resize(560, 480)
        form = QFormLayout(self)
        self.enabled = QCheckBox("Stream the station")
        self.enabled.setChecked(info.get("enabled", False))
        form.addRow(self.enabled)
        self.kind = QComboBox()
        self.kind.addItem("Icecast", "icecast")
        self.kind.addItem("Shoutcast", "shoutcast")
        self.kind.setCurrentIndex(max(0, self.kind.findData(info.get("kind", "icecast"))))
        self.kind.currentIndexChanged.connect(lambda _: self.show_kind())
        form.addRow("Server", self.kind)
        self.host = QLineEdit(info.get("host", ""))
        self.host.setPlaceholderText("e.g. stream.example.com")
        form.addRow("Address", self.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65534)
        self.port.setMinimumWidth(100)
        self.port.setValue(int(info.get("port", 8000)))
        form.addRow("Port", self.port)
        self.mount = QLineEdit(info.get("mount", "/live"))
        form.addRow("Mount", self.mount)
        self.user = QLineEdit(info.get("user", "source"))
        form.addRow("User", self.user)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("(unchanged)" if info.get("password_set") else "")
        form.addRow("Password", self.password)
        self.bitrate = QComboBox()
        for kbps in (64, 96, 112, 128, 160, 192, 256, 320):
            self.bitrate.addItem(f"{kbps} kbps MP3", kbps)
        self.bitrate.setCurrentIndex(max(0, self.bitrate.findData(info.get("bitrate", 128))))
        form.addRow("Quality", self.bitrate)
        self.name = QLineEdit(info.get("name", ""))
        form.addRow("Station name", self.name)
        self.genre = QLineEdit(info.get("genre", ""))
        form.addRow("Genre", self.genre)
        self.description = QLineEdit(info.get("description", ""))
        form.addRow("Description", self.description)
        self.url = QLineEdit(info.get("url", ""))
        form.addRow("Website", self.url)
        self.public = QCheckBox("List it in the server's public directory")
        self.public.setChecked(info.get("public", False))
        form.addRow(self.public)
        state = info.get("state") or {}
        if state.get("connected"):
            form.addRow(QLabel(f"● Connected since {(state.get('since') or '').replace('T', ' ')}"))
        elif state.get("error"):
            note = QLabel(f"⚠ {state['error']}")
            note.setWordWrap(True)
            form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.form = form
        self.show_kind()

    def show_kind(self):
        icecast = self.kind.currentData() == "icecast"
        for widget in (self.mount, self.user):
            widget.setEnabled(icecast)

    def config(self):
        config = {"enabled": self.enabled.isChecked(), "kind": self.kind.currentData(), "host": self.host.text().strip(), "port": self.port.value(),
                  "mount": self.mount.text().strip() or "/live", "user": self.user.text().strip() or "source", "bitrate": self.bitrate.currentData(),
                  "name": self.name.text().strip(), "genre": self.genre.text().strip(), "description": self.description.text().strip(),
                  "url": self.url.text().strip(), "public": self.public.isChecked()}
        if self.password.text():
            config["password"] = self.password.text()
        return config


class SilenceDialog(QDialog):
    """The dead-air alarm: when the station is silent while it should be playing."""

    def __init__(self, alert, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Silence alarm")
        self.resize(620, 300)
        form = QFormLayout(self)
        self.enabled = QCheckBox("Watch for dead air while playing")
        self.enabled.setChecked(alert.get("enabled", True))
        form.addRow(self.enabled)
        self.seconds = QSpinBox()
        self.seconds.setRange(2, 600)
        self.seconds.setSuffix(" s")
        self.seconds.setMinimumWidth(100)
        self.seconds.setValue(int(alert.get("seconds", 10)))
        form.addRow("Alarm after", self.seconds)
        self.threshold = QSpinBox()
        self.threshold.setRange(-90, -10)
        self.threshold.setSuffix(" dB")
        self.threshold.setMinimumWidth(100)
        self.threshold.setValue(int(alert.get("threshold_db", -50)))
        form.addRow("Silence is quieter than", self.threshold)
        self.skip = QCheckBox("Skip the silent song")
        self.skip.setChecked(alert.get("skip", True))
        form.addRow(self.skip)
        row = QHBoxLayout()
        self.fallback = QLineEdit(alert.get("fallback") or "")
        self.fallback.setPlaceholderText("A file, playlist or folder played when nothing is left")
        row.addWidget(self.fallback, 1)
        for text, folder in (("File…", False), ("Folder…", True)):
            button = QPushButton(text)
            button.clicked.connect(lambda _, folder=folder: self.choose(folder))
            row.addWidget(button)
        form.addRow("Fallback", row)
        self.webhook = QLineEdit(alert.get("webhook") or "")
        self.webhook.setPlaceholderText("https://… (POST of JSON; or a GET with {message} in it, e.g. a Telegram bot)")
        form.addRow("Tell this address", self.webhook)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def choose(self, folder):
        if folder:
            path = QFileDialog.getExistingDirectory(self, "Fallback folder")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Fallback file", "", AUDIO_FILTER)
        if path:
            self.fallback.setText(os.path.normpath(path))

    def alert(self):
        return {"enabled": self.enabled.isChecked(), "seconds": self.seconds.value(), "threshold_db": self.threshold.value(),
                "skip": self.skip.isChecked(), "fallback": self.fallback.text().strip() or None, "webhook": self.webhook.text().strip() or None}


def clock_at(music, day, hour):
    """The clock that runs on `day` (1-7) at `hour`, as the engine decides: the first rule, else the default."""
    for rule in music.get("grid", []):
        if (not rule.get("days") or day in rule["days"]) and (not rule.get("hours") or hour in rule["hours"]):
            return rule["clock"]
    return music.get("default_clock")


def grid_rules(cells, default):
    """The week grid ({(day, hour): clock}) as rules: one per clock and set of hours, with its days."""
    rules = []
    for clock in sorted({c for c in cells.values() if c and c != default}):
        by_day = {}
        for (day, hour), name in cells.items():
            if name == clock:
                by_day.setdefault(day, set()).add(hour)
        groups = {}
        for day, hours in by_day.items():
            groups.setdefault(tuple(sorted(hours)), []).append(day)
        for hours, days in sorted(groups.items(), key=lambda g: min(g[1])):
            rules.append({"days": [] if len(days) == 7 else sorted(days), "hours": [] if len(hours) == 24 else list(hours), "clock": clock})
    return rules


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
        self.load_carts()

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
        controls.addSpacing(12)
        self.mic = QPushButton("🎙  Mic")
        self.mic.setObjectName("mic")
        self.mic.setCheckable(True)
        self.mic.setToolTip("Open or close the mic (Ctrl+M); the music dips while it is open")
        self.mic.clicked.connect(lambda on: self.api.call("POST", "/input/open", {"value": on}, self.mic_switched))
        controls.addWidget(self.mic)
        self.mic_meter = QProgressBar()
        self.mic_meter.setObjectName("meter")
        self.mic_meter.setRange(0, 600)
        self.mic_meter.setTextVisible(False)
        self.mic_meter.setFixedSize(70, 8)
        self.mic_meter.setToolTip("Mic level")
        controls.addWidget(self.mic_meter)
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
        controls.addSpacing(12)
        self.meter = QProgressBar()
        self.meter.setObjectName("meter")
        self.meter.setRange(0, 600)  # -60 to 0 dBFS, in tenths
        self.meter.setTextVisible(False)
        self.meter.setFixedSize(110, 8)
        self.meter.setToolTip("Output level")
        controls.addWidget(self.meter)
        layout.addLayout(controls)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_queue(), "Queue")
        self.tabs.addTab(self.build_library(), "Library")
        self.tabs.addTab(self.build_music(), "Music")
        self.tabs.addTab(self.build_carts(), "Jingles")
        self.tabs.addTab(self.build_events(), "Timed events")
        self.tabs.addTab(self.build_played(), "Played")
        layout.addWidget(self.tabs, 1)
        bottom = QHBoxLayout()
        self.footer = QLabel("")
        self.footer.setObjectName("muted")
        bottom.addWidget(self.footer, 1)
        self.stream_label = QLabel("")
        bottom.addWidget(self.stream_label)
        streaming = QPushButton("Streaming…")
        streaming.clicked.connect(self.edit_stream)
        bottom.addWidget(streaming)
        mic_setup = QPushButton("Mic/line…")
        mic_setup.clicked.connect(self.edit_input)
        bottom.addWidget(mic_setup)
        silence = QPushButton("Silence alarm…")
        silence.clicked.connect(self.edit_silence)
        bottom.addWidget(silence)
        label = "Start with Windows" if sys.platform == "win32" else "Start when I log in"
        self.start_with_windows = QCheckBox(label)
        self.start_with_windows.setToolTip("Start the engine (with its watchdog) when you log in, so it plays without this window")
        self.start_with_windows.toggled.connect(self.set_start_with_windows)
        bottom.addWidget(self.start_with_windows)
        layout.addLayout(bottom)
        self.setCentralWidget(root)
        self.show_start_with_windows()
        self.tabs.currentChanged.connect(lambda _: self.library_tab_shown())
        self.tabs.currentChanged.connect(lambda index: index == 2 and self.load_music())
        for n in range(1, 13):
            QShortcut(QKeySequence(f"F{n}"), self, activated=lambda n=n: self.press_cart(n))
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self.mic.click)

    def build_queue(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.queue_list = QListWidget()
        self.queue_list.setAlternatingRowColors(True)
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.queue_list)
        row = QHBoxLayout()
        for text, slot in (("Add files…", lambda: self.add_files(False)), ("Play next…", lambda: self.add_files(True)),
                           ("Remove", self.remove_queued), ("Clear", self.clear_queue), ("Voice track…", self.voice_tracks)):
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

    def build_music(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        self.music_on = QCheckBox("Fill the queue automatically from the hour clocks")
        self.music_on.setToolTip("While playing, the queue is kept topped up with songs; RadiQ's events still cut in")
        self.music_on.clicked.connect(lambda on: self.api.call("POST", "/music/enabled", {"value": on}, self.music_saved))
        top.addWidget(self.music_on)
        top.addStretch()
        self.music_info = QLabel("")
        self.music_info.setObjectName("muted")
        top.addWidget(self.music_info)
        layout.addLayout(top)

        columns = QHBoxLayout()
        # categories
        box = QGroupBox("Categories")
        inner = QVBoxLayout(box)
        self.category_list = QListWidget()
        self.category_list.doubleClicked.connect(lambda _: self.edit_category())
        inner.addWidget(self.category_list)
        row = QHBoxLayout()
        for text, slot in (("Add…", self.add_category), ("Edit…", self.edit_category), ("Remove", self.remove_category)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        inner.addLayout(row)
        columns.addWidget(box, 1)
        # clocks and their slots
        box = QGroupBox("Hour clocks")
        inner = QVBoxLayout(box)
        self.clock_list = QListWidget()
        self.clock_list.currentRowChanged.connect(lambda _: self.show_slots())
        self.clock_list.setMaximumHeight(110)
        inner.addWidget(self.clock_list)
        row = QHBoxLayout()
        for text, slot in (("New…", self.new_clock), ("Rename…", self.rename_clock), ("Delete", self.delete_clock)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        inner.addLayout(row)
        inner.addWidget(QLabel("Plays in turn, round and round through the hour:"))
        self.slot_list = QListWidget()
        inner.addWidget(self.slot_list)
        row = QHBoxLayout()
        self.slot_category = QComboBox()
        self.slot_category.setMinimumWidth(150)
        row.addWidget(self.slot_category, 1)
        for text, slot in (("Add", self.add_slot), ("Remove", self.remove_slot), ("↑", lambda: self.move_slot(-1)), ("↓", lambda: self.move_slot(1))):
            button = QPushButton(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        inner.addLayout(row)
        columns.addWidget(box, 1)
        # the week
        box = QGroupBox("Week: which clock runs when")
        inner = QVBoxLayout(box)
        self.week = QTableWidget(24, 7)
        self.week.setHorizontalHeaderLabels(DAYS)
        self.week.setVerticalHeaderLabels([f"{h:02d}" for h in range(24)])
        self.week.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.week.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.week.verticalHeader().setDefaultSectionSize(18)
        inner.addWidget(self.week)
        row = QHBoxLayout()
        self.week_clock = QComboBox()
        row.addWidget(self.week_clock, 1)
        button = QPushButton("Set for the selected hours")
        button.clicked.connect(self.set_week_cells)
        row.addWidget(button)
        inner.addLayout(row)
        columns.addWidget(box, 3)
        layout.addLayout(columns, 1)

        row = QHBoxLayout()
        form = QFormLayout()
        self.default_clock = QComboBox()
        self.default_clock.setMinimumWidth(170)
        self.default_clock.setToolTip("For the hours the week leaves empty")
        form.addRow("Other hours", self.default_clock)
        row.addLayout(form)
        form = QFormLayout()
        self.song_gap = QSpinBox()
        self.song_gap.setMinimumWidth(130)
        self.song_gap.setRange(0, 7 * 24 * 60)
        self.song_gap.setSuffix(" min")
        form.addRow("Same song again after", self.song_gap)
        row.addLayout(form)
        form = QFormLayout()
        self.artist_gap = QSpinBox()
        self.artist_gap.setMinimumWidth(130)
        self.artist_gap.setRange(0, 24 * 60)
        self.artist_gap.setSuffix(" min")
        form.addRow("Same artist again after", self.artist_gap)
        row.addLayout(form)
        form = QFormLayout()
        self.keep_queued = QSpinBox()
        self.keep_queued.setMinimumWidth(80)
        self.keep_queued.setRange(1, 20)
        form.addRow("Songs kept in the queue", self.keep_queued)
        row.addLayout(form)
        row.addStretch()
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self.save_music)
        row.addWidget(save)
        layout.addLayout(row)
        self.music = {}
        return page

    def build_carts(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        hint = QLabel("Click to play, click again to stop  ·  right-click to set a button  ·  F1-F12 play buttons 1-12")
        hint.setObjectName("muted")
        top.addWidget(hint)
        top.addStretch()
        top.addWidget(QLabel("Music dips by"))
        self.duck = QSpinBox()
        self.duck.setRange(0, 40)
        self.duck.setSuffix(" dB")
        self.duck.setMinimumWidth(100)
        self.duck.setToolTip("How much quieter the music gets while a jingle plays (0 = not at all)")
        self.duck.editingFinished.connect(self.save_carts)
        top.addWidget(self.duck)
        stop = QPushButton("■  Stop all")
        stop.setObjectName("stop")
        stop.clicked.connect(lambda: self.api.call("POST", "/carts/stop", {}, lambda *_: self.load_carts()))
        top.addWidget(stop)
        layout.addLayout(top)
        grid = QGridLayout()
        grid.setSpacing(8)
        self.cart_buttons = {}
        for n in range(1, 25):
            button = QPushButton()
            button.setMinimumHeight(74)
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda _, n=n: self.cart_menu(n))
            button.clicked.connect(lambda _, n=n: self.press_cart(n))
            grid.addWidget(button, (n - 1) // 6, (n - 1) % 6)
            self.cart_buttons[n] = button
        layout.addLayout(grid)
        layout.addStretch()
        self.carts = {}
        self.carts_playing = []
        self.draw_carts({})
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
        level = max(status.get("level_db") or [-100])
        self.meter.setValue(int(max(0, min(600, (level + 60) * 10))))
        stream = status.get("stream") or {}
        if stream.get("enabled"):
            self.stream_label.setText("● Streaming" if stream.get("connected") else "● Stream down")
            self.stream_label.setStyleSheet("color: #22c55e;" if stream.get("connected") else "color: #ef4444;")
            self.stream_label.setToolTip(stream.get("error") or f"Connected since {(stream.get('since') or '').replace('T', ' ')}")
        else:
            self.stream_label.setText("")
        mic = status.get("mic") or {}
        if not self.mic.isDown():
            self.mic.setChecked(bool(mic.get("open")))
        self.mic.setEnabled(bool(mic.get("input")) or bool(mic.get("open")))
        self.mic.setToolTip(f"Open or close the mic (Ctrl+M): {mic.get('input')}" if mic.get("input")
                            else f"No input: {mic.get('error')}" if mic.get("error") else "No input set: Mic/line… below")
        self.mic_meter.setValue(int(max(0, min(600, ((mic.get("level_db") or -100) + 60) * 10))))
        playing = status.get("carts_playing") or []
        if playing or self.carts_playing:
            self.load_carts()
        self.carts_playing = playing
        state = status.get("state", "")
        if (status.get("silence") or {}).get("alarm"):
            self.state.setText("DEAD AIR")
            self.state.setStyleSheet("background:#b91c1c; font-weight: bold;")
        else:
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

    def voice_tracks(self):
        dialog = VoiceTrackDialog(self)
        dialog.setModal(False)
        dialog.show()

    def mic_switched(self, _answer, error):
        if error:
            self.footer.setText(f"⚠ {error}")
        self.refresh_status()

    def edit_input(self):
        def got(info, error):
            if error:
                QMessageBox.warning(self, "Mic / line input", error)
                return
            dialog = InputDialog(info or {}, self)
            if dialog.exec():
                self.api.call("POST", "/input", dialog.config(), self.input_saved)
        self.api.call("GET", "/input", done=got)

    def input_saved(self, answer, error):
        if error:
            QMessageBox.warning(self, "Mic / line input", error)
            return
        state = (answer or {}).get("state") or {}
        self.footer.setText(f"Input: {state.get('input')}" if state.get("input") else f"⚠ input: {state.get('error')}" if state.get("error") else "No input")

    def edit_stream(self):
        def got(info, error):
            if error:
                QMessageBox.warning(self, "Streaming", error)
                return
            dialog = StreamDialog(info or {}, self)
            if dialog.exec():
                self.footer.setText("Connecting the stream…")
                self.api.call("POST", "/stream", dialog.config(), self.stream_saved)
        self.api.call("GET", "/stream", done=got)

    def stream_saved(self, _answer, error):
        if error:
            QMessageBox.warning(self, "Streaming", error)
        else:
            self.footer.setText("Streaming saved")

    def edit_silence(self):
        def got(alert, error):
            if error:
                QMessageBox.warning(self, "Silence alarm", error)
                return
            dialog = SilenceDialog(alert or {}, self)
            if dialog.exec():
                self.api.call("POST", "/silence", dialog.alert(), self.silence_saved)
        self.api.call("GET", "/silence", done=got)

    def silence_saved(self, _answer, error):
        if error:
            QMessageBox.warning(self, "Silence alarm", error)
        else:
            self.footer.setText("Silence alarm saved")

    # --- jingle buttons ---

    def load_carts(self):
        self.api.call("GET", "/carts", done=self.show_carts)

    def show_carts(self, answer, error):
        if error or not answer:
            return
        self.carts = {c["button"]: c for c in answer.get("carts", [])}
        if not self.duck.hasFocus():
            self.duck.setValue(int(round(-answer.get("duck_db", -8))))
        self.draw_carts(self.carts)

    def draw_carts(self, carts):
        for n, button in self.cart_buttons.items():
            cart = carts.get(n)
            if not cart:
                button.setText(f"{n}\n(empty)")
                button.setToolTip("Right-click or click to choose a file")
                button.setStyleSheet("color: #5b6270; border-style: dashed;")
                continue
            name = cart.get("name") or Path(cart["file"]).stem
            key = f"F{n}  " if n <= 12 else ""
            text = f"{key}{name}"
            color = cart.get("color") or "#232831"
            if cart.get("playing"):
                text += f"\n▶ {clock_text(cart.get('remaining') or 0)}"
                style = f"background: {color}; border: 3px solid #22c55e; font-weight: bold;"
            else:
                style = f"background: {color};"
            button.setText(text)
            button.setToolTip(cart["file"])
            button.setStyleSheet(style)

    def press_cart(self, n):
        cart = self.carts.get(n)
        if not cart:
            self.choose_cart_file(n)
        elif cart.get("playing"):
            self.api.call("POST", f"/carts/{n}/stop", {}, lambda *_: self.load_carts())
        else:
            self.api.call("POST", f"/carts/{n}/play", {}, self.cart_pressed)

    def cart_pressed(self, _answer, error):
        if error:
            self.footer.setText(f"⚠ {error}")
        self.load_carts()

    def cart_menu(self, n):
        menu = QMenu(self)
        menu.addAction("Choose file…", lambda: self.choose_cart_file(n))
        if n in self.carts:
            menu.addAction("Rename…", lambda: self.rename_cart(n))
            menu.addAction("Color…", lambda: self.color_cart(n))
            menu.addSeparator()
            menu.addAction("Clear", lambda: self.clear_cart(n))
        menu.exec(self.cart_buttons[n].mapToGlobal(self.cart_buttons[n].rect().center()))

    def choose_cart_file(self, n):
        path, _ = QFileDialog.getOpenFileName(self, f"Jingle for button {n}", "", AUDIO_FILTER)
        if path:
            old = self.carts.get(n, {})
            self.carts[n] = {"button": n, "name": old.get("name") or Path(path).stem, "file": os.path.normpath(path), "color": old.get("color")}
            self.save_carts()

    def rename_cart(self, n):
        name, ok = QInputDialog.getText(self, "Rename", f"Name of button {n}:", text=self.carts[n].get("name", ""))
        if ok:
            self.carts[n]["name"] = name.strip()
            self.save_carts()

    def color_cart(self, n):
        color = QColorDialog.getColor(QColor(self.carts[n].get("color") or "#232831"), self, "Button color")
        if color.isValid():
            self.carts[n]["color"] = color.name()
            self.save_carts()

    def clear_cart(self, n):
        self.carts.pop(n, None)
        self.save_carts()

    def save_carts(self):
        carts = [{k: c[k] for k in ("button", "name", "file", "color") if c.get(k) is not None} for c in sorted(self.carts.values(), key=lambda c: c["button"])]
        self.api.call("POST", "/carts", {"duck_db": -self.duck.value(), "carts": carts}, self.carts_saved)

    def carts_saved(self, answer, error):
        if error:
            QMessageBox.warning(self, "Jingle buttons", error)
            self.load_carts()
            return
        self.show_carts(answer, None)

    # --- music scheduling ---

    def load_music(self):
        self.api.call("GET", "/music", done=self.show_music)

    def show_music(self, music, error):
        if error or not music:
            if error:
                self.music_info.setText(f"⚠ {error}")
            return
        self.music = music
        self.music_on.setChecked(music.get("enabled", False))
        self.song_gap.setValue(music.get("song_separation_minutes", 180))
        self.artist_gap.setValue(music.get("artist_separation_minutes", 30))
        self.keep_queued.setValue(music.get("keep_queued", 2))
        self.cells = {(d, h): clock_at(music, d, h) for d in range(1, 8) for h in range(24)}
        self.default_name = music.get("default_clock")
        now = music.get("clock_now")
        self.music_info.setText(f"Now: {now} clock" if now else "Now: no clock (any song of the library)")
        self.redraw_music()

    def redraw_music(self, keep_clock=None):
        music = self.music
        self.category_list.clear()
        for c in music.get("categories", []):
            count = c.get("tracks")
            text = f"{c['name']}   ·  {count if count is not None else '?'} songs"
            item = QListWidgetItem(text + ("   ⚠ empty" if count == 0 else ""))
            item.setToolTip("\n".join(c.get("folders", [])))
            self.category_list.addItem(item)
        names = [c["name"] for c in music.get("categories", [])]
        self.slot_category.clear()
        self.slot_category.addItems(names)
        current = keep_clock if keep_clock is not None else max(self.clock_list.currentRow(), 0)
        self.clock_list.clear()
        clocks = [c["name"] for c in music.get("clocks", [])]
        self.clock_list.addItems(clocks)
        if clocks:
            self.clock_list.setCurrentRow(min(current, len(clocks) - 1))
        self.show_slots()
        for combo, first in ((self.week_clock, "(other hours)"), (self.default_clock, "Any song of the library")):
            chosen = combo.currentText()
            combo.clear()
            combo.addItems([first] + clocks)
            if chosen in clocks:
                combo.setCurrentText(chosen)
        self.default_clock.setCurrentText(self.default_name if self.default_name in clocks else "Any song of the library")
        colors = ["#1f3b57", "#3b2f57", "#1f5745", "#57401f", "#571f3a", "#2f5719", "#19505a"]
        for (day, hour), name in self.cells.items():
            name = name if name in clocks else None
            item = QTableWidgetItem(name or "")
            if name:
                item.setBackground(QColor(colors[clocks.index(name) % len(colors)]))
            self.week.setItem(hour, day - 1, item)

    def current_clock(self):
        row = self.clock_list.currentRow()
        clocks = self.music.get("clocks", [])
        return clocks[row] if 0 <= row < len(clocks) else None

    def show_slots(self):
        self.slot_list.clear()
        clock = self.current_clock()
        if clock:
            self.slot_list.addItems([f"{i + 1}. {s}" for i, s in enumerate(clock["slots"])])

    def add_category(self):
        dialog = CategoryDialog(parent=self)
        if dialog.exec():
            self.music.setdefault("categories", []).append({"name": dialog.name.text().strip(), "folders": dialog.folders()})
            self.redraw_music()

    def edit_category(self):
        row = self.category_list.currentRow()
        categories = self.music.get("categories", [])
        if not 0 <= row < len(categories):
            return
        old = categories[row]
        dialog = CategoryDialog(old["name"], old.get("folders", []), self)
        if dialog.exec():
            new = dialog.name.text().strip()
            for clock in self.music.get("clocks", []):
                clock["slots"] = [new if s == old["name"] else s for s in clock["slots"]]
            categories[row] = {"name": new, "folders": dialog.folders()}
            self.redraw_music()

    def remove_category(self):
        row = self.category_list.currentRow()
        categories = self.music.get("categories", [])
        if 0 <= row < len(categories):
            name = categories.pop(row)["name"]
            for clock in self.music.get("clocks", []):
                clock["slots"] = [s for s in clock["slots"] if s != name]
            self.redraw_music()

    def new_clock(self):
        name, ok = QInputDialog.getText(self, "New hour clock", "Name (e.g. Morning, Weekend):")
        if ok and name.strip():
            self.music.setdefault("clocks", []).append({"name": name.strip(), "slots": []})
            self.redraw_music(len(self.music["clocks"]) - 1)

    def rename_clock(self):
        clock = self.current_clock()
        if not clock:
            return
        name, ok = QInputDialog.getText(self, "Rename clock", "Name:", text=clock["name"])
        if ok and name.strip():
            old, clock["name"] = clock["name"], name.strip()
            self.cells = {k: (clock["name"] if v == old else v) for k, v in self.cells.items()}
            if self.default_name == old:
                self.default_name = clock["name"]
            self.redraw_music()

    def delete_clock(self):
        clock = self.current_clock()
        if clock:
            self.music["clocks"].remove(clock)
            self.cells = {k: (None if v == clock["name"] else v) for k, v in self.cells.items()}
            self.redraw_music()

    def add_slot(self):
        clock = self.current_clock()
        if clock and self.slot_category.currentText():
            clock["slots"].append(self.slot_category.currentText())
            self.show_slots()
            self.slot_list.setCurrentRow(len(clock["slots"]) - 1)

    def remove_slot(self):
        clock, row = self.current_clock(), self.slot_list.currentRow()
        if clock and 0 <= row < len(clock["slots"]):
            clock["slots"].pop(row)
            self.show_slots()
            self.slot_list.setCurrentRow(min(row, len(clock["slots"]) - 1))

    def move_slot(self, step):
        clock, row = self.current_clock(), self.slot_list.currentRow()
        if clock and 0 <= row < len(clock["slots"]) and 0 <= row + step < len(clock["slots"]):
            slots = clock["slots"]
            slots[row], slots[row + step] = slots[row + step], slots[row]
            self.show_slots()
            self.slot_list.setCurrentRow(row + step)

    def set_week_cells(self):
        name = self.week_clock.currentText()
        name = None if self.week_clock.currentIndex() <= 0 else name
        for index in self.week.selectedIndexes():
            self.cells[(index.column() + 1, index.row())] = name
        self.redraw_music()

    def save_music(self):
        if not self.music:
            return
        default = None if self.default_clock.currentIndex() <= 0 else self.default_clock.currentText()
        self.default_name = default
        body = {
            "enabled": self.music_on.isChecked(),
            "categories": [{"name": c["name"], "folders": c.get("folders", [])} for c in self.music.get("categories", [])],
            "clocks": self.music.get("clocks", []),
            "grid": grid_rules({k: v for k, v in self.cells.items() if v}, default),
            "default_clock": default,
            "song_separation_minutes": self.song_gap.value(),
            "artist_separation_minutes": self.artist_gap.value(),
            "keep_queued": self.keep_queued.value(),
        }
        self.api.call("POST", "/music", body, self.music_saved)

    def music_saved(self, music, error):
        if error:
            QMessageBox.warning(self, "Music scheduling", error)
            self.load_music()
            return
        self.show_music(music, None)
        self.footer.setText("Music scheduling saved")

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
            tag = entry.get("event_name") or entry.get("category")
            item = QListWidgetItem(entry["title"] + (f"   ·  {tag}" if tag else ""))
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
