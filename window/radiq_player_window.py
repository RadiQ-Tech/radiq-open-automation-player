"""RadiQ Player studio window: what's on air, the queue, the library, music scheduling, jingle
buttons, timed events and the play log.

It only talks to the engine's local API; the audio never depends on this window, so closing it (or
a crash) doesn't stop the music.

    python window/radiq_player_window.py [--api http://127.0.0.1:9310] [--no-splash] [--no-watchdog]

The engine's address and key are read from its config.json (listen, password) unless given. When the
engine isn't running, the window starts it under its watchdog (radiq-engine --supervise), detached:
it goes on when the window closes.
"""
import html
import json
import os
import re
import subprocess
import time
import urllib.request
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import window_watchdog  # noqa: E402

if __name__ == "__main__" and "--apply-update" in sys.argv:
    # the new version's copy, started by the old window to put itself in place (updater.py): no window, no watchdog
    import updater  # noqa: E402
    sys.exit(updater.main(sys.argv))

if __name__ == "__main__":
    window_watchdog.run_if_needed()   # the window runs as the watchdog's child (opened again after a crash or freeze)

from PyQt6.QtCore import QByteArray, QDate, QEvent, QItemSelectionModel, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket, QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtGui import QAction, QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                             QDateEdit, QFrame, QGridLayout, QLayout, QMenu, QToolBar,
                             QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QSizePolicy, QHeaderView, QInputDialog,
                             QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar,
                             QPushButton, QScrollArea, QSlider, QSpinBox, QSplitter, QStyle, QStyledItemDelegate, QTabWidget, QTableWidget, QTableWidgetItem, QTextBrowser, QTimeEdit,
                             QSystemTrayIcon, QVBoxLayout, QWidget, QWidgetAction)

import theme  # noqa: E402
import help_windows  # noqa: E402
import options  # noqa: E402
import studio  # noqa: E402
import updates  # noqa: E402
import updater  # noqa: E402
import cue_import  # noqa: E402
import browser  # noqa: E402
import scripts  # noqa: E402
import messages_window  # noqa: E402
import onair_phone  # noqa: E402
import online_welcome  # noqa: E402
import online_ads  # noqa: E402
import join_radiq  # noqa: E402
import program_recordings  # noqa: E402
from splash import Splash  # noqa: E402

APP_VERSION = "0.21.1"  # the window's version: the same as the engine's (tools/make_package.py checks it)
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_API = "http://127.0.0.1:9310"
AUDIO_FILTER = "Audio and playlists (*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.mp4 *.aiff *.aif *.m3u *.m3u8 *.pls);;All files (*)"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
ENGINE_NAME = "radiq-engine.exe" if sys.platform == "win32" else "radiq-engine"


def schedule_kind(event):
    """(type, tip) for the Schedule list: a RadiQ Online item (directly, or through RadiQ Bridge) is a Break, Program or
    Mention; one added here is Local (it plays the same, without what is about ads)."""
    if event.get("source") in ("radiq-online", "radiq"):
        via = "RadiQ Online" if event.get("source") == "radiq-online" else "RadiQ Online, through RadiQ Bridge"
        category = (event.get("category") or "").lower()
        kind = "Program" if category == "program" else "Mention" if category == "mention" or not event.get("files") else "Break"
        return kind, f"{kind} from {via}: change it there"
    return "Local", "The station's own, added here: it plays at its times, without what is about ads (proof of play, the check before a break, recordings)"


def engine_data_dir():
    # the engine's default data folder (engine/src/config.rs default_data_dir); run from the source code,
    # the development one (window_watchdog.DEVELOPMENT), never the installed player's
    return window_watchdog.data_dir()


def engine_config():
    try:
        return json.loads((engine_data_dir() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def window_settings_path():
    return engine_data_dir() / "window.json"


def engine_exe():
    # next to this window (the package), else the development builds
    for candidate in (Path(sys.executable).parent / ENGINE_NAME, ROOT / "engine" / "target" / "release" / ENGINE_NAME,
                      ROOT / "engine" / "target" / "debug" / ENGINE_NAME):
        if candidate.exists():
            return candidate
    return None


# the window's start-at-logon entry (the engine's is "RadiQ Player Engine"); run from the source code, its own
LOGON_ENTRY = "RadiQ Player Window (development)" if window_watchdog.DEVELOPMENT else "RadiQ Player Window"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def window_command():
    """How Windows starts this window at logon: the exe (packaged), else pythonw and this script."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    python = Path(sys.executable)
    quiet = python.with_name("pythonw.exe")
    return f'"{quiet if quiet.exists() else python}" "{Path(__file__).resolve()}"'


def configured_api(config=None):
    """The engine's address from its config.json ("0.0.0.0", every network, is reached at 127.0.0.1 here)."""
    config = engine_config() if config is None else config
    listen = (config.get("listen") or "").replace("0.0.0.0", "127.0.0.1")
    return f"http://{listen}" if listen else DEFAULT_API


def window_at_logon(name=LOGON_ENTRY):
    """Whether Windows opens the window at logon (its Run entry)."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, name)
            return True
    except OSError:
        return False


def set_window_at_logon(on, name=LOGON_ENTRY):
    """Adds or removes the Run entry; returns an error text, or None."""
    if sys.platform != "win32":
        return "Only on Windows"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, window_command())
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
        return None
    except OSError as error:
        return str(error)


def follow_logon_entry(name=LOGON_ENTRY):
    """Start with Windows (on) opens this copy when it is the one the setup installed, or when the copy it named is
    gone: after installing over an unzipped copy, the station's PC still starts the player at logon. The installer
    itself writes no Run entries (Windows Defender took a setup doing that for malware). True when it changed."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    import winreg
    import updater
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value = winreg.QueryValueEx(key, name)[0]
    except OSError:
        return False
    wanted = window_command()
    if os.path.normcase(value.strip()) == os.path.normcase(wanted):
        return False
    named = value.strip().split('"')[1] if value.strip().startswith('"') else value.strip()
    if not updater.is_installed_copy() and Path(named).exists():
        return False   # another copy that is still there keeps it (an unzipped copy opened only to look)
    return set_window_at_logon(True, name) is None


def instance_name():
    """The local socket the window listens on (one window per data folder)."""
    import hashlib
    return "radiq-player-window-" + hashlib.md5(str(engine_data_dir()).lower().encode()).hexdigest()[:12]


def tell_running_window(name, command="show"):
    """Sends a command to a window already open; False if there is none."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write((command + "\n").encode())
    socket.flush()
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


def run_quietly(args):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, capture_output=True, text=True, creationflags=flags, timeout=15)

# what each button's text gets as its icon
BUTTON_ICONS = {
    "Add…": "plus", "Add": "plus", "Add files…": "plus", "Edit…": "edit", "Remove": "trash", "New…": "plus",
    "Rename…": "edit", "Change": "edit", "Delete": "trash", "Delete…": "trash", "Up": "up", "Down": "down", "↑": "up", "↓": "down", "Set for the selected hours": "check",
    "Save": "save", "Add to queue": "plus", "Play next": "play-next", "Music folders…": "folder", "Rescan": "refresh",
    "Add…": "plus", "Run now": "play", "Put after": "play-next", "Close": "clear", "Remove folder": "trash",
    "Add folder…": "folder", "Clear": "clear", "Choose…": "folder", "Stop all": "stop", "Cue points…": "sliders", "Song rules…": "music",
}


def full_time(text):
    """ "7:30" -> "07:30:00" (to sort and compare times)."""
    try:
        parts = [int(x) for x in text.split(":")] + [0, 0]
        return f"{parts[0]:02d}:{parts[1]:02d}:{parts[2]:02d}"
    except ValueError:
        return text


def time_12(text):
    """ "16:35:00" -> "4:35:00 PM" (and "16:35" -> "4:35 PM")."""
    try:
        parts = [int(x) for x in text.split(":")]
    except ValueError:
        return text
    hour, rest = parts[0], parts[1:]
    return f"{hour % 12 or 12}:" + ":".join(f"{x:02d}" for x in rest) + (" PM" if hour >= 12 else " AM")


def next_run(time, days, start=None, end=None, now=None):
    """When a time slot ("09:00:00", days 1 = Monday, none = every day; an event's dates) runs next, or None."""
    now = now or datetime.now()
    first = max(now.date(), datetime.strptime(start, "%Y-%m-%d").date()) if start else now.date()
    last = datetime.strptime(end, "%Y-%m-%d").date() if end else None
    at = datetime.strptime(full_time(time), "%H:%M:%S").time()
    for n in range(8):
        day = first + timedelta(days=n)
        if last and day > last:
            return None
        when = datetime.combine(day, at)
        if when >= now and (not days or day.isoweekday() in days):
            return when
    return None


def late_play(play):
    """A play reported well after its break's time (aired late by hand): over 5 minutes after it."""
    at, booked = (play.get("at") or "")[:19], (play.get("break_time") or "")[:5]
    try:
        aired = datetime.fromisoformat(at)
        hour, minute = (int(x) for x in booked.split(":"))
    except ValueError:
        return False
    return (aired - aired.replace(hour=hour, minute=minute, second=0, microsecond=0)).total_seconds() > 300


def days_text(days):
    """[1, 2, 3, 4, 5] -> "Mon Tue Wed Thu Fri"; all or none -> "Every day"."""
    return "Every day" if not days or len(days) == 7 else " ".join(DAYS[d - 1] for d in days)


def date_text(text):
    """ "2026-12-31" -> "31 Dec 2026"."""
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%d %b %Y").lstrip("0")
    except (TypeError, ValueError):
        return text or ""


def make_button(text, slot=None, name=None):
    """A button with the icon its text calls for (BUTTON_ICONS); "↑"/"↓" become icon-only."""
    icon_name = BUTTON_ICONS.get(text)
    only_icon = text in ("↑", "↓")
    button = QPushButton("" if only_icon else (f" {text}" if icon_name else text))
    if icon_name:
        white = name == "primary"
        button.setIcon(theme.icon(icon_name, "#FFFFFF" if white else theme.STOP_TEXT if name == "stop" else theme.TEXT_SOFT))
        button.setIconSize(QSize(15, 15))
    if only_icon:
        button.setToolTip("Move up" if text == "↑" else "Move down")
    if name:
        button.setObjectName(name)
    if slot:
        button.clicked.connect(slot)
    return button



def clock_text(seconds):
    seconds = max(0, int(round(seconds or 0)))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


TRANSPORT_WIDTH = 54   # the bottom bar's buttons: icons only, all the same width

class Api:
    """The engine's API, asynchronously: callbacks get the parsed JSON (or None and the error)."""

    def __init__(self, base, key=None):
        self.base = base.rstrip("/") + "/api"
        self.key = key
        self.net = QNetworkAccessManager()
        # replies waiting, with their callbacks: held here so Python's garbage collector can't free a
        # callback (it and its reply refer to each other) before Qt calls it, which crashed the window
        self.pending = {}

    def call(self, method, path, body=None, done=None, timeout=3000):
        request = QNetworkRequest(QUrl(self.base + path))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setTransferTimeout(timeout)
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

    HINT = "No music folders yet. Add folder… to choose where the station's songs are."

    def __init__(self, folders, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Music folders")
        self.resize(560, 320)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("The library holds the audio files in these folders and their subfolders."))
        self.list = HintList(self.HINT)
        self.list.setObjectName("bordered")
        self.list.addItems(folders)
        self.list.itemSelectionChanged.connect(self.update_remove)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        add = make_button("Add folder…", self.add)
        self.remove_button = make_button("Remove", self.remove)
        self.remove_button.setToolTip("Takes the selected folder off the list (its files stay where they are)")
        row.addWidget(add)
        row.addWidget(self.remove_button)
        row.addStretch()
        layout.addLayout(row)
        self.update_remove()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def update_remove(self):
        self.remove_button.setEnabled(bool(self.list.selectedItems()))

    def remove(self):
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self.update_remove()

    def start_folder(self):
        """Where Add folder… opens: beside the last folder chosen."""
        folders = self.folders()
        return str(Path(folders[-1]).parent) if folders else ""

    def add(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a music folder", self.start_folder())
        if folder and os.path.normpath(folder) not in self.folders():
            self.list.addItem(os.path.normpath(folder))

    def folders(self):
        return [self.list.item(i).text() for i in range(self.list.count())]


def outside_music(folders, music_folders):
    """The folders not inside any of the music folders (the library has none of their songs)."""
    def norm(path):
        return os.path.normcase(os.path.normpath(path)).rstrip("\\/")
    roots = [norm(m) for m in music_folders]
    return [f for f in folders if not any(norm(f) == r or norm(f).startswith(r + os.sep) for r in roots)]


class CategoryDialog(FoldersDialog):
    """A music category: a name and its folders (inside the music folders)."""

    HINT = "No folders yet. Add folder… to choose the folders of its songs (inside the music folders)."

    def __init__(self, name="", folders=(), parent=None, song_gap=None, artist_gap=None, music_folders=()):
        self.music_folders = list(music_folders)
        super().__init__(list(folders), parent)
        self.setWindowTitle("Music category")
        self.name = QLineEdit(name)
        self.name.setPlaceholderText("e.g. Bongo, Gospel, Jingles")
        layout = self.layout()
        layout.insertWidget(0, QLabel("Name"))
        layout.insertWidget(1, self.name)
        layout.itemAt(2).widget().setText("Its songs are the library's files in these folders (they must be inside the music folders).")
        form = QFormLayout()
        self.song_gap = separation_box(song_gap)
        form.addRow("Same song again after", self.song_gap)
        self.artist_gap = separation_box(artist_gap)
        form.addRow("Same artist again after", self.artist_gap)
        layout.insertLayout(layout.count() - 1, form)

    def category(self):
        """The category as the engine takes it."""
        out = {"name": self.name.text().strip(), "folders": self.folders()}
        for key, box in (("song_separation_minutes", self.song_gap), ("artist_separation_minutes", self.artist_gap)):
            if box.value() >= 0:
                out[key] = box.value()
        return out

    def start_folder(self):
        """Add folder… opens in the music folders (a category's folders are inside them)."""
        return super().start_folder() or (self.music_folders[0] if self.music_folders else "")

    def accept(self):
        if not self.name.text().strip():
            QMessageBox.information(self, "Music category", "Give the category a name (e.g. Bongo, Gospel, Jingles).")
            self.name.setFocus()
            return
        # a category's songs come from the library: a folder outside the music folders would leave it empty
        self.add_to_music = outside_music(self.folders(), self.music_folders)
        if self.add_to_music:
            names = "\n".join(f"  {f}" for f in self.add_to_music)
            answer = QMessageBox.question(
                self, "Music category",
                f"Not in the music folders:\n{names}\n\nA category plays songs of the music library, which doesn't hold "
                "these yet, so it would stay empty (0 songs).\n\nAdd them to the music folders? (The library then reads "
                "their songs.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer != QMessageBox.StandardButton.Yes:
                self.add_to_music = []
        super().accept()


def separation_box(minutes):
    """A category's own separation: minutes, or (the lowest value) the station's."""
    box = QSpinBox()
    box.setRange(-1, 7 * 24 * 60)
    box.setSuffix(" min")
    box.setSpecialValueText("as the station")
    box.setMinimumWidth(140)
    box.setValue(-1 if minutes is None else int(minutes))
    box.setToolTip("Its own rule (e.g. 20 minutes for a few jingles), or the station's")
    return box


# moods offered to pick (Song rules, an hour clock's); any other can be typed ("Other mood…")
MOODS = ["Love", "Romantic", "Happy", "Party", "Dance", "Energetic", "Uplifting", "Worship", "Calm", "Chill", "Relaxed",
         "Sad", "Nostalgic", "Inspirational", "Motivational", "Traditional"]
OTHER_MOOD = "Other mood…"


def mood_choices(used=()):
    """The common moods, then those the songs already have (once each, whatever their case)."""
    out, seen = [], set()
    for mood in list(MOODS) + sorted(used or [], key=str.lower):
        mood = (mood or "").strip()
        if mood and mood.lower() not in seen:
            seen.add(mood.lower())
            out.append(mood)
    return out


class StayOpenMenu(QMenu):
    """A menu whose ticks don't close it (several moods are ticked in one go); Done at its foot (add_done) or
    Enter closes it."""

    def add_done(self):
        """A Done button at the foot of the list: it stays open while ticking, this closes it."""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(8, 6, 8, 8)
        row.addStretch()
        done = QPushButton("Done")
        done.setObjectName("primary")
        done.setMinimumWidth(90)
        done.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        done.clicked.connect(self.close)
        row.addWidget(done)
        action = QWidgetAction(self)
        action.setDefaultWidget(holder)
        self.addSeparator()
        self.addAction(action)
        return done

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (self.activeAction() is None or self.activeAction().isCheckable()):
            self.close()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        action = self.activeAction()
        if action is not None and action.isCheckable() and action.isEnabled():
            action.trigger()
            return
        super().mouseReleaseEvent(event)


class MoodPicker(QPushButton):
    """An hour clock's moods: picked from a list (the common ones and those the songs have) or typed with
    Other mood…; at most `LIMIT`. It shows them ("Love, Worship") or "Any mood"; `changed` when they change."""

    LIMIT = 8
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("picker")
        self.moods = []
        self.used = []
        self.menu = StayOpenMenu(self)
        self.menu.aboutToShow.connect(self.fill)
        self.setMenu(self.menu)
        self.setToolTip("In this clock's hours, songs of these moods are picked first; others only when none is "
                        f"left (at most {self.LIMIT}). A song's mood is set with Song rules… in the Library.")
        self.show_moods()

    def text_of(self):
        return ", ".join(self.moods)

    # the QLineEdit-like part the music window uses
    def text(self):
        return self.text_of()

    def setText(self, text):
        moods = []
        for mood in (text or "").split(","):
            mood = mood.strip()[:30]
            if mood and mood.lower() not in (m.lower() for m in moods):
                moods.append(mood)
        self.moods = moods[:self.LIMIT]
        self.show_moods()

    def show_moods(self):
        super().setText(f"  {self.text_of()}" if self.moods else "  Any mood")

    def unavailable(self, why):
        """Greyed out, saying why (e.g. no clock to set moods for yet)."""
        self.moods = []
        self.setEnabled(False)
        super().setText(f"  {why}")

    COLUMNS = 4   # the moods as a grid of toggle buttons (a long list was taller than the screen)

    def fill(self):
        self.menu.clear()
        self.buttons = {}
        chosen = {m.lower() for m in self.moods}
        grid_widget = QWidget()
        grid = QGridLayout(grid_widget)
        grid.setContentsMargins(8, 8, 8, 4)
        grid.setSpacing(4)
        for i, mood in enumerate(mood_choices(self.used + self.moods)):
            button = QPushButton(mood)
            button.setObjectName("tick")
            button.setCheckable(True)
            button.setChecked(mood.lower() in chosen)
            button.setEnabled(mood.lower() in chosen or len(self.moods) < self.LIMIT)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.toggled.connect(lambda on, mood=mood: self.toggle(mood, on))
            grid.addWidget(button, i // self.COLUMNS, i % self.COLUMNS)
            self.buttons[mood] = button
        holder = QWidgetAction(self.menu)
        holder.setDefaultWidget(grid_widget)
        self.menu.addAction(holder)
        self.menu.addSeparator()
        other = self.menu.addAction(OTHER_MOOD, self.ask_other)
        other.setEnabled(len(self.moods) < self.LIMIT)
        self.menu.addAction("Any mood (none preferred)", lambda: self.set_moods([]))
        self.menu.add_done()

    def toggle(self, mood, on):
        moods = [m for m in self.moods if m.lower() != mood.lower()]
        if on and len(moods) < self.LIMIT:
            moods.append(mood)
        self.set_moods(moods)
        # the ticks and the limit, in place (the menu isn't rebuilt from inside its own button's signal)
        chosen = {m.lower() for m in self.moods}
        full = len(self.moods) >= self.LIMIT
        for mood, button in getattr(self, "buttons", {}).items():
            ticked = mood.lower() in chosen
            if button.isChecked() != ticked:
                button.blockSignals(True)
                button.setChecked(ticked)
                button.blockSignals(False)
            button.setEnabled(ticked or not full)
        for action in self.menu.actions():
            if action.text() == OTHER_MOOD:
                action.setEnabled(not full)

    def ask_other(self):
        mood, ok = QInputDialog.getText(self, "Other mood", "A mood of your own (e.g. Taarab nights):")
        mood = mood.strip()[:30]
        if ok and mood and mood.lower() not in (m.lower() for m in self.moods):
            self.set_moods(self.moods + [mood])

    def set_moods(self, moods):
        self.moods = list(moods)[:self.LIMIT]
        self.show_moods()
        self.changed.emit()


class GuardedDialog(QDialog):
    """A window that asks `may_close()` before it closes (by Close, its X or Escape): unsaved changes."""

    def __init__(self, parent, may_close):
        super().__init__(parent)
        self.may_close = may_close

    def closeEvent(self, event):
        if self.may_close():
            event.accept()
        else:
            event.ignore()

    def reject(self):
        if self.may_close():
            super().reject()


class TicksPicker(QPushButton):
    """A dropdown of ticks (the hours or days an hour clock runs): `items` are (value, label); `quick` are
    (label, values) shortcuts (All day, Weekdays…). It shows `summary(values)`, or `empty` when none is ticked."""

    changed = pyqtSignal()

    def __init__(self, items, empty, summary, quick=(), parent=None, columns=0):
        super().__init__(parent)
        self.setObjectName("picker")
        self.columns = columns   # >0: the items as a grid of toggle buttons (24 hours in 4 rows of 6)
        self.buttons = {}
        self.items = list(items)
        self.empty = empty
        self.summary = summary
        self.quick = list(quick)
        self.values = []
        self.menu = StayOpenMenu(self)
        self.menu.aboutToShow.connect(self.fill)
        self.setMenu(self.menu)
        self.show_values()

    def show_values(self):
        self.setText(f"  {self.summary(self.values) if self.values else self.empty}")

    def set_values(self, values, emit=True):
        order = [value for value, _ in self.items]
        self.values = [v for v in order if v in set(values)]
        self.show_values()
        for action in self.menu.actions():
            if action.isCheckable():
                action.blockSignals(True)
                action.setChecked(action.data() in self.values)
                action.blockSignals(False)
        for value, button in self.buttons.items():
            button.blockSignals(True)
            button.setChecked(value in self.values)
            button.blockSignals(False)
        if emit:
            self.changed.emit()

    def fill(self):
        self.menu.clear()
        self.buttons = {}
        for label, values in self.quick:
            self.menu.addAction(label, lambda values=values: self.set_values(values))
        if self.quick:
            self.menu.addSeparator()
        if self.columns:
            grid_widget = QWidget()
            grid = QGridLayout(grid_widget)
            grid.setContentsMargins(8, 4, 8, 8)
            grid.setSpacing(4)
            for i, (value, label) in enumerate(self.items):
                button = QPushButton(label)
                button.setObjectName("tick")
                button.setCheckable(True)
                button.setChecked(value in self.values)
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                button.toggled.connect(lambda on, value=value: self.set_values(
                    [v for v in self.values if v != value] + ([value] if on else [])))
                grid.addWidget(button, i // self.columns, i % self.columns)
                self.buttons[value] = button
            holder = QWidgetAction(self.menu)
            holder.setDefaultWidget(grid_widget)
            self.menu.addAction(holder)
            self.menu.add_done()
            return
        for value, label in self.items:
            action = self.menu.addAction(label)
            action.setData(value)
            action.setCheckable(True)
            action.setChecked(value in self.values)
            action.toggled.connect(lambda on, value=value: self.set_values(
                [v for v in self.values if v != value] + ([value] if on else [])))
        self.menu.add_done()


def hours_text(hours):
    """Hours (0-23) as ranges: [6, 7, 8, 9, 16] -> "6 AM – 10 AM, 4 PM – 5 PM"; all of them -> "All day"."""
    hours = sorted(set(hours))
    if len(hours) == 24:
        return "All day"
    runs, start = [], None
    for i, hour in enumerate(hours):
        if start is None:
            start = hour
        if i + 1 == len(hours) or hours[i + 1] != hour + 1:
            runs.append(f"{time_12(f'{start:02d}:00').replace(':00', '')} – {time_12(f'{(hour + 1) % 24:02d}:00').replace(':00', '')}")
            start = None
    return ", ".join(runs)


def program_days_text(names):
    """A program's days from RadiQ Online ("monday"...): "Every day", "Mon–Fri", "Mon–Fri, Sun", "Sat", "Sat, Sun"."""
    order = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    days = [d for d in order if d in {str(n).lower() for n in names or []}]
    if not days or len(days) == 7:
        return "Every day"
    short = lambda d: d[:3].title()
    if all(d in days for d in order[:5]):
        return ", ".join(["Mon–Fri"] + [short(d) for d in days if d in order[5:]])
    return ", ".join(short(d) for d in days)


def clock_days_text(days):
    """Days (1 = Monday): "Every day", "Weekdays", "Weekend", or their names."""
    days = sorted(set(days))
    return {7: "Every day"}.get(len(days)) or ("Weekdays" if days == [1, 2, 3, 4, 5] else "Weekend" if days == [6, 7]
                                              else ", ".join(DAYS[d - 1] for d in days))


# common hour clocks: a name picked fills its usual hours (and days)
CLOCK_NAMES = {"Morning": (range(6, 10), range(1, 8)), "Midday": (range(10, 14), range(1, 8)),
               "Afternoon": (range(14, 16), range(1, 8)), "Drive time": (range(16, 19), range(1, 6)),
               "Evening": (range(19, 22), range(1, 8)), "Night": (range(22, 24), range(1, 8)),
               "Overnight": (range(0, 6), range(1, 8)), "Weekend": (range(0, 24), range(6, 8))}


class ClockDialog(QDialog):
    """An hour clock's name and when it runs (New… and Rename…): a name picked from the common ones (which
    fills its hours) or typed; the hours and days ticked go into the week grid."""

    def __init__(self, parent=None, name="", hours=(), days=(), taken=()):
        super().__init__(parent)
        self.setWindowTitle("Hour clock" if name else "New hour clock")
        self.setMinimumWidth(460)
        self.taken = {t.lower() for t in taken}
        self.touched = False   # hours or days chosen by hand (a name picked after doesn't change them)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.addItems(list(CLOCK_NAMES))
        self.name.setCurrentText(name)
        self.name.lineEdit().setPlaceholderText("Pick one or type a name (e.g. Morning, Weekend)")
        self.name.lineEdit().setMaxLength(40)
        self.name.setMaxVisibleItems(len(CLOCK_NAMES))
        self.name.textActivated.connect(self.name_picked)
        form.addRow("Name", self.name)
        self.hours = TicksPicker([(h, time_12(f"{h:02d}:00").replace(":00", "")) for h in range(24)], "No hours (set them in the week)",
                                 hours_text, [("All day", list(range(24))), ("Clear", [])], columns=6)
        self.hours.setToolTip("The hours it runs: click them in the grid (it stays open), 12 AM is midnight")
        self.days = TicksPicker([(d, day) for d, day in enumerate(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                                                  "Saturday", "Sunday"], 1)], "No days", clock_days_text,
                                [("Every day", list(range(1, 8))), ("Weekdays", [1, 2, 3, 4, 5]), ("Weekend", [6, 7])])
        self.days.setToolTip("The days it runs at those hours")
        self.hours.set_values(hours, emit=False)
        self.days.set_values(days or range(1, 8), emit=False)
        for picker in (self.hours, self.days):
            picker.changed.connect(lambda: setattr(self, "touched", True))
        form.addRow("Hours", self.hours)
        form.addRow("Days", self.days)
        layout.addLayout(form)
        note = QLabel("It runs at these hours on these days: the week grid is filled in (you can change it there too). "
                      "Hours another clock had there become this one's.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        if not name:
            self.name.setCurrentIndex(-1)
            self.name.setEditText("")

    def name_picked(self, text):
        """A common name fills its usual hours and days, unless they were chosen by hand."""
        if text in CLOCK_NAMES and not self.touched:
            hours, days = CLOCK_NAMES[text]
            self.hours.set_values(list(hours), emit=False)
            self.days.set_values(list(days), emit=False)

    def clock_name(self):
        return self.name.currentText().strip()

    def accept(self):
        name = self.clock_name()
        if not name:
            QMessageBox.information(self, self.windowTitle(), "Give the clock a name (e.g. Morning, Weekend).")
            return
        if name.lower() in self.taken:
            QMessageBox.information(self, self.windowTitle(), f"There is already a clock named {name}.")
            return
        super().accept()


ROTATIONS = [("rested", "Rested (never picked)"), ("light", "Light (about half as often)"), ("normal", "Normal"),
             ("heavy", "Heavy (about twice as often)"), ("power", "Power (about four times as often)")]
TEMPOS = [(None, "(none)"), ("slow", "Slow"), ("medium", "Medium"), ("fast", "Fast")]


class SongRulesDialog(QDialog):
    """Rotation, tempo and mood of library songs (music scheduling)."""

    KEEP = "(leave as they are)"
    NONE = "(none)"

    def __init__(self, files, current, parent=None, moods=()):
        super().__init__(parent)
        self.setWindowTitle("Song rules")
        self.setMinimumWidth(560)
        self.files = files
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        name = Path(files[0]).name if len(files) == 1 else f"{len(files)} songs"
        title = studio.ElidedLabel(name)   # one line, "…" when long; the whole name (or the songs) in its tooltip
        title.setObjectName("section")
        title.setToolTip("\n".join(files[:20]) + ("\n…" if len(files) > 20 else ""))
        layout.addWidget(title)
        about = QLabel("How music scheduling treats this song" if len(files) == 1 else "How music scheduling treats these songs")
        about.setObjectName("hint")
        layout.addWidget(about)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        self.rotation = QComboBox()
        self.tempo = QComboBox()
        many = len(files) > 1
        self.many = many
        if many:
            self.rotation.addItem("(leave as they are)", "keep")
            self.tempo.addItem("(leave as they are)", "keep")
        for value, text in ROTATIONS:
            self.rotation.addItem(text, value)
        for value, text in TEMPOS:
            self.tempo.addItem(text, value)
        if not many:
            self.rotation.setCurrentIndex(max(self.rotation.findData(current.get("rotation") or "normal"), 0))
            self.tempo.setCurrentIndex(max(self.tempo.findData(current.get("tempo")), 0))
        self.rotation.setToolTip("How often the music scheduler picks it, against the other songs of its category "
                                 "(always within the separation rules)")
        self.tempo.setToolTip("For the rule in Music scheduling: at most so many songs of one tempo in a row")
        def note(text):
            label = QLabel(text)
            label.setObjectName("hint")
            label.setWordWrap(True)
            return label

        form.addRow("Rotation", self.rotation)
        form.addRow("", note("How often it is picked against the other songs of its category."))
        form.addRow("Tempo", self.tempo)
        form.addRow("", note("Keeps slow and fast songs from piling up in a row (Music scheduling's tempo rule)."))
        self.mood = QComboBox()
        self.mood.setEditable(True)
        self.mood.setMinimumWidth(200)
        if many:
            self.mood.addItem(self.KEEP)
        self.mood.addItem(self.NONE)
        self.mood.addItems(mood_choices(list(moods) + ([current.get("mood")] if current.get("mood") else [])))
        self.mood.addItem(OTHER_MOOD)
        self.mood.setMaxVisibleItems(min(self.mood.count(), 24))   # the whole list, Other mood… without scrolling
        if not many:
            self.mood.setCurrentText(current.get("mood") or self.NONE)
        self.mood.lineEdit().setMaxLength(30)
        self.mood.lineEdit().setPlaceholderText("Type a mood of your own")
        self.mood.activated.connect(self.mood_chosen)
        self.mood.setToolTip("A word of your own (Worship, Love, Party…): pick one or type a new one. For the mood "
                             "rules in Music scheduling and the moods an hour clock prefers.")
        form.addRow("Mood", self.mood)
        form.addRow("", note("Pick one, or Other mood… to type your own; hour clocks can prefer moods."))
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def mood_chosen(self, _index):
        """Other mood…: the box empties for typing one's own."""
        if self.mood.currentText() == OTHER_MOOD:
            self.mood.setEditText("")
            self.mood.lineEdit().setFocus()

    def body(self):
        """What to send to POST /api/songs (None: nothing changes)."""
        body = {"files": self.files}
        if self.rotation.currentData() != "keep":
            body["rotation"] = self.rotation.currentData()
        if self.tempo.currentData() != "keep":
            body["tempo"] = self.tempo.currentData()
        mood = self.mood.currentText().strip()
        if mood == OTHER_MOOD:
            mood = self.NONE if not self.many else self.KEEP   # chosen but nothing typed
        if mood != self.KEEP:
            body["mood"] = None if mood in ("", self.NONE) else mood
        return body if len(body) > 1 else None


class InputDialog(QDialog):
    """One mic/line input."""

    def __init__(self, info, parent=None, number=1):
        super().__init__(parent)
        self.setWindowTitle(f"Mic {number}" if number > 1 else "Mic / line input")
        self.resize(520, 280)
        form = QFormLayout(self)
        self.name = QLineEdit(info.get("name", ""))
        self.name.setMaxLength(30)
        self.name.setPlaceholderText(f"Mic {number}")
        self.name.setToolTip("What it is called on its button, e.g. Guest or Phone")
        form.addRow("Name", self.name)
        self.device = QComboBox()
        self.device.addItem("No input", None)
        self.device.addItem("Windows' default input", "")
        for name in info.get("devices", []):
            if name != TEST_INPUT:   # the engine's test signal (for the tests): kept only if already chosen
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
        self.gate = QSpinBox()
        self.gate.setRange(-81, -10)
        self.gate.setSuffix(" dBFS")
        self.gate.setSpecialValueText("off")
        self.gate.setMinimumWidth(100)
        self.gate.setValue(-81 if info.get("gate_db") is None else int(round(info["gate_db"])))
        self.gate.setToolTip("Quieter than this (after the gain), the room is turned down 30 dB between words. "
                             "Set it just above the room's noise; -45 dBFS suits most studios.")
        form.addRow("Noise gate", self.gate)
        self.compressor = QComboBox()
        for value, text in (("off", "Off"), ("light", "Light (2:1 from -18 dBFS)"), ("medium", "Medium (3:1 from -22 dBFS)"),
                            ("strong", "Strong (5:1 from -26 dBFS)")):
            self.compressor.addItem(text, value)
        self.compressor.setCurrentIndex(max(0, self.compressor.findData(info.get("compressor", "off"))))
        self.compressor.setToolTip("Evens the voice out: loud words are turned down and the voice as a whole a little up")
        form.addRow("Compressor", self.compressor)
        self.de_esser = QComboBox()
        for value, text in (("off", "Off"), ("light", "Light (up to 6 dB)"), ("medium", "Medium (up to 9 dB)"), ("strong", "Strong (up to 12 dB)")):
            self.de_esser.addItem(text, value)
        self.de_esser.setCurrentIndex(max(0, self.de_esser.findData(info.get("de_esser", "off"))))
        self.de_esser.setToolTip("Turns down sharp \"s\" and \"sh\" sounds (above 5 kHz) while they are loud; the voice itself is left alone")
        form.addRow("De-esser", self.de_esser)
        self.low_cut = QComboBox()
        for hz in (None, 60, 80, 100, 120, 150, 200):
            self.low_cut.addItem("Off" if hz is None else f"Below {hz} Hz", hz)
        current = info.get("low_cut_hz")
        index = self.low_cut.findData(int(current)) if current else 0
        if current and index < 0:
            self.low_cut.addItem(f"Below {current:g} Hz", current)
            index = self.low_cut.count() - 1
        self.low_cut.setCurrentIndex(max(index, 0))
        self.low_cut.setToolTip("Cuts the rumble, the hum and the pops under the voice (12 dB an octave). "
                                "80 Hz suits most voices; 100-120 Hz for a boomy room or a close mic.")
        form.addRow("Bass cut", self.low_cut)
        self.presence = QSpinBox()
        self.presence.setRange(0, 9)
        self.presence.setSuffix(" dB")
        self.presence.setSpecialValueText("off")
        self.presence.setMinimumWidth(100)
        self.presence.setValue(int(round(info.get("presence_db") or 0)))
        self.presence.setToolTip("Lifts the voice around 3 kHz so it is clearer over the music and on small radios. "
                                 "2-4 dB is usually enough.")
        form.addRow("Presence", self.presence)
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
        return {"name": self.name.text().strip(), "device": self.device.currentData(), "gain_db": self.gain.value(), "duck_db": -self.duck.value(),
                "gate_db": None if self.gate.value() < -80 else self.gate.value(), "compressor": self.compressor.currentData(),
                "low_cut_hz": self.low_cut.currentData(), "presence_db": self.presence.value(), "de_esser": self.de_esser.currentData()}


TEST_INPUT = "test-tone"   # the engine's built-in test signal: not offered as an input


class InputsDialog(QDialog):
    """The mics and line inputs (up to 4): each is opened on its own; voice tracks are recorded from mic 1."""

    MAX = 4

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mic / line inputs")
        self.resize(600, 300)
        self.devices = info.get("devices", [])
        self.inputs = [dict(i) for i in info.get("inputs", [])] or [{}]
        layout = QVBoxLayout(self)
        note = QLabel("Each input has its own button next to Mic and its own gain, dip and processing (a guest's mic, "
                      "a phone line…). The music dips by the most of those open. Voice tracks are recorded from mic 1.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.list = QListWidget()
        self.list.setObjectName("bordered")
        self.list.doubleClicked.connect(lambda _: self.edit())
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        layout.addWidget(self.list)
        row = QHBoxLayout()
        self.add_button = make_button("Add…", self.add)
        row.addWidget(self.add_button)
        row.addWidget(make_button("Edit…", self.edit))
        self.remove_button = make_button("Remove", self.remove)
        row.addWidget(self.remove_button)
        row.addStretch()
        layout.addLayout(row)
        # the selected input's level, to check it before opening it (the meter in the bottom bar moves
        # only while a mic is open)
        check = QHBoxLayout()
        self.check_label = QLabel("Level")
        self.check_label.setObjectName("muted")
        check.addWidget(self.check_label)
        self.check_meter = theme.LevelMeter(1, 240)
        self.check_meter.setToolTip("The selected input's level, open or not (not on air while closed)")
        check.addWidget(self.check_meter)
        check.addStretch()
        layout.addLayout(check)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.list.currentRowChanged.connect(lambda _: self.update_remove())
        self.redraw()
        self.api = getattr(parent, "api", None)
        self.poll = QTimer(self)
        self.poll.setInterval(150)
        self.poll.timeout.connect(self.read_level)
        if self.api:
            self.poll.start()

    def read_level(self):
        def got(status, error):
            if error or not isinstance(status, dict):
                return
            number = self.list.currentRow() + 1
            mics = {m.get("mic"): m for m in status.get("mics") or []}
            mic = (status.get("mic") or {}) if number == 1 else mics.get(number) or {}
            name = (self.inputs[number - 1].get("name") if 0 < number <= len(self.inputs) else None) or f"Mic {number}"
            self.check_label.setText(f"{name} level" + ("" if mic.get("open") else " (closed, not on air)"))
            self.check_meter.set_levels([mic.get("level_db")])
        self.api.call("GET", "/status", done=got)

    def done(self, result):
        self.poll.stop()
        super().done(result)

    @staticmethod
    def text(number, item):
        name = item.get("name") or f"Mic {number}"
        device = item.get("device")
        state = item.get("state") or {}
        if device is None:
            where = "no input"
        elif device == "":   # Windows' default: the one it is now
            where = f"Windows' default ({state['input']})" if state.get("input") else "Windows' default input"
        else:
            where = device
        how = "  ·  open" if state.get("open") else f"  ·  ⚠ {state['error']}" if state.get("error") else ""
        dip = abs(item.get("duck_db", -12))
        music = f"dips the music {dip:g} dB" if dip else "music not dipped"
        return f"{name}   ·  {where}, gain {item.get('gain_db', 0):+g} dB, {music}{how}"

    def redraw(self, current=0):
        self.list.clear()
        for number, item in enumerate(self.inputs, 1):
            self.list.addItem(self.text(number, item))
        self.list.setCurrentRow(min(current, len(self.inputs) - 1))
        self.add_button.setEnabled(len(self.inputs) < self.MAX)
        self.add_button.setToolTip("" if len(self.inputs) < self.MAX else f"At most {self.MAX} inputs")
        self.update_remove()

    def update_remove(self):
        """Remove: not mic 1 (voice tracks are recorded from it; set it to "No input" with Edit… instead)."""
        row = self.list.currentRow()
        self.remove_button.setEnabled(row > 0)
        self.remove_button.setToolTip("Mic 1 stays: voice tracks are recorded from it (Edit… it and choose \"No input\" "
                                      "to turn it off)" if row == 0 else "")

    def add(self):
        if len(self.inputs) >= self.MAX:
            return
        dialog = InputDialog({"devices": self.devices, "device": None}, self, len(self.inputs) + 1)
        if dialog.exec():
            self.inputs.append(dialog.config())
            self.redraw(len(self.inputs) - 1)

    def edit(self):
        row = self.list.currentRow()
        if not 0 <= row < len(self.inputs):
            return
        dialog = InputDialog({**self.inputs[row], "devices": self.devices}, self, row + 1)
        if dialog.exec():
            self.inputs[row] = {**dialog.config(), "state": self.inputs[row].get("state")}
            self.redraw(row)

    def remove(self):
        row = self.list.currentRow()
        if row > 0:  # mic 1 stays (set it to "No input" instead)
            self.inputs.pop(row)
            self.redraw(row - 1)

    def body(self):
        return {"inputs": [{k: v for k, v in item.items() if k not in ("state", "mic", "devices")} for item in self.inputs]}


def voice_track_text(track):
    """A recording as the voice-track lists show it: the engine names its file "2026-11-15 202641 Name" (no
    colons in a file name), shown as "Name  ·  15 Nov 2026, 8:26 PM  ·  0:04" ("Voice track" without a name)."""
    stem = track.get("name") or Path(track.get("file", "")).stem
    seconds = track.get("seconds")
    length = clock_text(seconds) if seconds else "?"
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2})(\d{2})(\d{2})\s*(.*)$", stem)
    if not match:
        return f"{stem}  ·  {length}"
    year, month, day, hour, minute, _second, name = match.groups()
    try:
        when = datetime(int(year), int(month), int(day), int(hour), int(minute))
    except ValueError:
        return f"{stem}  ·  {length}"
    at = f"{when.day} {when.strftime('%b %Y')}, {time_12(when.strftime('%H:%M'))}"
    return f"{name.strip() or 'Voice track'}  ·  {at}  ·  {length}"


class RecordsLinks:
    """Recording a link, hearing the songs around it on the headphones (both voice-track windows use it:
    they have record, timer_label, before, after and window, and say which songs are around it)."""

    SILENT_AFTER = 2.0   # seconds of no sound at all from the input while recording before saying so

    def build_hearing(self, layout):
        # recording and nothing comes from the input (a mic muted in Windows or with the laptop's mic key
        # gives silence, not an error): said here, not found out later from a silent recording
        self.silent = QLabel("⚠ No sound from the mic: it may be muted in Windows (Settings › System › Sound › "
                             "Input) or with the laptop's mic key. The recording is silent.")
        self.silent.setObjectName("warning")
        self.silent.setWordWrap(True)
        self.silent.hide()
        layout.addWidget(self.silent)
        self.quiet_since = None
        row = QHBoxLayout()
        self.hear = QCheckBox("Hear the songs on the headphones, from")
        self.hear.setToolTip("The end of the song before plays on the headphones (Options › Sound › Output › Headphones), and "
                             "recording starts as the voice track will start on air. Nothing of it goes on air.")
        self.hear.setChecked(getattr(self.window, "hear_songs", False))
        self.hear.toggled.connect(lambda on: setattr(self.window, "hear_songs", on))
        row.addWidget(self.hear)
        self.lead = QSpinBox()
        self.lead.setRange(3, 30)
        self.lead.setValue(10)
        self.lead.setSuffix(" s")
        fit_to_text(self.lead, "30 s")   # (a long suffix in the box was cut off)
        row.addWidget(self.lead)
        before_end = QLabel("before its end")
        row.addWidget(before_end)
        row.addSpacing(8)
        self.next_song = make_button("Song after  ▶", self.play_next)
        self.next_song.setToolTip("Start the song after under your voice, on the headphones: where you press it "
                                  "becomes when it starts on air (Next song starts before it ends)")
        self.next_song.setEnabled(False)
        row.addWidget(self.next_song)
        row.addStretch()
        layout.addLayout(row)
        self.waiting = False
        self.started = None
        self.song_after = None

    def songs_around(self):
        """(the song before's file, the song after's file or None)."""
        return None, None

    def start_link(self, name):
        body = {"name": name}
        self.song_after = None
        if self.hear.isChecked():
            before, after = self.songs_around()
            if not before:
                self.record.setChecked(False)
                QMessageBox.information(self, self.windowTitle(), "Select the song the link goes after first.")
                return
            body.update(before=before, lead=self.lead.value(), overlap_before=self.before.value())
            if after:
                body["after"] = after
                self.song_after = after

        def started(answer, error):
            if error:
                self.record.setChecked(False)
                QMessageBox.warning(self, self.windowTitle(), error)
                return
            self.record.setText("■  Stop")
            if answer.get("waiting"):
                self.waiting = True
                self.timer_label.setText(f"in {answer.get('talk_in', 0):.0f} s")
            else:
                self.started = datetime.now()
            self.next_song.setEnabled(bool(self.song_after))
        self.api.call("POST", "/voicetracks/record", body, started)

    def tick_link(self):
        if self.waiting:
            status = self.window.status or {}
            if (status.get("mic") or {}).get("recording"):
                self.waiting = False
                self.started = datetime.now()
            else:
                talk_in = (status.get("preview") or {}).get("talk_in")
                self.timer_label.setText(f"talk in {talk_in:.0f}" if talk_in is not None else "…")
        if self.started is not None:
            self.timer_label.setText(clock_text((datetime.now() - self.started).total_seconds()))
        self.watch_input()

    def watch_input(self):
        """Shows the warning while recording when the input has given no sound at all for a while."""
        mic = (self.window.status or {}).get("mic") or {}
        silent = self.started is not None and (mic.get("level_db") is None or mic.get("level_db") <= -99)
        if not silent:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = datetime.now()
        show = silent and (datetime.now() - self.quiet_since).total_seconds() >= self.SILENT_AFTER
        if show != self.silent.isVisible():
            self.silent.setVisible(show)

    def play_next(self):
        def done(_answer, error):
            if error:
                QMessageBox.warning(self, self.windowTitle(), error)
        self.next_song.setEnabled(False)
        self.api.call("POST", "/voicetracks/next", {}, done)

    def stop_link(self, recorded):
        """Stops (or calls off) the recording; `recorded(answer)` gets the new file."""
        def stopped(answer, error):
            self.started = None
            self.waiting = False
            self.record.setText("●  Record")
            self.timer_label.setText("0:00")
            self.next_song.setEnabled(False)
            if error:
                QMessageBox.warning(self, self.windowTitle(), error)
                return
            if not answer or answer.get("cancelled"):
                return
            if answer.get("overlap_after") is not None:
                self.after.setValue(answer["overlap_after"])
            recorded(answer)
        self.api.call("POST", "/voicetracks/stop", {}, stopped)


class VoiceTrackDialog(RecordsLinks, QDialog):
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
        self.build_hearing(layout)
        self.files = QListWidget()
        self.files.setAlternatingRowColors(True)
        self.files.currentRowChanged.connect(lambda _: self.stop_listening())
        layout.addWidget(self.files, 1)
        self.listen_note = QLabel("")   # why it can't be heard (no headphones output), with a link to choose one
        self.listen_note.setWordWrap(True)
        self.listen_note.linkActivated.connect(self.choose_headphones)
        self.listen_note.hide()
        layout.addWidget(self.listen_note)
        form = QHBoxLayout()
        form.addWidget(QLabel("Starts before the song ends"))
        self.before = QDoubleSpinBox()
        self.before.setRange(0, 30)
        self.before.setSingleStep(0.5)
        self.before.setSuffix(" s")
        self.before.setValue(2.0)
        fit_to_text(self.before, "30.00 s")
        form.addWidget(self.before)
        form.addSpacing(12)
        form.addWidget(QLabel("Next song starts before it ends"))
        self.after = QDoubleSpinBox()
        self.after.setRange(0, 30)
        self.after.setSingleStep(0.5)
        self.after.setSuffix(" s")
        fit_to_text(self.after, "30.00 s")
        form.addWidget(self.after)
        form.addStretch()
        layout.addLayout(form)
        row = QHBoxLayout()
        self.place = QLabel("")
        self.place.setObjectName("muted")
        row.addWidget(self.place, 1)
        self.listen_button = make_button("▶  Listen", self.toggle_listen)
        self.listen_button.setToolTip("Plays the selected recording on the headphones (Options › Sound › Output › Headphones): "
                                      "hear it before it goes on air. With Hear the songs ticked, between the song it goes after "
                                      "(selected in the queue) and the next one, as it will go on air. Nothing of it goes on air.")
        self.listen_button.setMinimumWidth(self.listen_button.fontMetrics().horizontalAdvance(" ■  Stop · song before ") + 24)
        row.addWidget(self.listen_button)
        self.listening = None   # (the file heard, when it started)
        self.delete_button = make_button("Delete…", self.delete)
        self.delete_button.setToolTip("Deletes the selected recording (not one in the queue or on air)")
        row.addWidget(self.delete_button)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.files, self.delete)
        self.edit_button = edit = make_button("Edit…", self.edit)
        edit.setToolTip("Trim the selected recording (cue in, cue out) on its waveform and set its level")
        row.addWidget(edit)
        self.insert_button = insert = QPushButton("Put after")
        insert.setObjectName("primary")
        insert.setToolTip("Puts the selected recording in the queue after the song selected there (or the one on air)")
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
        items = self.window.selected_queue()
        if items:
            return items[0]
        now = self.window.status.get("now_playing") or {}
        return now.get("id"), now.get("title")

    def refresh(self):
        mic = self.window.status.get("mic") or {}
        self.meter.setValue(int(max(0, min(600, ((mic.get("level_db") or -100) + 60) * 10))))
        self.tick_link()
        target, title = self.target()
        self.place.setText(f"Goes after: {title}" if title else "Select a song in the queue (or play one) to put it after")
        chosen = self.recording() is not None
        self.follow_listening()
        self.listen_button.setEnabled(chosen and not self.record.isChecked())
        self.edit_button.setEnabled(chosen)
        self.delete_button.setEnabled(chosen and not self.record.isChecked())
        self.insert_button.setEnabled(chosen and target is not None)

    def toggle_listen(self):
        if self.listening:
            self.stop_listening()
            return
        file = self.recording()
        if not file:
            return

        before, after = self.songs_around()
        in_place = self.hear.isChecked() and before is not None

        def started(_answer, error):
            if error:
                if "headphones" in str(error):
                    self.listen_note.setText(f"<span style='color:{theme.AMBER}'>⚠ No headphones output is set. Listening "
                                             "plays on a second sound output, so nothing goes on air.</span> "
                                             f"<a href='options' style='color:{theme.CYAN}'>Choose headphones…</a>")
                else:
                    self.listen_note.setText(f"<span style='color:{theme.AMBER}'>⚠ {html.escape(str(error))}</span>")
                self.listen_note.show()
                return
            if self.hear.isChecked() and not in_place:
                self.listen_note.setText("<span style='color:%s'>Heard on its own: select the song it goes after in the queue "
                                         "(or play one) to hear it between its songs.</span>" % theme.TEXT_DIM)
                self.listen_note.show()
            else:
                self.listen_note.hide()
            self.listening = (file, time.monotonic())
            self.follow_listening()
        if in_place:
            body = {"file": file, "before": before, "after": after, "lead": self.lead.value(),
                    "overlap_before": self.before.value(), "overlap_after": self.after.value()}
            self.api.call("POST", "/voicetracks/listen", body, started)
        else:
            self.api.call("POST", "/voicetracks/listen", {"file": file}, started)

    def follow_listening(self):
        """The Listen button while it plays: "■  Stop  0:12"; back to Listen at the end."""
        if not self.listening:
            self.listen_button.setText(" ▶  Listen")
            return
        preview = self.window.status.get("preview") or {}
        stage = preview.get("listening")
        if stage is None and time.monotonic() - self.listening[1] > 1.5:   # it has ended
            self.listening = None
            self.listen_button.setText(" ▶  Listen")
            return
        if stage == "before":
            self.listen_button.setText(" ■  Stop · song before")
        elif stage == "after":
            self.listen_button.setText(" ■  Stop · song after")
        else:   # the voice track (on the second deck): how far in
            seconds = int(preview.get("after") or 0)
            self.listen_button.setText(f" ■  Stop  {seconds // 60}:{seconds % 60:02d}")

    def stop_listening(self):
        if self.listening:
            self.listening = None
            self.api.call("POST", "/preview/stop", {})
        if hasattr(self, "listen_button"):
            self.follow_listening()

    def choose_headphones(self, _link=None):
        self.window.show_options("Output")
        self.listen_note.hide()

    def recording(self):
        """The selected recording's file, or None (none yet: the list shows how to make one)."""
        item = self.files.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def load(self, row=0):
        def got(answer, error):
            if error or not answer:
                return
            self.files.clear()
            for track in answer.get("files", []):
                item = QListWidgetItem(voice_track_text(track))
                item.setToolTip(track["file"])
                item.setData(Qt.ItemDataRole.UserRole, track["file"])
                self.files.addItem(item)
            if self.files.count():
                self.files.setCurrentRow(min(row, self.files.count() - 1))
            else:
                hint = QListWidgetItem("No voice tracks yet: type a name above and press Record.")
                hint.setFlags(Qt.ItemFlag.NoItemFlags)   # not a recording: can't be chosen
                hint.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                hint.setForeground(QColor(theme.TEXT_DIM))
                self.files.addItem(hint)
            self.refresh()
        self.api.call("GET", "/voicetracks", done=got)

    def songs_around(self):
        target, _ = self.target()
        queue = getattr(self.window, "queue_entries", None) or []
        now = self.window.status.get("now_playing") or {}
        if target is not None and target == now.get("id"):
            return now.get("file"), queue[0]["file"] if queue else None
        for i, entry in enumerate(queue):
            if entry["id"] == target:
                return entry["file"], queue[i + 1]["file"] if i + 1 < len(queue) else None
        return None, None

    def toggle(self, on):
        if on:
            self.stop_listening()
            self.start_link(self.name.text().strip())
        else:
            self.stop_link(lambda _answer: self.load())

    def edit(self):
        if self.recording():
            CueDialog(self.window, self.recording()).exec()

    def delete(self):
        """Deletes the selected recording, once asked (the engine refuses one in the queue or on air)."""
        file = self.recording()
        if not file or self.record.isChecked():
            return
        text = self.files.currentItem().text()
        asked = QMessageBox.question(self, "Voice tracks", f"Delete this voice track?\n\n{text}\n\nIts file is deleted too.")
        if asked != QMessageBox.StandardButton.Yes:
            return
        row = self.files.currentRow()

        def done(_answer, error):
            if error:
                QMessageBox.warning(self, "Voice tracks", f"It wasn't deleted: {error}")
                return
            self.window.footer.setText("Voice track deleted")
            self.load(row)
        self.api.call("POST", "/voicetracks/delete", {"file": file}, done)

    def insert(self):
        after, title = self.target()
        if not self.recording() or after is None:
            return
        body = {"files": [self.recording()], "after": after,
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
        self.stop_listening()
        self.poll.stop()
        super().closeEvent(event)


class ImportCuesDialog(QDialog):
    """Library › Import cue points: RadioBOSS's cue in, mix and cue out points, from its database. mAirList's
    (.mmd files beside the songs) need no import: the engine reads them by itself."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Import cue points")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        intro = QLabel("<b>RadioBOSS</b> keeps its cue points in its own database (tracks.db). Import them once, "
                       "and RadiQ Player plays its songs from the same cue in, mix and cue out points.")
        intro.setWordWrap(True)
        intro.setMinimumWidth(580)   # the window's width (it is as tall as what it shows)
        layout.addWidget(intro)
        row = QHBoxLayout()
        found = cue_import.radioboss_database()   # RadioBOSS on this PC, or None
        self.database = QLineEdit(str(found or ""))
        self.database.setPlaceholderText("RadioBOSS's tracks.db: Browse… to choose it")
        self.database.textChanged.connect(lambda _t: self.update_go())
        row.addWidget(self.database, 1)
        browse = QPushButton("Browse…")
        browse.setAutoDefault(False)
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        layout.addLayout(row)
        where = QLabel("Found RadioBOSS on this PC." if found else
                       "RadioBOSS isn't on this PC. From the PC that had it, copy <b>tracks.db</b> (in "
                       "<i>%APPDATA%\\djsoft.net</i> there, with RadioBOSS closed) and choose it here. Songs in "
                       "other folders on this PC are found by their file name in the music folders.")
        where.setObjectName("muted")
        where.setWordWrap(True)
        layout.addWidget(where)
        self.replace = QCheckBox("Replace points already set in RadiQ Player")
        self.replace.setToolTip("Off: a song whose points were set here keeps them")
        layout.addWidget(self.replace)
        note = QLabel("<b>mAirList</b>: nothing to import. Its .mmd files beside the songs are read by "
                      "themselves; points set in RadiQ Player come first.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result.hide()
        layout.addWidget(self.result)
        layout.addSpacing(8)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.go = QPushButton("Import")
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.run)
        buttons.addWidget(self.go)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)   # as tall as what it shows (the result too)
        self.update_go()

    def update_go(self):
        """Import only once a file is chosen."""
        self.go.setEnabled(bool(self.database.text().strip()))

    def tell(self, text):
        self.result.setText(text)
        self.result.setVisible(bool(text))

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "RadioBOSS's track database", self.database.text(), "RadioBOSS database (tracks.db *.db)")
        if path:
            self.database.setText(path)

    def run(self):
        path = self.database.text().strip()
        if not path or not Path(path).is_file():
            self.tell("⚠ Choose RadioBOSS's tracks.db first.")
            return
        try:
            cues = cue_import.read_radioboss(path)
        except Exception as error:  # a damaged or different file
            self.tell(f"⚠ The database couldn't be read: {error}")
            return
        if not cues:
            self.tell("No song in this database has cue points set.")
            return
        self.go.setEnabled(False)
        self.tell(f"Importing {len(cues)} song(s)…")
        self.window.api.call("POST", "/cues/import", {"cues": cues, "replace": self.replace.isChecked(), "from": "RadioBOSS"},
                             self.imported, timeout=120000)

    def imported(self, answer, error):
        # (not "done": that is QDialog's own, called as it closes; this one there crashed the window on Close)
        self.go.setEnabled(True)
        if error or not isinstance(answer, dict):
            self.tell(f"⚠ {error or 'no answer from the engine'}")
            return
        lines = [f"<b>{answer.get('imported', 0)}</b> song(s) imported."]
        if answer.get("by_name"):
            lines.append(f"{answer['by_name']} of them found in the music folders by their file name (they were "
                         "in another folder on RadioBOSS's PC).")
        if answer.get("kept"):
            lines.append(f"{answer['kept']} kept their own points (tick Replace to take RadioBOSS's).")
        if answer.get("missing"):
            lines.append(f"{answer['missing']} file(s) not found on this PC (not in the music folders, or the same "
                         "name in several of them).")
        if answer.get("refused"):
            lines.append(f"{answer['refused']} with points that don't fit the file.")
        problems = answer.get("problems") or []
        if problems:
            lines.append("<span style='font-size: 8pt;'>" + "<br>".join(html.escape(p) for p in problems[:5]) + "</span>")
        self.tell("<br>".join(lines))


class PlanDialog(RecordsLinks, QDialog):
    """Voice tracking ahead: the music planned for a coming hour, with links recorded between its songs
    before it is on air. When the hour comes the engine plays the plan (music scheduling on)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.api = window.api
        self.items = []
        self.on_air = False
        self.started = None
        self.setWindowTitle("Voice tracking ahead")
        self.resize(820, 600)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Hour"))
        coming = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        self.day = QDateEdit(QDate(coming.year, coming.month, coming.day))
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("ddd d MMM yyyy")
        fit_to_text(self.day, "Wed 30 Sep 2026")   # (the year was cut off)
        self.day.dateChanged.connect(self.load)
        row.addWidget(self.day)
        self.hour = QComboBox()
        self.hour.addItems([time_12(f"{h:02d}:00") for h in range(24)])   # 12 AM … 11 PM (the index is the hour)
        self.hour.setCurrentIndex(coming.hour)
        self.hour.currentIndexChanged.connect(self.load)
        row.addWidget(self.hour)
        row.addSpacing(10)
        self.make = make_button("Make plan", self.make_plan, "primary")
        self.make.setToolTip("Pick the hour's songs now, as the music scheduler would (its clock and rules)")
        row.addWidget(self.make)
        self.hours = QSpinBox()
        self.hours.setRange(1, 24)
        self.hours.setPrefix("for ")
        self.hours.setSuffix(" hour")
        self.hours.valueChanged.connect(lambda n: self.hours.setSuffix(" hour" if n == 1 else " hours"))
        fit_to_text(self.hours, "for 24 hours")   # ("for 1 hour(s)" was cut off)
        self.hours.setToolTip("Plan this many hours from the one chosen (an hour that has a plan keeps it)")
        row.addWidget(self.hours)
        self.delete = make_button("Delete plan", self.delete_plan)
        row.addWidget(self.delete)
        row.addStretch()
        layout.addLayout(row)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Starts", "Title", "Length", "From"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setColumnWidth(0, 110)   # "10:03:25 AM"
        self.table.setColumnWidth(2, 70)
        self.table.setColumnWidth(3, 150)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self.show_place)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table, activated=self.remove,
                  context=Qt.ShortcutContext.WidgetShortcut)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.remove_button = make_button("Remove", self.remove)
        self.remove_button.setToolTip("Take the selected song or voice track out of the plan")
        row.addWidget(self.remove_button)
        self.up = make_button("Up", lambda: self.move(-1))
        self.down = make_button("Down", lambda: self.move(1))
        row.addWidget(self.up)
        row.addWidget(self.down)
        self.repick_button = make_button("Another song", self.repick)
        self.repick_button.setToolTip("Pick another song in place of the selected one (same category, by the music rules)")
        row.addWidget(self.repick_button)
        self.edit_button = make_button("Edit…", self.edit)
        self.edit_button.setToolTip("Trim the selected voice track on its waveform and set its level")
        row.addWidget(self.edit_button)
        row.addStretch()
        layout.addLayout(row)

        box = QGroupBox("Link after the selected song")
        grid = QVBoxLayout(box)
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name (e.g. Into the news)")
        row.addWidget(self.name, 1)
        self.record = QPushButton("●  Record")
        self.record.setObjectName("mic")
        self.record.setCheckable(True)
        self.record.setToolTip("Record from the input set in Mic/line…; when you stop, it goes after the selected song")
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
        grid.addLayout(row)
        self.build_hearing(grid)
        row = QHBoxLayout()
        row.addWidget(QLabel("Or a recording"))
        self.recordings = QComboBox()
        self.recordings.setMinimumWidth(260)
        self.recordings.setPlaceholderText("No recordings yet: record one above")
        row.addWidget(self.recordings, 1)
        self.put = make_button("Put after", self.put_recording)
        row.addWidget(self.put)
        grid.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Starts before the song ends"))
        self.before = QDoubleSpinBox()
        self.before.setRange(0, 30)
        self.before.setSingleStep(0.5)
        self.before.setSuffix(" s")
        self.before.setValue(2.0)
        fit_to_text(self.before, "30.00 s")
        row.addWidget(self.before)
        row.addSpacing(12)
        row.addWidget(QLabel("Next song starts before it ends"))
        self.after = QDoubleSpinBox()
        self.after.setRange(0, 30)
        self.after.setSingleStep(0.5)
        self.after.setSuffix(" s")
        fit_to_text(self.after, "30.00 s")
        row.addWidget(self.after)
        row.addStretch()
        grid.addLayout(row)
        self.place = QLabel("")
        self.place.setObjectName("muted")
        grid.addWidget(self.place)
        layout.addWidget(box)
        row = QHBoxLayout()
        note = QLabel("The plan plays when its hour comes, with music scheduling on.")
        note.setObjectName("muted")
        row.addWidget(note, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)

        self.poll = QTimer(self)
        self.poll.timeout.connect(self.tick)
        self.poll.start(250)
        self.load_recordings()
        self.load()

    def hour_text(self):
        day = self.day.date()
        return f"{day.year():04d}-{day.month():02d}-{day.day():02d}T{self.hour.currentIndex():02d}:00"

    def tick(self):
        mic = self.window.status.get("mic") or {}
        self.meter.setValue(int(max(0, min(600, ((mic.get("level_db") or -100) + 60) * 10))))
        self.tick_link()

    # --- the plan ---

    def load(self):
        hour = self.hour_text()

        def got(answer, error):
            if hour != self.hour_text():
                return  # another hour was chosen meanwhile
            self.show_plan(answer if not error else None, None if not error or "no plan" in error else error)
        self.api.call("GET", f"/plan?hour={quote(hour)}", done=got)

    def show_plan(self, plan, error=None):
        self.items = (plan or {}).get("items", [])
        self.on_air = bool((plan or {}).get("on_air"))
        selected = self.selected()
        self.table.setRowCount(len(self.items))
        for r, item in enumerate(self.items):
            starts = item.get("starts_at", "")[11:19]
            starts = time_12(starts) if starts else ""
            voice = item.get("voice")
            title = QTableWidgetItem(item.get("title") or item.get("file"))
            title.setToolTip(item.get("file"))
            if voice:
                title.setIcon(theme.icon("voice", theme.CYAN))
            if item.get("artist") and not voice and " - " not in title.text():
                title.setText(f"{item['artist']} - {title.text()}")
            cells = [QTableWidgetItem(starts), title, QTableWidgetItem(clock_text(item.get("length"))),
                     QTableWidgetItem("Voice track" if voice else item.get("category") or "")]
            for c, cell in enumerate(cells):
                if item.get("taken"):
                    cell.setForeground(QColor(theme.TEXT_FAINT))
                self.table.setItem(r, c, cell)
        if selected is not None and selected < len(self.items):
            self.table.selectRow(selected)
        if error:
            self.summary.setText(f"⚠ {error}")
        elif not plan:
            self.summary.setText("No plan for this hour yet. Make plan picks its songs now (from the hour's clock), "
                                 "so you can record the links between them.")
        else:
            songs = sum(1 for i in self.items if not i.get("voice"))
            links = len(self.items) - songs
            over = plan.get("over_by") or 0
            ends = plan.get("ends_at", "")[11:19]
            ends = time_12(ends) if ends else "?"
            fit = f"{over:+.0f} s past the hour" if over > 0 else f"{-over:.0f} s before the hour" if over < 0 else "on the hour"
            try:
                when = datetime.fromisoformat(plan.get("made", "")[:19])
                made = f"{when.day} {when.strftime('%b')}, {time_12(when.strftime('%H:%M'))}"
            except ValueError:
                made = plan.get("made", "")[:16].replace("T", " ")
            state = "On air: it can't be changed now. " if self.on_air else ""
            self.summary.setText(f"{state}{songs} songs, {links} voice track{'s' if links != 1 else ''}; ends {ends} "
                                 f"({fit}). Made {made}.")
        editable = bool(plan) and not self.on_air
        for widget in (self.remove_button, self.up, self.down, self.record, self.repick_button):
            widget.setEnabled(editable or (widget is self.record and self.record.isChecked()))
        self.update_put()
        self.delete.setEnabled(bool(plan))
        self.make.setText("Make again" if plan else "Make plan")
        self.make.setEnabled(not self.on_air)
        self.show_place()

    def selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else None

    def show_place(self):
        row = self.selected()
        if row is None or row >= len(self.items):
            self.place.setText("Select the song the link goes after")
        else:
            item = self.items[row]
            self.place.setText(f"Goes after: {item.get('title')} (starts {item.get('starts_at', '')[11:19]})")
        voice = row is not None and row < len(self.items) and bool(self.items[row].get("voice"))
        self.edit_button.setEnabled(voice)
        self.repick_button.setEnabled(row is not None and row < len(self.items) and not voice and not self.on_air)

    def make_plan(self):
        if self.hours.value() > 1:
            def made(answer, error):
                if error:
                    QMessageBox.warning(self, "Voice tracking ahead", error)
                    return
                hours = answer.get("hours", [])
                done = [h["hour"][11:16] for h in hours if h.get("made")]
                kept = [h["hour"][11:16] for h in hours if not h.get("made")]
                self.window.footer.setText(f"Planned: {', '.join(done) or 'none'}" + (f"; kept as they were: {', '.join(kept)}" if kept else ""))
                self.load()
            self.api.call("POST", "/plan", {"hour": self.hour_text(), "make": True, "hours": self.hours.value()}, made)
            return
        if self.items:
            answer = QMessageBox.question(self, "Voice tracking ahead",
                                          "Pick this hour's songs again? Its voice tracks are taken out of the plan "
                                          "(the recordings are kept).")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.api.call("POST", "/plan", {"hour": self.hour_text(), "make": True, "replace": bool(self.items)}, self.saved)

    def delete_plan(self):
        if QMessageBox.question(self, "Voice tracking ahead", "Delete this hour's plan? The hour's music will be "
                                "picked as it plays.") != QMessageBox.StandardButton.Yes:
            return
        self.api.call("DELETE", f"/plan?hour={quote(self.hour_text())}", done=lambda _a, e: self.show_plan(None, e))

    def saved(self, answer, error):
        if error:
            QMessageBox.warning(self, "Voice tracking ahead", error)
            self.load()
            return
        self.show_plan(answer)

    def send(self, items, select=None):
        body = [{k: i[k] for k in ("file", "title", "category", "voice") if i.get(k) is not None} for i in items]

        def done(answer, error):
            self.saved(answer, error)
            if not error and select is not None:
                self.table.selectRow(select)
        self.api.call("POST", "/plan", {"hour": self.hour_text(), "items": body}, done)

    def remove(self):
        row = self.selected()
        if row is None or self.on_air:
            return
        self.send(self.items[:row] + self.items[row + 1:], min(row, len(self.items) - 2))

    def repick(self):
        row = self.selected()
        if row is None or self.on_air or self.items[row].get("voice"):
            return

        def done(answer, error):
            self.saved(answer, error)
            if not error:
                self.table.selectRow(row)
        self.api.call("POST", "/plan", {"hour": self.hour_text(), "repick": row}, done)

    def move(self, step):
        row = self.selected()
        if row is None or self.on_air or not 0 <= row + step < len(self.items):
            return
        items = list(self.items)
        items[row], items[row + step] = items[row + step], items[row]
        self.send(items, row + step)

    def edit(self):
        row = self.selected()
        if row is not None and self.items[row].get("voice"):
            CueDialog(self.window, self.items[row]["file"]).exec()
            self.load()

    # --- the links ---

    def load_recordings(self, select=None):
        def got(answer, error):
            if error or not answer:
                return
            self.recordings.clear()
            for track in answer.get("files", []):
                self.recordings.addItem(voice_track_text(track), track["file"])
            if select:
                self.recordings.setCurrentIndex(max(0, self.recordings.findData(select)))
            self.update_put()
        self.api.call("GET", "/voicetracks", done=got)

    def update_put(self):
        """Put after: only with a recording to put, in a plan that can be changed."""
        self.put.setEnabled(bool(self.items) and not self.on_air and self.recordings.count() > 0)

    def insert_after(self, file):
        row = self.selected()
        if row is None or self.on_air:
            self.window.footer.setText("Select the song the link goes after")
            return
        link = {"file": file, "voice": {"overlap_before": self.before.value(), "overlap_after": self.after.value()}}
        # the song after the link is selected next, ready for the next link
        self.send(self.items[:row + 1] + [link] + self.items[row + 1:], min(row + 2, len(self.items)))

    def put_recording(self):
        file = self.recordings.currentData()
        if file:
            self.insert_after(file)

    def songs_around(self):
        row = self.selected()
        if row is None or row >= len(self.items):
            return None, None
        after = self.items[row + 1] if row + 1 < len(self.items) else None
        return self.items[row]["file"], after["file"] if after and not after.get("voice") else None

    def toggle(self, on):
        if on:
            if self.selected() is None:
                self.record.setChecked(False)
                QMessageBox.information(self, "Voice tracking ahead", "Select the song the link goes after first.")
                return
            self.start_link(self.name.text().strip() or f"Link {self.hour_text()[11:13]}h")
        else:
            def recorded(answer):
                self.name.clear()
                self.load_recordings(answer.get("file"))
                self.insert_after(answer.get("file"))
            self.stop_link(recorded)

    def closeEvent(self, event):
        if self.record.isChecked():
            self.api.call("POST", "/voicetracks/stop", {})
        self.poll.stop()
        super().closeEvent(event)


def seconds_text(seconds):
    """1:02.50 for 62.5 seconds."""
    minutes, rest = divmod(max(0.0, seconds), 60)
    return f"{int(minutes)}:{rest:05.2f}"


class Waveform(QWidget):
    """A file's waveform with its cue points. Clicking or dragging sets the chosen point (`clicked`,
    in seconds); the mouse wheel zooms in and out around the pointer."""

    clicked = pyqtSignal(float)
    listen = pyqtSignal(float)
    # cutting (drag a part) and drawing the level (click a point); Ctrl+click takes one away
    cut = pyqtSignal(float, float)
    level_point = pyqtSignal(float, float)
    remove_at = pyqtSignal(float)
    COLORS = {"cue_in": theme.GREEN, "mix": theme.AMBER, "cue_out": theme.RED}
    LABELS = {"cue_in": "in", "mix": "mix", "cue_out": "out"}
    # the drawn level's scale: the top is +12 dB, the bottom -60 dB
    DB_TOP, DB_BOTTOM = 12.0, -60.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(130)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.peaks, self.rms, self.seconds = [], [], 0.0
        self.points, self.auto_mix = {}, None
        self.view = (0.0, 0.0)
        self.hover = None
        self.playhead = None
        self.note = "Reading the waveform…"
        self.mode = "point"  # or "cut", "level"
        self.cuts, self.envelope = [], []
        self.drag_from, self.selection = None, None

    def set_wave(self, seconds, peaks, rms=None):
        self.seconds, self.peaks = max(seconds, 0.001), peaks
        self.rms = rms if rms and len(rms) == len(peaks) else []   # an older engine sends none
        self.view = (0.0, self.seconds)
        self.note = "" if peaks else "No waveform"
        self.update()

    def set_points(self, points, auto_mix=None):
        self.points, self.auto_mix = dict(points), auto_mix
        self.update()

    def set_edits(self, cuts, envelope):
        self.cuts, self.envelope = [list(c) for c in cuts], [list(p) for p in envelope]
        self.update()

    def y_of(self, db, height):
        return (self.DB_TOP - db) / (self.DB_TOP - self.DB_BOTTOM) * height

    def db_of(self, y):
        height = max(self.height() - 16, 1)
        db = self.DB_TOP - y / height * (self.DB_TOP - self.DB_BOTTOM)
        return round(min(max(db, self.DB_BOTTOM), self.DB_TOP) * 2) / 2

    def x_of(self, t):
        start, end = self.view
        return (t - start) / max(end - start, 1e-6) * self.width()

    def t_of(self, x):
        start, end = self.view
        return min(max(start + x / max(self.width(), 1) * (end - start), 0.0), self.seconds)

    def label(self, p, x, y, text):
        """A marker's name beside its line: on the right, or on the left when it would run off the edge."""
        width = p.fontMetrics().horizontalAdvance(text)
        left = x + 3 + width > self.width() - 2
        at = x - 3 - width if left else x + 3
        p.drawText(QPointF(at, y), text)
        return at

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor(theme.FIELD))
        p.setPen(QColor(theme.BORDER))
        p.drawRect(0, 0, w - 1, h - 1)
        ruler = 16
        mid = (h - ruler) / 2
        if not self.peaks:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, self.note)
            return
        # the peaks: each pixel column shows the loudest part under it (dimmer), and inside them the average
        # level (bright): a loud, compressed song is no longer one solid block, its shape shows
        n = len(self.peaks)
        start, end = self.view
        peak_pen, rms_pen = QColor(theme.BLUE), QColor(theme.CYAN)
        if self.rms:
            peak_pen.setAlpha(110)
        for x in range(w):
            a = int(self.t_of(x) / self.seconds * n)
            b = max(int(self.t_of(x + 1) / self.seconds * n), a + 1)
            peak = max(self.peaks[a:b], default=0.0)
            half = max(peak * (mid - 4), 0.5)
            p.setPen(peak_pen)
            p.drawLine(x, int(mid - half), x, int(mid + half))
            if self.rms:
                part = self.rms[a:b]
                level = sum(part) / len(part) if part else 0.0
                half = max(min(level, peak) * (mid - 4), 0.5)
                p.setPen(rms_pen)
                p.drawLine(x, int(mid - half), x, int(mid + half))
        # what isn't played (before the cue in, after the cue out) is shaded
        shade = QColor(theme.BACKGROUND)
        shade.setAlpha(170)
        if self.points.get("cue_in") is not None:
            p.fillRect(QRectF(0, 0, self.x_of(self.points["cue_in"]), h - ruler), shade)
        if self.points.get("cue_out") is not None:
            x = self.x_of(self.points["cue_out"])
            p.fillRect(QRectF(x, 0, w - x, h - ruler), shade)
        # the parts cut out, and the part being chosen
        cut_shade = QColor(theme.RED)
        cut_shade.setAlpha(80)
        for a, b in self.cuts + ([list(self.selection)] if self.selection else []):
            x0, x1 = self.x_of(min(a, b)), self.x_of(max(a, b))
            p.fillRect(QRectF(x0, 0, max(x1 - x0, 1), h - ruler), shade if [a, b] in self.cuts else cut_shade)
            if [a, b] in self.cuts:
                p.setPen(QPen(QColor(theme.RED), 1))
                p.drawLine(int(x0), 0, int(x1), h - ruler)
                p.drawLine(int(x0), h - ruler, int(x1), 0)
                p.drawText(QPointF(x0 + 3, h - ruler - 4), "cut")
        # the level drawn by hand (and 0 dB while drawing)
        if self.envelope or self.mode == "level":
            height = h - ruler
            if self.mode == "level":
                pen = QPen(QColor(theme.TEXT_DIM))
                pen.setStyle(Qt.PenStyle.DotLine)
                p.setPen(pen)
                y0 = self.y_of(0.0, height)
                p.drawLine(0, int(y0), w, int(y0))
                p.drawText(QPointF(4, y0 - 3), "0 dB")
            if self.envelope:
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(QPen(QColor(theme.AMBER), 2))
                pts = [QPointF(self.x_of(t), self.y_of(db, height)) for t, db in self.envelope]
                first, last = pts[0], pts[-1]
                line = [QPointF(0, first.y())] + pts + [QPointF(w, last.y())]
                for a, b in zip(line, line[1:]):
                    p.drawLine(a, b)
                p.setBrush(QColor(theme.AMBER))
                for point in pts:
                    p.drawEllipse(point, 3, 3)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        # the time ruler
        span = end - start
        step = next((s for s in (0.1, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300) if span / s <= 10), 600)
        p.setPen(QColor(theme.TEXT_DIM))
        t = (int(start / step) + 1) * step
        while t < end:
            x = self.x_of(t)
            p.drawLine(int(x), h - ruler, int(x), h - ruler + 4)
            p.drawText(QRectF(x - 40, h - ruler + 2, 80, ruler), Qt.AlignmentFlag.AlignCenter, f"{int(t // 60)}:{int(round(t)) % 60:02d}" if step >= 1 else f"{t:.1f}")
            t += step
        # the points
        if self.auto_mix is not None and self.points.get("mix") is None:
            pen = QPen(QColor(theme.AMBER))
            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            x = self.x_of(self.auto_mix)
            p.drawLine(int(x), 0, int(x), h - ruler)
            self.label(p, x, 12, "mix (auto)")
        for key, color in self.COLORS.items():
            value = self.points.get(key)
            if value is None:
                continue
            x = self.x_of(value)
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(int(x), 0, int(x), h - ruler)
            self.label(p, x, 12 if key != "mix" else 26, self.LABELS[key])
        if self.playhead is not None and start <= self.playhead <= end:
            p.setPen(QPen(QColor(theme.TEXT_STRONG), 2))
            x = self.x_of(self.playhead)
            p.drawLine(int(x), 0, int(x), h - ruler)
        if self.hover is not None:
            p.setPen(QColor(theme.TEXT_SOFT))
            x = self.x_of(self.hover)
            p.drawLine(int(x), 0, int(x), h - ruler)
            text = f"{self.hover:.2f} s"
            p.drawText(QPointF(min(x + 4, w - 60), h - ruler - 4), text)

    def mousePressEvent(self, event):
        t = round(self.t_of(event.position().x()), 2)
        if event.button() == Qt.MouseButton.LeftButton and self.peaks:
            if self.mode != "point" and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.remove_at.emit(t)
            elif self.mode == "cut":
                self.drag_from, self.selection = t, (t, t)
            elif self.mode == "level":
                self.level_point.emit(t, self.db_of(event.position().y()))
            else:
                self.clicked.emit(t)
        elif event.button() == Qt.MouseButton.RightButton and self.peaks:
            self.listen.emit(t)

    def mouseReleaseEvent(self, event):
        if self.drag_from is not None and event.button() == Qt.MouseButton.LeftButton:
            a, b = sorted((self.drag_from, round(self.t_of(event.position().x()), 2)))
            self.drag_from, self.selection = None, None
            if b - a >= 0.05:
                self.cut.emit(a, b)
            self.update()

    def set_playhead(self, seconds):
        if seconds != self.playhead:
            self.playhead = seconds
            self.update()

    def mouseMoveEvent(self, event):
        if not self.peaks:
            return
        self.hover = self.t_of(event.position().x())
        if event.buttons() & Qt.MouseButton.LeftButton:
            if self.mode == "cut" and self.drag_from is not None:
                self.selection = (self.drag_from, round(self.hover, 2))
            elif self.mode == "point":
                self.clicked.emit(round(self.hover, 2))
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def wheelEvent(self, event):
        if not self.peaks:
            return
        at = self.t_of(event.position().x())
        start, end = self.view
        factor = 0.5 if event.angleDelta().y() > 0 else 2.0
        span = min(max((end - start) * factor, 2.0), self.seconds)
        frac = (at - start) / max(end - start, 1e-6)
        start = min(max(at - frac * span, 0.0), self.seconds - span)
        self.view = (start, start + span)
        self.update()


class CueDialog(QDialog):
    """A file's cue points: where it starts (cue in), where the next song starts over it (mix) and where
    it ends (cue out), in seconds in the file."""

    POINTS = (("cue_in", "Cue in", "It starts here (what comes before isn't played)."),
              ("mix", "Mix", "The next song starts here, and this one fades out over the crossfade."),
              ("cue_out", "Cue out", "It ends here."))

    def __init__(self, window, file):
        super().__init__(window)
        self.window = window
        self.file = file
        self.setWindowTitle("Cue points and level")
        self.resize(780, 600)
        layout = QVBoxLayout(self)
        name = QLabel(Path(file).name)
        name.setObjectName("section")
        name.setToolTip(file)
        layout.addWidget(name)
        self.about = QLabel("Reading the file…")
        self.about.setWordWrap(True)
        self.about.setObjectName("hint")
        layout.addWidget(self.about)
        self.wave = Waveform()
        self.wave.clicked.connect(self.wave_clicked)
        self.wave.listen.connect(lambda at: self.listen(at, 8.0))
        self.wave.cut.connect(self.add_cut)
        self.wave.level_point.connect(self.add_level_point)
        self.wave.remove_at.connect(self.remove_at)
        self.cuts, self.envelope = [], []
        layout.addWidget(self.wave, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Listen (headphones)"))
        for text, slot, tip in (("Around cue in", self.listen_in, "From 3 s before the cue in to 3 s after it"),
                                ("Around mix", self.listen_mix, "From 4 s before the mix point (set or automatic) to 4 s after it"),
                                ("Around cue out", self.listen_out, "The last 5 s before the cue out (or the end) and 2 s past it")):
            button = make_button(text, slot)
            button.setToolTip(tip + ". Right-click the waveform to listen from anywhere.")
            button.setAutoDefault(False)
            row.addWidget(button)
        stop = make_button("Stop", self.stop_listening)
        stop.setAutoDefault(False)
        row.addWidget(stop)
        row.addStretch()
        layout.addLayout(row)
        self.listen_note = QLabel("")
        self.listen_note.setWordWrap(True)
        self.listen_note.setTextFormat(Qt.TextFormat.RichText)
        self.listen_note.setOpenExternalLinks(False)
        self.listen_note.linkActivated.connect(self.choose_headphones)
        self.listen_note.hide()
        layout.addWidget(self.listen_note)
        self.listen_from = None
        self.playing = QTimer(self)
        self.playing.timeout.connect(self.follow)
        row = QHBoxLayout()
        row.addWidget(QLabel("Clicking the waveform sets"))
        self.click_sets = QComboBox()
        for key, label, _ in self.POINTS:
            self.click_sets.addItem(label, key)
        self.click_sets.addItem("A part to cut out (drag over it)", "cut")
        self.click_sets.addItem("The level (click to add a point)", "level")
        self.click_sets.setCurrentIndex(1)
        self.click_sets.currentIndexChanged.connect(lambda _: self.set_mode())
        row.addWidget(self.click_sets)
        self.click_hint = QLabel("(the mouse wheel zooms in and out)")
        self.click_hint.setObjectName("hint")
        row.addWidget(self.click_hint)
        row.addStretch()
        layout.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Edit"))
        for text, slot, tip in (("Fade in", self.fade_in, "The level rises from silence over the first second (from the cue in)"),
                                ("Fade out", self.fade_out, "The level falls to silence over the last 2 seconds (before the cue out)"),
                                ("Clear cuts", self.clear_cuts, "Puts back every part cut out"),
                                ("Clear level", self.clear_level, "Takes away the level drawn by hand")):
            button = make_button(text, slot)
            button.setToolTip(tip)
            button.setAutoDefault(False)
            row.addWidget(button)
        self.edits_label = QLabel("")
        self.edits_label.setObjectName("hint")
        row.addWidget(self.edits_label)
        row.addStretch()
        layout.addLayout(row)
        self.auto_mix = None
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        self.fields = {}
        for key, label, tip in self.POINTS:
            row = QHBoxLayout()
            use = QCheckBox()
            use.setToolTip(tip)
            box = QDoubleSpinBox()
            box.setDecimals(2)
            box.setSingleStep(0.1)
            box.setSuffix(" s")
            box.setRange(0, 24 * 3600)
            box.setFixedWidth(150)   # "3600.00 s" and its arrows (140 at most cut a long song's "370.90 s")
            box.setEnabled(False)
            box.setToolTip(tip)
            shown = QLabel("")
            shown.setObjectName("hint")
            use.toggled.connect(box.setEnabled)
            box.valueChanged.connect(lambda value, shown=shown: shown.setText(seconds_text(value)))
            use.toggled.connect(lambda _: self.show_points())
            box.valueChanged.connect(lambda _: self.show_points())
            row.addWidget(use)
            row.addWidget(box)
            row.addWidget(shown)
            row.addStretch()
            form.addRow(label, row)
            self.fields[key] = (use, box, shown)
        self.level = QDoubleSpinBox()
        self.level.setRange(-20, 20)
        self.level.setDecimals(1)
        self.level.setSingleStep(0.5)
        self.level.setSuffix(" dB")
        self.level.setMaximumWidth(140)
        self.level.setToolTip("Turns this file up or down, on top of the loudness correction "
                              "(e.g. a voice track recorded too quietly)")
        form.addRow("Level", self.level)
        layout.addLayout(form)
        hint = QLabel("Cue in, cue out and the cuts are made with a 5 ms fade, so nothing clicks. Without a mix point set here, "
                      "a song in the music folders gets one where its fade-out begins (Options › Files).")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        layout.addWidget(hint)
        buttons = QHBoxLayout()
        clear = make_button("Clear", self.clear)
        clear.setAutoDefault(False)
        buttons.addWidget(clear)
        buttons.addStretch()
        self.save_button = make_button("Save", self.save, "primary")
        self.save_button.setEnabled(False)
        self.save_button.setDefault(True)
        buttons.addWidget(self.save_button)
        buttons.addWidget(make_button("Close", self.reject))
        layout.addLayout(buttons)
        self.window.api.call("GET", "/cues?file=" + quote(file), done=self.loaded)
        self.window.api.call("GET", f"/waveform?points=4000&file={quote(file)}", done=self.got_wave)

    # --- listening on the headphones, whatever the cue points (to hear what is cut) ---

    def point(self, key):
        use, box, _ = self.fields[key]
        return box.value() if use.isChecked() else None

    def listen_in(self):
        self.listen(max(0.0, (self.point("cue_in") or 0.0) - 3.0), 6.0)

    def listen_mix(self):
        mix = self.point("mix") if self.point("mix") is not None else self.auto_mix
        if mix is None:
            self.tell_listen("No mix point: set one, or listen around the cue out.")
            return
        self.listen(max(0.0, mix - 4.0), 8.0)

    def listen_out(self):
        out = self.point("cue_out")
        end = out if out is not None else self.wave.seconds
        self.listen(max(0.0, end - 5.0), 7.0)

    def tell_listen(self, text):
        self.listen_note.setText(text)
        self.listen_note.setVisible(bool(text))

    def choose_headphones(self, _link=None):
        """Options › Output, where the headphones output is chosen; the message goes once one is set."""
        self.window.show_options("Output")
        self.tell_listen("")

    def listen(self, at, seconds):
        def started(answer, error):
            if error:
                if "headphones" in str(error):
                    # listening goes to a second output (headphones), never on air: none chosen yet
                    self.tell_listen(f"<span style='color:{theme.AMBER}'>⚠ No headphones output is set. Listening "
                                     "plays on a second sound output, so nothing goes on air.</span> "
                                     f"<a href='options' style='color:{theme.CYAN}'>Choose headphones…</a>")
                else:
                    self.tell_listen(f"<span style='color:{theme.AMBER}'>⚠ {html.escape(str(error))}</span>")
                return
            self.tell_listen("")
            self.listen_from = answer.get("from", at)
            self.playing.start(100)
        self.window.api.call("POST", "/preview", {"file": self.file, "from": round(at, 3), "seconds": seconds, "raw": True}, started)

    def follow(self):
        def got(status, error):
            heard = None if error or not status else (status.get("preview") or {}).get("before")
            if heard is None or self.listen_from is None:
                self.playing.stop()
                self.wave.set_playhead(None)
            else:
                self.wave.set_playhead(self.listen_from + heard)
        self.window.api.call("GET", "/status", done=got)

    def stop_listening(self):
        self.window.api.call("POST", "/preview/stop", {})
        self.listen_from = None

    def done(self, result):
        if self.listen_from is not None:
            self.stop_listening()
        self.playing.stop()
        super().done(result)

    def got_wave(self, answer, error):
        if error or not isinstance(answer, dict):
            self.wave.note = f"No waveform: {error or 'no answer'}"
            self.wave.update()
            return
        self.wave.set_wave(answer.get("seconds") or 0.0, answer.get("peaks") or [], answer.get("rms"))

    def show_points(self):
        if hasattr(self, "wave"):
            points = {key: box.value() if use.isChecked() else None for key, (use, box, _) in self.fields.items()}
            self.wave.set_points(points, self.auto_mix)

    def wave_clicked(self, seconds):
        use, box, _ = self.fields[self.click_sets.currentData()]
        use.setChecked(True)
        box.setValue(seconds)

    # --- cuts and the level drawn by hand ---

    def set_mode(self):
        mode = self.click_sets.currentData()
        self.wave.mode = mode if mode in ("cut", "level") else "point"
        self.click_hint.setText({"cut": "(drag over it; Ctrl+click a cut puts it back)",
                                 "level": "(top +12 dB, bottom silent; Ctrl+click removes a point)"}
                                .get(mode, "(the mouse wheel zooms in and out)"))
        self.wave.update()

    def show_edits(self):
        self.wave.set_edits(self.cuts, self.envelope)
        cut = sum(b - a for a, b in self.cuts)
        parts = []
        if self.cuts:
            parts.append(f"{len(self.cuts)} cut{'s' if len(self.cuts) > 1 else ''} ({seconds_text(cut)} left out)")
        if self.envelope:
            parts.append(f"level drawn ({len(self.envelope)} points)")
        self.edits_label.setText(", ".join(parts))

    def add_cut(self, a, b):
        cuts = sorted(self.cuts + [[a, b]])
        merged = []
        for cut in cuts:
            if merged and cut[0] <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], cut[1])
            else:
                merged.append(list(cut))
        self.cuts = merged
        self.show_edits()

    def add_level_point(self, t, db):
        near = (self.wave.view[1] - self.wave.view[0]) * 0.01
        self.envelope = sorted([p for p in self.envelope if abs(p[0] - t) > near] + [[t, db]])
        self.show_edits()

    def remove_at(self, t):
        if self.wave.mode == "cut":
            self.cuts = [c for c in self.cuts if not c[0] <= t <= c[1]]
        elif self.envelope:
            nearest = min(self.envelope, key=lambda p: abs(p[0] - t))
            self.envelope.remove(nearest)
        self.show_edits()

    def ends(self):
        start = self.point("cue_in") or 0.0
        end = self.point("cue_out") if self.point("cue_out") is not None else self.wave.seconds
        return start, end

    def fade_in(self):
        start, end = self.ends()
        top = min(start + 1.0, end)
        self.envelope = sorted([p for p in self.envelope if not start <= p[0] <= top] + [[round(start, 2), -60.0], [round(top, 2), 0.0]])
        self.show_edits()

    def fade_out(self):
        start, end = self.ends()
        if not end:
            return
        low = max(end - 2.0, start)
        self.envelope = sorted([p for p in self.envelope if not low <= p[0] <= end] + [[round(low, 2), 0.0], [round(end, 2), -60.0]])
        self.show_edits()

    def clear_cuts(self):
        self.cuts = []
        self.show_edits()

    def clear_level(self):
        self.envelope = []
        self.show_edits()

    def loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.about.setText(f"⚠ The cue points couldn't be read: {error or 'no answer'}")
            return
        length = answer.get("length")
        for key, _, _ in self.POINTS:
            use, box, shown = self.fields[key]
            if length:
                box.setMaximum(length)
            value = answer.get(key)
            box.setValue(value if value is not None else (length or 0) if key == "cue_out" else 0)
            shown.setText(seconds_text(box.value()))
            use.setChecked(value is not None)
        self.level.setValue(answer.get("gain_db") or 0.0)
        self.cuts = [list(c) for c in answer.get("cuts") or []]
        self.envelope = [list(p) for p in answer.get("envelope") or []]
        self.show_edits()
        parts = [f"Length {seconds_text(length)}." if length else "Length not known until it plays."]
        self.auto_mix = answer.get("plays_with_mix") if answer.get("auto_mix") else None
        self.show_points()
        if answer.get("auto_mix"):
            parts.append(f"It mixes at {seconds_text(answer['plays_with_mix'])}, where its fade-out begins (automatic).")
        elif answer.get("mix") is None and answer.get("fade_at") is not None and not answer.get("in_library"):
            parts.append("Not in the music folders: no automatic mix point.")
        if answer.get("source") == "mairlist":
            parts.append("These points are mAirList's (its .mmd file); saving makes them RadiQ Player's own.")
        if (answer.get("intro_overlap") or 0) > 0:
            parts.append(f"Its intro starts quietly: it starts {answer['intro_overlap']:.1f} s sooner.")
        self.about.setText(" ".join(parts))
        self.save_button.setEnabled(True)

    def clear(self):
        for use, _, _ in self.fields.values():
            use.setChecked(False)
        self.level.setValue(0.0)
        self.cuts, self.envelope = [], []
        self.show_edits()

    def save(self):
        body = {"file": self.file}
        for key, (use, box, _) in self.fields.items():
            body[key] = round(box.value(), 3) if use.isChecked() else None
        body["gain_db"] = round(self.level.value(), 1) or None
        body["cuts"] = [[round(a, 3), round(b, 3)] for a, b in self.cuts]
        body["envelope"] = [[round(t, 3), round(db, 1)] for t, db in self.envelope]

        def done(answer, error):
            if error:
                QMessageBox.warning(self, "Cue points", error)
                return
            self.window.footer.setText(f"Cue points of {Path(self.file).name} saved")
            self.accept()

        self.window.api.call("POST", "/cues", body, done)


class StreamDialog(QDialog):
    """Streaming to an Icecast or Shoutcast server."""

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Streaming server")
        self.resize(560, 480)
        form = QFormLayout(self)
        self.enabled = QCheckBox("Stream the station to this server")
        self.enabled.setChecked(info.get("enabled", False))
        form.addRow(self.enabled)
        self.kind = QComboBox()
        self.kind.addItem("Icecast", "icecast")
        self.kind.addItem("Shoutcast", "shoutcast")
        self.kind.setCurrentIndex(max(0, self.kind.findData(info.get("kind", "icecast"))))
        self.kind.currentIndexChanged.connect(lambda _: self.show_kind())
        form.addRow("Server", self.kind)
        self.format = QComboBox()
        self.format.addItem("MP3", "mp3")
        self.format.addItem("Ogg Vorbis (Icecast only)", "ogg")
        self.format.setCurrentIndex(max(0, self.format.findData(info.get("format", "mp3"))))
        form.addRow("Format", self.format)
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
        self.stream_id = QSpinBox()
        self.stream_id.setRange(1, 999)
        self.stream_id.setMinimumWidth(100)
        self.stream_id.setValue(int(info.get("stream_id", 1)))
        self.stream_id.setToolTip("Shoutcast 2 servers can carry several streams: 1 is the first (Shoutcast 1 has only that one).")
        form.addRow("Stream ID", self.stream_id)
        self.user = QLineEdit(info.get("user", "source"))
        form.addRow("User", self.user)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("(unchanged)" if info.get("password_set") else "")
        form.addRow("Password", self.password)
        self.bitrate = QComboBox()
        for kbps in (64, 96, 112, 128, 160, 192, 256, 320):
            self.bitrate.addItem(f"{kbps} kbps", kbps)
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
        self.stream_id.setEnabled(not icecast)
        # Shoutcast takes MP3 only
        ogg = self.format.model().item(self.format.findData("ogg"))
        ogg.setEnabled(icecast)
        if not icecast:
            self.format.setCurrentIndex(self.format.findData("mp3"))

    def config(self):
        config = {"enabled": self.enabled.isChecked(), "kind": self.kind.currentData(), "format": self.format.currentData(),
                  "stream_id": self.stream_id.value(), "host": self.host.text().strip(), "port": self.port.value(),
                  "mount": self.mount.text().strip() or "/live", "user": self.user.text().strip() or "source", "bitrate": self.bitrate.currentData(),
                  "name": self.name.text().strip(), "genre": self.genre.text().strip(), "description": self.description.text().strip(),
                  "url": self.url.text().strip(), "public": self.public.isChecked()}
        if self.password.text():
            config["password"] = self.password.text()
        return config


def stream_error_text(server, short=False):
    """Why a server isn't connected, in plain words: a refused login says whether a password is saved
    (`short`: a few words for the list; the whole of it goes under the list)."""
    error = (server.get("state") or {}).get("error") or ""
    if " 401" in error or "Authentication" in error or "Unauthorized" in error:
        if not server.get("password_set") and not server.get("password"):
            return "no password saved" if short else "No password is saved for this server: Edit… it and type the server's password."
        return "login refused" if short else "The server refused the user name or password: check them with Edit… (your streaming provider has them)."
    if short:
        return error if len(error) <= 40 else error[:38] + "…"
    return error


def listeners_text(state):
    """ "3 listeners (peak 7)", from the server's status page ("" when it hasn't told)."""
    count = state.get("listeners")
    if count is None:
        return ""
    peak = state.get("peak_listeners")
    return f"{count} listener{'' if count == 1 else 's'}" + (f" (peak {peak})" if peak is not None else "")


def server_colour(server):
    """Green when connected, red when it can't connect, None otherwise (off, not started, connecting)."""
    state = server.get("state") or {}
    if not server.get("enabled") or server.get("unsaved"):
        return None
    return theme.GREEN if state.get("connected") else theme.RED if state.get("error") else None


def same_server(a, b):
    return all(a.get(k) == b.get(k) for k in ("kind", "host", "port", "mount", "format", "stream_id"))


def server_text(server):
    """One line for a streaming server: where, the quality, and how it is."""
    icecast = server.get("kind", "icecast") == "icecast"
    where = f"{server.get('host') or '(no address)'}:{server.get('port', 8000)}" + (server.get("mount", "") if icecast else "")
    if not icecast and server.get("stream_id", 1) > 1:
        where += f" #{server['stream_id']}"
    state = server.get("state") or {}
    if not server.get("enabled"):
        how = "■ stopped (Start sends it again)"
    elif server.get("unsaved"):   # added or changed here: the engine has it once OK is pressed
        how = "not started yet: OK starts it"
    elif state.get("connected"):
        since = (state.get("since") or "").partition("T")[2][:5]
        sent = state.get("bytes", 0) / 1e6
        how = "● connected" + (f" since {time_12(since)}" if since else "") + (f", {sent:.1f} MB sent" if sent >= 0.1 else "")
        if state.get("listeners") is not None:
            how += ", " + listeners_text(state)
    elif state.get("error"):
        how = "⚠ not connected: " + stream_error_text(server, short=True)
    else:
        how = "connecting…"
    form = "Ogg" if server.get("format") == "ogg" else "MP3"
    return f"{where}   ·  {server.get('kind', 'icecast').capitalize()}, {form} {server.get('bitrate', 128)} kbps   ·  {how}"


class StreamServersDialog(QDialog):
    """The streaming servers (up to 4): the station is sent to each one turned on, at its own quality.
    The engine always keeps one server's setup: one with no address is a blank, not listed (an empty list
    says how to add one) and sent back turned off when every server is removed."""

    MAX = 4
    HINT = ("No streaming servers yet. Add… to send the station to an Icecast or Shoutcast server "
            "(its address, port and password come from your streaming provider).")

    def __init__(self, servers, parent=None, api=None):
        super().__init__(parent)
        self.setWindowTitle("Streaming")
        self.resize(780, 340)   # a server's line whole, with why it isn't connected
        self.api = api
        servers = [dict(s) for s in servers]
        self.blank = next((s for s in servers if not (s.get("host") or "").strip()), {})
        self.servers = [s for s in servers if (s.get("host") or "").strip()]
        layout = QVBoxLayout(self)
        note = QLabel("The station is sent to every server turned on, each at its own quality "
                      "(e.g. a main server and a backup, or a low-quality stream for phones).")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.list = HintList(self.HINT)
        self.list.setObjectName("bordered")
        self.list.setItemDelegate(theme.TextColours(self.list))   # connected green, not connected red
        self.list.doubleClicked.connect(lambda _: self.edit())
        self.list.currentRowChanged.connect(lambda _: self.update_buttons())
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        layout.addWidget(self.list)
        self.detail = QLabel()   # the selected server's state in full (the list's line is short)
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.hide()
        layout.addWidget(self.detail)
        row = QHBoxLayout()
        self.add_button = make_button("Add…", self.add)
        row.addWidget(self.add_button)
        self.edit_button = make_button("Edit…", self.edit)
        row.addWidget(self.edit_button)
        self.remove_button = make_button("Remove", self.remove)
        row.addWidget(self.remove_button)
        self.toggle_button = QPushButton()   # Stop / Start the selected server, at once (kept in the list)
        self.toggle_button.setIconSize(QSize(15, 15))
        self.toggle_button.clicked.connect(self.toggle)
        row.addWidget(self.toggle_button)
        row.addStretch()
        layout.addLayout(row)
        where = QLabel("Whether each server is connected shows here (checked every 2 s) and, all the time, at the "
                       "bottom of the main window: ● Streaming in green, or ● Stream down in red.")
        where.setObjectName("muted")
        where.setWordWrap(True)
        layout.addWidget(where)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.redraw()
        self.watch = QTimer(self)   # the servers' state while the window is open
        self.watch.timeout.connect(self.refresh)
        if api is not None:
            self.watch.start(2000)

    def refresh(self):
        def got(info, error):
            if error or not isinstance(info, dict):
                return
            live = info.get("servers") or []
            changed = False
            for server in self.servers:
                if server.get("unsaved"):
                    continue
                match = next((s for s in live if same_server(s, server)), None)
                if match is not None and match.get("state") != server.get("state"):
                    server["state"] = match.get("state")
                    changed = True
            if changed:
                self.redraw(self.list.currentRow())
        self.api.call("GET", "/streams", done=got)

    def redraw(self, current=0):
        self.list.clear()
        for server in self.servers:
            self.list.addItem(server_text(server))
            item = self.list.item(self.list.count() - 1)
            colour = server_colour(server)
            if colour:
                item.setForeground(QColor(colour))
            error = (server.get("state") or {}).get("error")
            if error:
                item.setToolTip(f"{stream_error_text(server)}\n\nThe server said: {error}")
        if self.servers:
            self.list.setCurrentRow(min(current, len(self.servers) - 1))
        self.add_button.setEnabled(len(self.servers) < self.MAX)
        self.add_button.setToolTip("" if len(self.servers) < self.MAX else f"At most {self.MAX} servers")
        self.update_buttons()

    def update_buttons(self):
        """Edit… and Remove act on the selected server."""
        row = self.list.currentRow()
        chosen = 0 <= row < len(self.servers)
        self.edit_button.setEnabled(chosen)
        self.remove_button.setEnabled(chosen)
        on = chosen and self.servers[row].get("enabled")
        self.toggle_button.setText(" Stop" if on or not chosen else " Start")
        self.toggle_button.setObjectName("stop" if on else "")
        self.toggle_button.setIcon(theme.icon("stop" if on or not chosen else "play", theme.STOP_TEXT if on else theme.TEXT_SOFT))
        self.toggle_button.setToolTip("Stops sending the station to this server now (it stays in the list: Start sends it again)" if on or not chosen
                                      else "Sends the station to this server again, now")
        self.toggle_button.style().unpolish(self.toggle_button)
        self.toggle_button.style().polish(self.toggle_button)
        self.toggle_button.setEnabled(chosen)
        self.show_detail()

    def toggle(self):
        """Stop (or Start) the selected server at once: the list is saved to the engine now, not at OK."""
        row = self.list.currentRow()
        if not 0 <= row < len(self.servers):
            return
        server = self.servers[row]
        server["enabled"] = not server.get("enabled")
        server["state"] = {}
        if self.api is None:
            server["unsaved"] = True
            self.redraw(row)
            return
        body = self.body()
        self.toggle_button.setEnabled(False)

        def done(answer, error):
            if error:
                server["enabled"] = not server["enabled"]
                QMessageBox.warning(self, "Streaming", error)
                self.redraw(row)
                return
            self.applied = body   # what the engine has now: OK needn't send it again
            live = (answer or {}).get("servers") or []
            for s in self.servers:
                s.pop("unsaved", None)
                if s.get("password"):
                    s["password_set"] = True
                match = next((x for x in live if same_server(x, s)), None)
                s["state"] = (match or {}).get("state") or {}
            self.redraw(row)
        self.api.call("POST", "/streams", body, done)

    def show_detail(self):
        """Under the list: why the selected server isn't connected, whole, with what to do."""
        row = self.list.currentRow()
        server = self.servers[row] if 0 <= row < len(self.servers) else {}
        state = server.get("state") or {}
        text = ""
        if server.get("enabled") and not server.get("unsaved") and state.get("error") and not state.get("connected"):
            text = f"⚠ {stream_error_text(server)}"
            if stream_error_text(server) != state["error"]:
                text += f"  (The server said: {state['error']})"
        self.detail.setText(text)
        self.detail.setStyleSheet(f"color: {theme.RED};")
        self.detail.setVisible(bool(text))

    def add(self):
        if len(self.servers) >= self.MAX:
            return
        first = self.servers[0] if self.servers else self.blank
        # a new server starts with the station's details of the first
        info = {k: first[k] for k in ("name", "genre", "description", "url") if k in first}
        info["enabled"] = True
        dialog = StreamDialog(info, self)
        if dialog.exec():
            self.servers.append({**dialog.config(), "unsaved": True})
            self.redraw(len(self.servers) - 1)

    def edit(self):
        row = self.list.currentRow()
        if not 0 <= row < len(self.servers):
            return
        dialog = StreamDialog(self.servers[row], self)
        if dialog.exec():
            old = self.servers[row]
            new = dialog.config()
            new["state"] = old.get("state") if same_server(new, old) else {}
            new["password_set"] = bool(new.get("password")) or old.get("password_set", False)
            new["unsaved"] = True   # the engine has the change once OK is pressed
            self.servers[row] = new
            self.redraw(row)

    def remove(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.servers):
            self.servers.pop(row)
            self.redraw(row)

    def body(self):
        keep = ("enabled", "kind", "format", "stream_id", "host", "port", "mount", "user", "password", "bitrate", "name", "genre", "description", "url", "public")
        # none left: the engine keeps one server's setup, a blank turned off (the station's details kept)
        servers = self.servers or [{**{k: v for k, v in self.blank.items() if k in ("name", "genre", "description", "url", "public")},
                                    "enabled": False, "host": ""}]
        return {"servers": [{k: s[k] for k in keep if k in s} for s in servers]}


# common e-mail services: (name, (SMTP server, port, security))
EMAIL_PROVIDERS = [
    ("Gmail", ("smtp.gmail.com", 587, "starttls")),
    ("Outlook / Hotmail", ("smtp-mail.outlook.com", 587, "starttls")),
    ("Microsoft 365 (work)", ("smtp.office365.com", 587, "starttls")),
    ("Yahoo Mail", ("smtp.mail.yahoo.com", 465, "ssl")),
]


# the SMS services (the engine's alerts::SMS_PROVIDERS): the fields each needs, as (label, hint); None: not asked
SMS_PROVIDERS = {
    "africastalking": {"name": "Africa's Talking",
                       "user": ("Username", "the Africa's Talking app's username (sandbox to try it)"),
                       "key": ("API key", "the app's API key"), "address": None,
                       "sender": ("Sender name", "the sender name, if the account has one"),
                       "note": "Africa's Talking (africastalking.com): an account with credit; each alert is one SMS to each "
                               "number. The key stays on this PC."},
    "beem": {"name": "Beem Africa",
             "user": ("API key", "from Beem's dashboard › Profile › Authentication Information"),
             "key": ("Secret key", "the secret key shown beside it"), "address": None,
             "sender": ("Sender name", "a sender ID approved for the account (INFO when empty)"),
             "note": "Beem (beem.africa): an account with SMS credit. The secret key stays on this PC."},
    "nextsms": {"name": "NextSMS",
                "user": ("Username", "the NextSMS account's username"),
                "key": ("Password", "the account's password"), "address": None,
                "sender": ("Sender name", "a sender ID approved for the account"),
                "note": "NextSMS (nextsms.co.tz): an account with SMS credit. The password stays on this PC."},
    "twilio": {"name": "Twilio",
               "user": ("Account SID", "AC… from the Twilio Console"),
               "key": ("Auth token", "the Auth Token beside it"), "address": None,
               "sender": ("From", "your Twilio number (+1…) or an approved sender name"),
               "note": "Twilio (twilio.com): each alert is one SMS to each number, from the number bought there. "
                       "The token stays on this PC."},
    "infobip": {"name": "Infobip",
                "user": None,
                "key": ("API key", "from the Infobip portal (API keys)"),
                "address": ("Base URL", "your account's, e.g. xxxxx.api.infobip.com (on the portal's home page)"),
                "sender": ("Sender name", "a sender approved for the account"),
                "note": "Infobip (infobip.com): an account with credit; the base URL and API key are on its portal. "
                        "The key stays on this PC."},
    "other": {"name": "Other (a web address)",
              "user": None, "key": None,
              "address": ("Address", "https://… with {to} and {message} where the number and the text go"),
              "sender": None,
              "note": "Any SMS service that sends with a web address: put {to} and {message} in it, e.g. "
                      "https://sms.example.co.tz/send?user=X&key=Y&to={to}&text={message}. It is called once for each "
                      "number. The address stays on this PC."},
    # listed only once a studio phone is paired (Settings › OnAir Phone), or when it is already the one chosen
    "onair": {"name": "OnAir Phone (the studio phone)",
              "user": None, "key": None, "address": None, "sender": None,
              "note": "The studio phone paired in Settings › OnAir Phone sends each alert from its own SIM, through RadiQ Online: "
                      "no SMS account, only the phone's airtime. RadiQ Online must be linked and the phone online (if the "
                      "internet is down, the alert waits)."},
}


def listen_address(server):
    """Where listeners hear a streaming server: Icecast http://host:port/mount; Shoutcast 1 http://host:port/,
    Shoutcast 2's stream ID n http://host:port/stream/n/ (None without an address)."""
    host = (server.get("host") or "").strip()
    if not host:
        return None
    port = server.get("port", 8000)
    if server.get("kind", "icecast") == "shoutcast":
        sid = server.get("stream_id", 1) or 1
        return f"http://{host}:{port}/" + (f"stream/{sid}/" if sid > 1 else "")
    mount = server.get("mount") or "/"
    return f"http://{host}:{port}{mount if mount.startswith('/') else '/' + mount}"


class SilenceDialog(QDialog):
    """The dead-air alarm: when the station is silent while it should be playing (on this PC's output,
    or on the public stream), and who is told (a webhook, e-mail, SMS)."""

    def got_streams(self, info, error):
        if not error and isinstance(info, dict):
            self.streams = [s for s in info.get("servers") or [] if listen_address(s)]
        self.update_enabled()

    def fill_stream(self):
        """Use my stream: the first server turned on (else the first there is)."""
        chosen = next((s for s in self.streams if s.get("enabled")), None) or (self.streams[0] if self.streams else None)
        if chosen:
            self.listen_url.setText(listen_address(chosen))

    def update_enabled(self):
        on = self.enabled.isChecked()
        for widget in getattr(self, "watched", []):
            widget.setEnabled(on)
        self.off_note.setVisible(not on)
        if hasattr(self, "use_stream"):
            self.use_stream.setEnabled(on and bool(getattr(self, "streams", [])))
            self.use_stream.setToolTip("Fills in the listening address of the stream this player sends" if self.streams
                                       else "No streaming server yet (Settings › Streaming…)")

    def __init__(self, alert, parent=None, api=None):
        super().__init__(parent)
        self.setWindowTitle("Silence alarm")
        self.resize(640, 420)
        self.api = api
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        page = QWidget()
        form = QFormLayout(page)
        self.enabled = QCheckBox("Watch for dead air while playing")
        self.enabled.setChecked(alert.get("enabled", True))
        self.enabled.toggled.connect(self.update_enabled)
        form.addRow(self.enabled)
        self.off_note = QLabel("Off: nothing is watched (this PC's output nor the stream). Tick it to set the alarm.")
        self.off_note.setObjectName("muted")
        self.off_note.setWordWrap(True)
        form.addRow(self.off_note)
        self.watched = []   # what only counts while watching: greyed while it's off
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
            button = make_button(text)
            button.clicked.connect(lambda _, folder=folder: self.choose(folder))
            row.addWidget(button)
            self.watched.append(button)
        form.addRow("Fallback", row)
        row = QHBoxLayout()
        self.listen_url = QLineEdit(alert.get("listen_url") or "")
        self.listen_url.setPlaceholderText("http://… the station's public stream (optional)")
        self.listen_url.setToolTip("Listened to like a listener does: silence there, or the stream down, raises the alarm too "
                                   "(it only tells; this PC's output may be fine)")
        row.addWidget(self.listen_url, 1)
        self.use_stream = QPushButton("Use my stream")
        self.use_stream.setToolTip("Fills in the listening address of the stream this player sends (Settings › Streaming…)")
        self.use_stream.clicked.connect(self.fill_stream)
        row.addWidget(self.use_stream)
        form.addRow("Listen to the stream", row)
        self.webhook = QLineEdit(alert.get("webhook") or "")
        self.webhook.setPlaceholderText("https://… (POST of JSON; or a GET with {message} in it, e.g. a Telegram bot)")
        self.webhook.setToolTip("A web address told of the alarm (a webhook): optional; e-mail and SMS are on their own tabs")
        form.addRow("Webhook (web address)", self.webhook)
        self.when_clocks_stop = QCheckBox("Also when the music clocks stop the music (no hour clock now)")
        self.when_clocks_stop.setChecked(alert.get("when_clocks_stop", True))
        self.when_clocks_stop.setToolTip("With Music scheduling › Start and stop the music on its own: nothing is on air once it "
                                         "stops, so the alerts are sent (the silent song isn't skipped, nor the fallback played)")
        form.addRow(self.when_clocks_stop)
        self.watched += [self.seconds, self.threshold, self.skip, self.fallback, self.listen_url, self.use_stream, self.webhook,
                         self.when_clocks_stop]
        for widget in (self.seconds, self.threshold, self.listen_url, self.webhook):
            label = form.labelForField(widget) or form.labelForField(widget.parentWidget())
            if label is not None:
                self.watched.append(label)
        for field in (self.fallback, self.listen_url):   # the rows' labels (their fields are inside a row)
            for i in range(form.rowCount()):
                item = form.itemAt(i, QFormLayout.ItemRole.FieldRole)
                if item is not None and item.layout() is not None and item.layout().indexOf(field) >= 0:
                    label = form.itemAt(i, QFormLayout.ItemRole.LabelRole)
                    if label is not None and label.widget() is not None:
                        self.watched.append(label.widget())
        self.streams = []   # the streaming servers, for Use my stream
        if api is not None:
            api.call("GET", "/streams", done=self.got_streams)
        self.update_enabled()
        tabs.addTab(page, "Dead air")

        email = alert.get("email") or {}
        self.has_password = bool(email.get("has_password"))
        self.has_api_key = bool((alert.get("sms") or {}).get("has_api_key"))
        page = QWidget()
        form = QFormLayout(page)
        self.provider = QComboBox()   # fills in the server, port and security of common e-mail services
        for name, _setup in EMAIL_PROVIDERS:
            self.provider.addItem(name)
        self.provider.addItem("Other (type the server)")
        known = [i for i, (_n, setup) in enumerate(EMAIL_PROVIDERS) if setup[0] == (email.get("server") or "").strip().lower()]
        self.provider.setPlaceholderText("Choose your e-mail service (fills in the server)")
        self.provider.setCurrentIndex(known[0] if known else -1 if not email.get("server") else len(EMAIL_PROVIDERS))
        self.provider.activated.connect(self.provider_chosen)
        form.addRow("Provider", self.provider)
        self.smtp_server = QLineEdit(email.get("server") or "")
        self.smtp_server.setPlaceholderText("smtp.gmail.com")
        form.addRow("SMTP server", self.smtp_server)
        row = QHBoxLayout()
        self.smtp_port = QSpinBox()
        self.smtp_port.setRange(1, 65535)
        self.smtp_port.setValue(int(email.get("port") or 587))
        self.smtp_port.setMinimumWidth(90)
        row.addWidget(self.smtp_port)
        self.smtp_security = QComboBox()
        for name, label in (("starttls", "STARTTLS (port 587)"), ("ssl", "SSL (port 465)"), ("none", "None (a server on the station's network)")):
            self.smtp_security.addItem(label, name)
        self.smtp_security.setCurrentIndex(max(0, self.smtp_security.findData(email.get("security") or "starttls")))
        self.smtp_security.currentIndexChanged.connect(self.security_changed)
        row.addWidget(self.smtp_security, 1)
        form.addRow("Port", row)
        self.smtp_user = QLineEdit(email.get("user") or "")
        self.smtp_user.setPlaceholderText("the account, e.g. station@gmail.com")
        form.addRow("User", self.smtp_user)
        self.smtp_password = QLineEdit()
        self.smtp_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.smtp_password.setPlaceholderText("(kept as it is)" if email.get("has_password") else "for Gmail, an app password")
        form.addRow("Password", self.smtp_password)
        self.smtp_from = QLineEdit(email.get("from") or "")
        self.smtp_from.setPlaceholderText("the user, when empty")
        form.addRow("From", self.smtp_from)
        self.smtp_to = QLineEdit(", ".join(email.get("to") or []))
        self.smtp_to.setPlaceholderText("who is told: addresses, separated by commas")
        form.addRow("Send to", self.smtp_to)
        self.email_warning = QLabel()   # what isn't an e-mail address
        self.email_warning.setObjectName("warning")
        self.email_warning.setWordWrap(True)
        self.email_warning.hide()
        form.addRow(self.email_warning)
        form.addRow(self.note("Gmail: turn on 2-step verification, then make an app password (Google Account › Security › "
                              "App passwords) and use it here. The password stays on this PC."))
        tabs.addTab(page, "E-mail")

        sms = alert.get("sms") or {}
        self.sms_saved = sms.get("provider") or "africastalking"   # the key kept is this service's
        page = QWidget()
        form = QFormLayout(page)
        self.sms_form = form
        self.sms_provider = QComboBox()
        paired = [d for d in (getattr(parent, "phone_devices", None) or []) if isinstance(d, dict)]
        for key, setup in SMS_PROVIDERS.items():
            if key != "onair" or paired or self.sms_saved == "onair":
                self.sms_provider.addItem(setup["name"], key)
        self.sms_provider.setCurrentIndex(max(0, self.sms_provider.findData(self.sms_saved)))
        form.addRow("Service", self.sms_provider)
        self.sms_user = QLineEdit(sms.get("username") or "")
        form.addRow("Username", self.sms_user)
        self.sms_key = QLineEdit()
        self.sms_key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API key", self.sms_key)
        self.sms_address = QLineEdit(sms.get("url") or "" if self.sms_saved in ("infobip", "other") else "")
        form.addRow("Address", self.sms_address)
        self.sms_to = QLineEdit(", ".join(sms.get("to") or []))
        self.sms_to.setPlaceholderText("+255712345678, +255…")
        form.addRow("Send to", self.sms_to)
        self.sms_warning = QLabel()   # numbers without the country code (Africa's Talking refuses them)
        self.sms_warning.setObjectName("warning")
        self.sms_warning.setWordWrap(True)
        self.sms_warning.hide()
        form.addRow(self.sms_warning)
        self.sms_sender = QLineEdit(sms.get("sender_id") or "")
        self.sms_sender.setMaxLength(16)
        form.addRow("Sender name", self.sms_sender)
        self.sms_url = sms.get("url") if self.sms_saved == "africastalking" else None   # another address (tests)
        self.sms_note = self.note("")
        form.addRow(self.sms_note)
        self.sms_provider.currentIndexChanged.connect(lambda _: self.sms_service_changed())
        self.sms_service_changed()
        tabs.addTab(page, "SMS")
        if api is not None and self.sms_provider.findData("onair") < 0:
            # the main window asks every 30 s: ask now too, so a phone paired a moment ago is listed
            api.call("GET", "/online/phone/status", done=self.phones_known)

        bottom = QHBoxLayout()
        self.test = make_button("Send a test alert")
        self.test.setToolTip("Saves this setup, then sends a test to the webhook, the e-mail addresses and the phones")
        self.test.clicked.connect(self.send_test)
        bottom.addWidget(self.test)
        self.test_result = QLabel("")
        self.test_result.setObjectName("muted")
        self.test_result.setWordWrap(True)
        bottom.addWidget(self.test_result, 1)
        layout.addLayout(bottom)
        for field in (self.webhook, self.smtp_server, self.smtp_password, self.smtp_to, self.sms_user, self.sms_key, self.sms_to,
                      self.sms_address):
            field.textChanged.connect(lambda _: self.show_who())
        self.enabled.toggled.connect(lambda _: self.show_who())
        self.smtp_server.textEdited.connect(lambda _: self.provider.setCurrentIndex(len(EMAIL_PROVIDERS)))
        self.show_who()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def note(text):
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    def provider_chosen(self, index):
        if 0 <= index < len(EMAIL_PROVIDERS):
            server, port, security = EMAIL_PROVIDERS[index][1]
            self.smtp_server.setText(server)
            self.smtp_security.setCurrentIndex(max(0, self.smtp_security.findData(security)))
            self.smtp_port.setValue(port)
        else:
            self.smtp_server.setFocus()

    def phones_known(self, answer, error):
        """A studio phone is paired: the OnAir Phone becomes one of the SMS services."""
        if error or not (answer or {}).get("devices") or self.sms_provider.findData("onair") >= 0:
            return
        self.sms_provider.addItem(SMS_PROVIDERS["onair"]["name"], "onair")

    def sms_service_changed(self):
        """The SMS tab shows the fields the chosen service needs, named as it names them."""
        provider = self.sms_provider.currentData()
        service = SMS_PROVIDERS[provider]
        for field, what in ((self.sms_user, "user"), (self.sms_key, "key"), (self.sms_address, "address"), (self.sms_sender, "sender")):
            shown = service[what]
            self.sms_form.setRowVisible(field, bool(shown))
            if shown:
                label, hint = shown
                self.sms_form.labelForField(field).setText(label)
                field.setPlaceholderText(hint)
        if service["key"] and self.has_api_key and provider == self.sms_saved:
            self.sms_key.setPlaceholderText("(kept as it is)")
        self.sms_note.setText(service["note"])
        if hasattr(self, "test"):
            self.show_who()

    def who(self):
        """Who is told of an alarm as the window is filled in: the webhook, e-mail and SMS that are complete."""
        told = []
        if self.webhook.text().strip():
            told.append("the webhook")
        mails = self.split(self.smtp_to.text())
        if mails and self.smtp_server.text().strip() and (self.smtp_password.text() or self.has_password or not self.smtp_user.text().strip()):
            told.append(f"e-mail to {len(mails)} address{'' if len(mails) == 1 else 'es'}")
        phones = self.split(self.sms_to.text())
        service = SMS_PROVIDERS[self.sms_provider.currentData()]
        key = self.sms_key.text().strip() or (self.has_api_key and self.sms_provider.currentData() == self.sms_saved)
        if phones and (not service["user"] or self.sms_user.text().strip()) and (not service["key"] or key) \
                and (not service["address"] or self.sms_address.text().strip()):
            told.append(f"SMS to {len(phones)} phone{'' if len(phones) == 1 else 's'}"
                        + (" by the OnAir Phone" if self.sms_provider.currentData() == "onair" else ""))
        return told

    @staticmethod
    def bad_phones(numbers):
        """The numbers Africa's Talking won't take: they need the country code (+255…), digits only."""
        return [n for n in numbers if not re.fullmatch(r"\+\d{8,15}", n.replace(" ", "").replace("-", ""))]

    @staticmethod
    def bad_emails(addresses):
        return [a for a in addresses if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a)]

    def show_who(self):
        """The line beside Send a test alert: who is told (the button only when someone is), and what's wrong
        with the numbers and addresses typed."""
        bad = self.bad_phones(self.split(self.sms_to.text()))
        self.sms_warning.setText(f"⚠ {', '.join(bad)}: {'it needs' if len(bad) == 1 else 'they need'} the country code, "
                                 "e.g. +255712345678 (not 0712345678)" if bad else "")
        self.sms_warning.setVisible(bool(bad))
        bad = self.bad_emails(self.split(self.smtp_to.text()))
        self.email_warning.setText(f"⚠ {', '.join(bad)}: not an e-mail address" if bad else "")
        self.email_warning.setVisible(bool(bad))
        told = self.who()
        if told:
            text = "Alerts go to: " + ", ".join(told) + "."
            if not self.enabled.isChecked():
                text += " But the alarm is off: tick Watch for dead air (Dead air tab) to have them sent."
            self.test_result.setText(text)
        else:
            self.test_result.setText("No one is told yet: fill in a webhook (Dead air), or the E-mail or SMS tab.")
        self.test.setEnabled(self.api is not None and bool(told))

    def security_changed(self):
        port = {"starttls": 587, "ssl": 465}.get(self.smtp_security.currentData())
        if port and self.smtp_port.value() in (25, 465, 587):
            self.smtp_port.setValue(port)

    def choose(self, folder):
        if folder:
            path = QFileDialog.getExistingDirectory(self, "Fallback folder")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Fallback file", "", AUDIO_FILTER)
        if path:
            self.fallback.setText(os.path.normpath(path))

    @staticmethod
    def split(text):
        return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]

    def alert(self):
        email = {"server": self.smtp_server.text().strip(), "port": self.smtp_port.value(), "security": self.smtp_security.currentData(),
                 "user": self.smtp_user.text().strip(), "from": self.smtp_from.text().strip(), "to": self.split(self.smtp_to.text())}
        if self.smtp_password.text():
            email["password"] = self.smtp_password.text()
        provider = self.sms_provider.currentData()
        service = SMS_PROVIDERS[provider]
        url = self.sms_address.text().strip() or None if service["address"] else self.sms_url if provider == "africastalking" else None
        sms = {"provider": provider, "username": self.sms_user.text().strip() if service["user"] else "",
               "to": self.split(self.sms_to.text()), "sender_id": (self.sms_sender.text().strip() or None) if service["sender"] else None,
               "url": url}
        if self.sms_key.text().strip() and service["key"]:
            sms["api_key"] = self.sms_key.text().strip()
        return {"enabled": self.enabled.isChecked(), "seconds": self.seconds.value(), "threshold_db": self.threshold.value(),
                "skip": self.skip.isChecked(), "when_clocks_stop": self.when_clocks_stop.isChecked(), "fallback": self.fallback.text().strip() or None, "webhook": self.webhook.text().strip() or None,
                "listen_url": self.listen_url.text().strip() or None, "email": email, "sms": sms}

    def send_test(self):
        self.test.setEnabled(False)
        self.test_result.setText("Saving and sending…")

        def tested(answer, error):
            self.test.setEnabled(bool(self.who()))
            if error:
                self.test_result.setText(f"⚠ {error}")
                return
            lines = [f"{name}: {'✓ sent' if result == 'sent' else '⚠ ' + str(result)}"
                     for name, result in (("Webhook", answer.get("webhook")), ("E-mail", answer.get("email")), ("SMS", answer.get("sms")))
                     if result is not None]
            self.test_result.setText("\n".join(lines) or "Nothing to send to: set up a webhook, e-mail or SMS first.")

        def saved(_answer, error):
            if error:
                self.test.setEnabled(bool(self.who()))
                self.test_result.setText(f"⚠ {error}")
                return
            self.api.call("POST", "/silence/test", None, tested, timeout=45000)

        self.api.call("POST", "/silence", self.alert(), saved)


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


def fit_to_text(box, sample):
    """Makes a spin box (or date box) wide enough for `sample` in its own font, at any screen scaling: Qt
    doesn't count the stylesheet's room for the arrows (22 px) and padding, and Windows 11's own style keeps a
    margin inside the text too, so the numbers were cut off. Polished first: the stylesheet's font, not Qt's."""
    box.ensurePolished()
    box.setMinimumWidth(box.fontMetrics().horizontalAdvance(sample) + 8 + 8 + 22 + 2 + 30)


class TwoDigits(QSpinBox):
    """A spin box showing 05, not 5 (minutes and seconds); it wraps round (59 then 00)."""

    def __init__(self, low, high):
        super().__init__()
        self.setRange(low, high)
        self.setWrapping(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        fit_to_text(self, "00")

    def textFromValue(self, value):
        return f"{value:02d}"


class HintList(QListWidget):
    """A list that shows a hint (what to do first) while it is empty."""

    def __init__(self, hint, parent=None):
        super().__init__(parent)
        self.hint = hint

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() == 0 and self.hint:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(theme.TEXT_DIM))
            painter.drawText(self.viewport().rect().adjusted(12, 8, -12, -8),
                             int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.hint)
            painter.end()


class WeekCell(QStyledItemDelegate):
    """An hour of the music week, drawn as a box of its own (the table's grid lines came out uneven at 125 %
    scaling): its clock's colour and name; selected (to Set a clock), outlined in the accent."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(1.5, 1.5, -1.5, -1.5)
        brush = index.data(Qt.ItemDataRole.BackgroundRole)
        fill = brush.color() if brush is not None else QColor(theme.FIELD)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            painter.setPen(QPen(QColor(theme.CYAN), 1.5))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
        else:
            painter.setPen(QPen(QColor(theme.BORDER if brush is None else fill), 1))
        painter.setBrush(fill.lighter(125) if selected else fill)
        painter.drawRoundedRect(rect, 3, 3)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        if text:
            font = QFont(option.font)
            font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
            painter.setFont(font)
            painter.setPen(QColor(theme.TEXT))
            inner = rect.adjusted(3, 0, -3, 0)
            painter.drawText(inner, int(Qt.AlignmentFlag.AlignCenter),
                             QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(inner.width())))
        painter.restore()


class TickCell(QStyledItemDelegate):
    """A box of the event grid, drawn here as a box of its own (not by the style: Windows 11's could leave a
    ticked box looking empty; nor with the table's grid lines, which came out uneven at 125 % scaling): empty,
    an outlined box; under the mouse, lighter; ticked, filled with the accent and a ✓."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(3, 3, -3, -3)
        ticked = bool(index.data(Qt.ItemDataRole.UserRole))
        over = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if ticked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.BLUE))
        else:
            painter.setPen(QPen(QColor(theme.BORDER_STRONG if over else theme.BORDER), 1))
            painter.setBrush(QColor(theme.HOVER if over else theme.FIELD))
            rect = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.drawRoundedRect(rect, 4, 4)
        if ticked:
            painter.setPen(QColor("#FFFFFF"))
            font = QFont(option.font)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), "✓")
        painter.restore()


class TimesHeader(QHeaderView):
    """The event grid's times (at the side), drawn here: the stylesheet's header colour hid a ticked time's own
    (in the accent colour); the time under the mouse is brighter (a click ticks its whole row)."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)
        self.setSectionsClickable(True)
        self.setMouseTracking(True)
        self.over = -1

    def mouseMoveEvent(self, event):
        index = self.logicalIndexAt(event.position().toPoint())
        if index != self.over:
            self.over = index
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.over = -1
        self.viewport().update()
        super().leaveEvent(event)

    def paintSection(self, painter, rect, index):
        painter.save()
        painter.fillRect(rect, QColor(theme.PANEL))
        painter.setPen(QColor(theme.LINE))
        painter.drawLine(rect.topRight(), rect.bottomRight())
        model = self.model()
        text = model.headerData(index, Qt.Orientation.Vertical, Qt.ItemDataRole.DisplayRole) or ""
        ticked = model.headerData(index, Qt.Orientation.Vertical, Qt.ItemDataRole.ForegroundRole) is not None
        font = QFont(self.font())
        font.setPointSizeF(9)
        font.setWeight(QFont.Weight.Bold if ticked else QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(theme.CYAN if ticked else theme.TEXT if index == self.over else theme.TEXT_DIM))
        painter.drawText(rect.adjusted(8, 0, -6, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), str(text))
        painter.restore()

    def sizeHint(self):
        size = super().sizeHint()
        font = QFont(self.font())
        font.setPointSizeF(9)
        font.setWeight(QFont.Weight.Bold)
        size.setWidth(QFontMetrics(font).horizontalAdvance("12:00:00 PM") + 16)
        return size


class EventDialog(QDialog):
    """A new timed event: its files, name, times and days (a grid: a row for every time of the day, every 30
    minutes or as the user chooses, and a column per day; a ticked box = it runs then; nothing ticked at
    first), an optional first and last date (it doesn't run outside them: an expired event stays listed but
    never plays). Given an event (from GET /api/events), it edits that one."""

    ROW_HEIGHT = 32
    STEPS = (5, 10, 15, 20, 30, 60)   # minutes between the grid's rows

    def __init__(self, parent=None, event=None):
        super().__init__(parent)
        self.title = "Edit a schedule item" if event else "Add to the schedule"
        self.setWindowTitle(self.title)
        self.files = []
        self.ticks = {}       # "HH:MM:SS" -> sorted days ticked
        self.own_times = set()   # times added by hand (off the grid's step): kept as rows
        settings = getattr(parent, "window_settings", None) or {}
        self.step = settings.get("event_grid_minutes", 30) if settings.get("event_grid_minutes", 30) in self.STEPS else 30
        form = QFormLayout(self)
        # what it plays first: choosing the files names the event
        self.files_label = QLabel("No files")
        self.files_label.setObjectName("muted")
        pick = QPushButton("Choose files…")
        pick.clicked.connect(self.pick)
        self.name = QLineEdit()
        # the grid's step, and a time of one's own (e.g. 6:05 PM, or to the second)
        self.every = QComboBox()
        for minutes in self.STEPS:
            self.every.addItem("1 hour" if minutes == 60 else f"{minutes} minutes", minutes)
        self.every.setCurrentIndex(self.STEPS.index(self.step))
        self.every.setToolTip("How far apart the grid's times are")
        self.every.currentIndexChanged.connect(self.step_changed)
        start = (datetime.now() + timedelta(minutes=1)).replace(second=0, microsecond=0)
        self.hour = TwoDigits(1, 12)
        self.hour.setToolTip("Hour (1-12)")
        self.minute = TwoDigits(0, 59)
        self.minute.setToolTip("Minute")
        self.second = TwoDigits(0, 59)
        self.second.setToolTip("Second")
        self.half = QComboBox()
        self.half.addItems(["AM", "PM"])
        self.half.ensurePolished()
        self.half.setMinimumWidth(self.half.fontMetrics().horizontalAdvance("PM") + 8 + 26 + 2 + 30)
        self.half.setToolTip("AM: midnight to noon (12 AM is midnight)  ·  PM: noon to midnight (12 PM is noon)")
        self.set_time(start.hour, start.minute, 0)
        clock = QHBoxLayout()
        clock.setSpacing(4)
        every_label = QLabel("Every")
        every_label.setObjectName("muted")
        clock.addWidget(every_label)
        clock.addWidget(self.every)
        clock.addSpacing(16)
        other = QLabel("Another time")
        other.setObjectName("muted")
        clock.addWidget(other)
        for i, part in enumerate((self.hour, self.minute, self.second)):
            if i:
                colon = QLabel(":")
                colon.setObjectName("muted")
                clock.addWidget(colon)
            clock.addWidget(part)
        clock.addWidget(self.half)
        add_time = make_button("Add")
        add_time.setToolTip("Adds this time to the grid as a row of its own (nothing ticked: tick its days)")
        add_time.clicked.connect(self.add_slot)
        clock.addWidget(add_time)
        clock.addStretch()
        # the grid: a row per time, a column per day
        self.grid = QTableWidget(0, 7)
        self.grid.setObjectName("bordered")
        self.grid.setHorizontalHeaderLabels(DAYS)
        self.grid.setVerticalHeader(TimesHeader(self.grid))
        self.grid.setItemDelegate(TickCell(self.grid))
        self.grid.setMouseTracking(True)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.grid.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.grid.setShowGrid(False)   # each cell draws its own box (TickCell)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.grid.verticalHeader().setDefaultSectionSize(self.ROW_HEIGHT)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.grid.horizontalHeader().sectionClicked.connect(self.toggle_day)
        self.grid.verticalHeader().sectionClicked.connect(self.toggle_row)
        self.grid.cellClicked.connect(self.toggle_cell)
        self.grid.setMinimumHeight(self.ROW_HEIGHT * 8 + 34)
        self.grid.setMinimumWidth(7 * 56 + 110)
        hint = QLabel("Click a box to tick it  ·  a time ticks its whole row  ·  a day adds it at the times ticked")
        hint.setObjectName("muted")
        hint.setToolTip("Tick the boxes of the days and times it runs. A time (at the side) ticks or unticks its whole "
                        "row; a day (at the top) ticks or unticks that day at the times already ticked.")
        self.summary = studio.ElidedLabel("")   # one line (a wrapped label here overlapped the grid)
        # optional dates: from (it starts that day) and until (its last day); unticked = no limit
        today = QDate.currentDate()
        self.from_on = QCheckBox("From")
        self.from_date = QDateEdit(today)
        self.until_on = QCheckBox("Until")
        self.until_date = QDateEdit(today.addMonths(1))
        dates = QHBoxLayout()
        dates.setSpacing(6)
        for box, edit, tip in ((self.from_on, self.from_date, "The first day it runs (before it, it doesn't)"),
                               (self.until_on, self.until_date, "Its last day: after it the event has expired and doesn't run")):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd MMM yyyy")
            fit_to_text(edit, "30 Sep 2026")
            edit.setEnabled(False)
            box.setToolTip(tip)
            edit.setToolTip(tip)
            box.toggled.connect(edit.setEnabled)
            dates.addWidget(box)
            dates.addWidget(edit)
            dates.addSpacing(8)
        dates.addStretch()
        self.hard = QCheckBox("Start exactly on time (fade out what's playing)")
        self.hard.setChecked(True)
        own = QLabel("For the station's own things at set times: the news, station IDs, a show. Ads are booked in RadiQ "
                     "Online and come here as breaks, with their proof of play.")
        own.setWordWrap(True)
        own.setObjectName("muted")
        form.addRow(own)
        form.addRow("Plays", pick)
        form.addRow("", self.files_label)
        form.addRow("Name", self.name)
        form.addRow("Times", clock)
        days = QVBoxLayout()   # the grid with its hint and summary under it (wrapped labels in a form row overlap)
        days.setSpacing(6)
        days.addWidget(self.grid, 1)
        days.addWidget(hint)
        days.addWidget(self.summary)
        form.addRow("Days", days)
        form.addRow("Dates", dates)
        form.addRow("", self.hard)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        if event:
            self.load(event)
        self.draw_grid()
        ticked = [t for t in self.times() if self.ticks.get(t)]
        self.first_view = ticked[0] if ticked else start.strftime("%H:%M:00")   # shown when the dialog opens

    def showEvent(self, event):
        super().showEvent(event)
        if self.first_view:
            time, self.first_view = self.first_view, None
            QTimer.singleShot(0, lambda: self.scroll_to(time))
            # again once the dialog has its size: scrolled while it was still being laid out, the grid's range was
            # shorter and the jump stopped early (it opened at 2:30 AM for 10:30 PM)
            QTimer.singleShot(150, lambda: self.scroll_to(time))

    # the grid
    def times(self):
        """The grid's rows: every `step` minutes of the day, plus times of one's own and those ticked."""
        rows = {f"{m // 60:02d}:{m % 60:02d}:00" for m in range(0, 24 * 60, self.step)}
        rows |= self.own_times | {t for t, days in self.ticks.items() if days}
        return sorted(rows)

    def draw_grid(self):
        grid = self.grid
        rows = self.times()
        grid.setRowCount(len(rows))
        for row, time in enumerate(rows):
            header = QTableWidgetItem(time_12(time[:5] if time.endswith(":00") else time))
            header.setData(Qt.ItemDataRole.UserRole, time)
            header.setToolTip("Click to tick or untick every day at this time")
            if self.ticks.get(time):   # a ticked time stands out (the headers are already semi-bold)
                header.setForeground(QColor(theme.CYAN))
                font = header.font()
                font.setBold(True)
                header.setFont(font)
            grid.setVerticalHeaderItem(row, header)
            days = self.ticks.get(time, [])
            for column in range(7):
                cell = QTableWidgetItem("")
                cell.setData(Qt.ItemDataRole.UserRole, column + 1 in days)
                cell.setToolTip(f"{DAYS[column]} {time_12(time)}")
                grid.setItem(row, column, cell)
        self.show_summary()

    def show_summary(self):
        slots = self.slots()
        if not slots:
            self.summary.setText("Nothing ticked yet.")
        else:
            text = "; ".join(f"{time_12(s['time'][:5] if s['time'].endswith(':00') else s['time'])} {days_text(s['days'])}"
                             for s in slots[:6])
            self.summary.setText(f"Runs at {len(slots)} time{'s' if len(slots) > 1 else ''}: {text}" + (" …" if len(slots) > 6 else ""))

    def scroll_to(self, time):
        rows = self.times()
        row = next((i for i, t in enumerate(rows) if t >= time), len(rows) - 1)
        self.grid.scrollToItem(self.grid.item(max(row - 1, 0), 0), QAbstractItemView.ScrollHint.PositionAtTop)

    def row_time(self, row):
        return self.grid.verticalHeaderItem(row).data(Qt.ItemDataRole.UserRole)

    def set_days(self, time, days):
        """Ticks these days (1 = Monday) at a time ("HH:MM:SS"), and only these."""
        time = full_time(time)
        if days:
            self.ticks[time] = sorted(set(days))
        else:
            self.ticks.pop(time, None)
        self.draw_grid()

    def toggle_cell(self, row, column):
        time = self.row_time(row)
        days = set(self.ticks.get(time, []))
        days ^= {column + 1}
        self.set_days(time, days)

    def toggle_row(self, row):
        """Every day at this time, or none."""
        time = self.row_time(row)
        self.set_days(time, [] if len(self.ticks.get(time, [])) == 7 else range(1, 8))

    def toggle_day(self, column):
        """This day at every time already ticked (on another day), or off at all of them."""
        day = column + 1
        used = [t for t, days in self.ticks.items() if days]
        if not used:
            return
        on = not all(day in self.ticks[t] for t in used)
        for time in used:
            days = set(self.ticks[time])
            if on:
                days.add(day)
            else:
                days.discard(day)
            if days:
                self.ticks[time] = sorted(days)
            else:
                self.ticks.pop(time)
        self.draw_grid()

    def step_changed(self, _index):
        self.step = self.every.currentData()
        parent = self.parent()
        if parent is not None and hasattr(parent, "save_window_settings") and hasattr(parent, "window_settings"):
            parent.save_window_settings({**parent.window_settings, "event_grid_minutes": self.step})
        self.draw_grid()

    def add_slot(self):
        """The time in the boxes as a row of its own (to tick its days)."""
        time = self.time_24()
        self.own_times.add(time)
        self.draw_grid()
        self.scroll_to(time)

    def slots(self):
        """The ticked times, in order: [{"time", "days"}]."""
        return [{"time": t, "days": list(days)} for t, days in sorted(self.ticks.items()) if days]

    def days_at(self, time):
        """The days ticked at a time ("HH:MM:SS")."""
        return self.ticks.get(full_time(time), [])

    def load(self, event):
        """Fills the dialog with an event's own values."""
        self.name.setText(event.get("name", ""))
        for slot in [{"time": event.get("time", "00:00:00"), "days": event.get("days")}] + list(event.get("more_times") or []):
            time = full_time(slot.get("time", "00:00:00"))
            self.ticks[time] = sorted(set(self.ticks.get(time, [])) | set(slot.get("days") or range(1, 8)))
        for on, edit, text in ((self.from_on, self.from_date, event.get("start_date")),
                               (self.until_on, self.until_date, event.get("end_date"))):
            date = QDate.fromString(text or "", "yyyy-MM-dd")
            on.setChecked(date.isValid())
            if date.isValid():
                edit.setDate(date)
        self.hard.setChecked(event.get("hard", True))
        self.files = list(event.get("files", []))
        if self.files:
            self.files_label.setText(chr(10).join(Path(f).name for f in self.files))

    def set_time(self, hour, minute, second):
        """Shows a 24-hour time as 12-hour with AM/PM."""
        self.half.setCurrentIndex(1 if hour >= 12 else 0)
        self.hour.setValue(hour % 12 or 12)
        self.minute.setValue(minute)
        self.second.setValue(second)

    def time_24(self):
        """The time in the boxes, "HH:MM:SS" (24-hour): 12 AM is 00, 12 PM is 12."""
        hour = self.hour.value() % 12 + (12 if self.half.currentIndex() == 1 else 0)
        return f"{hour:02d}:{self.minute.value():02d}:{self.second.value():02d}"

    def save(self):
        if not self.slots():
            QMessageBox.warning(self, self.title, "Tick at least one box: a day and a time it runs.")
            return
        if self.from_on.isChecked() and self.until_on.isChecked() and self.until_date.date() < self.from_date.date():
            QMessageBox.warning(self, self.title, "The Until date is before the From date.")
            return
        self.accept()

    def pick(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Files to play", "", AUDIO_FILTER)
        if files:
            self.files = [os.path.normpath(f) for f in files]
            self.files_label.setText(chr(10).join(Path(f).name for f in self.files))
            if not self.name.text():
                self.name.setText(Path(self.files[0]).stem)

    def event_data(self):
        """The event as the API takes it (its first ticked time as `time`/`days`, the others `more_times`;
        nothing ticked: no time). (Not `event`: that is Qt's handler for every event the dialog gets;
        replacing it crashed the window as soon as the dialog was shown.)"""
        slots = self.slots()
        first = slots[0] if slots else {"time": None, "days": []}
        return {
            "name": self.name.text().strip() or "Event",
            "time": first["time"],
            "days": first["days"],
            "more_times": slots[1:],
            "start_date": self.from_date.date().toString("yyyy-MM-dd") if self.from_on.isChecked() else None,
            "end_date": self.until_date.date().toString("yyyy-MM-dd") if self.until_on.isChecked() else None,
            "files": self.files,
            "hard": self.hard.isChecked(),
        }


class CartGroupDialog(QDialog):
    """Add a group / Rename this group: with RadiQ Online linked, first the program it is for (from the programs
    timetable, GET /api/online/programs; hidden when not linked), then its name. A group for a program is shown while that program is on air."""

    def __init__(self, window, title, name="", program=None):
        super().__init__(window)
        self.window = window
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        self.program_id = program
        layout = QVBoxLayout(self)
        # the program first (it names the group), only with RadiQ Online linked: its timetable is where they come from
        self.linked = bool(getattr(window, "online_linked", False))
        self.program_label = QLabel("Program (from RadiQ Online's timetable):")
        layout.addWidget(self.program_label)
        self.program = QComboBox()
        self.program.addItem("None: not for a program", None)
        self.program.currentIndexChanged.connect(self.program_chosen)
        layout.addWidget(self.program)
        self.note = QLabel("")
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addWidget(QLabel("Name of the group (e.g. Program 1 jingles):"))
        self.name = QLineEdit(name)
        layout.addWidget(self.name)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.suggested = None   # the name given from a program, replaced when another is picked
        for widget in (self.program_label, self.program, self.note):
            widget.setVisible(self.linked)
        if self.linked:
            self.program.setEnabled(False)
            self.note.setText("Loading the programs…")
            window.api.call("GET", "/online/programs", done=self.programs_loaded)
        self.fit()

    def programs_loaded(self, answer, error):
        programs = ((answer or {}).get("programs") or []) if not error else []
        for p in sorted(programs, key=lambda p: (p.get("start") or "", p.get("name") or "")):
            self.program.addItem(f"{p.get('name')}  ({program_days_text(p.get('days'))} {(p.get('start') or '')[:5]} – "
                                 f"{(p.get('end') or '')[:5]})", p.get("id"))
            self.program.setItemData(self.program.count() - 1, p.get("name"), Qt.ItemDataRole.UserRole + 1)
        found = self.program.findData(self.program_id) if self.program_id is not None else 0
        self.program.blockSignals(True)
        self.program.setCurrentIndex(max(0, found))
        self.program.blockSignals(False)
        self.program.setEnabled(bool(programs))
        if programs:
            self.note.setText("Shown by itself while the program is on air (the pencil's menu turns this off).")
        else:
            self.note.setText("No programs in RadiQ Online's timetable yet.")
        if self.program_id is not None and found < 0:
            self.note.setText("Its program is no longer in RadiQ Online's timetable.")
        self.fit()

    def fit(self):
        """The window's height follows the note (its text comes after the window has opened)."""
        self.layout().activate()
        self.resize(self.width(), self.layout().heightForWidth(self.width()) if self.layout().hasHeightForWidth() else self.sizeHint().height())

    def program_chosen(self, index):
        name = self.program.itemData(index, Qt.ItemDataRole.UserRole + 1)
        if name and (not self.name.text().strip() or self.name.text().strip() == self.suggested):
            self.suggested = f"{name} jingles"
            self.name.setText(self.suggested)

    def chosen(self):
        """(name, program id or None). Not linked: the program it had is kept (the list isn't shown)."""
        if self.linked:
            self.program_text = self.program.currentText().strip()   # e.g. "Safari Bonanza  (Sat 09:00 – 11:00)"
        return self.name.text().strip(), self.program.currentData() if self.linked else self.program_id


class RecordingsDialog(QDialog):
    """Tools › Break recordings: each break as it went out (GET /api/recordings), a day at a time, with the ads in it and
    when each started; Listen opens the MP3 in the PC's player, Open the folder shows it."""

    def __init__(self, window, day=None, select=None):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Break recordings")
        self.resize(820, 520)
        self.select = select   # a recording's file to choose once listed (from Ads today)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Day"))
        self.day = QComboBox()
        self.day.setMinimumWidth(150)   # the whole date ("2026-11-20"), not "2026-11"
        self.day.currentIndexChanged.connect(lambda _: self.load(self.day.currentData()))
        top.addWidget(self.day)
        top.addStretch(1)
        self.folder_button = make_button("Open the folder", self.open_folder)
        self.folder_button.setAutoDefault(False)   # an ordinary button (the dialog's default looked like the main one)
        top.addWidget(self.folder_button)
        layout.addLayout(top)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Time", "Break", "Length", "In it"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in ((0, 80), (1, 170), (2, 60)):
            self.table.setColumnWidth(column, width)
        self.table.doubleClicked.connect(lambda _: self.listen())
        layout.addWidget(self.table, 1)
        self.note = QLabel("")
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.listen_button = make_button("Listen", self.listen)
        self.listen_button.setDefault(True)
        buttons.addWidget(self.listen_button)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.answer = {}
        self.names = {}   # RadiQ Online's name for each ad file (recordings made before they were named so)
        self.window.api.call("GET", "/online/ads", done=self.got_names)
        self.load(day)

    def got_names(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        self.names = {(a.get("file") or "").lower(): a.get("title") for a in answer.get("ads") or [] if a.get("file")}
        if self.answer:
            self.loaded(self.answer, None)

    def item_name(self, item):
        return self.names.get((item.get("file") or "").lower()) or item.get("title") or ""

    def load(self, day):
        path = "/recordings" + (f"?date={day}" if day else "")
        self.window.api.call("GET", path, done=self.loaded)

    def loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.note.setText(f"⚠ The engine didn't answer: {error or 'no answer'}")
            return
        self.answer = answer
        days = sorted(set(answer.get("days") or []) | {answer.get("date")}, reverse=True)
        if [self.day.itemData(i) for i in range(self.day.count())] != days:
            self.day.blockSignals(True)
            self.day.clear()
            for d in days:
                self.day.addItem(d, d)
            self.day.blockSignals(False)
        self.day.blockSignals(True)
        self.day.setCurrentIndex(max(0, self.day.findData(answer.get("date"))))
        self.day.blockSignals(False)
        rows = answer.get("recordings") or []
        self.table.setRowCount(len(rows))
        chosen = None
        for row, take in enumerate(rows):
            items = take.get("items") or []
            names = [self.item_name(i) for i in items]
            ads = f"{len(items)}: " + ", ".join(names) if len(items) > 1 else ", ".join(names)
            # each one and where it starts in the recording, a line each
            each = chr(10).join(f"{studio.length_text(i.get('at_seconds'))}   {n}" for i, n in zip(items, names))
            cells = [(take.get("started") or "")[11:19], take.get("name") or "", studio.length_text(take.get("seconds")), ads]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, take.get("file"))
                item.setToolTip(f"Where each starts in the recording:{chr(10)}{each}" if column == 3 and each else take.get("file") or "")
                self.table.setItem(row, column, item)
            if self.select and take.get("file") == self.select:
                chosen = row
        if chosen is not None:
            self.table.selectRow(chosen)
            self.select = None
        settings = answer.get("settings") or {}
        if not settings.get("enabled", True):
            self.note.setText("Recording is off (Options › Schedule › Break recordings).")
        else:
            self.note.setText(f"{len(rows)} recording{'s' if len(rows) != 1 else ''} that day · kept {settings.get('keep_days', 30)} days "
                              f"· {answer.get('folder', '')}. Point at a break's ads to see where each starts in the recording.")
        self.listen_button.setEnabled(bool(rows))

    def chosen_file(self):
        items = self.table.selectedItems()
        if items:
            return items[0].data(Qt.ItemDataRole.UserRole)
        return self.table.item(0, 0).data(Qt.ItemDataRole.UserRole) if self.table.rowCount() == 1 else None

    def listen(self):
        file = self.chosen_file()
        if file:
            QDesktopServices.openUrl(QUrl.fromLocalFile(file))

    def open_folder(self):
        file = self.chosen_file()
        folder = str(Path(file).parent) if file else self.answer.get("folder")
        if folder and Path(folder).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self.note.setText("No recordings yet: the folder is made with the first.")


class UpdateDialog(QDialog):
    """A new version: its notes, then (the installed Windows player) Download and install: the zip downloaded with
    its progress, checked against the release's SHA-512, unpacked, then Install now (the window's install_update).
    Elsewhere Download opens it in the browser: the .dmg or the .deb on a Mac or Linux PC, else the zip."""

    def __init__(self, window, info):
        super().__init__(window)
        self.window = window
        self.info = info
        self.in_place = updater.can_install(info)
        self.package = None
        self.result_package = None
        self.progress_now = (0, 0)
        self.worker = None
        self.failed = None
        self.stopping = False
        self.setWindowTitle("A new version")
        self.resize(600, 480)
        layout = QVBoxLayout(self)
        heading = QLabel(f"RadiQ Player {info['version']} is out (this is {APP_VERSION}).")
        heading.setStyleSheet("font-size: 12pt; font-weight: 600;")
        layout.addWidget(heading)
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setStyleSheet(f"QTextBrowser {{ background: {theme.BAR}; color: {theme.TEXT}; border: 1px solid {theme.LINE};"
                            " border-radius: 6px; padding: 8px; }")
        notes.setMarkdown(info["notes"] or "No notes came with it.")
        layout.addWidget(notes, 1)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)   # the theme's bars are 6 px: the words go in the line below
        self.bar.hide()
        layout.addWidget(self.bar)
        self.hint = QLabel("")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QDialogButtonBox()
        self.go = buttons.addButton("Download and install" if self.in_place else "Download", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setObjectName("primary")
        self.skip = buttons.addButton("Skip this version", QDialogButtonBox.ButtonRole.DestructiveRole)
        self.later = buttons.addButton("Later", QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)
        self.go.clicked.connect(self.start)
        self.skip.clicked.connect(self.skip_it)
        self.later.clicked.connect(self.reject)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.follow)
        if self.in_place:
            self.hint.setText("Downloads it here and checks it; then Install now closes the player for about half a "
                              "minute and opens the new version. The settings, the schedule and the music stay. "
                              "Best done when nothing important is on air.")
            ready = self.unpacked()
            if ready:
                self.ready(ready)
        elif self.installer() and sys.platform == "darwin":
            self.hint.setText("Download it, shut down the engine (File › Shut down the engine) and close the window, "
                              "then open the .dmg and drag RadiQ Player onto Applications, replacing this one. The "
                              "settings and the music stay. Best done when nothing is on air.")
        elif self.installer():
            self.hint.setText("Download it, shut down the engine (File › Shut down the engine) and close the window, "
                              "then install it: sudo apt install ./" + self.installer().rsplit("/", 1)[-1] + " in the "
                              "download folder. The settings and the music stay. Best done when nothing is on air.")
        else:
            self.hint.setText("Download it, close the window and the engine (File › Shut down the engine), and put the new "
                              "files in place of the old ones; the settings and the music stay. Best done when nothing "
                              "is on air.")

    def installer(self):
        """The .dmg or the .deb for this Mac or Linux PC (Windows' setup is for new PCs: a portable copy takes the zip)."""
        return self.info.get("installer") if sys.platform != "win32" else None

    def folder(self):
        return updater.updates_dir() / self.info["version"]

    def unpacked(self):
        """Downloaded and unpacked before (Install later): its package folder."""
        files = self.folder() / "files"
        if (files / "ok").is_file():
            found = [p for p in [files] + [d for d in files.iterdir() if d.is_dir()] if (p / updater.ENGINE_EXE).is_file()]
            return found[0] if found else None
        return None

    def start(self):
        if not self.in_place:
            QDesktopServices.openUrl(QUrl(self.installer() or self.info["download"]))
            self.accept()
            return
        if self.package:
            self.install()
            return
        self.go.setEnabled(False)
        self.skip.setEnabled(False)
        self.bar.setRange(0, 0)
        self.bar.show()
        self.hint.setText("Downloading…")
        import threading
        import zipfile

        def work():
            try:
                archive = updater.download(self.info["download"], self.folder() / "package.zip",
                                           progress=lambda done, total: setattr(self, "progress_now", (done, total)),
                                           stop=lambda: self.stopping, user_agent=f"RadiQ-Player/{APP_VERSION}")
                self.progress_now = (-1, -1)   # checking
                if updater.sha512(archive) != self.info["checksum"]:
                    archive.unlink(missing_ok=True)
                    raise ValueError("the download isn't the published file (its checksum differs): try again")
                package = updater.unpack(archive, self.folder() / "files")
                (self.folder() / "files" / "ok").write_text(self.info["version"])
                archive.unlink(missing_ok=True)   # unpacked: the zip isn't needed any more
                self.result_package = package
            except (OSError, ValueError, zipfile.BadZipFile) as error:
                self.failed = str(error)

        self.result_package = None
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        self.timer.start(200)

    def follow(self):
        done, total = self.progress_now
        if done == -1:
            self.bar.setRange(0, 0)
            self.hint.setText("Checking the download…")
        elif total:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(done * 100 / total))
            self.bar.setFormat(f"{done / 1048576:.1f} of {total / 1048576:.1f} MB")
            self.hint.setText(f"Downloading… {done / 1048576:.1f} of {total / 1048576:.1f} MB")
        if self.worker is not None and self.worker.is_alive():
            return
        self.timer.stop()
        self.skip.setEnabled(True)
        if self.failed:
            self.bar.hide()
            self.go.setEnabled(True)
            self.go.setText("Try again")
            self.hint.setText(f"⚠ {self.failed}")
            self.failed = None
            return
        if self.result_package:
            self.ready(self.result_package)

    def ready(self, package):
        self.package = package
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.bar.setFormat("Downloaded and checked")
        self.bar.show()
        self.go.setEnabled(True)
        self.go.setText("Install now")
        self.later.setText("Install later")
        self.hint.setText("✓ Downloaded and checked. Install now closes the player (the music stops for about half a minute), puts the "
                          "new version in place and opens it again; what was playing starts again. Install later: "
                          "the button at the top right installs it when it suits.")

    def install(self):
        answer = QMessageBox.question(self, "Install the update",
                                      f"Install RadiQ Player {self.info['version']} now? The music stops for about half a "
                                      "minute, then the player opens again and plays on.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.accept()
        self.window.install_update(self.package, self.info["version"])

    def skip_it(self):
        self.window.save_window_settings({**self.window.window_settings, "skipped_version": self.info["version"]})
        self.window.hide_update()
        self.accept()

    def reject(self):
        self.stopping = True   # a download under way ends
        super().reject()


NEWLINE = chr(10)


class ProgramsDialog(QDialog):
    """The programs timetable from RadiQ Online (GET /api/online/programs) as a week, as RadiQ Bridge's Programme
    Schedule shows it: the days across, a row per time slot (programs at the same times share it), today's column
    tinted and the program on air now (the engine's `now`: RadiQ Online's rule, past midnight too) in green. Each cell
    the program and its presenters; Refresh asks RadiQ Online again (a sync)."""

    DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Programs timetable")
        self.resize(1080, 600)
        layout = QVBoxLayout(self)
        self.now_label = QLabel("Loading…")
        self.now_label.setStyleSheet("font-size: 12pt; font-weight: 600;")
        self.now_label.setWordWrap(True)
        layout.addWidget(self.now_label)
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, len(self.DAYS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setWordWrap(True)
        self.table.setProperty("wrap_cells", True)   # theme.TextColours wraps its cells (only this table's)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.table, 1)
        self.note = QLabel("")
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.addStretch()
        refresh = QPushButton("Refresh from RadiQ Online")
        refresh.clicked.connect(self.refresh)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(refresh)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.load()

    def load(self):
        self.window.api.call("GET", "/online/programs", done=self.loaded)

    def refresh(self):
        def done(_answer, error):
            self.note.setText(f"⚠ {error}" if error else "Asked RadiQ Online: the timetable follows in a moment")
            if not error:
                QTimer.singleShot(4000, self.load)

        self.window.api.call("POST", "/online/sync", {}, done)

    def days_text(self, days):
        if sorted(days, key=self.DAYS.index) == self.DAYS:
            return "Every day"
        if sorted(days, key=self.DAYS.index) == self.DAYS[:5]:
            return "Monday to Friday"
        return ", ".join(d[:3].title() for d in sorted(days, key=self.DAYS.index))

    @staticmethod
    def slots(programs):
        """The week as rows: [((start, end), {day: [program, ...]})], by start time."""
        rows = {}
        for p in programs:
            start, end = (p.get("start") or "")[:5], (p.get("end") or "")[:5]
            if not start or not end:
                continue
            row = rows.setdefault((start, end), {})
            for day in p.get("days") or []:
                if day in ProgramsDialog.DAYS:
                    row.setdefault(day, []).append(p)
        return sorted(rows.items())

    def loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.now_label.setText(f"⚠ The engine didn't answer: {error or 'no answer'}")
            return
        programs = [p for p in answer.get("programs") or [] if isinstance(p, dict)]
        now_id = answer.get("now")
        today = self.DAYS[datetime.now().weekday()]
        week = self.slots(programs)
        table = self.table
        table.clearContents()
        table.setRowCount(len(week))
        for column, day in enumerate(self.DAYS):
            head = QTableWidgetItem(day.title() + ("  · today" if day == today else ""))
            if day == today:
                font = head.font()
                font.setBold(True)
                head.setFont(font)
            table.setHorizontalHeaderItem(column, head)
        tint = QColor(theme.BLUE)
        tint.setAlpha(30)
        on_air = QColor(theme.GREEN)
        on_air.setAlpha(55)
        for row, ((start, end), days) in enumerate(week):
            table.setVerticalHeaderItem(row, QTableWidgetItem(f"{start} – {end}"))
            for column, day in enumerate(self.DAYS):
                here = days.get(day, [])
                lines = []
                for p in here:
                    lines.append(p.get("name") or "")
                    if p.get("presenters"):
                        lines.append(", ".join(p["presenters"]))
                cell = QTableWidgetItem(NEWLINE.join(lines))
                cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                if here:
                    cell.setToolTip((NEWLINE * 2).join(
                        f"{p.get('name')}"+NEWLINE+f"{start} – {end}, {self.days_text(p.get('days') or [])}"
                        + (NEWLINE + f"Presenters: {', '.join(p['presenters'])}" if p.get("presenters") else "") for p in here))
                live = day == today and any(p.get("id") == now_id for p in here)
                if live:
                    cell.setBackground(on_air)
                    cell.setForeground(QColor(theme.GREEN))
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
                    cell.setToolTip("On air now" + NEWLINE + cell.toolTip())
                elif day == today:
                    cell.setBackground(tint)
                table.setItem(row, column, cell)
        live_row = next((r for r, (_slot, days) in enumerate(week) if any(p.get("id") == now_id for p in days.get(today, []))), None)
        if live_row is not None:   # opens at the program on air (once laid out)
            QTimer.singleShot(0, lambda: table.scrollToItem(table.item(live_row, self.DAYS.index(today)),
                                                            QAbstractItemView.ScrollHint.PositionAtCenter))
        on = next((p for p in programs if p.get("id") == now_id), None)
        if on:
            who = ", ".join(on.get("presenters") or [])
            self.now_label.setText(f"● On air now: {on['name']}  {on['start'][:5]} – {on['end'][:5]}" + (f"  ({who})" if who else ""))
            self.now_label.setStyleSheet(f"font-size: 12pt; font-weight: 600; color: {theme.GREEN};")
        else:
            self.now_label.setText("No program on air now" if programs else "No programs yet")
            self.now_label.setStyleSheet("font-size: 12pt; font-weight: 600;")
        self.summary.setText(f"{len(programs)} program{'' if len(programs) == 1 else 's'}  ·  today is {today.title()}"
                             if programs else "")
        if not programs:
            self.note.setText("The programs come from RadiQ Online once this player is linked (Settings › RadiQ Online…).")
        else:
            self.note.setText("Made in RadiQ Online (change them there); each sync brings them. Each ad's proof of play "
                              "names the program on air. Point at a program for its days and presenters.")


class StudioWindow(QMainWindow):
    def __init__(self, api_base, key=None, window_settings=None):
        super().__init__()
        self.api = Api(api_base, key)
        self.window_settings = window_settings or options.load_window_settings(window_settings_path())
        self.closing_quietly = False   # reopening for a new theme: don't ask
        self.really_quit = False       # File › Close the window, the tray's Close: not just to the tray
        self.exit_code = None          # for the watchdog: REOPEN (a new theme)
        self.quit_app_on_close = False   # main(): the program ends when the window really closes
        self.tray = None
        self.tray_told = False
        self.alerted = None            # the event the tray last warned about
        self.instance_server = None
        self.help_windows = {}
        self.engine_process = None
        self.tried_start = False
        self.status = {}
        self.queue_entries = []
        self.queue_history = {}   # recent log items by id (the on-air item's category)
        self.splash = None
        self.setWindowTitle(f"RadiQ Player {APP_VERSION}")
        self.resize(1180, 760)
        self.setMinimumSize(980, 640)
        self.build()
        self.place_on_screen()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        self.timer.start(250)
        self.lists_timer = QTimer(self)
        self.lists_timer.timeout.connect(self.refresh_lists)
        self.lists_timer.start(2000)
        self.refresh_status()
        self.refresh_lists()
        self.load_carts()
        self.apply_tray()
        heartbeat = os.environ.get(window_watchdog.HEARTBEAT_ENV)
        if heartbeat:   # under the watchdog: it reopens the window if this stops (a freeze)
            self.heartbeat_file = Path(heartbeat)
            self.heartbeat = QTimer(self)
            self.heartbeat.timeout.connect(self.beat)
            self.heartbeat.start(window_watchdog.HEARTBEAT_SECONDS * 1000)
            self.beat()

    def beat(self):
        try:
            self.heartbeat_file.touch()
        except OSError:
            pass

    # --- one window; the tray ---

    def listen_for_others(self, name):
        """Another start of the player brings this window to the front (it may be in the tray)."""
        QLocalServer.removeServer(name)
        self.instance_server = QLocalServer(self)
        self.instance_server.newConnection.connect(self.other_start)
        self.instance_server.listen(name)

    def other_start(self):
        while self.instance_server.hasPendingConnections():
            socket = self.instance_server.nextPendingConnection()
            socket.readyRead.connect(lambda socket=socket: self.other_command(socket))

    def other_command(self, socket):
        for line in bytes(socket.readAll()).decode(errors="replace").split():
            if line == "show":
                self.bring_to_front()
            elif os.environ.get("RADIQ_WINDOW_TEST_HOOKS") == "1":   # tools/window_watchdog_test.py
                if line == "hang":
                    time.sleep(3600)
                elif line == "crash":
                    raise RuntimeError("a crash, for the test")
                elif line == "quit":
                    self.quit_window()
                elif line == "reopen":
                    self.reopen()
                elif line == "close":
                    self.close()
                elif line == "state":
                    socket.write(json.dumps({"visible": self.isVisible(), "tray": bool(self.tray and self.tray.isVisible())}).encode())
                    socket.flush()

    def place_on_screen(self):
        """Where the window opens: where it was left last time (its size, place and maximized, saved when it
        closes), else in the middle of the screen (Windows' default put it at the top left)."""
        saved = self.window_settings.get("window_geometry") or ""
        try:
            if saved and self.restoreGeometry(QByteArray.fromHex(saved.encode())):
                return
        except ValueError:
            pass
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.resize(min(self.width(), area.width() - 40), min(self.height(), area.height() - 40))
        self.centre_on(area)
        self.centre_when_shown = area   # again once shown: only then is the title bar part of the frame

    def centre_on(self, area):
        frame = self.frameGeometry()
        frame.moveCenter(area.center())
        self.move(frame.topLeft())

    def showEvent(self, event):
        super().showEvent(event)
        area = getattr(self, "centre_when_shown", None)
        if area is not None:
            self.centre_when_shown = None
            QTimer.singleShot(0, lambda: self.centre_on(area))

    def remember_place(self):
        """Saved in window.json for the next start (see place_on_screen)."""
        geometry = bytes(self.saveGeometry().toHex()).decode()
        if geometry != self.window_settings.get("window_geometry"):
            self.window_settings["window_geometry"] = geometry
            options.save_window_settings(window_settings_path(), self.window_settings)

    def bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def apply_tray(self):
        """The tray icon, while closing the window puts it there (Options › General › Closing)."""
        wanted = bool(self.window_settings.get("close_to_tray")) and QSystemTrayIcon.isSystemTrayAvailable()
        if wanted and self.tray is None:
            self.tray = QSystemTrayIcon(theme.app_icon(), self)
            self.tray.setToolTip("RadiQ Player")
            menu = QMenu(self)
            menu.addAction(theme.app_icon(), "Show RadiQ Player", self.bring_to_front)
            menu.addSeparator()
            menu.addAction(theme.icon("exit"), "Close the window", self.quit_window)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self.tray_clicked)
        if self.tray is not None:
            self.tray.setVisible(wanted)
            if not wanted and not self.isVisible():
                self.bring_to_front()   # turned off while in the tray: back on screen

    def tray_clicked(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.bring_to_front()

    def window_logon(self):
        return window_at_logon()

    def set_window_logon(self, on):
        return set_window_at_logon(on)

    def quit_window(self):
        """Closes the window for good (not to the tray): File › Close the window, the tray's Close."""
        self.really_quit = True
        self.close()
        self.really_quit = False   # still open: the user said No

    # --- layout ---

    def build(self):
        self.setWindowIcon(theme.app_icon())
        self.build_menus_and_toolbar()
        root = QWidget()
        root.setObjectName("studio")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.build_top_bar())
        # a line across the window a few seconds before a timed event (Options › Events)
        self.event_alert = QLabel("")
        self.event_alert.setObjectName("event_alert")
        self.event_alert.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.event_alert.setTextFormat(Qt.TextFormat.RichText)
        self.event_alert.hide()
        outer.addWidget(self.event_alert)
        # the check before each break (the engine's break_checks): a line across the window while a break can't play everything
        self.break_banner = QFrame()
        self.break_banner.setObjectName("missed_bar")
        row = QHBoxLayout(self.break_banner)
        row.setContentsMargins(12, 4, 8, 4)
        self.break_text = QLabel("")
        self.break_text.setObjectName("missed_text")
        self.break_text.setTextFormat(Qt.TextFormat.RichText)
        self.break_text.setWordWrap(True)
        row.addWidget(self.break_text, 1)
        self.break_sync = make_button("Sync now", lambda: self.api.call("POST", "/online/sync", {}))
        self.break_sync.setToolTip("Ask RadiQ Online again: an ad not downloaded may come now")
        self.break_events = make_button("Schedule", self.show_events_tab)
        self.break_events.setToolTip("The Schedule tab: the break and its files")
        hide = QPushButton("✕")
        hide.setObjectName("missed_close")
        hide.setFixedSize(32, 30)
        hide.setToolTip("Hide this until something else is found")
        hide.clicked.connect(self.hide_break_banner)
        for widget in (self.break_sync, self.break_events, hide):
            row.addWidget(widget)
        self.break_banner.hide()
        outer.addWidget(self.break_banner)
        # RadiQ Online's ads missed today (linked directly only): a line across the window until they air late or are hidden
        self.missed_banner = QFrame()
        self.missed_banner.setObjectName("missed_bar")
        row = QHBoxLayout(self.missed_banner)
        row.setContentsMargins(12, 4, 8, 4)
        self.missed_text = QLabel("")
        self.missed_text.setObjectName("missed_text")
        self.missed_text.setTextFormat(Qt.TextFormat.RichText)
        row.addWidget(self.missed_text, 1)
        show = make_button("Show them", self.show_missed_ads)
        show.setToolTip("Ads today, the missed ones chosen")
        self.missed_play = make_button("Play them next", self.play_all_missed)
        self.missed_play.setToolTip("All of today's missed ads, after what is on air; each reported to RadiQ Online as it airs")
        hide = QPushButton("✕")
        hide.setObjectName("missed_close")
        hide.setFixedSize(32, 30)
        hide.setToolTip("Hide this until more ads are missed (they stay in Ads today)")
        hide.clicked.connect(self.hide_missed_banner)
        for widget in (show, self.missed_play, hide):
            row.addWidget(widget)
        self.missed_banner.hide()
        outer.addWidget(self.missed_banner)

        # left: the deck on air, the queue and the log (played too); right: files, library, jingles, events
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setObjectName("studio_split")
        split.setHandleWidth(8)
        split.setChildrenCollapsible(False)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(14, 12, 4, 10)
        column.setSpacing(10)
        column.addWidget(self.build_deck())
        self.tabs = QTabWidget()
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.addTab(self.build_queue(), theme.icon("queue", theme.TEXT_DIM), "Queue")
        self.tabs.addTab(self.build_log(), theme.icon("history", theme.TEXT_DIM), "Log")
        self.tabs.setCurrentIndex(0)
        # music scheduling is set-up work: its own window (Tools › Music scheduling), opened from beside the tab
        open_music = QPushButton("  Music scheduling…")
        open_music.setObjectName("flat")
        open_music.setIcon(theme.icon("music", theme.TEXT_SOFT))
        open_music.setIconSize(QSize(15, 15))
        open_music.setToolTip("Categories, hour clocks, the week and the rules")
        open_music.clicked.connect(self.show_music_window)
        self.tabs.setCornerWidget(open_music, Qt.Corner.TopRightCorner)
        self.music_window = GuardedDialog(self, self.music_may_close)
        self.music_window.setWindowTitle("Music scheduling")
        self.music_window.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.music_window.resize(1180, 760)
        holder = QVBoxLayout(self.music_window)
        holder.setContentsMargins(6, 6, 6, 6)
        holder.addWidget(self.build_music(), 1)
        row = QHBoxLayout()
        row.setContentsMargins(10, 4, 10, 6)
        # what Save did and what comes next (it was only told in the main window's footer, behind this one)
        self.music_status = QLabel("")
        self.music_status.setWordWrap(True)
        self.music_status.setTextFormat(Qt.TextFormat.RichText)
        self.music_status.linkActivated.connect(self.music_status_link)
        row.addWidget(self.music_status, 1)
        row.addSpacing(12)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.setMinimumWidth(110)
        save.setToolTip("Save everything in this window: categories, clocks, the week, the rules and timing")
        save.clicked.connect(self.save_music)
        self.music_save_button = save
        row.addWidget(save)
        close = QPushButton("Close")
        close.clicked.connect(self.music_window.close)
        row.addWidget(close)
        holder.addLayout(row)
        column.addWidget(self.tabs, 1)
        split.addWidget(left)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(4, 12, 14, 10)
        self.side_tabs = QTabWidget()
        self.side_tabs.setObjectName("side")
        self.side_tabs.setIconSize(QSize(15, 15))
        self.side_tabs.tabBar().setExpanding(False)
        right.setMinimumWidth(420)
        for build, name, icon_name in ((self.build_files, "Files", "folder"), (self.build_library, "Library", "library"),
                                       (self.build_carts, "Jingles", "grid"), (self.build_events, "Schedule", "calendar"),
                                       (self.build_ads_today, "Ads today", "megaphone")):
            self.side_tabs.addTab(build(), theme.icon(icon_name, theme.TEXT_DIM), name)
        self.side_tabs.setCurrentIndex(0)
        self.ads_tab_index = self.side_tabs.indexOf(self.ads_page)
        self.side_tabs.tabBar().installEventFilter(self)
        self.show_ads_tab(False)   # until the engine says RadiQ Online is linked
        side.addWidget(self.side_tabs)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([760, 520])
        outer.addWidget(split, 1)
        outer.addWidget(self.build_transport())
        self.setCentralWidget(root)
        self.build_status_bar()
        self.show_start_with_windows()
        self.updates = updates.UpdateCheck(APP_VERSION, self)
        self.update_found = None
        QTimer.singleShot(15000, self.daily_update_check)
        QTimer.singleShot(2000, self.tell_update_result)   # after an update: what happened
        self.update_timer = QTimer(self)   # every hour: a window left open for days still checks once a day
        self.update_timer.timeout.connect(self.daily_update_check)
        self.update_timer.start(3600 * 1000)
        self.side_tabs.currentChanged.connect(lambda _: self.library_tab_shown())
        QTimer.singleShot(0, self.library_tab_shown)
        for n in range(1, 13):
            QShortcut(QKeySequence(f"F{n}"), self, activated=lambda n=n: self.press_cart(n))

    def build_top_bar(self):
        """The studio's top line: the logo, the state, the countdown to the top of the hour and to the
        next timed event, and the clock."""
        bar = QFrame()
        bar.setObjectName("topbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 8, 18, 8)
        row.setSpacing(14)
        logo = QLabel()
        logo.setPixmap(theme.logo_tile(30))
        row.addWidget(logo)
        name = QLabel("RadiQ Player")
        name.setObjectName("brand")
        row.addWidget(name)
        row.addSpacing(6)
        self.state = QLabel("…")
        self.state.setObjectName("badge")
        row.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch()

        def readout(heading, value_name):
            box = QVBoxLayout()
            box.setSpacing(0)
            title = QLabel(heading)
            title.setObjectName("section")
            title.setAlignment(Qt.AlignmentFlag.AlignRight)
            value = QLabel("")
            value.setObjectName(value_name)
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            box.addWidget(title)
            box.addWidget(value)
            row.addLayout(box)
            return value

        self.next_event = readout("NEXT ON THE SCHEDULE", "readout")
        divider = QFrame()
        divider.setObjectName("vline")
        row.addWidget(divider)
        self.to_hour = readout("TOP OF THE HOUR", "readout")
        self.to_hour.setToolTip("Time left until the top of the hour")
        divider = QFrame()
        divider.setObjectName("vline")
        row.addWidget(divider)
        clock = QVBoxLayout()
        clock.setSpacing(0)
        self.clock = QLabel("")
        self.clock.setObjectName("clock")
        self.clock.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.date = QLabel("")
        self.date.setObjectName("muted")
        self.date.setAlignment(Qt.AlignmentFlag.AlignRight)
        clock.addWidget(self.clock)
        clock.addWidget(self.date)
        row.addLayout(clock)
        return bar

    def build_deck(self):
        """On air: what plays and from where, its waveform and how far it is, the big countdown, what's next."""
        card = QFrame()
        card.setObjectName("deck")
        inside = QVBoxLayout(card)
        inside.setContentsMargins(18, 14, 18, 12)
        inside.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(2)
        heading = QHBoxLayout()
        heading.setSpacing(8)
        self.on_air_label = QLabel("ON AIR")
        self.on_air_label.setObjectName("onair")
        heading.addWidget(self.on_air_label)
        self.source_chip = QLabel("")
        self.source_chip.setObjectName("chip")
        self.source_chip.hide()
        heading.addWidget(self.source_chip)
        heading.addStretch()
        words.addLayout(heading)
        self.title = studio.ElidedLabel("Nothing on air")   # a long title ends in "…" before the countdown
        self.title.setObjectName("deck_title")
        words.addWidget(self.title)
        self.subtitle = studio.ElidedLabel("")
        self.subtitle.setObjectName("muted")
        words.addWidget(self.subtitle)
        top.addLayout(words, 1)
        countdown = QVBoxLayout()
        countdown.setSpacing(0)
        label = QLabel("REMAINING")
        label.setObjectName("section")
        label.setAlignment(Qt.AlignmentFlag.AlignRight)
        countdown.addWidget(label)
        self.remaining = QLabel("-0:00")
        self.remaining.setObjectName("countdown")
        self.remaining.setAlignment(Qt.AlignmentFlag.AlignRight)
        countdown.addWidget(self.remaining)
        top.addSpacing(16)   # always a gap between the title and the countdown
        top.addLayout(countdown)
        inside.addLayout(top)
        self.progress = studio.WaveProgress()
        self.progress.setToolTip("The song on air: bright up to where it is")
        inside.addWidget(self.progress)
        self.wave_file = None
        times = QHBoxLayout()
        self.elapsed = QLabel("0:00")
        self.elapsed.setObjectName("time")
        self.length_label = QLabel("")
        self.length_label.setObjectName("time")
        times.addWidget(self.elapsed)
        times.addStretch()
        times.addWidget(self.length_label)
        inside.addLayout(times)
        line = QFrame()
        line.setObjectName("hline")
        inside.addWidget(line)
        upcoming = QHBoxLayout()
        upcoming.setSpacing(10)
        label = QLabel("NEXT")
        label.setObjectName("section")
        upcoming.addWidget(label)
        self.next_label = studio.ElidedLabel("")
        self.next_label.setObjectName("next")
        upcoming.addWidget(self.next_label, 1)
        self.next_length = QLabel("")
        self.next_length.setObjectName("time")
        upcoming.addWidget(self.next_length)
        inside.addLayout(upcoming)
        return card

    def build_transport(self):
        """The bottom bar: play, pause, stop, next; the mics; crossfade, volume and the output meters."""
        bar = QFrame()
        bar.setObjectName("transport")
        controls = QHBoxLayout(bar)
        controls.setContentsMargins(14, 10, 14, 10)
        controls.setSpacing(8)
        self.transport_buttons = {}
        for text, name, icon_name, slot, tip in (
                ("Play", "play", "play", self.play, "Play: start playing the queue"),
                ("Pause", "transport", "pause", self.pause, "Pause (jingle buttons still play)"),
                ("Stop", "stop", "stop", self.stop, "Stop playing: the station goes silent"),
                ("Next", "transport", "next", self.next, "Next: fade to the next item now")):
            # icons only, to save room; the name is in the tooltip
            button = QPushButton()
            button.setAccessibleName(text)
            button.setFixedWidth(TRANSPORT_WIDTH)
            button.setObjectName(name)
            button.setIcon(theme.icon(icon_name, "#FFFFFF" if name == "play" else theme.STOP_TEXT if name == "stop" else theme.TEXT))
            button.setIconSize(QSize(18, 18))
            button.setMinimumHeight(42)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            controls.addWidget(button)
            self.transport_buttons[text.lower()] = button
        self.repeat_buttons = {}
        for mode, icon_name, tip in (("playlist", "repeat", "Repeat playlist: each item played goes back to the end of the queue"),
                                     ("track", "repeat-one", "Repeat track: the song on air plays again and again (Next goes on)")):
            button = QPushButton()
            button.setAccessibleName({"playlist": "Repeat playlist", "track": "Repeat track"}[mode])
            button.setFixedWidth(TRANSPORT_WIDTH)
            button.setObjectName("repeat")
            button.setCheckable(True)
            button.setIcon(theme.icon(icon_name, theme.TEXT_DIM, theme.CYAN))
            button.setIconSize(QSize(18, 18))
            button.setMinimumHeight(42)
            button.setToolTip(tip)
            button.clicked.connect(lambda on, m=mode: self.set_repeat(m if on else "off"))
            controls.addWidget(button)
            self.repeat_buttons[mode] = button
        self.show_transport_state("stopped")
        controls.addSpacing(18)
        self.mic = QPushButton()
        self.mic.setAccessibleName("Mic")
        self.mic.setFixedWidth(TRANSPORT_WIDTH)
        self.mic.setObjectName("mic")
        self.mic.setIcon(theme.icon("mic", theme.TEXT, "#FFFFFF"))
        self.mic.setIconSize(QSize(18, 18))
        self.mic.setMinimumHeight(42)
        self.mic.setCheckable(True)
        self.mic.setToolTip("Mic: open or close it (Ctrl+M); the music dips while it is open")
        self.mic.clicked.connect(lambda on: self.api.call("POST", "/input/open", {"value": on}, self.mic_switched))
        controls.addWidget(self.mic)
        # mics 2 to 4 (a guest's mic...), shown when set up
        self.more_mics = []
        for number in range(2, 5):
            button = QPushButton(f" {number}")   # the mic icon and its number; its name in the tooltip
            button.setAccessibleName(f"Mic {number}")
            button.setObjectName("mic")
            button.setIcon(theme.icon("mic", theme.TEXT, "#FFFFFF"))
            button.setIconSize(QSize(18, 18))
            button.setMinimumHeight(42)
            button.setCheckable(True)
            button.clicked.connect(lambda on, n=number: self.api.call("POST", "/input/open", {"value": on, "mic": n}, self.mic_switched))
            button.hide()
            controls.addWidget(button)
            self.more_mics.append(button)
        self.mic_meter = theme.LevelMeter(1, 80)
        self.mic_meter.setToolTip("Mic level, while the mic is open")
        controls.addWidget(self.mic_meter)
        controls.addStretch()
        controls.addWidget(self.small_icon("crossfade", "Crossfade between songs"))
        self.crossfade = QDoubleSpinBox()
        self.crossfade.setRange(0.0, 6.0)
        self.crossfade.setSingleStep(0.5)
        self.crossfade.setSuffix(" s")
        self.crossfade.setDecimals(1)
        self.crossfade.setMinimumWidth(90)
        self.crossfade.setToolTip("Crossfade between songs")
        self.crossfade.editingFinished.connect(lambda: self.api.call("POST", "/crossfade", {"value": self.crossfade.value()}, self.after))
        controls.addWidget(self.crossfade)
        controls.addSpacing(14)
        self.mute = QPushButton()
        self.mute.setObjectName("mute")
        self.mute.setCheckable(True)
        self.mute.setIcon(theme.icon("volume", theme.TEXT_DIM))
        self.mute.setIconSize(QSize(18, 18))
        self.mute.setToolTip("Mute this PC's output (click again to unmute); the stream goes on")
        self.mute.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mute.clicked.connect(self.set_muted)
        controls.addWidget(self.mute)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(120)
        self.volume.setToolTip("Volume of this PC's output (not the stream)")
        self.volume.sliderReleased.connect(lambda: self.api.call("POST", "/volume", {"value": self.volume.value()}, self.after))
        controls.addWidget(self.volume)
        controls.addSpacing(16)
        meters = QVBoxLayout()
        meters.setSpacing(4)
        heading = QHBoxLayout()
        label = QLabel("OUTPUT  L / R")
        label.setObjectName("section")
        heading.addWidget(label)
        heading.addStretch()
        self.limit_label = QLabel("LIM")
        self.limit_label.setObjectName("section")
        heading.addWidget(self.limit_label)
        meters.addLayout(heading)
        self.meter = theme.LevelMeter(2, 230)
        self.meter.setToolTip("Output level, left and right")
        meters.addWidget(self.meter)
        self.limit_meter = theme.ReductionMeter(230)
        meters.addWidget(self.limit_meter)
        controls.addLayout(meters)
        return bar

    def show_limiting(self, status):
        on = status.get("limiter", True) is not False
        db = status.get("limiting_db") or 0.0
        self.limit_meter.set_reduction(db, on)
        self.limit_label.setText(f"LIM {db:.1f}" if on and db <= -0.5 else "LIM" if on else "LIM off")
        tip = ("The program limiter: how much it turns the station down right now so nothing goes past -1 dBFS "
               "(amber; red past 6 dB: the music is too loud, turn the loudness target down in Options › Sound › Files)."
               if on else "The program limiter is off (Options › Sound › Files).")
        processor = status.get("processor") or {}
        if processor.get("preset") not in (None, "off"):
            low, mid, high = (processor.get("reduction_db") or [0, 0, 0])[:3]
            tip += (f"\nOn-air processor: {processor['preset'].capitalize()} (turning down bass {abs(low):.1f}, "
                    f"voice {abs(mid):.1f}, treble {abs(high):.1f} dB)")
        for widget in (self.limit_meter, self.limit_label):
            widget.setToolTip(tip)

    def show_transport_state(self, state):
        """Play lit while playing, Pause lit (amber) while paused; the repeat buttons as the engine has them."""
        play, pause = self.transport_buttons["play"], self.transport_buttons["pause"]
        for button, lit, icon_name, on_colour in ((play, state == "playing", "play", "#FFFFFF"),
                                                  (pause, state == "paused", "pause", theme.WARN_TEXT)):
            if button.property("lit") != lit:
                button.setProperty("lit", lit)
                button.setIcon(theme.icon(icon_name, on_colour if lit else theme.TEXT))
                button.style().unpolish(button)
                button.style().polish(button)

    def set_muted(self, on):
        self.toggles_held = time.monotonic() + 1.5   # a status already on its way doesn't flip it back
        self.api.call("POST", "/mute", {"value": on}, self.after)

    def set_repeat(self, mode):
        self.toggles_held = time.monotonic() + 1.5
        for name, button in self.repeat_buttons.items():
            button.setChecked(name == mode)
        self.api.call("POST", "/repeat", {"value": mode}, self.after)
        self.footer.setText({"off": "Repeat off", "track": "Repeat track: the song on air plays again",
                             "playlist": "Repeat playlist: what plays goes back to the end of the queue"}[mode])

    def small_icon(self, name, tip):
        label = QLabel()
        label.setPixmap(theme.pixmap(name, theme.TEXT_DIM, 16))
        label.setToolTip(tip)
        return label

    def action(self, text, icon_name, slot, shortcut=None, tip=None):
        action = QAction(theme.icon(icon_name) if icon_name else QIcon(), text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        action.triggered.connect(slot)
        return action

    def build_menus_and_toolbar(self):
        a = {
            "add": self.action("Add files…", "plus", lambda: self.add_files(False), "Ctrl+O", "Add files to the end of the queue"),
            "next": self.action("Play next…", "play-next", lambda: self.add_files(True), "Ctrl+Shift+O", "Add files to play after the current song"),
            "voice": self.action("Voice tracks…", "voice", self.voice_tracks, "Ctrl+R", "Record a link and put it between two songs"),
            "folders": self.action("Music folders…", "folder", self.edit_folders, None, "Where the library finds its music"),
            "rescan": self.action("Rescan library", "refresh", self.rescan_library, None, "Read the music folders again"),
            "import_cues": self.action("Import cue points…", "download", self.import_cues, None,
                                       "Cue and mix points set in RadioBOSS (mAirList's .mmd files are read by themselves)"),
            "stream": self.action("Streaming…", "stream", self.edit_stream, None, "Send the station to an Icecast or Shoutcast server"),
            "input": self.action("Mic / line input…", "mic", self.edit_input, None, "Which input the Mic button opens, its gain and the dip"),
            "silence": self.action("Silence alarm…", "bell", self.edit_silence, None, "What to do when the station goes silent"),
            "event": self.action("Add to the schedule…", "calendar", self.new_event, "Ctrl+E",
                                 "Play something of the station's own at a set time (news, IDs, a show); ads come from RadiQ Online"),
            "options": self.action("Options…", "sliders", lambda: self.show_options(), "Ctrl+,",
                                   "Start-up, theme, sound card, trimming and loudness"),
        }
        bar = self.menuBar()
        # a new version, where it is seen: the menu bar's top right (the bottom bar says it too)
        corner = QWidget()
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 3, 10, 3)
        self.update_corner = QPushButton("")
        self.update_corner.setObjectName("primary")
        self.update_corner.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_corner.setIcon(theme.icon("download", "#FFFFFF"))
        self.update_corner.clicked.connect(lambda: self.show_update(self.update_found))
        row.addWidget(self.update_corner)
        self.update_corner_box = corner
        bar.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self.update_corner.hide()
        menu = bar.addMenu("&File")
        menu.addAction(a["add"])
        menu.addAction(a["next"])
        menu.addSeparator()
        menu.addAction(self.action("Restart the engine…", "refresh", self.restart_engine, None,
                                   "Stop the engine and start it again (it plays on if it was playing)"))
        menu.addAction(self.action("Shut down the engine…", "power", self.quit_engine, None, "Stop the engine and its watchdog: nothing plays"))
        menu.addSeparator()
        menu.addAction(self.action("Close the window", "exit", self.quit_window, "Ctrl+Q",
                                   "Closes the window (not to the tray); the engine too if so set in Options"))
        menu = bar.addMenu("&Playback")
        menu.addAction(self.action("Play", "play", self.play))
        menu.addAction(self.action("Pause", "pause", self.pause))
        menu.addAction(self.action("Stop…", "stop", self.stop))
        menu.addAction(self.action("Next", "next", self.next))
        menu.addSeparator()
        menu.addAction(self.action("Mic on / off", "mic", lambda: self.mic.click(), "Ctrl+M"))
        menu.addAction(self.action("Stop all jingles", "stop", self.stop_carts))
        menu = bar.addMenu("&Library")
        menu.addAction(a["folders"])
        menu.addAction(a["rescan"])
        menu.addAction(a["import_cues"])
        self.build_events_menu(bar.addMenu("&Schedule"), a["event"])
        menu = bar.addMenu("&Tools")
        menu.addAction(a["voice"])
        menu.addAction(self.action("Voice tracking ahead…", "calendar", self.plan_ahead, None,
                                   "Plan a coming hour's music and record the links between its songs"))
        menu.addAction(self.action("Music scheduling", "music", self.show_music_window, None,
                                   "Categories, hour clocks and the week"))
        menu.addAction(self.action("Jingle buttons", "grid", lambda: self.side_tabs.setCurrentIndex(2)))
        menu.addAction(self.action("RadiQ Online ads…", "download", self.show_online_ads, None,
                                   "Every ad from RadiQ Online: downloaded or not, its client, when it plays next"))
        menu.addAction(self.action("Programs timetable", "calendar", self.show_programs, None,
                                   "The station's programs from RadiQ Online, and the one on air now"))
        menu.addAction(self.action("Break recordings…", "record-break", self.show_recordings, None,
                                   "Each break as it went out (proof for clients), with the ads in it"))
        menu.addAction(self.action("Program recordings…", "cassette", self.show_program_recordings, None,
                                   "Whole shows recorded as they air (the morning show, 6 to 9), with what played in each"))
        # one action for the menu and the toolbar (which says how many are new)
        self.messages_action = self.action("Messages…", "mail", self.show_messages, "Ctrl+Shift+M",
                                           "Listeners' SMS and calls as cards, newest at the top, in large type to read on air")
        menu.addAction(self.messages_action)
        menu.addSeparator()
        menu.addAction(a["stream"])
        menu.addAction(a["input"])
        menu.addAction(a["silence"])
        menu.addSeparator()
        menu.addAction(self.action("Open the data folder", "folder", self.open_data_folder, None, "Settings, schedule and play log"))
        menu.addAction(self.action("Open the engine log", "file", self.open_engine_log))
        menu = bar.addMenu("&Settings")
        menu.addAction(a["options"])
        # the two links, one click away (they are pages of Options)
        menu.addAction(self.action("RadiQ Online…", "cloud", lambda: self.show_options("RadiQ Online"), "Ctrl+Shift+L",
                                   "Link this player to the station's RadiQ Online account, or import an earlier RadiQ's link"))
        self.join_action = self.action("Join RadiQ Online…", "cloud-plus", lambda: self.show_join(), None,
                                       "The plans, and the request for the station's RadiQ Online account (or where the one sent is)")
        menu.addAction(self.join_action)   # hidden while the player is linked (show_online)
        menu.addAction(self.action("RadiQ Bridge…", "link", lambda: self.show_options("RadiQ Bridge"), "Ctrl+Shift+B",
                                   "How RadiQ Bridge reaches this player: the port, other PCs, the password, its last contact"))
        menu.addAction(self.action("OnAir Phone…", "phone", self.show_onair_phone, None,
                                   "The studio phone: pairing it (through RadiQ Online), and the client SMS before their ads"))
        menu.addSeparator()
        themes = menu.addMenu(theme.icon("palette"), "Theme")
        self.theme_actions = {}
        for key, name in theme.THEMES.items():
            choice = QAction(name, self)
            choice.setCheckable(True)
            choice.setChecked(self.window_settings["theme"] == key)
            choice.triggered.connect(lambda _checked, key=key: self.choose_theme(key))
            themes.addAction(choice)
            self.theme_actions[key] = choice
        # kept as the state of the Run entry; changed in Options > General
        label = "Start with Windows" if sys.platform == "win32" else "Start when I log in"
        self.start_with_windows = QAction(label, self)
        self.start_with_windows.setCheckable(True)
        menu = bar.addMenu("&Help")
        menu.addAction(self.action("User Guide", "book", lambda: self.show_help("guide"), "Ctrl+F1",
                                   "How RadiQ Player works (F1-F12 are the jingle buttons)"))
        menu.addAction(self.action("Keyboard shortcuts", "keyboard", self.show_shortcuts))
        menu.addSeparator()
        menu.addAction(self.action("About RadiQ Player", "info", self.show_about))
        menu.addAction(self.action("Contact Support", "mail", lambda: self.show_help("support")))
        menu.addAction(self.action("Report a problem…", "bug", lambda: self.show_help("problem"), None,
                                   "The engine's log, to send to RadiQ support"))
        menu.addSeparator()
        menu.addAction(self.action("Release notes", "file", lambda: self.show_help("notes")))
        menu.addAction(self.action("Check for updates…", "download", self.check_updates_now, None,
                                   "Whether a new version of RadiQ Player is out"))
        # the same setting as Options › General › Updates
        self.auto_update_action = QAction("Check for updates automatically", self)
        self.auto_update_action.setCheckable(True)
        self.auto_update_action.setChecked(bool(self.window_settings.get("check_updates")))
        self.auto_update_action.setToolTip("Once a day, quietly: a new version is shown at the bottom right")
        self.auto_update_action.toggled.connect(self.set_auto_updates)
        menu.addAction(self.auto_update_action)

        tools = QToolBar("Tools")
        tools.setMovable(False)
        tools.setFloatable(False)
        tools.setIconSize(QSize(18, 18))
        tools.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tools.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        short = {"add": "Add files", "next": "Play next", "voice": "Voice tracks", "folders": "Folders", "rescan": "Rescan",
                 "event": "Schedule", "stream": "Streaming", "input": "Mic / line", "silence": "Silence alarm"}
        for key in ("add", "next", "voice", None, "folders", "rescan", None, "event", None, "stream", "input", "silence"):
            if key is None:
                tools.addSeparator()
            else:
                a[key].setIconText(" " + short[key])
                tools.addAction(a[key])
        tools.addSeparator()
        self.messages_action.setIconText(" Messages")
        tools.addAction(self.messages_action)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tools)

    def build_events_menu(self, menu, new_event):
        """Everything about the schedule (timed events) in one menu. Edit, Enable/Disable, Move, Run now and Delete act
        on the item chosen in the Schedule list (as its right-click menu does); without one they are greyed."""
        menu.addAction(new_event)
        menu.addAction(self.action("Show the schedule", "queue", self.show_events_tab, None,
                                   "The Schedule tab on the right: RadiQ Online's breaks, programs and mentions, and the station's own"))
        menu.addSeparator()
        self.event_menu_actions = {
            "edit": self.action("Edit the chosen item…", "edit", self.edit_event),
            "enable": self.action("Enable", "check", lambda: self.enable_chosen_event(True)),
            "disable": self.action("Disable", "clear", lambda: self.enable_chosen_event(False)),
        }
        for key in ("edit", "enable", "disable"):
            menu.addAction(self.event_menu_actions[key])
        self.event_move_menu = menu.addMenu(theme.icon("up"), "Move (among the items at its time)")
        for text, to in (("First", "first"), ("Up", "up"), ("Down", "down"), ("Last", "last")):
            self.event_menu_actions[to] = self.event_move_menu.addAction(text, lambda to=to: self.move_event(to))
        self.event_menu_actions["run"] = self.action("Run now", "play", self.run_event)
        self.event_menu_actions["delete"] = self.action("Delete…", "trash", self.delete_event)
        menu.addAction(self.event_menu_actions["run"])
        menu.addAction(self.event_menu_actions["delete"])
        menu.addSeparator()
        menu.addAction(self.action("Reminder before scheduled items…", "bell", lambda: self.show_options("Schedule"), None,
                                   "How many seconds before a scheduled item the window reminds you (Options › Schedule)"))
        menu.aboutToShow.connect(self.update_events_menu)
        self.update_events_menu()

    def show_events_tab(self):
        self.side_tabs.setCurrentIndex(3)

    def update_events_menu(self):
        """Greys what can't be done to the event chosen in the Events list (none chosen: all of it)."""
        event = self.event_by_id(self.selected_event()) if hasattr(self, "events_table") else None
        on = bool(event) and event.get("enabled", True)
        _time, block = self.selected_block() if event else (None, [])
        where = block.index(event["id"]) if event and event["id"] in block else 0
        can = {"edit": bool(event), "run": bool(event), "delete": bool(event), "enable": bool(event) and not on,
               "disable": on, "first": where > 0, "up": where > 0,
               "down": where < len(block) - 1, "last": where < len(block) - 1}
        for key, ok in can.items():
            self.event_menu_actions[key].setEnabled(ok)
        self.event_move_menu.setEnabled(len(block) > 1)
        name = event["name"] if event else ""
        short = name if len(name) <= 30 else name[:28] + "…"
        self.event_menu_actions["edit"].setText(f"Edit “{short}”…" if event else "Edit the chosen item… (choose one in the list)")

    def enable_chosen_event(self, on):
        event_id = self.selected_event()
        if event_id is not None:
            self.enable_event(event_id, on)

    def build_status_bar(self):
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        self.footer = QLabel("")
        bar.addWidget(self.footer, 1)

        def divider():
            line = QLabel()
            line.setObjectName("divider")
            return line

        self.engine_label = QLabel("● Connecting…")
        self.output_label = QLabel("")
        self.stream_label = QLabel("")
        self.mic_label = QLabel("")
        self.version_label = QLabel(f"Window {APP_VERSION}")
        self.update_button = QPushButton("")
        self.update_button.setFlat(True)
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.setStyleSheet(f"color: {theme.CYAN}; padding: 0 4px; border: none;")
        self.update_button.clicked.connect(lambda: self.show_update(self.update_found))
        self.update_button.hide()
        # RadiQ Online's light (only when linked); a click opens its page in Options
        self.online_button = QPushButton("")
        self.online_button.setFlat(True)
        self.online_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.online_button.clicked.connect(self.online_menu)
        self.online_button.hide()
        self.online_divider = divider()
        self.online_divider.hide()
        # the studio phone (RadiQ OnAir): its light, and a bar while a listener's call rings
        self.phone_button = QPushButton("")
        self.phone_button.setFlat(True)
        self.phone_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.phone_button.clicked.connect(self.show_onair_phone)
        self.phone_button.hide()
        self.phone_divider = divider()
        self.phone_divider.hide()
        self.messages_button = QPushButton("")
        self.messages_button.setFlat(True)
        self.messages_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.messages_button.clicked.connect(self.show_messages)
        self.messages_button.hide()
        self.messages_divider = divider()
        self.messages_divider.hide()
        self.messages = None          # the Messages window, made at the first feed (it gathers while closed)
        self.phone_feed_asked = False
        self.call_bar = QPushButton("")
        self.call_bar.setFlat(True)
        self.call_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.call_bar.setStyleSheet(f"background: {theme.AMBER}; color: #000000; font-weight: 600; padding: 2px 10px; border-radius: 4px;")
        self.call_bar.clicked.connect(self.show_onair_phone)
        self.call_bar.hide()
        bar.insertWidget(0, self.call_bar)
        # a listener's new SMS, a minute on its own line (the footer's other messages don't hide it)
        self.sms_bar = QPushButton("")
        self.sms_bar.setFlat(True)
        self.sms_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sms_bar.setStyleSheet(f"color: {theme.CYAN}; font-weight: 600; padding: 2px 8px; border: none; text-align: left;")
        self.sms_bar.clicked.connect(self.show_messages)
        self.sms_bar.hide()
        bar.insertWidget(1, self.sms_bar)
        self.sms_bar_timer = QTimer(self)
        self.sms_bar_timer.setSingleShot(True)
        self.sms_bar_timer.timeout.connect(self.sms_bar.hide)
        self.phone_cursor = onair_phone.FeedCursor()
        self.phone_devices = []
        self.ringing = None
        self.phone_checks = 0
        for widget in (self.messages_button, self.messages_divider, self.phone_button, self.phone_divider):
            bar.addPermanentWidget(widget)
        # program recordings: shown only while they are on (red while a show is being recorded); a click opens them
        self.rec_button = QPushButton("")
        self.rec_button.setFlat(True)
        self.rec_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rec_button.clicked.connect(self.show_program_recordings)
        self.rec_button.hide()
        self.rec_divider = divider()
        self.rec_divider.hide()
        for widget in (self.rec_button, self.rec_divider):
            bar.addPermanentWidget(widget)
        for widget in (self.online_button, self.online_divider, self.stream_label, divider(), self.mic_label, divider(),
                       self.output_label, divider(), self.engine_label, divider(), self.version_label, self.update_button):
            bar.addPermanentWidget(widget)
        self.online_timer = QTimer(self)
        self.online_timer.timeout.connect(lambda: self.api.call("GET", "/online", done=self.show_online))
        self.online_timer.start(10000)
        QTimer.singleShot(1500, lambda: self.api.call("GET", "/online", done=self.show_online))

    def await_restore(self, name):
        """Options › Backup › Restore… staged `name` and the engine restarts: asked every 2 s (for a minute) until it
        says the restore is done."""
        self.restore_asked = name
        self.restore_since = datetime.now().astimezone()
        self.restore_tries = 0
        self.restart_engine(ask=False)
        QTimer.singleShot(2000, self.check_restore)

    def check_restore(self):
        self.restore_tries += 1
        self.api.call("GET", "/backups", done=self.restore_done)

    def restore_done(self, answer, error):
        """The engine is back after a restore: what it says, and the window opened again for its own settings
        (window.json came back too)."""
        asked = getattr(self, "restore_asked", None)
        if not asked:
            return
        result = (answer or {}).get("last_restore") or {}
        at = None
        try:
            at = datetime.fromisoformat(result["at"][:26] + result["at"][-6:]) if result.get("at") else None
        except ValueError:
            at = None
        done = not error and result.get("name") == asked and (at is None or at >= self.restore_since - timedelta(seconds=5))
        if not done:
            if self.restore_tries < 30:
                QTimer.singleShot(2000, self.check_restore)
            else:
                self.restore_asked = None
                QMessageBox.warning(self, "Restore", f"The engine didn't say it restored {asked}: {error or 'see the engine log'}")
            return
        self.restore_asked = None
        if not result.get("ok"):
            QMessageBox.warning(self, "Restore", f"The restore failed: {result.get('error')}. The engine started from how "
                                "things were; a backup of them was made first.")
            return
        self.footer.setText(f"Restored: {result.get('files')} files from {asked}")
        answer = QMessageBox.question(self, "Restore", f"Restored ({result.get('files')} files). Open the window again for "
                                      "its own settings from the backup? The music doesn't stop.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.reopen()

    def inbox_window(self):
        if self.messages is None:
            self.messages = messages_window.MessagesWindow(self)
            self.messages.unread_changed.connect(lambda _n: self.show_messages_button())
            self.messages.set_paired(bool(self.phone_devices))
        return self.messages

    def show_messages(self):
        """Tools › Messages… (and the status bar's Messages, a new SMS's line): listeners' SMS and calls as cards."""
        window = self.inbox_window()
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
        self.show_messages_button()

    def show_messages_button(self):
        """The status bar's Messages: shown while a phone is paired; cyan with how many are new."""
        paired = bool(self.phone_devices)
        self.messages_button.setVisible(paired)
        self.messages_divider.setVisible(paired)
        unread = self.messages.inbox.unread if self.messages else 0
        self.messages_button.setText(f"✉ Messages · {unread} new" if unread else "✉ Messages")
        self.messages_button.setStyleSheet(f"color: {theme.CYAN if unread else theme.TEXT_SOFT}; padding: 0 4px; border: none;"
                                           + (" font-weight: 600;" if unread else ""))
        self.messages_button.setToolTip("Listeners' SMS and calls (Tools › Messages…, Ctrl+Shift+M)")
        self.messages_action.setIconText(f" Messages ({unread})" if unread else " Messages")

    def ask_phone_feed(self):
        """The OnAir Phone feed (its SMS and calls), one request at a time: each 10 s with the RadiQ Online light, each
        3 s while Messages is open."""
        if self.phone_devices and not self.phone_feed_asked:
            self.phone_feed_asked = True
            self.api.call("GET", "/online/phone/feed?" + self.phone_cursor.query(), done=self.phone_feed, timeout=30000)

    def show_onair_phone(self):
        """Settings › OnAir Phone (one window; brought forward if open)."""
        if getattr(self, "phone_window", None) is None or not self.phone_window.isVisible():
            self.phone_window = onair_phone.OnAirPhoneDialog(self)
        self.phone_window.show()
        self.phone_window.raise_()
        self.phone_window.activateWindow()

    def watch_phone(self):
        """With RadiQ Online linked (each 10 s): the paired phones every 30 s, and their SMS and calls."""
        self.phone_checks += 1
        if self.phone_checks % 3 == 1:
            self.api.call("GET", "/online/phone/status", done=self.show_phone_light, timeout=30000)
        self.ask_phone_feed()
        if self.ringing and not onair_phone.ringing_now(self.ringing):
            self.end_ringing()

    def show_phone_light(self, answer, error):
        devices = (answer or {}).get("devices") or [] if not error else []
        self.phone_devices = devices
        shown = onair_phone.light(devices)
        self.phone_button.setVisible(bool(shown))
        self.phone_divider.setVisible(bool(shown))
        if shown:
            kind, text, tip = shown
            colour = {"ok": theme.GREEN, "warn": theme.AMBER, "error": theme.RED}[kind]
            self.phone_button.setText(("● " if kind == "ok" else "⚠ ") + text)
            self.phone_button.setStyleSheet(f"color: {colour}; padding: 0 4px; border: none;")
            self.phone_button.setToolTip(tip)
        if self.messages is not None:
            self.messages.set_paired(bool(devices))
        self.show_messages_button()

    def phone_feed(self, answer, error):
        self.phone_feed_asked = False
        if error:
            return
        # the first answer is the last day's (history); counted here, not from the cursor (an answer without RadiQ
        # Online's "now" leaves it where it was)
        first = not getattr(self, "phone_fed", False)
        self.phone_fed = True
        events = self.phone_cursor.take(answer)
        # the Messages window gathers them: the first answer (the last day's) as read, the rest as new
        self.inbox_window().add_events(events, new=not first)
        for event in events:
            if onair_phone.ringing_now(event):
                self.ringing = event
                history = onair_phone.call_history(event)
                self.call_bar.setText(f"📞  {onair_phone.describe(event)}" + (f"  ·  {history}" if history else ""))
                self.call_bar.show()
            elif self.ringing and onair_phone.same_call(self.ringing, event):
                self.end_ringing()
            elif event.get("type") == "sms.received" and (not first or onair_phone.recent(event, 60)):
                text = onair_phone.describe(event)
                self.sms_bar.setText("✉  " + (text if len(text) <= 90 else text[:88] + "…"))
                self.sms_bar.setToolTip(text + chr(10) * 2 + "Click: Messages, every SMS and call (Tools › Messages…)")
                self.sms_bar.show()
                self.sms_bar_timer.start(60000)

    def end_ringing(self):
        self.ringing = None
        self.call_bar.hide()

    def show_programs(self):
        """Tools › Programs timetable: RadiQ Online's programs (synced), the one on air now marked."""
        dialog = ProgramsDialog(self)
        dialog.exec()

    def watch_scripts(self, latest):
        """A script to read on air (a mention...) is due: shown at its time (Options › Events). One already over
        when the window opens isn't shown again, unless it came up in the last minute."""
        if not latest:
            if getattr(self, "script_seen", None) is None:
                self.script_seen = 0
            return
        at = datetime.fromisoformat(latest["at"]) if latest.get("at") else datetime.now()
        if getattr(self, "script_seen", None) is None:
            self.script_seen = latest["id"] if (datetime.now() - at).total_seconds() > 60 else 0
        if latest["id"] <= self.script_seen or at > datetime.now() or getattr(self, "script_asked", False):
            return
        self.script_asked = True

        def got(answer, error):
            self.script_asked = False
            if error or not isinstance(answer, list):
                return
            now = datetime.now()
            due = [s for s in answer if s.get("id", 0) > self.script_seen and datetime.fromisoformat(s["at"]) <= now]
            if not due:
                return
            self.script_seen = max(s["id"] for s in due)
            if not self.window_settings.get("show_scripts"):
                return
            if getattr(self, "script_window", None) is None:
                self.script_window = scripts.ScriptWindow(self)
            fresh = not self.script_window.isVisible()
            for script in due:
                self.script_window.add(script)
            if fresh:
                self.script_window.showMaximized()
                if self.window_settings.get("script_dip"):
                    self.script_window.dip_music(int(self.window_settings.get("script_dip_db") or 20))
                if self.window_settings.get("script_mic"):
                    self.script_window.open_mic()
            self.script_window.raise_()
            self.script_window.activateWindow()

        self.api.call("GET", "/scripts", done=got)

    def show_online(self, answer, error):
        """The bottom bar's RadiQ Online light: green linked, amber a problem (the breaks kept here still air)."""
        state = (answer or {}).get("state") if isinstance(answer, dict) else None
        linked = bool(not error and state and state.get("enabled"))
        # shown unlinked too (dim): one click to link
        self.online_button.setVisible(linked or not error)
        if not error:
            self.online_linked = linked
            self.join_action.setVisible(not linked)
            self.schedule_hint.setVisible(not linked)
            self.show_ads_tab(linked)
            self.watch_first_link(answer, linked)
        self.online_divider.setVisible(linked or not error)
        if not linked:
            if not error:
                self.online_button.setText("○ RadiQ Online: not linked")
                self.online_button.setToolTip("Link this player to the station's RadiQ Online account (Settings › RadiQ Online…)")
                self.online_button.setStyleSheet(f"color: {theme.TEXT_DIM}; padding: 0 4px; border: none;")
            if not error:   # unlinked: no phone either (an engine slow to answer changes nothing)
                self.show_phone_light({"devices": []}, None)
                self.end_ringing()
            return
        # the sync as it goes (each step, the downloads), then when it last synced and what it brought
        text = online_ads.sync_text(state, short=True)
        if state.get("error"):
            colour = theme.AMBER
        elif state.get("syncing"):
            colour = theme.CYAN
        elif state.get("connected"):
            colour = theme.GREEN
        else:
            colour = theme.TEXT_DIM
        self.online_button.setText(text)
        # every second while it syncs (to follow it), else every 10 s
        self.online_timer.setInterval(1000 if state.get("syncing") else 10000)
        self.online_button.setStyleSheet(f"color: {colour}; padding: 0 4px; border: none;")
        self.follow_program(state)
        station = state.get("station")
        self.station_name = station
        self.setWindowTitle(f"RadiQ Player {APP_VERSION} — {station}" if station else f"RadiQ Player {APP_VERSION}")
        if state.get("last_sync") != getattr(self, "names_synced", None) and not state.get("syncing"):
            # the ads' names as RadiQ Online gives them (Events › Plays), after each sync
            self.names_synced = state.get("last_sync")
            self.api.call("GET", "/online/ads", done=self.got_ad_names, timeout=30000)
        self.watch_phone()
        tip = options.online_status_text(state).replace("<br>", chr(10))
        news = online_ads.fresh_news(state)
        if news:
            tip += chr(10) + "New from the last sync: " + ", ".join(news)
        self.online_button.setToolTip(re.sub(r"<[^>]+>", "", tip) + chr(10) + "Click: the ads, Sync now, Options")

    def online_menu(self):
        """The status bar's RadiQ Online: its ads, Sync now, its Options page (straight there when not linked)."""
        if not getattr(self, "online_linked", False):
            self.show_options("RadiQ Online")
            return
        menu = QMenu(self)
        menu.addAction("RadiQ Online ads…", self.show_online_ads)
        menu.addAction("Ads today", lambda: self.side_tabs.setCurrentWidget(self.ads_page))
        menu.addAction("Sync now", self.sync_online_now)
        menu.addSeparator()
        menu.addAction("Options › RadiQ Online…", lambda: self.show_options("RadiQ Online"))
        menu.exec(self.online_button.mapToGlobal(self.online_button.rect().topLeft()) - QPoint(0, menu.sizeHint().height()))

    def sync_online_now(self):
        self.api.call("POST", "/online/sync", {})
        self.online_button.setText("⟳ Syncing RadiQ Online…")
        self.online_button.setStyleSheet(f"color: {theme.CYAN}; padding: 0 4px; border: none;")
        self.online_timer.setInterval(1000)

    def got_ad_names(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        names = {(a.get("file") or "").lower(): a.get("title") for a in answer.get("ads") or [] if a.get("file") and a.get("title")}
        if names != getattr(self, "ad_names", {}):
            self.ad_names = names
            self.api.call("GET", "/events", done=self.show_events)

    def play_name(self, file):
        """What an event plays, as the station knows it: a RadiQ Online ad's name, else the file's name."""
        return getattr(self, "ad_names", {}).get(str(file).lower()) or Path(file).name

    def show_online_ads(self):
        online_ads.OnlineAdsDialog(self).exec()

    def watch_first_link(self, answer, linked):
        """The "Connected to RadiQ Online" window, once per account (its address and account id, window.json's
        `online_welcomed`): when this window sees it linked and its station's profile has come. An account already
        linked when the window opens (linked before this window had it) is only remembered."""
        key = f"{answer.get('api_url') or ''}|{answer.get('station') or ''}" if linked else ""
        seen, self.online_key_seen = getattr(self, "online_key_seen", None), key
        if not linked:
            self.welcome_pending = None
            return
        welcomed = list(self.window_settings.get("online_welcomed") or [])
        if key in welcomed:
            return
        if seen is None:
            self.save_window_settings({**self.window_settings, "online_welcomed": welcomed + [key]})
            return
        if seen != key:
            self.welcome_pending = key
        pending = getattr(self, "welcome_pending", None) == key
        if pending and not (answer.get("state") or {}).get("station"):
            if not getattr(self, "welcome_polling", False):   # the profile comes a few seconds into the first sync
                self.welcome_polling = True

                def again():
                    self.welcome_polling = False
                    self.api.call("GET", "/online", done=self.show_online)

                QTimer.singleShot(1500, again)
            return
        if pending:
            self.welcome_pending = None
            self.save_window_settings({**self.window_settings, "online_welcomed": welcomed + [key]})
            self.welcome = online_welcome.WelcomeDialog(self)
            self.welcome.show()
            self.welcome.raise_()
            self.welcome.activateWindow()

    def show_ads_today_tab(self):
        self.side_tabs.setCurrentWidget(self.ads_page)

    # --- updates ---

    def set_auto_updates(self, on):
        """Help › Check for updates automatically (Options › General › Updates too)."""
        if bool(self.window_settings.get("check_updates")) != on:
            self.save_window_settings({**self.window_settings, "check_updates": on})
            if on:
                self.daily_update_check()

    def daily_update_check(self):
        """Once a day, quietly: a new version is shown at the bottom right, nothing pops up."""
        settings = self.window_settings
        today = datetime.now().strftime("%Y-%m-%d")
        if not settings.get("check_updates") or settings.get("last_update_check") == today:
            return

        def done(info, error):
            if error:
                return  # tried again at the next start
            self.save_window_settings({**self.window_settings, "last_update_check": today})
            if updates.newer(info["version"], APP_VERSION) and info["version"] != self.window_settings.get("skipped_version"):
                self.found_update(info)

        self.updates.check(self.window_settings.get("update_address") or updates.DEFAULT_ADDRESS, done)

    def found_update(self, info):
        self.update_found = info
        self.update_button.setText(f"⬆ {info['version']} is out")
        self.update_button.setToolTip("A new version of RadiQ Player: click to see what's new")
        self.update_button.show()
        ready = updater.can_install(info)
        self.update_corner.setText(f"Update to {info['version']}" if ready else f"{info['version']} is out")
        self.update_corner.setToolTip("A new version of RadiQ Player: see what's new" + (", then install it here" if ready else ""))
        self.update_corner.show()
        # the menu bar sized its corner while the button was hidden (0 wide): given again, it is laid out anew
        self.update_corner_box.adjustSize()
        self.menuBar().setCornerWidget(self.update_corner_box, Qt.Corner.TopRightCorner)
        self.update_corner_box.show()

    def check_updates_now(self):
        self.footer.setText("Checking for a new version…")
        address = self.window_settings.get("update_address") or updates.DEFAULT_ADDRESS

        def done(info, error):
            self.footer.setText("")
            if error:
                QMessageBox.warning(self, "Check for updates", f"The new version couldn't be checked:\n{error}\n\n({address})")
                return
            self.save_window_settings({**self.window_settings, "last_update_check": datetime.now().strftime("%Y-%m-%d")})
            if updates.newer(info["version"], APP_VERSION):
                self.found_update(info)
                self.show_update(info)
            else:
                QMessageBox.information(self, "Check for updates", f"RadiQ Player {APP_VERSION} is the latest version.")

        self.updates.check(address, done)

    def show_update(self, info):
        if not info:
            return
        UpdateDialog(self, info).exec()

    def hide_update(self):
        self.update_button.hide()
        self.update_corner.hide()
        self.update_corner_box.adjustSize()

    def install_update(self, package, version):
        """The new version's copy puts itself in place (updater.py), then opens the player again: started detached,
        then the engine (its watchdog with it; it plays on after, as it was) and this window close."""
        target = updater.install_dir()
        result = updater.updates_dir() / "result.json"
        result.unlink(missing_ok=True)
        command = [str(Path(package) / updater.WINDOW_EXE), "--apply-update", "--source", str(package), "--target", str(target),
                   "--version", version, "--result", str(result)]
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(command, cwd=str(package), creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, close_fds=True)
        except OSError:
            subprocess.Popen(command, cwd=str(package), creationflags=flags, close_fds=True)
        # the engine ends on purpose (not "stop": the next start plays on if it was playing)
        request = urllib.request.Request(self.api.base + "/quit", data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json", **({"X-RadiQ-Key": self.api.key} if self.api.key else {})})
        try:
            with urllib.request.urlopen(request, timeout=3) as reply:
                reply.read()
        except (OSError, ValueError):
            pass
        self.closing_quietly = True
        self.really_quit = True
        self.exit_code = 0   # closed on purpose: the window's watchdog ends too
        self.close()
        QTimer.singleShot(0, QApplication.instance().quit)

    def tell_update_result(self):
        """After an update: what happened (the updater's result.json), once."""
        result = updater.read_result(updater.updates_dir() / "result.json")
        updater.clear_old(updater.updates_dir(), APP_VERSION)   # downloads of this version or older: not needed
        if not result:
            return
        if result.get("ok"):
            self.footer.setText(f"Updated to RadiQ Player {result.get('version')}")
            self.hide_update()
        else:
            QMessageBox.warning(self, "Update", f"RadiQ Player wasn't updated to {result.get('version')}: "
                                f"{result.get('error')}" + NEWLINE * 2 + "This version goes on as before. Try again from "
                                "Help › Check for updates…, or download it from the web page.")

    def open_data_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(engine_data_dir())))

    def open_engine_log(self):
        log = engine_data_dir() / "engine.log"
        if log.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(log)))
        else:
            self.footer.setText("No engine log yet")

    def quit_engine(self):
        answer = QMessageBox.warning(self, "Shut down the engine",
                                     "Stop the engine and its watchdog? Nothing plays until it is started again "
                                     "(opening this window starts it).",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.tried_start = True  # don't start it again by ourselves
            self.api.call("POST", "/quit", {"stop": True}, lambda *_: self.footer.setText("The engine was shut down"))

    def stop_carts(self):
        self.api.call("POST", "/carts/stop", {}, lambda *_: self.load_carts())

    def show_shortcuts(self):
        QMessageBox.information(self, "Keyboard shortcuts", "\n".join((
            "F1 - F12\tPlay jingle buttons 1 - 12",
            "Ctrl+M\tMic on / off",
            "Ctrl+Shift+M\tMessages (listeners' SMS and calls)",
            "Ctrl+Shift+L\tRadiQ Online (link this player)",
            "Ctrl+Shift+B\tRadiQ Bridge",
            "Ctrl+O\tAdd files to the queue",
            "Ctrl+Shift+O\tPlay files next",
            "Ctrl+R\tVoice tracks",
            "Ctrl+E\tAdd to the schedule",
            "Delete\tRemove the selected queue items",
            "Ctrl+Q\tClose the window " + self.closing_says())))

    def closing_says(self):
        """What closing the window does, as set in Options › General › Closing."""
        if self.window_settings.get("close_to_tray"):
            return "(it goes to the tray; the music plays on)"
        if self.window_settings.get("engine_with_window"):
            return "(the engine closes too: the music stops)"
        return "(the engine plays on)"

    def show_about(self):
        status = self.status or {}
        box = QMessageBox(self)
        box.setWindowTitle("About RadiQ Player")
        box.setIconPixmap(theme.logo_tile(64, self.devicePixelRatioF() or 1.0))
        box.setText("<b style='font-size:13pt'>RadiQ Player</b><br>An automation player for radio stations")
        copy = " (development copy)" if window_watchdog.DEVELOPMENT else ""
        phones = (status.get("preview") or {}).get("device")
        if self.window_settings.get("close_to_tray"):
            closing = "The music plays in the engine: closing this window puts it in the tray, and the music plays on."
        elif self.window_settings.get("engine_with_window"):
            closing = ("Closing this window closes the engine too, so the music stops (Options › General › Closing "
                       "can keep it playing).")
        else:
            closing = "The music plays in the engine: closing this window doesn't stop it."
        box.setInformativeText(
            f"Window {APP_VERSION}{copy}<br>Engine {status.get('version') or 'not connected'}<br>"
            f"Output: {html.escape(status.get('output') or '-')}<br>"
            + (f"Headphones: {html.escape(phones)}<br>" if phones else "")
            + f"API: {self.api.base}<br><br>{closing}")
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)   # to copy when asking for help
        box.exec()

    def build_queue(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setContentsMargins(6, 6, 6, 8)
        self.queue_list = browser.QueueTable(0, 7)
        self.queue_list.setObjectName("log")
        self.queue_list.setHorizontalHeaderLabels(["", "", "Starts", "Title", "Type", "Length", "File"])
        self.queue_list.horizontalHeaderItem(2).setToolTip("When it is expected on air (while playing), allowing for "
                                                           "mix points, crossfades and timed events")
        self.queue_list.setToolTip("▶ plays a song now, ■ stops · drop songs or folders here from Files, the Library "
                                   "or Windows Explorer")
        header = self.queue_list.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(5)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.queue_list.setWordWrap(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.queue_list.setColumnWidth(0, 5)
        self.queue_list.setColumnWidth(1, 34)
        self.queue_list.setColumnWidth(2, 76)
        self.queue_list.setColumnWidth(4, 120)
        self.queue_list.setColumnWidth(5, 60)
        self.queue_list.setColumnWidth(6, 160)
        self.queue_list.setIconSize(QSize(16, 16))
        self.queue_list.cellClicked.connect(self.queue_cell_clicked)
        self.queue_list.cellDoubleClicked.connect(self.queue_double_clicked)
        self.queue_list.dropped.connect(self.queue_dropped)
        self.queue_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.queue_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.queue_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_list.setShowGrid(False)
        self.queue_list.verticalHeader().hide()
        self.queue_list.verticalHeader().setDefaultSectionSize(34)
        self.queue_list.setAlternatingRowColors(True)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.queue_list, activated=self.remove_queued,
                  context=Qt.ShortcutContext.WidgetShortcut)
        layout.addWidget(self.queue_list)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(make_button("Add files…", lambda: self.add_files(False)))
        button = make_button("Play next", lambda: self.add_files(True))
        button.setText(" Play next…")
        row.addWidget(button)
        row.addWidget(make_button("Remove", self.remove_queued))
        row.addWidget(make_button("Clear", self.clear_queue))
        row.addWidget(make_button("Cue points…", self.cue_queued))
        row.addStretch()
        voice = QPushButton(" Voice tracks…")
        voice.setIcon(theme.icon("voice", theme.TEXT_SOFT))
        voice.setIconSize(QSize(15, 15))
        voice.clicked.connect(self.voice_tracks)
        row.addWidget(voice)
        layout.addLayout(row)
        return page

    def build_library(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        top = QHBoxLayout()
        self.library_search = QLineEdit()
        self.library_search.setPlaceholderText("Search artist, title, album or file…")
        self.library_search.setClearButtonEnabled(True)
        self.library_search.addAction(theme.icon("search", theme.TEXT_DIM), QLineEdit.ActionPosition.LeadingPosition)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self.refresh_library)
        self.library_search.textChanged.connect(lambda _: self.search_timer.start())
        top.addWidget(self.library_search, 1)
        layout.addLayout(top)
        # on its own line: the side pane is narrow, and the search box keeps its width
        self.library_info = QLabel("")
        self.library_info.setObjectName("muted")
        self.library_info.setWordWrap(True)
        layout.addWidget(self.library_info)
        self.library_table = browser.PathTable(0, 7)
        self.library_table.setToolTip("Drag songs onto the queue, or double-click one")
        self.library_table.setHorizontalHeaderLabels(["Artist", "Title", "Length", "Rotation", "Tempo", "Mood", "File"])
        header = self.library_table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self.library_columns_menu)
        header.setToolTip("Right-click to choose the columns")
        self.library_table.setColumnWidth(0, 140)
        self.library_table.setColumnWidth(2, 56)
        self.library_table.setColumnWidth(6, 260)
        self.library_table.setColumnWidth(3, 80)
        self.library_table.setColumnWidth(4, 70)
        self.library_table.setColumnWidth(5, 90)
        self.library_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.library_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.library_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.library_table.verticalHeader().hide()
        self.library_table.verticalHeader().setDefaultSectionSize(30)
        self.library_table.setShowGrid(False)
        self.library_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.library_table.setAlternatingRowColors(True)
        self.library_table.doubleClicked.connect(lambda _: self.queue_from_library(False))
        layout.addWidget(self.library_table)
        row = QHBoxLayout()
        row.setSpacing(6)
        for text, slot in (("Add to queue", lambda: self.queue_from_library(False)), ("Play next", lambda: self.queue_from_library(True))):
            button = make_button(text)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch()
        more = QPushButton("  More")
        more.setIcon(theme.icon("sliders", theme.TEXT_SOFT))
        more.setIconSize(QSize(15, 15))
        menu = QMenu(more)
        for text, icon_name, slot in (("Cue points…", "edit", self.cue_library), ("Song rules…", "music", self.song_rules),
                                      ("Music folders…", "folder", self.edit_folders), ("Rescan", "refresh", self.rescan_library),
                                      ("Import cue points…", "download", self.import_cues)):
            menu.addAction(theme.icon(icon_name), text, slot)
        more.setMenu(menu)
        row.addWidget(more)
        layout.addLayout(row)
        self.library_loaded = False
        self.library_scanning = False
        return page

    def build_music(self):
        # it scrolls when the window is short: the deck on air takes the top of this column
        scroll = QScrollArea()
        scroll.setObjectName("music_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("music_page")
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.music_on = QCheckBox("Fill the queue automatically from the hour clocks")
        self.music_on.setToolTip("While playing, the queue is kept topped up with songs; timed events still cut in")
        self.music_on.clicked.connect(self.set_music_on)
        top.addWidget(self.music_on)
        top.addStretch()
        self.music_info = QLabel("")
        self.music_info.setObjectName("muted")
        top.addWidget(self.music_info)
        layout.addLayout(top)

        columns_holder = QWidget()
        columns_holder.setMinimumHeight(360)
        columns = QHBoxLayout(columns_holder)
        columns.setContentsMargins(0, 0, 0, 0)
        # categories
        box = QGroupBox("Categories")
        inner = QVBoxLayout(box)
        self.category_list = HintList("No categories yet. Add… one: a name and the folders of its songs "
                                      "(e.g. Bongo, Gospel, Oldies).")
        self.category_list.setObjectName("bordered")
        self.category_list.doubleClicked.connect(lambda _: self.edit_category())
        self.category_list.currentRowChanged.connect(lambda _: self.update_category_buttons())
        inner.addWidget(self.category_list)
        row = QHBoxLayout()
        self.category_buttons = []   # Edit…, Remove: only with a category selected
        for text, slot in (("Add…", self.add_category), ("Edit…", self.edit_category), ("Remove", self.remove_category)):
            button = make_button(text)
            button.clicked.connect(slot)
            row.addWidget(button)
            if text != "Add…":
                self.category_buttons.append(button)
        inner.addLayout(row)
        box.setMinimumWidth(340)   # its three buttons whole ("Remove" was cut off)
        columns.addWidget(box, 3)
        # clocks and their slots
        box = QGroupBox("Hour clocks")
        inner = QVBoxLayout(box)
        self.clock_list = HintList("No hour clocks yet. New… makes one: the order of categories an hour plays.")
        self.clock_list.setObjectName("bordered")
        self.clock_list.currentRowChanged.connect(lambda _: self.show_slots())
        self.clock_list.setMinimumHeight(70)
        self.clock_list.setMaximumHeight(110)
        inner.addWidget(self.clock_list)
        row = QHBoxLayout()
        self.clock_buttons = []   # Rename…, Delete: only with a clock
        for text, slot in (("New…", self.new_clock), ("Edit…", self.rename_clock), ("Delete", self.delete_clock)):
            button = make_button(text)
            button.clicked.connect(slot)
            row.addWidget(button)
            if text != "New…":
                self.clock_buttons.append(button)
        inner.addLayout(row)
        self.clock_moods = MoodPicker()   # picked from a list, or Other mood… typed
        self.clock_moods.changed.connect(self.set_clock_moods)
        moods_row = QHBoxLayout()
        moods_row.addWidget(QLabel("Moods"))
        moods_row.addWidget(self.clock_moods, 1)
        inner.addLayout(moods_row)
        inner.addWidget(QLabel("Plays in turn, round and round through the hour:"))
        self.slot_list = HintList("Choose a category below and Add it; add several, in the order they play.")
        self.slot_list.setObjectName("bordered")
        self.slot_list.setMinimumHeight(80)
        self.slot_list.currentRowChanged.connect(lambda _: (self.update_slot_buttons(), self.update_add_slot()))
        inner.addWidget(self.slot_list)
        row = QHBoxLayout()   # the category to add, and Add (the box was squeezed to nothing beside four buttons)
        self.slot_category = QComboBox()
        self.slot_category.setMinimumWidth(160)
        self.slot_category.setPlaceholderText("(no categories yet)")
        self.slot_category.setItemDelegate(theme.TextColours(self.slot_category))   # greyed categories drawn grey
        row.addWidget(self.slot_category, 1)
        self.add_slot_button = make_button("Add", self.add_slot)
        row.addWidget(self.add_slot_button)
        inner.addLayout(row)
        self.slot_category.currentIndexChanged.connect(lambda _: self.update_add_slot())
        row = QHBoxLayout()
        self.slot_buttons = []   # Remove, ↑, ↓: only with a category of the clock selected
        for text, slot in (("Remove", self.remove_slot), ("↑", lambda: self.move_slot(-1)), ("↓", lambda: self.move_slot(1))):
            button = make_button(text)
            button.clicked.connect(slot)
            row.addWidget(button)
            self.slot_buttons.append(button)
        row.addStretch()
        inner.addLayout(row)
        box.setMinimumWidth(380)
        columns.addWidget(box, 4)
        # the week
        box = QGroupBox("Week: which clock runs when")
        inner = QVBoxLayout(box)
        self.week = QTableWidget(24, 7)
        self.week.setHorizontalHeaderLabels(DAYS)
        self.week.setVerticalHeaderLabels([time_12(f"{h:02d}:00").replace(":00", "") for h in range(24)])   # 12 AM … 11 PM
        self.week.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.week.setItemDelegate(WeekCell(self.week))
        self.week.setShowGrid(False)   # each hour draws its own box (WeekCell)
        self.week.setMouseTracking(True)
        self.week.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.week.verticalHeader().setDefaultSectionSize(20)
        self.week.setObjectName("bordered")
        self.week.setStyleSheet("QHeaderView::section { padding: 3px 2px; } QHeaderView::section:vertical { padding: 0 4px; }")
        self.week.horizontalHeader().setMinimumSectionSize(30)
        inner.addWidget(self.week)
        row = QHBoxLayout()
        self.week_clock = QComboBox()
        self.week_clock.setMinimumWidth(110)
        row.addWidget(self.week_clock, 1)
        button = QPushButton("Set")
        button.setToolTip("Set the chosen clock for the hours selected in the week")
        button.clicked.connect(self.set_week_cells)
        row.addWidget(button)
        inner.addLayout(row)
        box.setMinimumWidth(300)
        columns.addWidget(box, 4)
        layout.addWidget(columns_holder, 1)

        def grid_box(title):
            box = QGroupBox(title)
            grid = QGridLayout(box)
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(8)
            grid.setColumnStretch(4, 1)
            grid.setColumnMinimumWidth(2, 180)
            return box, grid

        def label(text):
            shown = QLabel(text)
            shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return shown

        # the rules
        box, grid = grid_box("Rules")
        self.default_clock = QComboBox()
        self.default_clock.setToolTip("For the hours the week leaves empty")
        self.keep_queued = QSpinBox()
        self.keep_queued.setRange(1, 20)
        self.song_gap = QSpinBox()
        self.song_gap.setRange(0, 7 * 24 * 60)
        self.song_gap.setSuffix(" min")
        self.artist_gap = QSpinBox()
        self.artist_gap.setRange(0, 24 * 60)
        self.artist_gap.setSuffix(" min")
        self.same_tempo = QSpinBox()
        self.same_tempo.setRange(0, 10)
        self.same_tempo.setSpecialValueText("no rule")
        self.same_tempo.setToolTip("At most this many songs of one tempo in a row (set a song's tempo with "
                                   "Song rules… in the Library)")
        self.same_mood = QSpinBox()
        self.same_mood.setRange(0, 10)
        self.same_mood.setSpecialValueText("no rule")
        self.same_mood.setToolTip("At most this many songs of one mood in a row (set a song's mood with "
                                  "Song rules… in the Library)")
        self.smooth_tempo = QCheckBox("No slow song straight to a fast one")
        self.smooth_tempo.setToolTip("Slow to fast (or fast to slow) only through a medium song, so the tempo "
                                     "changes smoothly. Songs without a tempo don't count.")
        for row, pairs in enumerate(((("Other hours", self.default_clock), ("Songs kept in the queue", self.keep_queued)),
                                     (("Same song again after", self.song_gap), ("Same artist again after", self.artist_gap)),
                                     (("Same tempo in a row", self.same_tempo), ("Same mood in a row", self.same_mood)))):
            for side, (text, field) in enumerate(pairs):
                field.setMinimumWidth(240 if isinstance(field, QComboBox) else 130)
                grid.addWidget(label(text), row, side * 2)
                grid.addWidget(field, row, side * 2 + 1)
        grid.addWidget(self.smooth_tempo, 3, 1, 1, 3)
        self.start_stop = QCheckBox("Start and stop the music on its own, by the hour clocks")
        self.start_stop.setToolTip("The music starts when a clock's hours begin (on the week grid) and stops after them, "
                                   "the last song timed to end then. Other hours play nothing; timed events still play.")
        self.start_stop.toggled.connect(self.show_start_stop)
        grid.addWidget(self.start_stop, 4, 1, 1, 3)
        layout.addWidget(box)

        # timing: the songs before timed events (and the top of the hour) are picked to reach them on time
        box, grid = grid_box("Timing")
        self.time_events = QCheckBox("Time the music to timed events")
        self.time_events.setToolTip("Near a timed event (RadiQ Bridge's ads and programs too), the songs are picked so the music reaches it on time "
                                    "(a hard event doesn't cut a song in the middle; a soft one doesn't wait).")
        self.time_hour = QCheckBox("and to the top of every hour")
        self.time_hour.setToolTip("The hour's clock then starts at :00")
        self.timing_filler = QComboBox()
        self.timing_filler.setToolTip("Short items (jingles, IDs) that fill the last seconds")
        self.timing_overrun = QSpinBox()
        self.timing_overrun.setRange(0, 60)
        self.timing_overrun.setSuffix(" s")
        self.timing_overrun.setToolTip("How far the music may run past the event: a hard event fades it out there, "
                                       "a soft one waits")
        checks = QHBoxLayout()
        checks.setSpacing(18)
        checks.addWidget(self.time_events)
        checks.addWidget(self.time_hour)
        checks.addStretch()
        grid.addLayout(checks, 0, 0, 1, 4)
        for side, (text, field) in enumerate((("Fillers", self.timing_filler), ("Run past it at most", self.timing_overrun))):
            field.setMinimumWidth(240 if isinstance(field, QComboBox) else 130)
            grid.addWidget(label(text), 1, side * 2)
            grid.addWidget(field, 1, side * 2 + 1)
        layout.addWidget(box)

        layout.addStretch()
        self.music = {}
        self.show_slots()   # nothing loaded yet: the clock's parts say what comes first
        self.update_category_buttons()
        return scroll

    def build_carts(self):
        """Jingle buttons in groups (the station's jingles, a program's own...): 24 per group; the jingles'
        volume and how far the music dips while one plays; each button can have its own of both, and loop."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.cart_group_box = QComboBox()
        self.cart_group_box.setToolTip("The group of jingle buttons shown (▶: one of its jingles is playing)")
        self.cart_group_box.currentIndexChanged.connect(self.cart_group_chosen)
        top.addWidget(self.cart_group_box, 1)
        groups = QPushButton()
        groups.setIcon(theme.icon("edit", theme.TEXT_SOFT))
        groups.setIconSize(QSize(15, 15))
        groups.setToolTip("Groups: add, rename, move or delete")
        groups.clicked.connect(lambda: self.cart_group_menu(groups))
        top.addWidget(groups)
        stop = make_button("Stop all", self.stop_carts, "stop")
        stop.setToolTip("Stop all the jingles playing (in every group)")
        top.addWidget(stop)
        layout.addLayout(top)
        levels = QHBoxLayout()
        levels.setSpacing(6)
        levels.addWidget(QLabel("Volume"))
        self.cart_volume = QSpinBox()
        self.cart_volume.setRange(-30, 10)
        self.cart_volume.setSuffix(" dB")
        self.cart_volume.setMinimumWidth(104)   # room for "-30 dB" beside the arrows
        self.cart_volume.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.cart_volume.setToolTip("The volume of this group's jingles, on top of the loudness levelling (each button can add "
                                    "its own: right-click it). It changes a jingle playing too.")
        self.cart_volume.valueChanged.connect(self.cart_levels_changed)
        levels.addWidget(self.cart_volume)
        levels.addSpacing(10)
        levels.addWidget(QLabel("Music dips"))
        self.duck = QSpinBox()
        self.duck.setRange(0, 40)
        self.duck.setSuffix(" dB")
        self.duck.setMinimumWidth(104)   # room for "-30 dB" beside the arrows
        self.duck.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.duck.setToolTip("How much quieter the music (the playlist) gets while a jingle of this group plays; 0 = not "
                             "at all. A button can have its own: right-click it")
        self.duck.valueChanged.connect(self.cart_levels_changed)
        levels.addWidget(self.duck)
        # the arrows and typing save a moment after the last change (not only on Enter)
        self.cart_levels_timer = QTimer(self)
        self.cart_levels_timer.setSingleShot(True)
        self.cart_levels_timer.setInterval(400)
        self.cart_levels_timer.timeout.connect(self.save_carts)
        levels.addStretch()
        layout.addLayout(levels)
        grid = QGridLayout()
        grid.setSpacing(6)
        grid.setContentsMargins(0, 0, 0, 0)
        self.cart_buttons = {}
        for n in range(1, 25):
            button = QPushButton()
            button.setMinimumHeight(46)   # two lines; taller when there is room
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)   # 4 equal columns, long names or not
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(lambda _, n=n: self.cart_menu(n))
            button.clicked.connect(lambda _, n=n: self.press_cart(n))
            grid.addWidget(button, (n - 1) // 4, (n - 1) % 4)
            self.cart_buttons[n] = button
        for column in range(4):
            grid.setColumnStretch(column, 1)
        # in a scroll area: a short window scrolls the buttons instead of squeezing them over each other
        wall = QWidget()
        wall.setObjectName("cart_wall")
        wall.setLayout(grid)
        scroll = QScrollArea()
        scroll.setObjectName("cart_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(wall)
        layout.addWidget(scroll, 1)
        # under the buttons, where it doesn't squeeze the volume boxes
        hint = QLabel("Click: play / stop · right-click: set a button · F1-F12: buttons 1-12")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        hint.setToolTip("Right-click a button to set its file, name, colour, volume, music dip or loop, or move it to another group")
        layout.addWidget(hint)
        self.cart_groups = [{"name": "Radio jingles", "carts": {}, "volume_db": 0, "duck_db": -8}]
        self.cart_levels = (0, -8)
        self.cart_group = 0
        self.carts = self.cart_groups[0]["carts"]
        self.carts_playing = []
        self.show_cart_groups()
        self.draw_carts(self.carts)
        return page

    def build_events(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        # not linked: where ads come from (they are RadiQ Online's: breaks, proof of play, missed ads, recordings)
        self.schedule_hint = QFrame()
        self.schedule_hint.setObjectName("schedule_hint")
        self.schedule_hint.setStyleSheet(f"QFrame#schedule_hint {{ background: {theme.CARD}; border: 1px solid {theme.LINE}; "
                                         f"border-left: 3px solid {theme.CYAN}; border-radius: 8px; }}")
        hint_row = QHBoxLayout(self.schedule_hint)
        hint_row.setContentsMargins(12, 8, 10, 8)
        hint_row.setSpacing(10)
        self.schedule_hint_text = QLabel("<b>Ads come from RadiQ Online.</b> Breaks booked there air here at their times, with "
                                         "proof of play, missed-ad alerts, the check before each break and break recordings.")
        self.schedule_hint_text.setWordWrap(True)
        self.schedule_hint_text.setTextFormat(Qt.TextFormat.RichText)
        self.schedule_hint_text.setStyleSheet(f"color:{theme.TEXT_SOFT};border:none;background:transparent")
        hint_row.addWidget(self.schedule_hint_text, 1)
        hint_buttons = QVBoxLayout()
        hint_buttons.setSpacing(4)
        for text, slot, tip in (("Link this player…", lambda: self.show_options("RadiQ Online"),
                                 "The station has a RadiQ Online account: its account id and API key (Options › RadiQ Online)"),
                                ("Join RadiQ Online…", lambda: self.show_join(), "The plans, and a request for the station's account")):
            button = make_button(text, slot)
            button.setToolTip(tip)
            hint_buttons.addWidget(button)
        hint_row.addLayout(hint_buttons)
        self.schedule_hint.hide()   # until the engine says the player isn't linked (show_online)
        layout.addWidget(self.schedule_hint)
        self.events_table = QTableWidget(0, 7)
        self.events_table.setHorizontalHeaderLabels(["Time", "Order", "Days", "Name", "Type", "Start", "Plays"])
        self.events_table.horizontalHeaderItem(4).setToolTip("Break, Program or Mention: from RadiQ Online (its ads, with proof "
                                                             "of play). Local: the station's own, added here")
        self.events_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        for column in (0, 1, 4):
            self.events_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.events_table.horizontalHeaderItem(1).setToolTip("Items at the same time play one after another in this order "
                                                             "(right-click › Move to change it)")
        self.events_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.events_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.events_table.verticalHeader().hide()
        self.events_table.verticalHeader().setDefaultSectionSize(30)
        self.events_table.setShowGrid(False)
        self.events_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.events_table.setAlternatingRowColors(True)
        layout.addWidget(self.events_table)
        self.schedule_empty = QLabel("Nothing on the schedule yet.\n\nRadiQ Online's breaks, programs and mentions come here "
                                     "by themselves once the player is linked. Add… puts the station's own here: the news, "
                                     "station IDs, a show.", self.events_table.viewport())
        self.schedule_empty.setWordWrap(True)
        self.schedule_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.schedule_empty.setStyleSheet(f"color:{theme.TEXT_DIM};background:transparent;padding:24px")
        self.events_table.viewport().installEventFilter(self)   # keeps it the viewport's size (eventFilter)
        self.events_table.itemSelectionChanged.connect(self.schedule_buttons)
        self.schedule_chosen_buttons = []
        row = QHBoxLayout()
        self.events_table.doubleClicked.connect(lambda _index: self.edit_event())
        self.events_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.events_table.customContextMenuRequested.connect(self.events_menu)
        for text, slot in (("Add…", self.new_event), ("Edit…", self.edit_event), ("Run now", self.run_event),
                           ("Delete", self.delete_event)):
            button = make_button(text)
            button.clicked.connect(slot)
            row.addWidget(button)
            if text != "Add…":
                self.schedule_chosen_buttons.append(button)
        row.addStretch()
        layout.addLayout(row)
        self.schedule_buttons()
        return page

    def schedule_buttons(self):
        """Edit…, Run now and Delete act on the item chosen in the list: greyed without one (as in the Schedule menu)."""
        chosen = self.selected_event() is not None
        for button in self.schedule_chosen_buttons:
            button.setEnabled(chosen)
            button.setToolTip("" if chosen else "Choose an item in the list first")
        self.schedule_empty.setVisible(self.events_table.rowCount() == 0)
        self.schedule_empty.setGeometry(self.events_table.viewport().rect())

    # --- start-up ---

    def splash_say(self, text):
        if self.splash:
            self.splash.say(text)

    def splash_done(self):
        """Shows the window and closes the splash (when the engine answers, or after a while anyway)."""
        if self.splash:
            self.splash.close()
            self.splash = None
        if not self.isVisible():
            self.show()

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
        # the path in the tooltip: in the text it took the status bar's room (and showed only its middle)
        self.footer.setText("Started the engine")
        self.footer.setToolTip(str(exe))

    # --- settings and help ---

    def save_window_settings(self, settings):
        self.window_settings = dict(settings)
        for key, choice in self.theme_actions.items():
            choice.setChecked(key == settings["theme"])
        if hasattr(self, "auto_update_action"):
            self.auto_update_action.blockSignals(True)
            self.auto_update_action.setChecked(bool(settings.get("check_updates")))
            self.auto_update_action.blockSignals(False)
        if not options.save_window_settings(window_settings_path(), settings):
            self.footer.setText("⚠ The window's settings couldn't be saved")
        self.apply_tray()

    def show_options(self, page=None):
        options.OptionsDialog(self, page).exec()

    def show_join(self, api=None, from_options=False):
        """Settings › Join RadiQ Online… (and Options › RadiQ Online): the plans and the request to join, at the RadiQ
        Online address the engine is set to (or the one typed on the Options page). Its Options › RadiQ Online… button
        opens that page once the account is made."""
        def open_dialog(address):
            dialog = join_radiq.JoinDialog(
                self, address or join_radiq.DEFAULT_API, self.window_settings.get("join_request"),
                lambda request: self.save_window_settings({**self.window_settings, "join_request": request}),
                APP_VERSION, getattr(self, "online_linked", False))
            result = dialog.exec()
            if result == join_radiq.LINK and not from_options:
                self.show_options("RadiQ Online")
            return result

        if api:
            return open_dialog(api)
        self.api.call("GET", "/online", done=lambda answer, error: open_dialog(
            (answer or {}).get("api_url") if isinstance(answer, dict) else None))

    def choose_theme(self, key):
        changed = key != self.window_settings["theme"]
        self.save_window_settings(dict(self.window_settings, theme=key))
        if changed:
            self.offer_reopen()

    def offer_reopen(self):
        answer = QMessageBox.question(self, "Theme", "Open the window again in the new theme now? The music doesn't stop.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.reopen()

    def reopen(self):
        # a new window process (the engine is left alone), then this one closes; under the watchdog it opens it
        if os.environ.get(window_watchdog.CHILD_ENV) == "1":
            self.exit_code = window_watchdog.REOPEN
            self.closing_quietly = True
            self.close()
            return
        args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
        args = [a for a in args if a != "--no-splash"] + ["--no-splash"]
        subprocess.Popen([sys.executable] + args, close_fds=True)
        self.closing_quietly = True
        self.close()

    def show_help(self, which):
        window = self.help_windows.get(which)
        if window is None:
            if which == "guide":
                window = help_windows.UserGuide(self)
            elif which == "support":
                window = help_windows.SupportDialog(self)
            elif which == "problem":
                window = help_windows.ProblemDialog(self, engine_data_dir(), APP_VERSION)
            else:
                window = help_windows.ReleaseNotes(self)
            self.help_windows[which] = window
        elif which == "problem":
            window.load()
        window.show()
        window.raise_()
        window.activateWindow()

    def restart_engine(self, ask=True):
        if ask:
            answer = QMessageBox.question(self, "Restart the engine",
                                          "Stop the engine and start it again? The station is silent for a few seconds; "
                                          "if it was playing it plays on.",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.tried_start = True
        self.footer.setText("Restarting the engine…")

        def started_again(*_):
            # the address it will answer on (Options › RadiQ Bridge may have changed the port)
            if "--api" not in sys.argv and not os.environ.get("RADIQ_PLAYER_API"):
                self.api.base = configured_api() + "/api"
            QTimer.singleShot(2500, self.start_engine)

        self.api.call("POST", "/quit", {}, started_again)

    def closeEvent(self, event):
        # to the tray (if so set), unless closing for good
        if self.tray is not None and self.tray.isVisible() and not self.really_quit and not self.closing_quietly:
            event.ignore()
            self.hide()
            if not self.tray_told:
                self.tray_told = True
                self.tray.showMessage("RadiQ Player", "Still here, by the clock. Click it to open the window; "
                                      "right-click › Close the window to close it.", theme.app_icon(), 6000)
            return
        # closed by the user (not a crash, not reopening for a new theme): the engine closes too, if so set
        with_engine = bool(self.window_settings.get("engine_with_window")) and not self.closing_quietly
        if self.window_settings.get("ask_before_close") and not self.closing_quietly:
            question = ("Close the window? The engine stops too: nothing plays until the window is opened again."
                        if with_engine else "Close the window? The engine keeps playing.")
            answer = QMessageBox.question(self, "Close RadiQ Player", question,
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.remember_place()
        if with_engine:
            self.close_engine()
        for window in self.help_windows.values():
            window.close()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(event)
        if self.quit_app_on_close:
            QTimer.singleShot(0, QApplication.instance().quit)

    def close_engine(self):
        """Asks the engine to quit (its watchdog stops with it), waiting a moment for the answer: the window
        is closing, so the network calls of the event loop would never be sent."""
        # stopped on purpose: the next start (opening the window) waits for Play; a crash still plays on
        request = urllib.request.Request(self.api.base + "/quit", data=b'{"stop": true}', method="POST",
                                         headers={"Content-Type": "application/json", **({"X-RadiQ-Key": self.api.key} if self.api.key else {})})
        try:
            with urllib.request.urlopen(request, timeout=3) as reply:
                reply.read()
        except (OSError, ValueError):
            pass  # not running, or not answering: nothing to close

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
        now = datetime.now()
        self.clock.setText(now.strftime("%H:%M:%S"))
        self.date.setText(now.strftime("%A %d %B %Y"))
        left = 3600 - (now.minute * 60 + now.second)
        self.to_hour.setText(f"{left // 60:02d}:{left % 60:02d}")
        self.to_hour.setStyleSheet(f"color: {theme.AMBER};" if left <= 60 else "")
        self.api.call("GET", "/status", done=self.show_status)

    def show_program_recording(self, status):
        """The status bar's light for program recordings: hidden while off; "● REC <show>" in red while one is recorded;
        "○ Recording on" between shows."""
        now = status.get("program_recording")
        on = bool(status.get("program_recordings_on")) or bool(now)
        self.rec_button.setVisible(on)
        self.rec_divider.setVisible(on)
        if not on:
            return
        if now:
            until = (now.get("until") or "")[11:16]
            self.rec_button.setText(f"● REC  {now.get('name')}")
            self.rec_button.setStyleSheet(f"color: {theme.RED}; font-weight: 600; padding: 0 4px; border: none;")
            self.rec_button.setToolTip(f"Recording the show {now.get('name')}" + (f" until {program_recordings.time_text(until)}" if until else "")
                                       + ". Click to see the program recordings.")
        else:
            self.rec_button.setText("○ Recording on")
            self.rec_button.setStyleSheet(f"color: {theme.TEXT_DIM}; padding: 0 4px; border: none;")
            self.rec_button.setToolTip("Program recordings are on: each show is recorded when it starts. Click to see them.")

    def show_status(self, status, error):
        if error or not status:
            self.on_air_label.setStyleSheet(f"background: {theme.BUTTON}; color: {theme.TEXT_DIM};")
            self.state.setText("ENGINE OFFLINE")
            self.state.setStyleSheet("background: #7F1D1D; color: #FFFFFF;")
            self.engine_label.setText("● Engine offline")
            self.engine_label.setStyleSheet(f"color: {theme.RED};")
            self.engine_label.setToolTip(error or "")
            self.meter.set_levels([])
            self.engine_up = False
            if not self.tried_start:
                self.start_engine()
                self.splash_say("Starting the engine…")
            return
        first = not self.status
        self.status = status
        if first and not self.window_logged:
            self.window_logged = True
            self.api.call("POST", "/log", {"message": f"opened (RadiQ Player {APP_VERSION})"}, lambda *_: self.read_log())
        if first:
            self.splash_say("Connected to the engine")
            QTimer.singleShot(400, self.splash_done)
        if not getattr(self, "engine_up", False):
            # the engine answers (at last, or again after a restart): what is read only once, read now
            # (the window may have asked before the engine it started was up)
            self.engine_up = True
            self.load_carts()
        self.meter.set_levels(status.get("level_db") or [])
        self.show_limiting(status)
        self.watch_scripts(status.get("script"))
        self.engine_label.setText("● Engine online")
        self.engine_label.setStyleSheet(f"color: {theme.GREEN};")
        self.engine_label.setToolTip(f"{self.api.base}  ·  engine {status.get('version')}  ·  pid {status.get('pid')}")
        self.version_label.setText(f"v{status.get('version')}")
        rate = status.get("sample_rate")
        lost = status.get("output_lost")
        self.output_label.setText(f"{'⚠ ' if lost else ''}{status.get('output') or 'No output'}" + (f"  ·  {rate / 1000:g} kHz" if rate else ""))
        self.output_label.setStyleSheet(f"color: {theme.RED};" if lost else "")
        streams = [s for s in (status.get("streams") or [status.get("stream") or {}]) if s.get("enabled")]
        if streams:
            up = sum(1 for s in streams if s.get("connected"))
            many = len(streams) > 1
            counted = [s["listeners"] for s in streams if s.get("connected") and s.get("listeners") is not None]
            heard = f" · {sum(counted)} listener{'' if sum(counted) == 1 else 's'}" if counted else ""
            if up == len(streams):
                self.stream_label.setText((f"● Streaming ({up})" if many else "● Streaming") + heard)
            else:
                self.stream_label.setText(f"● Stream down ({len(streams) - up} of {len(streams)})" if many else "● Stream down")
            self.stream_label.setStyleSheet(f"color: {theme.GREEN};" if up == len(streams) else f"color: {theme.RED};")
            self.stream_label.setToolTip("\n".join(f"{s.get('server', '')}: " + (f"connected since {(s.get('since') or '').replace('T', ' ')}"
                                                                             + (f", {listeners_text(s)}" if s.get("listeners") is not None else "")
                                                                             if s.get("connected") else (s.get("error") or "connecting…"))
                                                   for s in streams)
                                         + ("\n\nListeners are read from each server's status page every 30 s." if counted else ""))
        else:
            self.stream_label.setText("Not streaming")
            self.stream_label.setStyleSheet("")
            self.stream_label.setToolTip("Settings → Streaming…")
        self.show_program_recording(status)
        mics = {m.get("mic"): m for m in status.get("mics") or []}
        for number, button in enumerate(self.more_mics, 2):
            other = mics.get(number)
            button.setVisible(other is not None)
            if other:
                name = other.get("name") or f"Mic {number}"
                button.setAccessibleName(name)
                if not button.isDown():
                    button.setChecked(bool(other.get("open")))
                button.setEnabled(bool(other.get("input")) or bool(other.get("open")))
                button.setToolTip(f"{name} ({number}): open or close it; {other.get('input')}" if other.get("input")
                                  else f"{name} ({number}): no input: {other.get('error')}" if other.get("error")
                                  else f"{name} ({number}): no input set")
        mic = status.get("mic") or {}
        if not self.mic.isDown():
            self.mic.setChecked(bool(mic.get("open")))
        self.mic.setEnabled(bool(mic.get("input")) or bool(mic.get("open")))
        self.mic.setToolTip(f"Open or close the mic (Ctrl+M): {mic.get('input')}" if mic.get("input")
                            else f"No input: {mic.get('error')}" if mic.get("error") else "No input set: Mic/line… below")
        # flat while the mic is closed (Tools › Mic / line input… shows the level for a check)
        self.mic_meter.set_levels([mic.get("level_db") if mic.get("open") else None])
        open_names = [m.get("name") or f"Mic {n}" for n, m in sorted(mics.items()) if m.get("open")]
        if len(open_names) > 1 or (open_names and not mic.get("open")):
            self.mic_label.setText("● " + ", ".join("Mic" if n == "Mic 1" else n for n in open_names) + " open")
            self.mic_label.setStyleSheet(f"color: {theme.RED};")
        elif mic.get("open"):
            self.mic_label.setText("● Mic open")
            self.mic_label.setStyleSheet(f"color: {theme.RED};")
        else:
            self.mic_label.setText("Mic closed" if mic.get("input") else "No mic")
            self.mic_label.setStyleSheet("")
        tip = mic.get("input") or mic.get("error") or "Settings → Mic / line input…"
        if mic.get("open") and mic.get("compressor_db"):
            tip += f"\ncompressor {mic['compressor_db']:.1f} dB"
        if mic.get("open") and mic.get("de_esser_db"):
            tip += f"\nde-esser {mic['de_esser_db']:.1f} dB"
        if mic.get("open") and mic.get("gate_open") is False:
            tip += "\nnoise gate closed"
        self.mic_label.setToolTip(tip)
        playing = status.get("carts_playing") or []
        if self.cart_buttons[1].width() != getattr(self, "carts_drawn_width", None):
            self.draw_carts(self.carts)   # resized: the names are fitted to the buttons again
        if playing or self.carts_playing:
            self.load_carts()
        self.carts_playing = playing
        state = status.get("state", "")
        silence = status.get("silence") or {}
        stream_alarm = (silence.get("stream") or {}).get("alarm")
        self.state.setToolTip("Listeners hear nothing on the stream (or it is down); this PC's output is fine "
                              "(Tools › Silence alarm)." if stream_alarm and not silence.get("alarm") else "")
        if silence.get("alarm") or stream_alarm:
            self.state.setText("DEAD AIR" if silence.get("alarm") else "STREAM SILENT")
            self.state.setStyleSheet("background: #B91C1C; color: #FFFFFF;")
        now = status.get("now_playing")
        # playing with nothing on air or queued: the station is silent until something comes (a timed
        # event, or the music scheduler if it is on)
        idle = state == "playing" and not now and not status.get("queue_length")
        if silence.get("alarm") or stream_alarm:
            pass
        elif idle:
            self.state.setText("●  WAITING")
            self.state.setStyleSheet(f"background: {theme.WARN_BG}; color: {theme.WARN_TEXT};")
            self.state.setToolTip("Playing, but the queue is empty: nothing is on air. Add songs, turn on music "
                                  "scheduling, or wait for the next timed event.")
        else:
            self.state.setText(f"●  {state.upper()}" if state == "playing" else state.upper())
            self.state.setStyleSheet({"playing": f"background: {theme.OK_BG}; color: {theme.OK_TEXT};", "paused": f"background: {theme.WARN_BG}; color: {theme.WARN_TEXT};"}
                                     .get(state, f"background: {theme.BUTTON}; color: {theme.TEXT_DIM};"))
        self.on_air_label.setStyleSheet("background: #DC2626; color: #FFFFFF;" if state == "playing" and now else
                                        f"background: {theme.BUTTON}; color: {theme.TEXT_DIM};")
        if now:
            self.title.setText(now.get("title") or "")
            self.subtitle.setText(Path(now.get("file", "")).name)
            self.subtitle.setToolTip(now.get("file", ""))
            source = now.get("event_name") or self.on_air_source(now)
            self.source_chip.setText(source.upper() if source else "")
            self.source_chip.setVisible(bool(source))
            self.source_chip.setStyleSheet(f"color: {studio.EVENT_COLOUR if now.get('event_name') else theme.CYAN};")
            duration = now.get("duration") or 0
            self.progress.setValue(int(1000 * (now.get("position") or 0) / duration) if duration else 0)
            self.elapsed.setText(clock_text(now.get("position")))
            self.length_label.setText(clock_text(duration) if duration else "")
            remaining = now.get("remaining") or 0
            self.remaining.setText("-" + clock_text(remaining))
            self.remaining.setStyleSheet(f"color: {theme.RED};" if remaining <= 5 and state == "playing" else
                                         f"color: {theme.AMBER};" if remaining <= 15 and state == "playing" else "")
            self.load_wave(now.get("file"))
        else:
            self.title.setText("Nothing on air")
            music_on = (status.get("music") or {}).get("enabled")
            self.subtitle.setText("" if not idle else "The queue is empty: add songs from Files or the Library"
                                  + ("" if music_on else ", or turn on Music scheduling") + ".")
            self.source_chip.hide()
            self.progress.setValue(0)
            self.load_wave(None)
            self.elapsed.setText("0:00")
            self.length_label.setText("")
            self.remaining.setText("-0:00")
            self.remaining.setStyleSheet("")
        upcoming = status.get("next")
        self.next_label.setText((upcoming["title"] + (f"  (carries on from {studio.length_text(upcoming['resume'])})"
                                                      if upcoming.get("resume") is not None else "")) if upcoming else "Nothing queued")
        self.next_label.setToolTip(upcoming.get("file", "") if upcoming else "")
        seconds = next((e.get("seconds") for e in self.queue_entries if upcoming and e.get("id") == upcoming.get("id")), None)
        self.next_length.setText(studio.length_text(seconds))
        event = status.get("next_event")
        self.next_event.setText(f"{event['name']}  {clock_text(event['in_seconds'])}" if event else "None")
        self.show_event_alert(event, state)
        self.show_break_checks(status.get("break_checks"))
        self.next_event.setToolTip((f"At {event['at'][11:19]}: " + ("exactly at its time (hard)" if event['hard'] else "after the song (soft)"))
                                   if event else "")
        if not self.volume.isSliderDown():
            self.volume.setValue(int(status.get("volume") or 0))
        self.show_transport_state(state)
        if time.monotonic() >= getattr(self, "toggles_held", 0):   # not just after a click (a status on its way)
            repeat = status.get("repeat") or "off"
            for name, button in self.repeat_buttons.items():
                button.setChecked(name == repeat)
            muted = bool(status.get("muted"))
            if self.mute.property("muted") != muted:
                self.mute.setProperty("muted", muted)
                self.mute.setIcon(theme.icon("volume-off", theme.RED) if muted else theme.icon("volume", theme.TEXT_DIM))
                self.mute.setToolTip("Muted: this PC's output is silent (the stream goes on). Click to unmute" if muted
                                     else "Mute this PC's output (click again to unmute); the stream goes on")
            self.mute.setChecked(muted)
        if not self.crossfade.hasFocus():
            self.crossfade.setValue(float(status.get("crossfade_seconds") or 0))
        problems = []
        if status.get("last_error"):
            problems.append(f"⚠ {status['last_error']}")
        if status.get("underruns"):
            problems.append(f"{status['underruns']} frames played late")
        if problems:
            self.footer.setText("   ".join(problems))
            self.footer.setStyleSheet(f"color: {theme.AMBER};")
        elif self.footer.styleSheet():
            self.footer.setText("")
            self.footer.setStyleSheet("")

    def on_air_source(self, now):
        """The category of the item on air (it was in the log just before)."""
        entry = self.queue_history.get(now.get("id"))
        return studio.item_kind(entry) if entry and (entry.get("category") or entry.get("voice")) else ""

    def load_wave(self, file):
        """The on-air song's waveform, fetched once when the song changes."""
        if file == self.wave_file:
            return
        self.wave_file = file
        self.progress.set_peaks([])
        if not file:
            return

        def got(answer, error):
            if not error and answer and self.wave_file == file:
                self.progress.set_peaks(answer.get("peaks") or [])
        self.api.call("GET", f"/waveform?points=600&file={quote(file)}", None, got, timeout=30000)

    def library_tab_shown(self):
        if self.side_tabs.currentIndex() == 1 and not self.library_loaded:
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
            rotation = track.get("rotation") or "normal"
            cells = [artist, title, clock_text(seconds) if seconds else "", "" if rotation == "normal" else rotation.capitalize(),
                     (track.get("tempo") or "").capitalize(), track.get("mood") or "", track["path"]]
            for column, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if column == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, track["path"])
                    cell.setData(Qt.ItemDataRole.UserRole + 1, {"rotation": rotation, "tempo": track.get("tempo"), "mood": track.get("mood")})
                if column in (3, 4, 5):
                    cell.setForeground(QColor(theme.TEXT_DIM if rotation != "rested" else theme.AMBER))
                if column == 2:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    cell.setForeground(QColor(theme.TEXT_DIM))
                if column in (0, 1):
                    cell.setToolTip(track["path"])
                self.library_table.setItem(row, column, cell)
        self.apply_library_columns(any(t.get("artist") for t in tracks))
        shown = f"{library['total']} of {library['count']}" if library["total"] != library["count"] else f"{library['count']}"
        text = f"{shown} tracks" + (f"  ·  scanning… {library.get('scanned', 0)} files" if self.library_scanning else "")
        self.music_folder_list = list(library.get("folders") or [])   # where a category's Add folder… opens
        if not library.get("folders"):
            text = "No music folders yet: add them with Music folders…"
        missing = (library.get("last_scan") or {}).get("missing_folders") or []
        if missing:
            text += "  ·  ⚠ not found: " + ", ".join(missing)
        if library["total"] > len(tracks):
            text += f"  ·  first {len(tracks)} shown, search to narrow"
        self.library_info.setText(text)

    LIBRARY_COLUMNS = ["Artist", "Title", "Length", "Rotation", "Tempo", "Mood", "File"]

    def library_columns_menu(self, at):
        menu = QMenu(self)
        for column in (0, 3, 4, 5, 6):
            action = menu.addAction(self.LIBRARY_COLUMNS[column])
            action.setCheckable(True)
            action.setChecked(not self.library_table.isColumnHidden(column))
            action.toggled.connect(lambda on, c=column: self.show_library_column(c, on))
        menu.exec(self.library_table.horizontalHeader().mapToGlobal(at))

    def show_library_column(self, column, on):
        name = self.LIBRARY_COLUMNS[column]
        shown = [c for c in self.window_settings.get("library_columns") or [] if c != name and c != "-" + name]
        shown.append(name if on else "-" + name)
        self.save_window_settings({**self.window_settings, "library_columns": shown})
        self.library_table.setColumnHidden(column, not on)

    def apply_library_columns(self, any_artist):
        """Rotation, Tempo, Mood and File only when chosen; Artist unless no song has one (or chosen)."""
        chosen = self.window_settings.get("library_columns") or []
        for column, name in enumerate(self.LIBRARY_COLUMNS):
            if column in (1, 2):
                continue
            default = any_artist if column == 0 else False
            on = True if name in chosen else False if "-" + name in chosen else default
            self.library_table.setColumnHidden(column, not on)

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

    def import_cues(self):
        ImportCuesDialog(self).exec()

    def cue_points(self, file):
        if file:
            CueDialog(self, file).exec()

    def cue_queued(self):
        rows = sorted({index.row() for index in self.queue_list.selectedIndexes()})
        item = self.queue_list.item(rows[0], 3) if rows else None
        if item is None or not item.toolTip():
            self.footer.setText("Select a song in the queue first")
            return
        self.cue_points(item.toolTip())

    def song_rules(self):
        rows = sorted({index.row() for index in self.library_table.selectedIndexes()})
        files = self.selected_library_files()
        if not files:
            self.footer.setText("Select songs in the library first")
            return
        current = self.library_table.item(rows[0], 0).data(Qt.ItemDataRole.UserRole + 1) or {}

        def ask(answer, error):
            # the moods already used, to pick from (an older engine has none)
            dialog = SongRulesDialog(files, current, self, (answer or {}).get("moods", []))
            if dialog.exec() and dialog.body():
                def done(answer, error):
                    self.footer.setText(f"⚠ {error}" if error else f"Song rules set for {len(files)} song(s)")
                    self.refresh_library()
                self.api.call("POST", "/songs", dialog.body(), done)
        self.api.call("GET", "/moods", done=ask)

    def cue_library(self):
        files = self.selected_library_files()
        if not files:
            self.footer.setText("Select a song in the library first")
            return
        self.cue_points(files[0])

    def plan_ahead(self):
        dialog = PlanDialog(self)
        dialog.setModal(False)
        dialog.show()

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
            dialog = InputsDialog(info or {}, self)
            if dialog.exec():
                self.api.call("POST", "/inputs", dialog.body(), self.input_saved)
        self.api.call("GET", "/inputs", done=got)

    def input_saved(self, answer, error):
        if error:
            QMessageBox.warning(self, "Mic / line input", error)
            return
        state = ((answer or {}).get("inputs") or [{}])[0].get("state") or {}
        more = len((answer or {}).get("inputs") or []) - 1
        text = f"Input: {state.get('input')}" if state.get("input") else f"⚠ input: {state.get('error')}" if state.get("error") else "No input"
        self.footer.setText(text + (f" (and {more} more)" if more > 0 else ""))
        self.refresh_status()

    def edit_stream(self):
        def got(info, error):
            if error:
                QMessageBox.warning(self, "Streaming", error)
                return
            dialog = StreamServersDialog((info or {}).get("servers", []), self, self.api)
            if dialog.exec() and dialog.body() != getattr(dialog, "applied", None):   # Stop/Start already saved it
                self.footer.setText("Connecting the streams…")
                self.api.call("POST", "/streams", dialog.body(), self.stream_saved)
        self.api.call("GET", "/streams", done=got)

    def stream_saved(self, _answer, error):
        if error:
            QMessageBox.warning(self, "Streaming", error)
        else:
            self.footer.setText("Streaming saved: connecting (the bottom bar shows ● Streaming once connected, "
                                "Settings › Streaming… each server)")

    def edit_silence(self):
        def got(alert, error):
            if error:
                QMessageBox.warning(self, "Silence alarm", error)
                return
            dialog = SilenceDialog(alert or {}, self, self.api)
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
        if error or not answer or self.cart_levels_timer.isActive():
            return   # (a change of the user's is about to be saved: its answer shows them)
        groups = answer.get("groups") or [{"name": "Radio jingles", "carts": answer.get("carts", [])}]
        self.cart_levels = (answer.get("volume_db", 0), answer.get("duck_db", -8))   # for a group without its own
        self.cart_groups = [{"name": g.get("name") or f"Group {i + 1}", "carts": {c["button"]: c for c in g.get("carts", [])},
                             "volume_db": g.get("volume_db", self.cart_levels[0]), "duck_db": g.get("duck_db", self.cart_levels[1]),
                             "program": g.get("program")}
                            for i, g in enumerate(groups)]
        if self.cart_group >= len(self.cart_groups):
            self.cart_group = 0
        self.carts = self.cart_groups[self.cart_group]["carts"]
        if not self.cart_levels_timer.isActive():   # not while a change of the user's is about to be saved
            self.show_cart_levels()
        self.show_cart_groups()
        self.draw_carts(self.carts)

    def show_cart_levels(self):
        """The volume and music dip of the group shown."""
        group = self.cart_groups[self.cart_group]
        for box, value in ((self.duck, int(round(-group.get("duck_db", -8)))), (self.cart_volume, int(round(group.get("volume_db", 0))))):
            box.blockSignals(True)   # set from the engine or the group chosen: not a change to save
            box.setValue(value)
            box.blockSignals(False)

    def cart_levels_changed(self, _value):
        group = self.cart_groups[self.cart_group]   # this group's, not every group's
        group["volume_db"] = self.cart_volume.value()
        group["duck_db"] = -self.duck.value()
        self.cart_levels_timer.start()

    def show_cart_groups(self):
        """The group list: its names, ▶ before a group with a jingle playing."""
        box = self.cart_group_box
        box.blockSignals(True)
        names = [("▶ " if any(c.get("playing") for c in g["carts"].values()) else "") + g["name"] for g in self.cart_groups]
        if [box.itemText(i) for i in range(box.count())] != names:
            box.clear()
            box.addItems(names)
        box.setCurrentIndex(self.cart_group)
        box.blockSignals(False)

    def cart_group_chosen(self, index):
        if 0 <= index < len(self.cart_groups):
            if self.cart_levels_timer.isActive():   # the last group's change first
                self.cart_levels_timer.stop()
                self.save_carts()
            self.cart_group = index
            self.carts = self.cart_groups[index]["carts"]
            self.show_cart_levels()
            self.draw_carts(self.carts)

    def cart_group_menu(self, anchor):
        menu = QMenu(self)
        menu.addAction("Add a group…", self.add_cart_group)
        menu.addAction("Rename this group…", self.rename_cart_group)
        move_up = menu.addAction("Move it up", lambda: self.move_cart_group(-1))
        move_up.setEnabled(self.cart_group > 0)
        move_down = menu.addAction("Move it down", lambda: self.move_cart_group(1))
        move_down.setEnabled(self.cart_group < len(self.cart_groups) - 1)
        menu.addSeparator()
        follow = menu.addAction("Show each program's group while it is on air")
        follow.setCheckable(True)
        follow.setChecked(self.window_settings.get("carts_follow_program", True) is not False)
        follow.setToolTip("A group made for a RadiQ Online program (Add a group / Rename) is shown when the program starts")
        follow.toggled.connect(self.set_carts_follow_program)
        menu.addSeparator()
        delete = menu.addAction("Delete this group…", self.delete_cart_group)
        delete.setEnabled(len(self.cart_groups) > 1)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def add_cart_group(self):
        self.group_dialog = CartGroupDialog(self, "Add a group")
        if self.group_dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, program = self.group_dialog.chosen()
        if name:
            self.cart_groups.append({"name": name, "carts": {}, "volume_db": 0, "duck_db": self.cart_levels[1], "program": program})
            self.cart_group = len(self.cart_groups) - 1
            self.carts = self.cart_groups[-1]["carts"]
            self.save_carts()
            self.program_group_later(name, program)

    def program_group_later(self, name, program):
        """A group just made for a program not on air now (another time, or another day: Saturday's 09:00 program on a
        Friday) isn't left shown: the group for what is on air comes back, and its own is shown at its program's time."""
        if program is None or self.window_settings.get("carts_follow_program", True) is False:
            return
        now = getattr(self, "program_now_id", None)
        if program == now:
            return
        self.program_seen = "unset"
        self.follow_program({"program_now": {"id": now}})
        when = getattr(self.group_dialog, "program_text", "") or "its program"
        QMessageBox.information(self, "Jingle groups", f"{name} is shown while its program is on air: {when}.\n\n"
                                f"To add or change its buttons now, pick it from the list of groups.")

    def rename_cart_group(self):
        group = self.cart_groups[self.cart_group]
        self.group_dialog = CartGroupDialog(self, "Rename the group", group["name"], group.get("program"))
        if self.group_dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, program = self.group_dialog.chosen()
        if name:
            group["name"] = name
            changed = group.get("program") != program
            group["program"] = program
            self.save_carts()
            if changed:
                self.program_group_later(name, program)

    def follow_program(self, state):
        """Each program's jingle group shown while it is on air (RadiQ Online's timetable; the groups' menu turns it
        off). On the edge only: a group picked by hand stays until the next program. A program without a group of its
        own leaves a program's group for the first group not for a program."""
        program = (state or {}).get("program_now") or {}
        now = program.get("id")
        self.program_now_id = now
        if now == getattr(self, "program_seen", "unset"):
            return
        self.program_seen = now
        if self.window_settings.get("carts_follow_program", True) is False or not self.cart_groups:
            return
        target = next((i for i, g in enumerate(self.cart_groups) if now is not None and g.get("program") == now), None)
        if target is None and self.cart_groups[self.cart_group].get("program") is not None:
            target = next((i for i, g in enumerate(self.cart_groups) if g.get("program") is None), None)
        if target is not None and target != self.cart_group:
            self.cart_group_chosen(target)
            self.show_cart_groups()

    def set_carts_follow_program(self, on):
        self.save_window_settings({**self.window_settings, "carts_follow_program": on})
        if on:
            self.program_seen = "unset"   # the program on air now, at the next look
            self.api.call("GET", "/online", done=self.show_online)

    def move_cart_group(self, step):
        i, j = self.cart_group, self.cart_group + step
        if 0 <= j < len(self.cart_groups):
            self.cart_groups[i], self.cart_groups[j] = self.cart_groups[j], self.cart_groups[i]
            self.cart_group = j
            self.save_carts()

    def delete_cart_group(self):
        group = self.cart_groups[self.cart_group]
        if len(self.cart_groups) < 2:
            return
        if group["carts"] and QMessageBox.question(self, "Delete the group", f"Delete {group['name']} and its "
                                                   f"{len(group['carts'])} button(s)? The files stay where they are.") \
                != QMessageBox.StandardButton.Yes:
            return
        del self.cart_groups[self.cart_group]
        self.cart_group = max(0, self.cart_group - 1)
        self.carts = self.cart_groups[self.cart_group]["carts"]
        self.save_carts()

    def draw_carts(self, carts):
        self.carts_drawn_width = self.cart_buttons[1].width()
        for n, button in self.cart_buttons.items():
            cart = carts.get(n)
            if not cart:
                button.setText(str(n))
                button.setToolTip("Empty: click or right-click to choose a file")
                button.setStyleSheet(f"color: {theme.TEXT_FAINT}; border: 1px solid {theme.LINE}; background: {theme.CART_EMPTY}; "
                                     "border-radius: 10px; padding: 4px 6px;")
                continue
            name = cart.get("name") or Path(cart["file"]).stem
            # line 1: the name, shortened to fit; line 2: its key and what is set on it (or the time left)
            room = max(40, button.width() - 18)   # inside its padding (6 px a side) and border
            line1 = button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, room)
            marks = [f"F{n}"] if n <= 12 else []
            if cart.get("loop"):
                marks.append("↻")
            if cart.get("volume_db"):
                marks.append(f"{cart['volume_db']:+g}dB")
            if cart.get("duck_db") is not None:
                marks.append(f"↓{-cart['duck_db']:g}")   # the music dips this much
            color = cart.get("color") or theme.CART
            ink = "#FFFFFF" if QColor(color).lightness() < 140 else "#0E1320"  # readable on the button's colour
            if cart.get("playing"):
                text = f"{line1}\n▶ {clock_text(cart.get('remaining') or 0)}" + ("  ↻" if cart.get("loop") else "")
                style = f"background: {color}; color: {ink}; border: 2px solid {theme.GREEN}; border-radius: 10px; padding: 4px 6px; font-weight: bold;"
            else:
                line2 = button.fontMetrics().elidedText(" ".join(marks), Qt.TextElideMode.ElideRight, room)
                text = line1 + ("\n" + line2 if marks else "")
                style = f"background: {color}; color: {ink}; border: 1px solid {theme.SCROLL}; border-radius: 10px; padding: 4px 6px; font-weight: 600;"
            button.setText(text)
            tip = [cart["file"]]
            if cart.get("loop"):
                tip.append("Loops until you stop it")
            if cart.get("volume_db"):
                tip.append(f"Its volume: {cart['volume_db']:+g} dB")
            if cart.get("duck_db") is not None:
                tip.append(f"The music dips {-cart['duck_db']:g} dB while it plays")
            button.setToolTip("\n".join(tip))
            button.setStyleSheet(style)

    def cart_path(self, n):
        """The API path of button `n` of the group shown."""
        return f"/carts/{self.cart_group + 1}/{n}"

    def press_cart(self, n):
        cart = self.carts.get(n)
        if not cart:
            self.choose_cart_file(n)
        elif cart.get("playing"):
            self.api.call("POST", self.cart_path(n) + "/stop", {}, lambda *_: self.load_carts())
        else:
            self.api.call("POST", self.cart_path(n) + "/play", {}, self.cart_pressed)

    def cart_pressed(self, _answer, error):
        if error:
            self.footer.setText(f"⚠ {error}")
        self.load_carts()

    def cart_menu(self, n):
        menu = QMenu(self)
        menu.addAction("Choose file…", lambda: self.choose_cart_file(n))
        if n in self.carts:
            cart = self.carts[n]
            menu.addAction("Rename…", lambda: self.rename_cart(n))
            menu.addAction("Color…", lambda: self.color_cart(n))
            menu.addSeparator()
            menu.addAction(f"Volume… ({cart.get('volume_db', 0):+g} dB)", lambda: self.cart_volume_of(n))
            dip = cart.get("duck_db")
            menu.addAction(f"Music dip… ({'as the others' if dip is None else f'{-dip:g} dB'})", lambda: self.cart_dip_of(n))
            loop = menu.addAction("Loop (play again and again until stopped)", lambda: self.loop_cart(n))
            loop.setCheckable(True)
            loop.setChecked(bool(cart.get("loop")))
            if self.cart_group_box.count() > 1:
                move = menu.addMenu("Move to group")
                for index, group in enumerate(self.cart_groups):
                    if index != self.cart_group:
                        move.addAction(group["name"], lambda index=index: self.move_cart(n, index))
            menu.addSeparator()
            menu.addAction("Clear", lambda: self.clear_cart(n))
        menu.exec(self.cart_buttons[n].mapToGlobal(self.cart_buttons[n].rect().center()))

    def choose_cart_file(self, n):
        path, _ = QFileDialog.getOpenFileName(self, f"Jingle for button {n}", "", AUDIO_FILTER)
        if path:
            old = self.carts.get(n, {})
            self.carts[n] = {**old, "button": n, "name": old.get("name") or Path(path).stem, "file": os.path.normpath(path)}
            self.save_carts()

    def rename_cart(self, n):
        name, ok = QInputDialog.getText(self, "Rename", f"Name of button {n}:", text=self.carts[n].get("name", ""))
        if ok:
            self.carts[n]["name"] = name.strip()
            self.save_carts()

    def color_cart(self, n):
        color = QColorDialog.getColor(QColor(self.carts[n].get("color") or theme.CART), self, "Button color")
        if color.isValid():
            self.carts[n]["color"] = color.name()
            self.save_carts()

    def cart_volume_of(self, n):
        value, ok = QInputDialog.getInt(self, "Volume", f"Volume of {self.carts[n].get('name') or 'this jingle'} in dB "
                                        "(0 = as the others; -30 to +10):", int(round(self.carts[n].get("volume_db", 0))), -30, 10)
        if ok:
            self.carts[n]["volume_db"] = value
            self.save_carts()

    def cart_dip_of(self, n):
        dip = self.carts[n].get("duck_db")
        items = ["As the others"] + [f"{d} dB" for d in (0, 3, 6, 8, 10, 12, 15, 20, 25, 30, 40)]
        current = 0 if dip is None else max(0, items.index(f"{-int(dip)} dB") if f"{-int(dip)} dB" in items else 0)
        choice, ok = QInputDialog.getItem(self, "Music dip", "How much the music dips while it plays:", items, current, False)
        if ok:
            if choice == items[0]:
                self.carts[n].pop("duck_db", None)
            else:
                self.carts[n]["duck_db"] = -float(choice.split()[0])
            self.save_carts()

    def loop_cart(self, n):
        self.carts[n]["loop"] = not self.carts[n].get("loop")
        self.save_carts()

    def move_cart(self, n, index):
        """Moves button `n` to the first free button of group `index`."""
        target = self.cart_groups[index]["carts"]
        free = next((b for b in range(1, 25) if b not in target), None)
        if free is None:
            QMessageBox.information(self, "Move to group", f"{self.cart_groups[index]['name']} has no free button.")
            return
        target[free] = {**self.carts.pop(n), "button": free}
        self.save_carts()

    def clear_cart(self, n):
        self.carts.pop(n, None)
        self.save_carts()

    def save_carts(self):
        keys = ("button", "name", "file", "color", "volume_db", "duck_db", "loop")
        groups = [{"name": g["name"], "volume_db": g.get("volume_db", 0), "duck_db": g.get("duck_db", -8),
                   **({"program": g["program"]} if g.get("program") is not None else {}),
                   "carts": [{k: c[k] for k in keys if c.get(k) is not None} for c in sorted(g["carts"].values(), key=lambda c: c["button"])]}
                  for g in self.cart_groups]
        volume_db, duck_db = self.cart_levels
        self.api.call("POST", "/carts", {"duck_db": duck_db, "volume_db": volume_db, "groups": groups}, self.carts_saved)

    def carts_saved(self, answer, error):
        if error:
            QMessageBox.warning(self, "Jingle buttons", error)
            self.load_carts()
            return
        self.show_carts(answer, None)

    # --- music scheduling ---

    def show_music_window(self):
        self.music_saved_at = None
        self.load_music()
        if not hasattr(self, "music_watch"):   # "Unsaved changes" and the next step, kept up to date while it is open
            self.music_watch = QTimer(self)
            self.music_watch.timeout.connect(lambda: self.music_window.isVisible() and self.tell_music())
            self.music_watch.start(1000)
        self.music_window.show()
        self.music_window.raise_()
        self.music_window.activateWindow()

    def load_music(self):
        self.api.call("GET", "/music", done=self.show_music)

        def got_moods(answer, error):   # the songs' moods, to pick for a clock (an older engine has none)
            if not error:
                self.clock_moods.used = list((answer or {}).get("moods", []))
        self.api.call("GET", "/moods", done=got_moods)

    def show_music(self, music, error):
        if error or not music:
            if error:
                self.music_info.setText(f"⚠ {error}")
            return
        self.music = music
        self.music_on.setChecked(music.get("enabled", False))
        self.song_gap.setValue(music.get("song_separation_minutes", 180))
        self.same_tempo.setValue(music.get("max_same_tempo", 0))
        self.smooth_tempo.setChecked(bool(music.get("smooth_tempo")))
        self.start_stop.blockSignals(True)
        self.start_stop.setChecked(bool(music.get("start_stop")))
        self.start_stop.blockSignals(False)
        self.same_mood.setValue(music.get("max_same_mood", 0))
        self.artist_gap.setValue(music.get("artist_separation_minutes", 30))
        self.keep_queued.setValue(music.get("keep_queued", 2))
        timing = music.get("timing") or {}
        self.time_events.setChecked(timing.get("to_events", True))
        self.time_hour.setChecked(timing.get("to_hour", False))
        self.timing_overrun.setValue(int(round(timing.get("max_overrun_seconds", 10))))
        self.filler_name = timing.get("filler")
        self.cells = {(d, h): clock_at(music, d, h) for d in range(1, 8) for h in range(24)}
        self.default_name = music.get("default_clock")
        self.music_info.setText(self.music_now_text(music.get("clock_now")))
        self.redraw_music()
        self.music_saved_body = self.music_body()   # what the engine has: edits are told against it
        self.tell_music()

    def redraw_music(self, keep_clock=None):
        music = self.music
        self.category_list.clear()
        for c in music.get("categories", []):
            count = c.get("tracks")
            if c["name"] in self.counting:   # being counted (or the library still reading its folders)
                text = f"{c['name']}   ·  " + ("counting songs…" if count is None else f"{count} songs so far, counting…")
            else:
                text = f"{c['name']}   ·  {count if count is not None else '?'} songs"
            own = [f"{label} {c[key]} min" for key, label in (("song_separation_minutes", "song"), ("artist_separation_minutes", "artist"))
                   if c.get(key) is not None]
            if own:
                text += "  ·  own rule: " + ", ".join(own)
            outside = outside_music(c.get("folders", []), getattr(self, "music_folder_list", []))
            if count == 0 and outside and c["name"] not in self.counting:   # why it is empty: its folder isn't in the library
                text += "   ⚠ not in the music folders"
                tip = ("Its songs aren't in the music library: Edit… it and OK to add its folders to the music folders, "
                       "or add them with Library › Music folders…\n\n" + "\n".join(c.get("folders", [])))
            else:
                text += "   ⚠ empty" if count == 0 else ""
                tip = "\n".join(c.get("folders", []))
            item = QListWidgetItem(text)
            item.setToolTip(tip)
            self.category_list.addItem(item)
        self.update_category_buttons()
        names = [c["name"] for c in music.get("categories", [])]
        chosen_category = self.slot_category.currentText()
        self.slot_category.clear()
        self.slot_category.addItems(names)
        if names:   # (with a placeholder, a filled box chooses nothing by itself)
            self.slot_category.setCurrentIndex(names.index(chosen_category) if chosen_category in names else 0)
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
        self.other_hours = self.default_name if self.default_name in clocks else None
        if self.start_stop.isChecked():
            self.show_start_stop(True)
        filler = getattr(self, "filler_name", None)
        self.timing_filler.clear()
        self.timing_filler.addItems(["(none)"] + names)
        self.timing_filler.setCurrentText(filler if filler in names else "(none)")
        colors = ["#1f3b57", "#3b2f57", "#1f5745", "#57401f", "#571f3a", "#2f5719", "#19505a"] if theme.DARK else \
            ["#cfe3f7", "#e0d7f7", "#cdeee2", "#f4e3c6", "#f5d3e2", "#d9efc8", "#c8eaf0"]
        for (day, hour), name in self.cells.items():
            name = name if name in clocks else None
            item = QTableWidgetItem(name or "")
            when = f"{DAYS[day - 1]} {time_12(f'{hour:02d}:00')}"
            item.setToolTip(f"{when}: {name}" if name else f"{when}: other hours' clock")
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
        categories = bool(self.music.get("categories"))
        if clock:
            self.slot_list.addItems([f"{i + 1}. {s}" for i, s in enumerate(clock["slots"])])
            self.clock_moods.setEnabled(True)
            self.clock_moods.setText(", ".join(clock.get("moods", [])))
        else:   # nothing to set yet: said, not just greyed out
            self.clock_moods.unavailable("Make an hour clock first (New…)")
        self.slot_list.hint = ("Make an hour clock first (New… above)." if clock is None else
                               "Add a category first (Categories › Add…), then add it here." if not categories else
                               "Choose a category below and Add it; add several, in the order they play.")
        self.slot_list.viewport().update()
        for button in self.clock_buttons:
            button.setEnabled(clock is not None)
        self.slot_category.setEnabled(clock is not None and categories)
        self.update_slot_buttons()
        self.update_add_slot()

    def slot_place(self):
        """Where Add puts a category in the current clock: after the selected one, else at the end."""
        clock = self.current_clock()
        row = self.slot_list.currentRow()
        return row + 1 if clock and 0 <= row < len(clock["slots"]) else len(clock["slots"]) if clock else 0

    def slot_repeats(self, name):
        """True when the category would sit next to itself in the current clock (twice in a row adds nothing:
        the clock goes round and round). With another category between, a repeat is allowed: it plays more often."""
        clock = self.current_clock()
        if not clock or not name:
            return False
        slots = [s.lower() for s in clock["slots"]]
        at = self.slot_place()
        return name.lower() in slots[max(at - 1, 0):at + 1]

    TWICE = "Would play twice in a row here (with another category between them, it can come again)"

    def update_add_slot(self):
        """The categories that would play twice in a row where Add puts them are greyed in the list (not an alert
        that grows the window); the box moves to one that can be added, or says another category is needed."""
        if not hasattr(self, "add_slot_button"):
            return
        combo = self.slot_category
        model = combo.model()
        clock = self.current_clock()
        allowed = []
        for i in range(combo.count()):
            ok = not self.slot_repeats(combo.itemText(i))
            item = model.item(i)
            item.setEnabled(ok)
            item.setToolTip("" if ok else self.TWICE)
            item.setData(None if ok else QColor(theme.TEXT_FAINT), Qt.ItemDataRole.ForegroundRole)   # greyed in the list
            if ok:
                allowed.append(i)
        combo.blockSignals(True)
        if combo.currentIndex() not in allowed:
            combo.setCurrentIndex(allowed[0] if allowed else -1)
        combo.blockSignals(False)
        if combo.count() == 0:
            combo.setPlaceholderText("(no categories yet)")
            combo.setToolTip("")
        elif not allowed:
            combo.setPlaceholderText("(another category needed)")
            combo.setToolTip(f"{combo.itemText(0)} would play twice in a row here. Make another category "
                             "(Categories › Add…) to put between them, or select another place in the list.")
        else:
            combo.setToolTip("")
        self.add_slot_button.setEnabled(clock is not None and bool(allowed))
        self.add_slot_button.setToolTip("Adds the chosen category to the clock, after the selected one (or at the end)"
                                        if allowed else combo.toolTip())

    def update_category_buttons(self):
        chosen = 0 <= self.category_list.currentRow() < self.category_list.count()
        for button in self.category_buttons:
            button.setEnabled(chosen)

    def update_slot_buttons(self):
        """Remove, ↑, ↓ act on the selected category of the clock."""
        row = self.slot_list.currentRow()
        count = self.slot_list.count()
        chosen = 0 <= row < count
        for button, can in zip(self.slot_buttons, (chosen, chosen and row > 0, chosen and row < count - 1)):
            button.setEnabled(can)

    def set_clock_moods(self):
        clock = self.current_clock()
        if clock is None:
            return
        moods = []
        for mood in self.clock_moods.text().split(","):
            mood = mood.strip()[:30]
            if mood and mood.lower() not in (m.lower() for m in moods):
                moods.append(mood)
        clock["moods"] = moods[:8]
        if not clock["moods"]:
            clock.pop("moods")
        self.clock_moods.setText(", ".join(moods[:8]))

    def add_category(self):
        dialog = CategoryDialog(parent=self, music_folders=getattr(self, "music_folder_list", []))
        if dialog.exec():
            category = dialog.category()
            self.music.setdefault("categories", []).append(category)
            if getattr(dialog, "add_to_music", []):   # counted once its folders are in the music folders
                self.counting.add(category["name"])
                self.redraw_music()
            else:
                self.count_category(category)   # its songs at once, not "?" until it is saved
            self.add_music_folders(getattr(dialog, "add_to_music", []))

    def add_music_folders(self, folders):
        """Adds folders to the music library (a category's, outside it); the library reads them and the
        categories' song counts follow as it does."""
        if not folders:
            return

        def done(_answer, error):
            self.refresh_category_counts()   # counted now, and again every 2 s while the library reads
            if error:
                QMessageBox.warning(self.music_window, "Music folders", error)
                return
            self.footer.setText("Added to the music folders: the library is reading their songs")
            self.refresh_library()

        def got(current, error):
            # added to the engine's own list as it is now (the window's copy can be out of date: sending it
            # replaced the music folders, and another category's folder was dropped from the library)
            if isinstance(current, dict):
                current = current.get("folders")
            if error or not isinstance(current, list):
                self.refresh_category_counts()
                QMessageBox.warning(self.music_window, "Music folders",
                                    f"The music folders couldn't be read, so nothing was added: {error or 'no answer'}")
                return
            have = list(current)
            new = have + [f for f in folders if outside_music([f], have)]
            self.music_folder_list = new
            if new != have:
                self.api.call("POST", "/library/folders", {"folders": new}, done)
            else:
                self.refresh_category_counts()
        self.api.call("GET", "/library/folders", done=got)

    @property
    def counting(self):
        """The names of the categories whose songs are being counted ("counting songs…" in the list)."""
        if not hasattr(self, "_counting"):
            self._counting = set()
        return self._counting

    @property
    def recounts(self):
        if not hasattr(self, "_recounts"):
            self._recounts = set()
        return self._recounts

    def count_category(self, category, quiet=False):
        """Counts a category's songs in the library now (POST /api/music/count), saved or not: its folders as
        they are in the window."""
        name = category["name"]
        if not quiet:
            self.counting.add(name)
            self.redraw_music()

        def got(answer, error):
            here = any(c is category for c in (self.music or {}).get("categories", []))
            ok = not error and isinstance(answer, dict) and isinstance(answer.get("tracks"), int)
            if ok and here:
                category["tracks"] = answer["tracks"]
            if ok and here and answer.get("scanning"):   # the library still reading: counted again in 2 s
                self.counting.add(name)
                if id(category) not in self.recounts:   # one round of counting per category
                    self.recounts.add(id(category))
                    QTimer.singleShot(2000, lambda: (self.recounts.discard(id(category)),
                                                     self.count_category(category, quiet=True)))
            else:
                self.counting.discard(name)
            self.redraw_music()
        self.api.call("POST", "/music/count", {"folders": category.get("folders", [])}, got)

    def refresh_category_counts(self):
        """The categories' song counts as the library reads (each category's folders as edited here)."""
        for category in self.music.get("categories", []) if self.music else []:
            self.count_category(category, quiet=True)

    def edit_category(self):
        row = self.category_list.currentRow()
        categories = self.music.get("categories", [])
        if not 0 <= row < len(categories):
            return
        old = categories[row]
        dialog = CategoryDialog(old["name"], old.get("folders", []), self, old.get("song_separation_minutes"), old.get("artist_separation_minutes"),
                                music_folders=getattr(self, "music_folder_list", []))
        if dialog.exec():
            new = dialog.name.text().strip()
            for clock in self.music.get("clocks", []):
                clock["slots"] = [new if s == old["name"] else s for s in clock["slots"]]
            category = dialog.category()
            same = category.get("folders") == old.get("folders")
            categories[row] = {**category, "tracks": old.get("tracks") if same else None}
            if getattr(dialog, "add_to_music", []):
                self.counting.add(category["name"])
                self.redraw_music()
            elif same:
                self.redraw_music()
            else:
                self.count_category(categories[row])   # other folders: counted again at once
            self.add_music_folders(getattr(dialog, "add_to_music", []))

    def remove_category(self):
        row = self.category_list.currentRow()
        categories = self.music.get("categories", [])
        if 0 <= row < len(categories):
            name = categories.pop(row)["name"]
            for clock in self.music.get("clocks", []):
                clock["slots"] = [s for s in clock["slots"] if s != name]
            self.redraw_music()

    def clock_names(self, but=None):
        return [c["name"] for c in self.music.get("clocks", []) if c is not but]

    def place_clock(self, name, hours, days, old_cells=()):
        """Puts a clock on the week at these hours and days (taking them from any other); `old_cells` it had
        before and isn't at now go back to the other hours' clock."""
        for cell in old_cells:
            self.cells[cell] = None
        for day in days:
            for hour in hours:
                self.cells[(day, hour)] = name

    def new_clock(self):
        dialog = ClockDialog(self.music_window, taken=self.clock_names())
        if dialog.exec():
            name = dialog.clock_name()
            self.music.setdefault("clocks", []).append({"name": name, "slots": []})
            self.place_clock(name, dialog.hours.values, dialog.days.values)
            self.redraw_music(len(self.music["clocks"]) - 1)

    def rename_clock(self):
        """Its name and (when changed there) its hours and days."""
        clock = self.current_clock()
        if not clock:
            return
        mine = [cell for cell, name in self.cells.items() if name == clock["name"]]
        hours = sorted({hour for _day, hour in mine})
        days = sorted({day for day, _hour in mine})
        dialog = ClockDialog(self.music_window, clock["name"], hours, days, taken=self.clock_names(but=clock))
        if dialog.exec():
            old, clock["name"] = clock["name"], dialog.clock_name()
            self.cells = {k: (clock["name"] if v == old else v) for k, v in self.cells.items()}
            if self.default_name == old:
                self.default_name = clock["name"]
            if dialog.touched:   # hours or days changed: the week follows (else its own pattern stays)
                self.place_clock(clock["name"], dialog.hours.values, dialog.days.values, mine)
            self.redraw_music()

    def delete_clock(self):
        clock = self.current_clock()
        if clock:
            self.music["clocks"].remove(clock)
            self.cells = {k: (None if v == clock["name"] else v) for k, v in self.cells.items()}
            self.redraw_music()

    def add_slot(self):
        clock = self.current_clock()
        name = self.slot_category.currentText()
        if clock and name and not self.slot_repeats(name):
            at = self.slot_place()
            clock["slots"].insert(at, name)
            self.show_slots()
            self.slot_list.setCurrentRow(at)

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

    def music_now_text(self, now):
        if now:
            return f"Now: {now} clock"
        return "Now: no clock (the music stops)" if self.start_stop.isChecked() else "Now: no clock (any song of the library)"

    def show_start_stop(self, on=None):
        """Start and stop by the clocks: Other hours then play nothing (what it was chosen as is kept)."""
        on = self.start_stop.isChecked() if on is None else on
        combo = self.default_clock
        if on:
            if combo.currentIndex() >= 0:
                self.other_hours = combo.currentText() if combo.currentIndex() > 0 else None
            combo.setPlaceholderText("Nothing (the music stops)")
            combo.setCurrentIndex(-1)
            combo.setToolTip("The music starts and stops by the hour clocks: other hours play nothing")
        else:
            if combo.currentIndex() < 0:
                name = getattr(self, "other_hours", None)
                combo.setCurrentIndex(combo.findText(name) if name and combo.findText(name) > 0 else 0)
            combo.setToolTip("For the hours the week leaves empty")
        combo.setEnabled(not on)
        if self.music:
            self.music_info.setText(self.music_now_text(None if on and not self.music.get("clock_now") else self.music.get("clock_now")))
            self.tell_music()

    def set_music_on(self, on):
        """Fill the queue…: saved at once, by itself (what else is being edited stays as it is)."""
        def done(music, error):
            if error:
                QMessageBox.warning(self.music_window, "Music scheduling", error)
                self.music_on.setChecked(not on)
                return
            self.music["enabled"] = on
            if isinstance(music, dict) and "clock_now" in music:
                self.music_info.setText(self.music_now_text(music.get("clock_now")))
            self.footer.setText("Music scheduling on: the queue fills itself" if on else "Music scheduling off")
            self.tell_music(saved=None)
        self.api.call("POST", "/music/enabled", {"value": on}, done)

    def music_body(self):
        """Everything in the window as POST /api/music takes it (None before it is loaded)."""
        if not self.music:
            return None
        if self.start_stop.isChecked():   # Other hours greyed ("Nothing"): what it was chosen as is kept
            default = getattr(self, "other_hours", None)
        else:
            default = None if self.default_clock.currentIndex() <= 0 else self.default_clock.currentText()
        body = {
            "enabled": self.music_on.isChecked(),
            "categories": [{k: c[k] for k in ("name", "folders", "song_separation_minutes", "artist_separation_minutes") if c.get(k) is not None}
                           for c in self.music.get("categories", [])],
            "clocks": self.music.get("clocks", []),
            "grid": grid_rules({k: v for k, v in self.cells.items() if v}, default),
            "default_clock": default,
            "song_separation_minutes": self.song_gap.value(),
            "artist_separation_minutes": self.artist_gap.value(),
            "keep_queued": self.keep_queued.value(),
            "max_same_tempo": self.same_tempo.value(),
            "smooth_tempo": self.smooth_tempo.isChecked(),
            "max_same_mood": self.same_mood.value(),
            "start_stop": self.start_stop.isChecked(),
            "timing": {"to_events": self.time_events.isChecked(), "to_hour": self.time_hour.isChecked(),
                       "filler": None if self.timing_filler.currentIndex() <= 0 else self.timing_filler.currentText(),
                       "max_overrun_seconds": self.timing_overrun.value()},
        }
        return json.loads(json.dumps(body))   # a copy: the snapshot mustn't share lists with the window

    def music_changed(self):
        """Edited since it was loaded or saved (Fill the queue… saves by itself: not counted)."""
        body = self.music_body()
        if body is None or getattr(self, "music_saved_body", None) is None:
            return False
        strip = lambda b: {k: v for k, v in b.items() if k != "enabled"}  # noqa: E731
        return json.dumps(strip(body), sort_keys=True) != json.dumps(strip(self.music_saved_body), sort_keys=True)

    def save_music(self):
        if not self.music:
            return
        self.set_clock_moods()  # typed but not yet left
        body = self.music_body()
        self.default_name = body["default_clock"]
        self.music_save_button.setEnabled(False)
        self.music_status.setText("Saving…")
        self.api.call("POST", "/music", body, self.music_saved)

    def music_saved(self, music, error):
        self.music_save_button.setEnabled(True)
        if error:
            self.music_status.setText(f"<span style='color:{theme.RED}'>⚠ Not saved: {html.escape(error)}</span>")
            QMessageBox.warning(self.music_window, "Music scheduling", f"Not saved: {error}")
            return
        self.show_music(music, None)
        self.footer.setText("Music scheduling saved")
        self.tell_music(saved=datetime.now())

    def music_next_step(self):
        """What is still missing for music scheduling to fill the queue, in a line (None: nothing)."""
        music = self.music or {}
        categories = music.get("categories", [])
        clocks = music.get("clocks", [])
        if not categories:
            return "Next: add a category (Categories › Add…): a name and the folders of its songs."
        empty = [c["name"] for c in categories if c.get("tracks") == 0]
        if empty:
            return (f"⚠ {', '.join(empty[:3])} {'has' if len(empty) == 1 else 'have'} no songs: check {'its' if len(empty) == 1 else 'their'} "
                    "folders (they must be in the music folders).")
        if not clocks:
            return "Next: make an hour clock (Hour clocks › New…) and add categories to it."
        idle = [c["name"] for c in clocks if not c.get("slots")]
        if idle:
            return (f"Next: add categories to {', '.join(idle[:3])} (select {'it' if len(idle) == 1 else 'each'} and Add): "
                    f"{'it plays' if len(idle) == 1 else 'they play'} nothing yet, so {'its' if len(idle) == 1 else 'their'} "
                    "hours play any song.")
        if not any(self.cells.values()) and not self.default_name:
            return "Next: put the clocks on the week (select hours, choose a clock, Set) or choose one for Other hours."
        if not self.music_on.isChecked():
            return "Music scheduling is off. <a href='on'>Turn it on</a> to let the queue fill itself from the clocks."
        now = music.get("clock_now")
        if self.start_stop.isChecked():
            return ("Music scheduling is on: the music starts and stops on its own with the clocks' hours"
                    f"{f' (now {html.escape(now)})' if now else ' (none now: stopped)'}.")
        return f"Music scheduling is on: the queue fills itself{f' (now from {html.escape(now)})' if now else ''}."

    def tell_music(self, saved=None):
        """The line beside Save: saved (when), unsaved changes, and what comes next."""
        if saved is not None:
            self.music_saved_at = saved
        parts = []
        if self.music_changed():
            parts.append(f"<span style='color:{theme.WARN_TEXT}'>Unsaved changes: Save keeps them.</span>")
        elif getattr(self, "music_saved_at", None):
            parts.append(f"<span style='color:{theme.OK_TEXT}'>✓ Saved at {time_12(self.music_saved_at.strftime('%H:%M'))}.</span>")
        step = self.music_next_step()
        if step:
            parts.append(step)
        self.music_status.setText("  ".join(parts))

    def music_status_link(self, link):
        if link == "on":
            self.music_on.setChecked(True)
            self.set_music_on(True)

    def music_may_close(self):
        """Closing with unsaved changes: Save, Discard or Cancel."""
        if not self.music_changed():
            return True
        answer = QMessageBox.question(self.music_window, "Music scheduling", "Save the changes to music scheduling?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                      | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            self.save_music()
        else:
            self.music_saved_body = self.music_body()   # discarded: the window loads the saved ones when opened again
        return True

    def refresh_lists(self):
        if self.library_scanning:
            self.refresh_library()
        self.api.call("GET", "/queue", done=self.show_queue)
        self.api.call("GET", "/events", done=self.show_events)
        self.api.call("GET", "/played?limit=200", done=self.show_played)
        self.read_log()
        self.ads_tick = getattr(self, "ads_tick", 0) + 1
        # every 10 s, every 2 s while the tab is shown
        if self.side_tabs.currentWidget() is self.ads_page or self.ads_tick % 5 == 1:
            self.api.call("GET", "/online/today", done=self.show_ads_today)

    def selected_queue(self):
        """The selected queue items: [(id, title)], top first."""
        table = self.queue_list
        rows = sorted({index.row() for index in table.selectedIndexes()})
        return [(table.item(row, 0).data(Qt.ItemDataRole.UserRole), table.item(row, 3).text()) for row in rows
                if table.item(row, 0) and table.item(row, 0).data(Qt.ItemDataRole.UserRole) is not None and table.item(row, 3)]

    def show_queue(self, queue, error):
        if error or queue is None:
            return
        self.queue_entries = queue
        for entry in queue:
            self.queue_history[entry["id"]] = entry
        while len(self.queue_history) > 300:
            self.queue_history.pop(next(iter(self.queue_history)))
        table = self.queue_list
        selected = {item_id for item_id, _ in self.selected_queue()}
        # the next timed event, as a line where it comes (while playing, the items have times)
        rows = list(queue)
        event = (self.status or {}).get("next_event")
        if event and event.get("at") and any(e.get("starts_at") for e in queue):
            at = event["at"]
            place = next((i for i, e in enumerate(queue) if (e.get("starts_at") or "") >= at), len(queue))
            rows.insert(place, {"marker": event})
        now = (self.status or {}).get("now_playing")
        if now:
            rows.insert(0, {"on_air": now})
        self.queue_rows = rows
        table.clearSpans()
        table.setRowCount(len(rows))
        table.clearSelection()
        for row, entry in enumerate(rows):
            if "marker" in entry:
                marker = entry["marker"]
                text = (f"  {marker['at'][11:19]}   {'HARD' if marker.get('hard') else 'SOFT'}   {marker['name']}   "
                        f"{'(exactly at its time)' if marker.get('hard') else '(after the song)'}")
                item = QTableWidgetItem(text)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                item.setForeground(QColor(studio.EVENT_COLOUR))
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                table.setItem(row, 0, item)
                for column in range(1, 7):
                    table.setItem(row, column, None)
                table.setSpan(row, 0, 1, 7)
                continue
            if "on_air" in entry:
                playing = entry["on_air"]
                remaining = playing.get("remaining")
                cells = ("", "", "ON AIR", playing.get("title") or "", (playing.get("event_name") or self.on_air_source(playing) or ""),
                         ("-" + studio.length_text(remaining)) if remaining is not None else "", Path(playing.get("file", "")).name)
                for column, text in enumerate(cells):
                    item = QTableWidgetItem(text)
                    item.setToolTip(playing.get("file", ""))
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    item.setBackground(QColor(theme.OK_BG))
                    item.setForeground(QColor(theme.OK_TEXT if column in (2, 3) else theme.TEXT_DIM))
                    if column == 0:
                        item.setBackground(QColor(theme.GREEN))
                    if column == 1:
                        item.setIcon(theme.icon("stop", theme.RED))
                        item.setToolTip("Stop playing (the station goes silent)")
                    if column == 5:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    if column in (2, 3):
                        font = item.font()
                        font.setBold(True)
                        item.setFont(font)
                    table.setItem(row, column, item)
                continue
            starts = (entry.get("starts_at") or "")[11:19]
            colour = studio.item_colour(entry)
            cells = ("", "", starts, entry["title"], studio.item_kind(entry), studio.length_text(entry.get("seconds")), Path(entry["file"]).name)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(entry["file"])
                item.setData(Qt.ItemDataRole.UserRole, entry["id"])
                if column == 0:
                    item.setBackground(QColor(colour))
                elif column == 1:
                    item.setIcon(theme.icon("play", theme.CYAN))
                    item.setToolTip(f"Play {entry['title']} now")
                elif column == 4:
                    item.setForeground(QColor(colour))
                elif column in (2, 5, 6):
                    item.setForeground(QColor(theme.TEXT_DIM))
                if column == 5:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(row, column, item)
            if entry["id"] in selected:
                for column in range(7):
                    table.item(row, column).setSelected(True)

    def show_events(self, events, error):
        if error or events is None:
            return
        self.events = events
        table = self.events_table
        today = datetime.now().strftime("%Y-%m-%d")
        # one row per time an event runs at; those at the same time make a block, in the list's order
        rows = []
        for index, event in enumerate(events):
            slots = [(event["time"], event.get("days") or [])] + [(m["time"], m.get("days") or []) for m in event.get("more_times") or []]
            for time, days in slots:
                rows.append((full_time(time), index, event, days))
        # what runs next first (the soonest at the top; a block's events at one moment in the list's order), then
        # what doesn't run any more (finished, expired), then what is turned off; those by time
        now = datetime.now()

        def order(row):
            time, index, event, days = row
            nxt = next_run(time, days, event.get("start_date"), event.get("end_date"), now) if event.get("enabled", True) else None
            group = 0 if nxt else 1 if event.get("enabled", True) else 2
            return group, nxt or datetime.max, time, index

        rows.sort(key=order)
        blocks = {}
        for time, _index, _event, _days in rows:
            blocks[time] = blocks.get(time, 0) + 1
        table.setRowCount(len(rows))
        place = {}
        for row, (time, _index, event, days) in enumerate(rows):
            place[time] = place.get(time, 0) + 1
            when = days_text(days)
            start, end = event.get("start_date"), event.get("end_date")
            expired = bool(end) and end < today
            if start and end:
                when += f" · {date_text(start)} to {date_text(end)}"
            elif start:
                when += f" · from {date_text(start)}"
            elif end:
                when += f" · until {date_text(end)}"
            off = not event.get("enabled", True)
            in_block = f"{place[time]} of {blocks[time]}" if blocks[time] > 1 else ""
            kind, kind_tip = schedule_kind(event)
            cells = [time_12(time), in_block, when,
                     event["name"] + ("  (expired)" if expired else "") + ("  (off)" if off else ""), kind,
                     "Exactly" if event.get("hard", True) else "After the song",
                     ", ".join(self.play_name(f) for f in event.get("files", []))]
            plays_tip = chr(10).join(f"{n}: {self.play_name(f)}" + (f"  ({Path(f).name})" if self.play_name(f) != Path(f).name else "")
                                     for n, f in enumerate(event.get("files", []), 1))
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, event["id"])
                item.setData(Qt.ItemDataRole.UserRole + 1, time)
                item.setToolTip((plays_tip if column == 6 and plays_tip else kind_tip if column == 4 else text) + (f"\nAt {time_12(time)} it plays {place[time]} of {blocks[time]}, after the ones "
                                        "above it (right-click › Move to change)" if blocks[time] > 1 else ""))
                if expired or off:
                    item.setForeground(QColor(theme.TEXT_FAINT))
                elif column == 4:
                    item.setForeground(QColor(theme.TEXT_DIM if kind == "Local" else theme.CYAN))
                if expired:
                    item.setToolTip(f"Expired: its last day was {date_text(end)}; it doesn't run any more")
                elif off:
                    item.setToolTip("Turned off: it doesn't run (right-click › Enable)")
                table.setItem(row, column, item)
            if (event["id"], time) == getattr(self, "moved_event", None):   # the event just moved: selected in its
                table.selectRow(row)                                          # new place, once (then the user's choice)
                self.moved_event = None
        self.schedule_buttons()

    def show_event_alert(self, event, state):
        """A few seconds before a timed event (Options: `event_alert_seconds`, 0 = off): a calm reminder, not a
        warning (nothing is wrong): the countdown at the top turns the accent colour and a quiet line across the
        window says what comes up, when and how. No red, no flashing."""
        alert = int(self.window_settings.get("event_alert_seconds", 10) or 0)
        seconds = event.get("in_seconds") if event else None
        due = bool(alert) and seconds is not None and 0 <= seconds <= alert   # stopped too: a hard event starts by itself
        if due:
            flash = "soon"
            how = "on the dot" if event.get("hard", True) else "after this song"
            at = (event.get("at") or "")[11:19]
            when = f"at {time_12(at)}  ·  " if at else ""
            self.event_alert.setText(
                f"Coming up:  <b>{html.escape(event['name'])}</b>  ·  {when}{how}  ·  in "
                f"<b style='color:{theme.CYAN}'>{clock_text(seconds)}</b>")
        else:
            flash = ""
        self.event_alert.setVisible(due)
        # in the tray: a message once per event
        if due and self.tray is not None and self.tray.isVisible() and not self.isVisible() \
                and self.alerted != (event.get("id"), event.get("at")):
            self.alerted = (event.get("id"), event.get("at"))
            self.tray.showMessage("RadiQ Player", f"Coming up: {event['name']} in {clock_text(seconds)}",
                                  QSystemTrayIcon.MessageIcon.Information, 8000)
        for label in (self.next_event, self.event_alert):
            if label.property("alert") != flash:
                label.setProperty("alert", flash)
                label.style().unpolish(label)
                label.style().polish(label)

    def show_played(self, played, error):
        """The play log (GET /api/played), newest first: the Log tab's "Played"."""
        if error or played is None:
            return
        if played != self.played:
            self.played = played
            if self.log_filter.currentData() == "played":
                self.redraw_log()

    # --- actions ---

    def play(self):
        self.api.call("POST", "/play", {}, self.after)

    def pause(self):
        self.api.call("POST", "/pause", {}, self.after)

    def stop(self):
        if self.confirmed("confirm_stop", "Stop", "Stop playing? The station goes silent."):
            self.api.call("POST", "/stop", {}, self.after)

    def next(self):
        self.api.call("POST", "/next", {}, self.after)

    def add_files(self, next_up):
        files, _ = QFileDialog.getOpenFileNames(self, "Add to the queue", "", AUDIO_FILTER)
        if files:
            self.api.call("POST", "/queue", {"files": [os.path.normpath(f) for f in files], "next": next_up}, self.after)

    def queue_cell_clicked(self, row, column):
        """▶ plays that song now; ■ (the song on air) stops."""
        if column != 1 or row >= len(getattr(self, "queue_rows", [])):
            return
        entry = self.queue_rows[row]
        if "on_air" in entry:
            self.stop()
        elif "id" in entry:
            self.api.call("POST", f"/queue/{entry['id']}/play", {}, self.after)
            self.footer.setText(f"Playing now: {entry.get('title', '')}")

    def queue_double_clicked(self, row, column):
        """Double-click a waiting song: it plays now (as ▶ does)."""
        if column == 1 or row >= len(getattr(self, "queue_rows", [])):
            return   # the ▶ column already played it on the first click
        entry = self.queue_rows[row]
        if "id" in entry and "on_air" not in entry and "marker" not in entry:
            self.api.call("POST", f"/queue/{entry['id']}/play", {}, self.after)
            self.footer.setText(f"Playing now: {entry.get('title', '')}")

    def queue_dropped(self, paths, row):
        """Files or folders dropped on the queue: they go where they were dropped (before the row there)."""
        rows = getattr(self, "queue_rows", [])
        before = [r for r in rows[:row] if "id" in r and "marker" not in r and "on_air" not in r]
        body = {"files": paths}
        if before:
            body["after"] = before[-1]["id"]
        elif any("id" in r for r in rows[row:]):
            body["next"] = True   # before the first waiting song: it plays next
        self.api.call("POST", "/queue", body, self.after)
        self.footer.setText(f"{len(paths)} item(s) added to the queue")

    def build_files(self):
        self.file_browser = browser.FileBrowser(self.window_settings.get("browser_folder") or "")
        self.file_browser.add.connect(self.add_paths)
        self.file_browser.folder_changed.connect(
            lambda folder: self.save_window_settings({**self.window_settings, "browser_folder": folder}))
        return self.file_browser

    def add_paths(self, paths, next_up):
        self.api.call("POST", "/queue", {"files": paths, "next": next_up}, self.after)
        self.footer.setText(f"{len(paths)} added {'to play next' if next_up else 'to the queue'}")

    def build_ads_today(self):
        """Today's ads from RadiQ Online: each one that aired (played, or a mention read), the ones a break went by
        without, and whether RadiQ Online has the proof of play yet (GET /api/online/today)."""
        page = QWidget()
        self.ads_page = page
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 8)
        self.ads_summary = QLabel("")
        self.ads_summary.setWordWrap(True)
        self.ads_summary.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.ads_summary)
        self.ads_table = QTableWidget(0, 5)
        self.ads_table.setHorizontalHeaderLabels(["Time", "Ad", "Break", "Status", "RadiQ Online"])
        header = self.ads_table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for column, width in ((0, 70), (2, 60), (3, 80), (4, 110)):
            self.ads_table.setColumnWidth(column, width)
        self.ads_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ads_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.ads_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.ads_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.ads_table.customContextMenuRequested.connect(self.ads_menu)
        self.ads_table.itemSelectionChanged.connect(self.update_missed_buttons)
        self.ads_table.setShowGrid(False)
        self.ads_table.setWordWrap(False)
        self.ads_table.verticalHeader().hide()
        self.ads_table.verticalHeader().setDefaultSectionSize(26)
        self.ads_table.setAlternatingRowColors(True)
        layout.addWidget(self.ads_table, 1)
        # missed ads aired late (by hand): reported to RadiQ Online as played, at the time they air
        self.missed_bar = QWidget()
        bar = QHBoxLayout(self.missed_bar)
        bar.setContentsMargins(0, 4, 0, 0)
        self.missed_note = QLabel("")
        self.missed_note.setObjectName("muted")
        bar.addWidget(self.missed_note, 1)
        self.missed_next = make_button("Play next", lambda: self.play_missed(False))
        self.missed_next.setToolTip("Play the chosen missed ads after what is on air now; each is reported to RadiQ Online "
                                    "as played when it airs (its break's time and the real time)")
        self.missed_now = make_button("Play now", lambda: self.play_missed(True))
        self.missed_now.setToolTip("Play the chosen missed ads now: what is playing fades out, as for a break")
        bar.addWidget(self.missed_next)
        bar.addWidget(self.missed_now)
        layout.addWidget(self.missed_bar)
        self.ads_empty = QLabel("")
        self.ads_empty.setWordWrap(True)
        self.ads_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ads_empty.setStyleSheet(f"color: {theme.TEXT_DIM}; padding: 20px;")
        layout.addWidget(self.ads_empty)
        self.ads_shown = None
        self.update_missed_buttons()
        return page

    def chosen_missed(self):
        """The missed ads chosen in Ads today (rows), in the list's order (oldest break first)."""
        rows = sorted({i.row() for i in self.ads_table.selectedItems()}, reverse=True)
        plays = [self.ads_table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows if self.ads_table.item(r, 0)]
        return [p for p in plays if isinstance(p, dict) and p.get("status") == "missed" and p.get("key")]

    def update_missed_buttons(self):
        chosen = self.chosen_missed() if hasattr(self, "ads_table") else []
        for button in (self.missed_next, self.missed_now):
            button.setEnabled(bool(chosen))
        missed = (self.ads_counts or {}).get("missed", 0) if hasattr(self, "ads_counts") else 0
        said, when = getattr(self, "missed_said", ("", 0.0))   # what the last Play next/now did, for a while
        recent = bool(said) and time.monotonic() - when < 15
        self.missed_note.setText(said if recent else f"{len(chosen)} missed chosen" if chosen else
                                 "Choose missed ads (Ctrl or Shift for several) to play them late" if missed else "")
        self.missed_bar.setVisible(bool(missed) or bool(chosen) or recent)

    def ads_menu(self, pos):
        row = self.ads_table.rowAt(pos.y())
        if row >= 0 and row not in {i.row() for i in self.ads_table.selectedItems()}:
            self.ads_table.selectRow(row)
        chosen = self.chosen_missed()
        menu = QMenu(self)
        n = len(chosen)
        what = f"{n} missed ad{'s' if n != 1 else ''}" if n else "missed ads"
        menu.addAction(f"Play next ({what})", lambda: self.play_missed(False)).setEnabled(bool(chosen))
        menu.addAction(f"Play now ({what})", lambda: self.play_missed(True)).setEnabled(bool(chosen))
        menu.addSeparator()
        menu.addAction("Choose all missed", self.choose_all_missed)
        played = self.ads_table.item(row, 0).data(Qt.ItemDataRole.UserRole) if row >= 0 and self.ads_table.item(row, 0) else None
        listen = menu.addAction("Listen to its break (the recording)", lambda: self.listen_to_break(played))
        listen.setEnabled(isinstance(played, dict) and played.get("status") == "played")
        menu.exec(self.ads_table.viewport().mapToGlobal(pos))

    def listen_to_break(self, play):
        """The break recording an ad played in (Ads today): the recording of that day whose items hold it."""
        at = (play or {}).get("at") or ""

        def found(answer, error):
            if error or not isinstance(answer, dict):
                return
            title, when = play.get("title") or "", at[:19]
            take = next((t for t in answer.get("recordings") or []
                         if any((i.get("start_time") or "")[:19] == when or (i.get("title") == title and abs(
                             self.seconds_between(i.get("start_time"), at)) < 2) for i in t.get("items") or [])), None)
            if take:
                RecordingsDialog(self, at[:10], select=take["file"]).exec()
            else:
                QMessageBox.information(self, "Break recordings", f"No recording of the break {title} played in. "
                                        "Recording may have been off then (Options › Schedule › Break recordings).")

        self.api.call("GET", f"/recordings?date={at[:10]}", done=found)

    @staticmethod
    def seconds_between(a, b):
        try:
            return (datetime.fromisoformat((a or "")[:23]) - datetime.fromisoformat((b or "")[:23])).total_seconds()
        except ValueError:
            return 1e9

    def show_recordings(self):
        RecordingsDialog(self).exec()

    def show_program_recordings(self):
        program_recordings.ProgramRecordingsDialog(self).exec()

    def choose_all_missed(self):
        self.ads_table.clearSelection()
        mode = self.ads_table.selectionMode()
        self.ads_table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for row in range(self.ads_table.rowCount()):
            play = self.ads_table.item(row, 0).data(Qt.ItemDataRole.UserRole) if self.ads_table.item(row, 0) else None
            if isinstance(play, dict) and play.get("status") == "missed":
                self.ads_table.selectRow(row)
        self.ads_table.setSelectionMode(mode)

    def play_missed(self, now):
        """The chosen missed ads aired late (POST /api/online/missed/play): next, or now (what plays fades out). A mention
        opens its script again (reported at Done reading)."""
        chosen = list(reversed(self.chosen_missed()))   # the oldest break first
        if not chosen:
            return
        mentions = [p for p in chosen if (p.get("category") or "") == "mention"]
        if mentions and not self.window_settings.get("show_scripts"):
            QMessageBox.information(self, "Play missed ads", "A mention's script shows only with Options › Schedule › Scripts › "
                                    "Show scripts to read on air ticked: turn it on first, then play the mention again.")
            chosen = [p for p in chosen if p not in mentions]
            if not chosen:
                return
        n = len(chosen)
        if now and QMessageBox.question(self, "Play missed ads now",
                                        f"Play {n} missed ad{'s' if n != 1 else ''} now? What is playing fades out.") \
                != QMessageBox.StandardButton.Yes:
            return

        def done(answer, error):
            if error:
                self.missed_said = (f"⚠ {error}", time.monotonic())
                self.missed_note.setText(self.missed_said[0])
                return
            parts = []
            if answer.get("queued"):
                parts.append(f"{answer['queued']} to play {'now' if now else 'next'}")
            if answer.get("shown"):
                parts.append(f"{answer['shown']} mention(s) shown")
            if answer.get("passed"):
                parts.append(f"{answer['passed']} passed over (already played or queued)")
            self.missed_said = (("; ".join(parts) or "Nothing to play") + ". Each is reported to RadiQ Online when it airs.",
                                time.monotonic())
            self.missed_note.setText(self.missed_said[0])
            QTimer.singleShot(15500, self.update_missed_buttons)
            self.ads_shown = None
            self.refresh_lists()

        plays = [{"key": p["key"], "ad_id": p.get("ad_id"), "detail": p.get("detail")} for p in chosen]
        self.api.call("POST", "/online/missed/play", {"plays": plays, "now": now}, done)

    def show_ads_tab(self, linked):
        """Ads today lists only RadiQ Online's ads: inactive until it is linked (a click says why)."""
        bar = self.side_tabs.tabBar()
        was_shown = self.side_tabs.currentIndex() == self.ads_tab_index
        bar.setTabEnabled(self.ads_tab_index, linked)
        bar.setTabToolTip(self.ads_tab_index, "Today's RadiQ Online ads: what played, what was missed, the proof of play"
                          if linked else "Only when RadiQ Online is linked to this player (click for more)")
        if not linked and was_shown:   # Qt moved on to its neighbour: Files instead
            self.side_tabs.setCurrentIndex(0)

    def eventFilter(self, obj, event):
        if obj is getattr(getattr(self, "events_table", None), "viewport", lambda: None)() and event.type() == QEvent.Type.Resize:
            self.schedule_empty.setGeometry(obj.rect())   # the empty Schedule's words fill the list
        # a disabled tab takes no clicks: the tab bar's own press on Ads today says why it is inactive
        if (obj is self.side_tabs.tabBar() and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and obj.tabAt(event.position().toPoint()) == self.ads_tab_index
                and not obj.isTabEnabled(self.ads_tab_index)):
            QTimer.singleShot(0, self.ads_tab_clicked)
            return True
        return super().eventFilter(obj, event)

    def ads_tab_clicked(self):
        """A click on the inactive Ads today tab: what it is for and how to link RadiQ Online."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("Ads today")
        box.setText("Ads today shows the ads RadiQ Online schedules for this station: each one played or mention "
                    "read, the ones a break went without, and whether RadiQ Online has received the proof of play.")
        box.setInformativeText("It opens once this player is linked to RadiQ Online directly "
                               "(Settings › Options › RadiQ Online). Breaks sent through RadiQ Bridge are "
                               "listed in RadiQ Bridge itself, and every play is in the Log tab (Show › Played).")
        link = box.addButton("Link RadiQ Online…", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is link:
            self.show_options("RadiQ Online")

    def show_break_checks(self, checks):
        """The check before each break: the first break that can't play everything, what and why (✕ hides it until the
        problems change)."""
        checks = [c for c in checks or [] if c.get("problems")]
        key = json.dumps([[c.get("event_id"), c.get("at"), [(p.get("title"), p.get("reason")) for p in c["problems"]]] for c in checks])
        show = bool(checks) and key != getattr(self, "break_hidden", None)
        if show:
            first = checks[0]
            minutes = max(0, int(round((first.get("in_seconds") or 0) / 60)))
            when = f"in {minutes} min" if minutes else "now"
            problems = first["problems"]
            n = len(problems)
            items = "; ".join(f"<b>{html.escape(p.get('title') or '')}</b>: {html.escape(p.get('reason') or '')}" for p in problems[:3])
            more = f"; and {n - 3} more" if n > 3 else ""
            others = f"  (and {len(checks) - 1} more break{'s' if len(checks) > 2 else ''} after it)" if len(checks) > 1 else ""
            name, at = first.get("name") or "", (first.get("at") or "")[11:16]
            when = when if at in name else f"at {at}, {when}"   # "Ad break 12:00 (in 8 min)", "Morning news (at 07:00, in 8 min)"
            self.break_text.setText(f"<b style='color:{theme.RED}'>⚠ {html.escape(name)} ({when}): {n} item{'s' if n != 1 else ''} "
                                    f"can't play</b> — {items}{more}{others}")
            self.break_sync.setVisible(any(c.get("online") for c in checks))
        self.break_banner.setVisible(show)
        self.break_key = key

    def hide_break_banner(self):
        self.break_hidden = getattr(self, "break_key", None)
        self.break_banner.hide()

    def missed_breaks(self, answer):
        """Today's missed ads (not queued to air late): their count and their breaks' times, in order."""
        missed = [p for p in (answer or {}).get("plays") or [] if p.get("status") == "missed"]
        return len(missed), sorted({(p.get("break_time") or "")[:5] for p in missed if p.get("break_time")})

    def show_missed_banner(self, answer):
        """The line across the window about missed ads: only with RadiQ Online linked directly, and until hidden (✕) for
        as many as now (more missed brings it back)."""
        count, breaks = self.missed_breaks(answer)
        linked = getattr(self, "online_linked", False)
        hidden_at = getattr(self, "missed_hidden", 0)
        if count < hidden_at:
            self.missed_hidden = count   # fewer now (some aired late): a new one shows it again
        wanted = bool(self.window_settings.get("missed_line"))   # Options › RadiQ Online › Missed ads (off by default)
        show = wanted and linked and count > 0 and count > getattr(self, "missed_hidden", 0)
        if show:
            if len(breaks) > 3:
                where = f"{len(breaks)} breaks, from {breaks[0]} to {breaks[-1]}"
            else:
                where = ("the " + ", ".join(breaks[:-1]) + " and " + breaks[-1] if len(breaks) > 1 else "the " + breaks[0]) \
                    + (" breaks" if len(breaks) > 1 else " break")
            self.missed_text.setText(f"<b style='color:{theme.RED}'>⚠ {count} ad{'s' if count != 1 else ''} missed today</b>"
                                     f": {where}. They can still air late, and RadiQ Online is told when they do.")
        self.missed_banner.setVisible(show)
        self.missed_count = count

    def hide_missed_banner(self):
        self.missed_hidden = getattr(self, "missed_count", 0)
        self.missed_banner.hide()

    def show_missed_ads(self):
        self.show_ads_today_tab()
        QTimer.singleShot(0, self.choose_all_missed)

    def play_all_missed(self):
        """Every missed ad, after what is on air (asks first: they are several)."""
        self.show_ads_today_tab()
        self.choose_all_missed()
        n = len(self.chosen_missed())
        if n and QMessageBox.question(self, "Play the missed ads", f"Play the {n} missed ad{'s' if n != 1 else ''} after "
                                      "what is on air now? Each is reported to RadiQ Online as it airs.") \
                == QMessageBox.StandardButton.Yes:
            self.play_missed(False)

    def show_ads_today(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        self.show_missed_banner(answer)
        linked = getattr(self, "online_linked", False)
        plays = answer.get("plays") or []
        key = json.dumps([plays, answer.get("counts"), linked], sort_keys=True)
        if key == self.ads_shown:
            return
        self.ads_shown = key
        c = answer.get("counts") or {}
        self.ads_counts = c
        parts = [f"<b>{c.get('played', 0)}</b> played"]
        if c.get("aired"):
            parts.append(f"<b>{c['aired']}</b> mentions read")
        if c.get("missed"):
            parts.append(f"<b style='color:{theme.RED}'>{c['missed']}</b> missed")
        if c.get("queued"):
            parts.append(f"<b style='color:{theme.CYAN}'>{c['queued']}</b> to play late")
        if c.get("waiting"):
            parts.append(f"<b style='color:{theme.AMBER}'>{c['waiting']}</b> waiting to be sent")
        if c.get("refused"):
            parts.append(f"<b style='color:{theme.RED}'>{c['refused']}</b> refused by RadiQ Online")
        self.ads_summary.setText("Today: " + " · ".join(parts))
        self.ads_summary.setVisible(bool(plays))
        self.ads_table.setVisible(bool(plays))
        self.ads_empty.setVisible(not plays)
        self.ads_empty.setText("No ads have aired today yet." if linked else
                               "Today's ads show here once RadiQ Online is linked (Settings › Options › RadiQ Online).")
        status_text = {"played": ("Played", theme.GREEN), "aired": ("Read", theme.GREEN), "missed": ("Missed", theme.RED),
                       "queued": ("To play late", theme.CYAN)}
        chosen = {(p.get("key"), p.get("ad_id"), p.get("detail")) for p in self.chosen_missed()}
        self.ads_table.blockSignals(True)
        self.ads_table.clearSelection()
        self.ads_table.setRowCount(len(plays))
        for row, play in enumerate(plays):
            at = (play.get("at") or "")[11:19]
            title = play.get("title") or ""
            if play.get("category"):
                title += f"  ({play['category']})"
            if play.get("client"):
                title += f"  · {play['client']}"
            status, colour = status_text.get(play.get("status"), (play.get("status") or "", None))
            if play.get("status") in ("played", "aired") and late_play(play):
                status += " late"
            if play.get("status") in ("missed", "queued"):
                online, online_colour = "", None
            elif play.get("error"):
                online, online_colour = "Refused", theme.RED
            elif play.get("sent"):
                online, online_colour = "✓ Sent", theme.GREEN
            else:
                online, online_colour = "Waiting", theme.AMBER
            cells = [(at, None), (title, None), ((play.get("break_time") or "")[:5], None), (status, colour), (online, online_colour)]
            for column, (text, cell_colour) in enumerate(cells):
                item = QTableWidgetItem(text)
                if cell_colour:
                    item.setForeground(QColor(cell_colour))
                if column == 1 and play.get("program"):
                    item.setToolTip(f"In {play['program']}")
                if column == 4 and play.get("error"):
                    item.setToolTip(play["error"])
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, play)
                if column == 3 and play.get("status") == "missed":
                    item.setToolTip("Choose it and Play next or Play now (right-click too) to air it late")
                self.ads_table.setItem(row, column, item)
            if (play.get("key"), play.get("ad_id"), play.get("detail")) in chosen and play.get("status") == "missed":
                self.ads_table.selectionModel().select(self.ads_table.model().index(row, 0),
                                                       QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.ads_table.blockSignals(False)
        self.update_missed_buttons()

    def build_log(self):
        """What happened, as it happens: the engine (and window) starting, each song on air, the mic, events,
        errors; newest first. From the engine's log (GET /api/log)."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 8)
        top = QHBoxLayout()
        self.log_filter = QComboBox()
        for text, key in (("Everything", "all"), ("On air", "air"), ("Played", "played"), ("Problems", "problems"),
                          ("Start and stop", "start")):
            self.log_filter.addItem(text, key)
        self.log_filter.currentIndexChanged.connect(lambda _: self.redraw_log())
        top.addWidget(QLabel("Show"))
        top.addWidget(self.log_filter)
        self.log_search = QLineEdit()
        self.log_search.setPlaceholderText("Find in the log…")
        self.log_search.setClearButtonEnabled(True)
        self.log_search.textChanged.connect(lambda _: self.redraw_log())
        top.addWidget(self.log_search, 1)
        open_file = make_button("Open the log file", self.open_engine_log)
        top.addWidget(open_file)
        layout.addLayout(top)
        self.log_table = QTableWidget(0, 2)
        self.log_table.setHorizontalHeaderLabels(["Time", "What happened"])
        header = self.log_table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.log_table.setColumnWidth(0, 150)
        self.log_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.log_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.log_table.setShowGrid(False)
        self.log_table.setWordWrap(False)
        self.log_table.verticalHeader().hide()
        self.log_table.verticalHeader().setDefaultSectionSize(26)
        self.log_table.setAlternatingRowColors(True)
        layout.addWidget(self.log_table)
        self.log_lines = []      # (time, text), oldest first
        self.played = []         # the play log, newest first
        self.log_end = None
        self.log_reading = False
        self.window_logged = False
        return page

    @staticmethod
    def log_kind(text):
        lower = text.lower()
        if any(w in lower for w in ("error", "failed", "skipped", "silence:", "silent", "lost", "can't", "cannot", "not found",
                                    "dead air", "down", "crash", "refused", "⚠")) and "sound back" not in lower:
            return "problems"
        if lower.startswith(("on air", "event", "played now", "voice track", "jingle")) or " on air" in lower:
            return "air"
        if any(w in lower for w in ("started", "watchdog", "engine ", "window:", "api on", "quit", "stopping", "restart")):
            return "start"
        return "other"

    def read_log(self):
        if self.log_reading:
            return
        self.log_reading = True
        after = "" if self.log_end is None else f"&after={self.log_end}"

        def got(answer, error):
            self.log_reading = False
            if error or not isinstance(answer, dict):
                return
            lines = [(line.get("time") or "", line.get("text") or "") for line in answer.get("lines") or []]
            if answer.get("end", 0) < (self.log_end or 0):
                self.log_lines = []   # the log was made new
            self.log_end = answer.get("end", self.log_end)
            if lines:
                self.log_lines = (self.log_lines + lines)[-3000:]
                self.redraw_log()
        self.api.call("GET", f"/log?limit=500{after}", None, got)

    def redraw_log(self):
        key = self.log_filter.currentData()
        words = self.log_search.text().lower().split()
        if key == "played":
            self.redraw_played(words)
            return
        self.log_table.setColumnCount(2)
        self.log_table.setHorizontalHeaderLabels(["Time", "What happened"])
        shown = [(t, x) for t, x in reversed(self.log_lines)
                 if (key == "all" or self.log_kind(x) == key) and all(w in x.lower() for w in words)][:1500]
        table = self.log_table
        table.setRowCount(len(shown))
        colours = {"problems": theme.RED, "air": theme.TEXT_STRONG, "start": theme.CYAN, "other": theme.TEXT_SOFT}
        for row, (time_text, text) in enumerate(shown):
            when = QTableWidgetItem(time_text[:19])
            when.setForeground(QColor(theme.TEXT_DIM))
            when.setToolTip(time_text)
            what = QTableWidgetItem(text)
            what.setToolTip(text)
            what.setForeground(QColor(colours[self.log_kind(text)]))
            table.setItem(row, 0, when)
            table.setItem(row, 1, what)

    def redraw_played(self, words):
        """The play log: when each item started, its title and the event it played in."""
        table = self.log_table
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(["Started", "Title", "Scheduled as"])
        header = table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(2, 130)
        shown = [p for p in self.played
                 if all(w in f"{p.get('title', '')} {p.get('event_name') or ''} {p.get('file', '')}".lower() for w in words)]
        table.setRowCount(len(shown))
        for row, play in enumerate(shown):
            started = (play.get("start_time") or "").replace("T", " ")
            when = QTableWidgetItem(started[:19])
            when.setForeground(QColor(theme.TEXT_DIM))
            when.setToolTip(started)
            table.setItem(row, 0, when)
            title = QTableWidgetItem(play.get("title") or "")
            title.setForeground(QColor(theme.TEXT_STRONG))
            title.setToolTip(play.get("file") or "")
            table.setItem(row, 1, title)
            event = QTableWidgetItem(play.get("event_name") or "")
            event.setForeground(QColor(studio.EVENT_COLOUR))
            table.setItem(row, 2, event)

    def confirmed(self, setting, title, question):
        """Yes at once, unless Options › General › Ask first has this one on: then the user's answer."""
        if not self.window_settings.get(setting):
            return True
        return QMessageBox.question(self, title, question) == QMessageBox.StandardButton.Yes

    def remove_queued(self):
        for item_id, _ in self.selected_queue():
            self.api.call("DELETE", f"/queue/{item_id}", None, self.after)

    def clear_queue(self):
        if self.confirmed("confirm_clear_queue", "Clear the queue", "Remove everything waiting in the queue?"):
            self.api.call("POST", "/queue/clear", {}, self.after)

    def selected_event(self):
        items = self.events_table.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None

    def new_event(self):
        dialog = EventDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            event = dialog.event_data()
            if not event["files"]:
                QMessageBox.warning(self, "Add to the schedule", "Choose at least one file to play.")
                return
            self.api.call("POST", "/events", event, self.after)

    def event_by_id(self, event_id):
        return next((e for e in getattr(self, "events", None) or [] if e.get("id") == event_id), None)

    def selected_block(self):
        """The selected row's time and the ids of the events at that time, in the list's order."""
        items = self.events_table.selectedItems()
        if not items:
            return None, []
        time = items[0].data(Qt.ItemDataRole.UserRole + 1)
        return time, self.block_at(time)

    def block_at(self, time):
        """The ids of the events at this time ("19:30:00"), in the list's order."""
        return [e["id"] for e in getattr(self, "events", None) or []
                if time in [full_time(e["time"])] + [full_time(m["time"]) for m in e.get("more_times") or []]]

    def events_menu(self, pos):
        row = self.events_table.rowAt(pos.y())
        if row < 0:
            return
        self.events_table.selectRow(row)
        event = self.event_by_id(self.selected_event())
        if event is None:
            return
        on = event.get("enabled", True)
        _time, block = self.selected_block()
        where = block.index(event["id"]) if event["id"] in block else 0
        menu = QMenu(self)
        menu.addAction(theme.icon("edit"), "Edit…", self.edit_event)
        menu.addAction("Enable", lambda: self.enable_event(event["id"], True)).setEnabled(not on)
        menu.addAction("Disable", lambda: self.enable_event(event["id"], False)).setEnabled(on)
        menu.addSeparator()
        move = menu.addMenu("Move (among the items at this time)")
        move.setEnabled(len(block) > 1)
        for text, to, can in (("First", "first", where > 0), ("Up", "up", where > 0),
                              ("Down", "down", where < len(block) - 1), ("Last", "last", where < len(block) - 1)):
            # the event and time right-clicked, not the selection when chosen: a redraw of the list meanwhile
            # could change it
            move.addAction(text, lambda to=to, i=event["id"], t=_time: self.move_event(to, i, t)).setEnabled(can)
        menu.addAction(theme.icon("play"), "Run now", self.run_event)
        menu.addSeparator()
        menu.addAction(theme.icon("trash"), "Delete", self.delete_event)
        menu.exec(self.events_table.viewport().mapToGlobal(pos))

    def enable_event(self, event_id, on):
        """Turns an event on or off (off: it stays listed, greyed, and doesn't run)."""
        event = self.event_by_id(event_id)
        if event is None:
            return
        keep = ("name", "time", "days", "more_times", "start_date", "end_date", "files", "hard", "category", "source")
        body = {k: event[k] for k in keep if event.get(k) is not None}
        body["enabled"] = on
        self.api.call("PUT", f"/events/{event_id}", body, self.after)

    def move_event(self, to, event_id=None, _time=None):
        """Moves an event (the selected one if not given) first, up, down or last among the events at the same
        time: they play in that order. The whole list's order is sent (the others keep their places)."""
        if event_id is None:
            event_id = self.selected_event()
            _time, block = self.selected_block()
        else:
            block = self.block_at(_time)
        if event_id not in block or len(block) < 2:
            return
        new = [i for i in block if i != event_id]
        where = block.index(event_id)
        at = {"first": 0, "up": max(where - 1, 0), "down": min(where + 1, len(new)), "last": len(new)}[to]
        new.insert(at, event_id)
        order = [e["id"] for e in self.events]
        spots = [n for n, i in enumerate(order) if i in block]
        for spot, i in zip(spots, new):
            order[spot] = i
        self.api.call("POST", "/events/order", {"ids": order}, lambda payload, error: self.event_moved(event_id, _time, payload, error))

    def event_moved(self, event_id, time, payload, error):
        """The order is saved: the list (asked for now, after it) selects the event in its new place once. Not
        before the answer (the list could still be the old one) and never again after (it jumped there at every
        refresh when the engine couldn't move it)."""
        self.moved_event = None if error else (event_id, time)
        self.after(payload, error)

    def edit_event(self):
        """Changes the event chosen in the list (its time, days, dates, files...); it keeps its place in RadiQ."""
        event_id = self.selected_event()
        event = next((e for e in getattr(self, "events", None) or [] if e.get("id") == event_id), None)
        if event is None:
            return
        dialog = EventDialog(self, event)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            changed = dialog.event_data()
            if not changed["files"]:
                QMessageBox.warning(self, "Edit a schedule item", "Choose at least one file to play.")
                return
            changed["enabled"] = event.get("enabled", True)
            self.api.call("PUT", f"/events/{event_id}", changed, self.after)

    def run_event(self):
        event_id = self.selected_event()
        if event_id is not None:
            self.api.call("POST", f"/events/{event_id}/run", {}, self.after)

    def delete_event(self):
        event_id = self.selected_event()
        if event_id is not None and self.confirmed("confirm_delete_event", "Delete from the schedule", "Delete this item from the schedule?"):
            self.api.call("DELETE", f"/events/{event_id}", None, self.after)


def main():
    args = sys.argv[1:]
    config = engine_config()
    configured = configured_api(config)
    api = args[args.index("--api") + 1] if "--api" in args else os.environ.get("RADIQ_PLAYER_API", configured)
    key = os.environ.get("RADIQ_PLAYER_KEY") or config.get("password") or None
    window_settings = options.load_window_settings(window_settings_path())
    theme.use(window_settings["theme"])
    theme.set_app_id()
    app = QApplication(sys.argv)
    app.setApplicationName("RadiQ Player")
    app.setApplicationVersion(APP_VERSION)
    app.setWindowIcon(theme.app_icon())
    app.setStyleSheet(theme.stylesheet())
    titles = theme.DarkTitleBars(app)
    app.installEventFilter(titles)
    name = instance_name()
    if tell_running_window(name, "show"):   # already open (maybe in the tray): brought to the front
        sys.exit(0)
    app.setQuitOnLastWindowClosed(False)   # the window may be in the tray; it ends the program when really closed
    try:
        follow_logon_entry()
    except Exception:   # never in the way of opening the window
        pass
    splash = None
    if "--no-splash" not in args and window_settings["show_splash"]:
        splash = Splash(APP_VERSION)
        splash.show()
        splash.say("Connecting to the engine…")
    window = StudioWindow(api, key, window_settings)
    window.quit_app_on_close = True
    window.listen_for_others(name)
    if "--restarted" in args:
        window.footer.setText("The window was opened again after it closed unexpectedly (a crash or a freeze). "
                              "The music wasn't affected.")
    if splash:
        window.splash = splash
        QTimer.singleShot(10000, window.splash_done)  # the engine didn't answer: show the window anyway
    else:
        window.show()
    code = app.exec()
    code = window.exit_code if window.exit_code is not None else code
    # ended here, not by Python's clean-up: tearing down Qt's objects then crashed (an access violation), which
    # the watchdog took for a crash; everything is saved by now
    sys.stdout and sys.stdout.flush()
    sys.stderr and sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
