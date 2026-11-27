"""Settings > Options: RadiQ Player's settings in one window, laid out like RadiQ's (a sidebar of pages in
sections, the page's title and description, and Save / Apply / Cancel for every page).

The window's own settings (theme, splash, asking before closing) are kept in window.json in the engine's
data folder; the engine's (output, delay, playing on after a restart, trimming, loudness) go through
GET/POST /api/settings; RadiQ Bridge (port, password, other PCs, RadiQ's last contact) through
GET/POST /api/connection; RadiQ Online (the direct link: address, account id, key, sync) through GET/POST
/api/online. "Start with Windows" is the window's Run entry on Windows (the engine's elsewhere).
"""
import json
import sys
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QGuiApplication, QPixmap
from PyQt6.QtNetwork import QAbstractSocket, QNetworkInterface
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QScrollArea, QDialog, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout,
                             QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox,
                             QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import join_radiq
import radiq_import
import theme
import updates

WINDOW_DEFAULTS = {"theme": "dark", "show_splash": True, "ask_before_close": False, "guide_language": "en",
                   "check_updates": True, "update_address": updates.DEFAULT_ADDRESS, "last_update_check": "", "skipped_version": "",
                   "library_columns": [], "browser_folder": "", "engine_with_window": True,
                   "confirm_stop": False, "confirm_clear_queue": False, "confirm_delete_event": False, "event_alert_seconds": 10, "close_to_tray": False, "restart_window": False,
                   "event_grid_minutes": 30, "window_geometry": "",
                   "show_scripts": False, "missed_line": False, "script_mic": False, "script_dip": False, "script_dip_db": 20,
                   "join_request": None}   # the request to join RadiQ Online sent from here (join_radiq.py): its token, state


def load_window_settings(path):
    settings = dict(WINDOW_DEFAULTS)
    try:
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            settings.update({k: saved[k] for k in WINDOW_DEFAULTS if k in saved})
    except (OSError, ValueError):
        pass
    if settings["theme"] not in theme.THEMES:
        settings["theme"] = "dark"
    if settings["update_address"] in ("", updates.OLD_ADDRESS):  # releases moved from GitHub to S3
        settings["update_address"] = updates.DEFAULT_ADDRESS
    return settings


def save_window_settings(path, settings):
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(settings, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def hint(text):
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


def group(title, *rows):
    """A titled block of a page: widgets, or (label, widget) pairs for a form row."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 14)
    layout.setSpacing(8)
    heading = QLabel(title.upper())
    heading.setObjectName("section")
    layout.addWidget(heading)
    form = None
    for row in rows:
        if isinstance(row, tuple):
            if form is None:
                form = QFormLayout()
                form.setHorizontalSpacing(16)
                form.setVerticalSpacing(8)
                layout.addLayout(form)
            form.addRow(row[0], row[1])
        else:
            form = None
            layout.addWidget(row)
    return frame


def page(*blocks):
    """The blocks one under the other; it scrolls when they don't fit."""
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 6, 20)   # room under the last block, scrolled to the end
    layout.setSpacing(12)
    for block in blocks:
        layout.addWidget(block)
    layout.addStretch()
    scroll = QScrollArea()
    scroll.setWidget(widget)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
    return scroll


class OptionsDialog(QDialog):
    def __init__(self, window, start_page=None):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Options")
        self.resize(820, 580)
        self.setMinimumSize(720, 500)
        self.engine = None        # the engine's settings, once loaded
        self.connection = None    # the API's port, password set or not, RadiQ's last contact (GET /api/connection)
        self.password_changed = False
        self.devices = None
        self.saved_window = dict(window.window_settings)
        self.build()
        self.load_window_page()
        self.window.api.call("GET", "/settings", done=self.engine_loaded)
        self.window.api.call("GET", "/devices", done=self.devices_loaded)
        self.window.api.call("GET", "/connection", done=self.connection_loaded)
        self.online = None        # RadiQ Online's settings (GET /api/online)
        self.window.api.call("GET", "/online", done=self.online_loaded)
        self.window.api.call("GET", "/recordings", done=self.recordings_loaded)
        self.backups = None       # GET /api/backups
        self.window.api.call("GET", "/backups", done=self.backups_loaded)
        self.contact_timer = QTimer(self)   # RadiQ's last contact and the link's state, kept up to date while Options is open
        self.contact_timer.timeout.connect(lambda: self.window.api.call("GET", "/connection", done=self.contact_loaded))
        self.contact_timer.timeout.connect(lambda: self.window.api.call("GET", "/online", done=self.online_state_loaded))
        self.contact_timer.start(2000)
        self.set_page(start_page or self.pages[0])

    # --- layout ---

    def build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("options_sidebar")
        sidebar.setFixedWidth(210)
        sidebar.setStyleSheet(f"#options_sidebar {{ background: {theme.BAR}; border-right: 1px solid {theme.LINE}; }}")
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(0, 18, 0, 12)
        title = QLabel("Options")
        title.setStyleSheet("font-size: 14pt; font-weight: 600;")
        title.setContentsMargins(18, 0, 0, 8)
        side.addWidget(title)
        self.nav = QListWidget()
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.nav.setStyleSheet(
            "QListWidget { background: transparent; border: none; outline: 0; }"
            "QListWidget::item { border: none; border-radius: 6px; padding: 7px 8px; margin: 1px 8px; }"
            f"QListWidget::item:hover:!selected {{ background: {theme.BUTTON}; }}"
            f"QListWidget::item:selected {{ background: {theme.MENU_SELECT}; color: {theme.TEXT};"
            f" border-left: 3px solid {theme.CYAN}; }}")
        side.addWidget(self.nav, 1)

        content = QVBoxLayout()
        content.setContentsMargins(28, 22, 28, 0)
        content.setSpacing(4)
        self.page_title = QLabel()
        self.page_title.setStyleSheet("font-size: 15pt; font-weight: 600;")
        self.page_about = hint("")
        content.addWidget(self.page_title)
        content.addWidget(self.page_about)
        content.addSpacing(10)
        self.stack = QStackedWidget()
        content.addWidget(self.stack, 1)

        body.addWidget(sidebar)
        body.addLayout(content, 1)
        outer.addLayout(body, 1)

        footer = QFrame()
        footer.setObjectName("options_footer")
        footer.setStyleSheet(f"#options_footer {{ border-top: 1px solid {theme.LINE}; }}")
        row = QHBoxLayout(footer)
        row.setContentsMargins(18, 10, 18, 10)
        self.note = hint("")
        row.addWidget(self.note, 1)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(lambda: self.apply(close=True))
        apply = QPushButton("Apply")
        apply.clicked.connect(lambda: self.apply(close=False))
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        for button in (save, apply, cancel):
            row.addWidget(button)
        outer.addWidget(footer)

        # (section, page, description, icon, widget)
        sections = [
            ("App", [
                ("General", "How RadiQ Player starts and closes.", "power", self.build_general()),
                ("Appearance", "The window's theme.", "palette", self.build_appearance()),
                ("Schedule", "The schedule: the reminder before an item, scripts, breaks.", "calendar", self.build_events()),
                ("Backup", "Copies of what exists only on this PC (settings, schedules, play log, RadiQ Online's copy and "
                 "the proof of play waiting), and putting one back.", "folder", self.build_backup()),
            ]),
            ("Connections", [
                ("RadiQ Online", "The station's RadiQ Online account, linked directly: the ads and the week of breaks come "
                 "to this player and air as timed events, and what aired goes back as proof of play. No RadiQ Bridge "
                 "needed.", "cloud", self.build_online()),
                ("RadiQ Bridge", "How RadiQ Bridge reaches this player: it puts its ad breaks and programs here as "
                 "timed events and reads the play log to confirm them. Only for a station that keeps RadiQ Bridge: "
                 "not needed when RadiQ Online is linked directly.", "link", self.build_connection()),
            ]),
            ("Sound", [
                ("Output", "The sound card the station plays on, its delay and the crossfade.", "volume",
                 self.build_output()),
                ("Files", "What the engine does to every file it plays: silence trimming, loudness and mix points.", "music",
                 self.build_files()),
            ]),
        ]
        self.pages = []
        self.about = []
        for section, pages in sections:
            header = QListWidgetItem(section.upper())
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            header.setForeground(QColor(theme.TEXT_FAINT))
            self.nav.addItem(header)
            for name, about, icon_name, widget in pages:
                item = QListWidgetItem(theme.icon(icon_name, theme.TEXT_DIM, theme.CYAN), name)
                item.setData(Qt.ItemDataRole.UserRole, len(self.pages))
                self.nav.addItem(item)
                self.stack.addWidget(widget)
                self.pages.append(name)
                self.about.append(about)
        self.nav.currentItemChanged.connect(self.show_page)

    def show_page(self, item, _previous=None):
        index = item.data(Qt.ItemDataRole.UserRole) if item else None
        if index is None:
            return
        self.stack.setCurrentIndex(index)
        self.page_title.setText(self.pages[index])
        self.page_about.setText(self.about[index])

    def set_page(self, name):
        for row in range(self.nav.count()):
            if self.nav.item(row).text() == name:
                self.nav.setCurrentRow(row)

    def build_general(self):
        # Windows: the player (this window) opens at logon and starts the engine with its watchdog (the window's
        # Run entry); elsewhere the engine's own start at login (`service install`), as the window can't yet
        self.start_with_windows = QCheckBox("Start with Windows" if sys.platform == "win32" else "Start when I log in")
        self.start_with_windows.setToolTip("The player opens by itself when you log in and starts the engine"
                                           if sys.platform == "win32" else
                                           "The engine (with its watchdog) starts by itself when you log in")
        self.resume = QCheckBox("Resume playback")
        self.resume.setToolTip("After a restart, a crash or a power cut, the player plays on where it was, "
                               "if it was playing")
        self.keep_awake = QCheckBox("Keep this PC awake while the player runs (no sleep, screen on)")
        self.keep_awake.setToolTip("Windows' own sleep and screen-off timers are held off while the engine runs: "
                                   "a PC asleep plays nothing and misses its breaks. You can still lock it.")
        self.show_splash = QCheckBox("Show the splash while the window starts")
        self.ask_close = QCheckBox("Ask before closing the window")
        self.engine_with_window = QCheckBox("Close the engine when I close the window")
        self.close_to_tray = QCheckBox("Minimise to the system tray on close")
        self.close_to_tray.setToolTip("The window hides; click the tray icon to open it again. Its menu's "
                                      "Close the window (or File › Close the window) closes it for good.")
        self.restart_window = QCheckBox("Restart the player if it crashes or hangs")
        self.restart_window.setToolTip("Its watchdog opens it again after a crash, or when it hasn't answered for 45 s "
                                       "(the music isn't touched either way). Closing it yourself always closes it.")
        self.confirm_stop = QCheckBox("Ask before Stop (the station goes silent)")
        self.confirm_clear_queue = QCheckBox("Ask before clearing the queue")
        self.confirm_delete_event = QCheckBox("Ask before deleting from the schedule")
        self.event_alert = QSpinBox()
        self.event_alert.setRange(0, 300)
        self.event_alert.setSuffix(" s")
        self.event_alert.setSpecialValueText("Off")
        self.event_alert.setToolTip("Seconds before a timed event starts that the window shows a reminder of what comes up; 0 = off")
        self.event_alert.setMinimumWidth(110)
        self.event_alert.setMaximumWidth(140)
        self.check_updates = QCheckBox("Check for updates automatically (once a day)")
        self.update_address = QLineEdit()
        self.update_address.setPlaceholderText(updates.DEFAULT_ADDRESS)
        self.update_address.setToolTip("Empty: RadiQ's downloads (" + updates.DEFAULT_ADDRESS + "). Or another "
                                       "update_metadata.json, GitHub's latest release, or a JSON file: "
                                       "{\"version\": \"0.17.0\", \"url\": \"https://…\", \"notes\": \"…\"}")
        return page(
            group("Starting", self.start_with_windows,
                  hint("Recommended on an on-air PC: the player opens as soon as Windows logs in and starts the "
                       "engine, whose watchdog restarts it if it crashes or hangs."),
                  self.restart_window, self.resume,
                  hint("Resume playback: after a restart, a crash or a power cut it plays on where it was, if it "
                       "was playing."),
                  self.keep_awake,
                  hint("On (the default): Windows doesn't put the PC to sleep or turn the screen off by itself while "
                       "the engine runs; a sleeping PC goes silent and misses its breaks. Off: Windows' power settings "
                       "decide."),
                  self.show_splash),
            group("Closing", self.engine_with_window,
                  hint("On: closing the window stops the engine and the music (it starts again with the window, waiting for Play). "
                       "Off: the engine plays on without the window. Either way, if the window crashes the music "
                       "plays on."),
                  self.close_to_tray, self.ask_close),
            group("Ask first", self.confirm_stop, self.confirm_clear_queue, self.confirm_delete_event,
                  hint("Off (the default): the button does it at once. On: it asks Yes or No first.")),
            group("Updates", self.check_updates, ("Address", self.update_address),
                  hint("A new version is only shown (at the bottom of the window, and in Help › Check for updates…); "
                       "nothing is downloaded or installed by itself. The download opens in the browser.")))

    def build_events(self):
        self.break_check = QSpinBox()
        self.break_check.setRange(0, 120)
        self.break_check.setSuffix(" min before")
        self.break_check.setSpecialValueText("Off")
        self.break_check.setMaximumWidth(160)
        self.break_check_alert = QCheckBox("Also tell the people on the Silence alarm page (e-mail, SMS, webhook)")
        self.break_check.valueChanged.connect(lambda v: self.break_check_alert.setEnabled(v > 0 and self.engine is not None))
        self.record_breaks = QCheckBox("Record each break (from 5 s before it to 5 s after)")
        self.record_days = QSpinBox()
        self.record_days.setRange(1, 730)
        self.record_days.setSuffix(" days")
        self.record_days.setMaximumWidth(140)
        self.record_folder = QLineEdit()
        self.record_folder.setPlaceholderText("The data folder's recordings")
        record_browse = QPushButton("Browse…")
        record_browse.clicked.connect(lambda: self.record_folder.setText(
            QFileDialog.getExistingDirectory(self, "Where break recordings go", self.record_folder.text()) or self.record_folder.text()))
        self.record_folder_row = QWidget()
        folder_row = QHBoxLayout(self.record_folder_row)
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.addWidget(self.record_folder, 1)
        folder_row.addWidget(record_browse)
        self.record_breaks.toggled.connect(lambda on: (self.record_days.setEnabled(on), self.record_folder_row.setEnabled(on)))
        for widget in (self.record_breaks, self.record_days, self.record_folder_row):
            widget.setEnabled(False)   # until the engine's settings come
        self.recordings = None
        self.resume_after_break = QCheckBox("After a break, carry on the song it cut")
        self.resume_after_break.setToolTip("The engine's setting: off by default")
        self.show_scripts = QCheckBox("Show scripts to read on air at their time (mentions)")
        self.script_mic = QCheckBox("Open mic 1 while a script is shown (the music dips under it)")
        self.show_scripts.toggled.connect(self.script_mic.setEnabled)
        self.script_dip = QCheckBox("Lower the music while a script is shown, until Done reading")
        self.script_dip_db = QSpinBox()
        self.script_dip_db.setRange(3, 60)
        self.script_dip_db.setSuffix(" dB lower")
        self.script_dip_db.setMaximumWidth(140)
        self.script_dip_db.setToolTip("60 dB: silent")
        self.show_scripts.toggled.connect(self.script_dip.setEnabled)
        self.script_dip.toggled.connect(lambda on: self.script_dip_db.setEnabled(on and self.show_scripts.isChecked()))
        self.show_scripts.toggled.connect(lambda on: self.script_dip_db.setEnabled(on and self.script_dip.isChecked()))
        return page(group("Reminder", ("Remind me before an event", self.event_alert),
                          hint("A calm reminder this many seconds before an event: the countdown at the top turns blue and a "
                               "line across the window says what comes up, when and how. No sound (it would go on air). "
                               "Off: no reminder.")),
                    group("Before a break", ("Check each break", self.break_check), self.break_check_alert,
                          hint("Every file an event will play is checked (there, and playing to its end), and a RadiQ "
                               "Online break's ads all downloaded. A problem shows as a red line across the main window, "
                               "in time to put it right. Off: no check.")),
                    group("Break recordings", self.record_breaks, ("Keep them", self.record_days), ("Folder", self.record_folder_row),
                          hint("Proof for clients: each break as it went out, an MP3 a few MB each, with the ads in it "
                               "and when each started. Tools › Break recordings… lists them; in Ads today, right-click "
                               "an ad › Listen to its break. Older ones are deleted.")),
                    group("After a break", self.resume_after_break,
                          hint("A break set to start at its time (hard) cuts the song playing then. With this ticked, that "
                               "song comes back right after the ads, from 2 seconds before where it was cut, faded in, and "
                               "the queue goes on after it. Not when less than 30 seconds of it was left (the next song "
                               "then). Breaks that wait for the song to end never cut one. Off: the next song after the "
                               "break.")),
                    group("Scripts", self.show_scripts, self.script_dip, ("The music", self.script_dip_db), self.script_mic,
                          hint("An event whose file is a script (a mention's PDF from RadiQ Online, or a .pdf or .txt you "
                               "add) opens full-size at its time, a tab each, for the presenter to read. The music goes "
                               "down while it is shown (60 dB: silent) and back up at Done reading, which closes it (and "
                               "the mic, if it opened it). Jingle buttons and the mic aren't lowered.")))

    def build_connection(self):
        self.radiq_status = QLabel("Checking…")
        self.radiq_status.setWordWrap(True)
        self.radiq_status.setTextFormat(Qt.TextFormat.RichText)
        self.radiq_address = QLabel("127.0.0.1")
        self.radiq_address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.radiq_address.setStyleSheet("font-weight: 600;")
        copy = QPushButton("Copy")
        copy.setToolTip("Copy the address and port")
        copy.clicked.connect(self.copy_address)
        address_row = QWidget()
        row = QHBoxLayout(address_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.radiq_address)
        row.addSpacing(12)
        row.addWidget(copy)
        row.addStretch()
        self.radiq_port = QSpinBox()
        self.radiq_port.setRange(1024, 65535)
        self.radiq_port.setValue(9310)
        self.radiq_port.setMaximumWidth(140)
        self.radiq_port.setToolTip("9310 at first. Change it only if another program uses it; RadiQ Bridge must "
                                   "be given the same port")
        self.radiq_port.valueChanged.connect(lambda _v: self.show_address())
        self.radiq_password = QLineEdit()
        self.radiq_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.radiq_password.setMaxLength(100)
        self.radiq_password.setPlaceholderText("None")
        self.radiq_password.textEdited.connect(self.password_edited)
        show = QPushButton("Show")
        show.setCheckable(True)
        show.toggled.connect(lambda on: self.radiq_password.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.remove_password = QPushButton("Remove")
        self.remove_password.setToolTip("No password: any program on this PC (and other PCs, if allowed) can connect")
        self.remove_password.clicked.connect(self.password_removed)
        password_row = QWidget()
        row = QHBoxLayout(password_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.radiq_password, 1)
        row.addWidget(show)
        row.addWidget(self.remove_password)
        self.radiq_network = QCheckBox("Allow other PCs on the network (RadiQ Bridge on another PC)")
        self.radiq_network.toggled.connect(lambda _on: self.show_address())
        for widget in (self.radiq_port, self.radiq_password, self.radiq_network, self.remove_password):
            widget.setEnabled(False)   # until the engine answers
        return page(
            group("Status", self.radiq_status),
            group("In RadiQ Bridge", hint("In RadiQ Bridge's player settings choose RadiQ Player and enter:"),
                  ("IP address", address_row), ("Port", self.radiq_port), ("Password", password_row),
                  hint("The password is optional on a PC of its own; RadiQ Bridge must be given the same one. "
                       "It applies at once.")),
            group("Other PCs", self.radiq_network,
                  hint("Off (the default): only programs on this PC can connect. On: RadiQ Bridge on another PC "
                       "of the station's network can connect, at this PC's address; set a password then. Changing "
                       "the port or this restarts the engine (a few seconds of silence).")))

    def build_online(self):
        self.online_status = QLabel("Checking…")
        self.online_status.setWordWrap(True)
        self.online_status.setTextFormat(Qt.TextFormat.RichText)
        self.online_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.online_enabled = QCheckBox("Link this player to RadiQ Online")
        self.online_api = QLineEdit()
        self.online_api.setPlaceholderText("https://api.radiq.io/api")
        self.online_station = QLineEdit()
        self.online_station.setPlaceholderText("The station's account id, as in RadiQ Online")
        self.online_key = QLineEdit()
        self.online_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.online_key.setPlaceholderText("Not set")
        show = QPushButton("Show")
        show.setCheckable(True)
        show.toggled.connect(lambda on: self.online_key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        key_row = QWidget()
        row = QHBoxLayout(key_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.online_key, 1)
        row.addWidget(show)
        self.online_sync = QSpinBox()
        self.online_sync.setRange(1, 60)
        self.online_sync.setValue(5)
        self.online_sync.setSuffix(" min")
        self.online_sync.setMaximumWidth(140)
        self.online_hard = QCheckBox("Breaks start on the dot (the song fades out)")
        self.online_hard.setToolTip("Off: a break waits for the song on air to end")
        self.online_unused = QCheckBox("Delete ad files no longer used")
        self.online_unused.setToolTip("An ad's old file, after RadiQ Online gave it a new one, and the files of ads removed there")
        self.missed_line = QCheckBox("Show a line across the main window when ads were missed today")
        self.missed_line.setToolTip("How many and in which breaks, with Play them next. Ads today lists them either way.")
        self.online_test = QPushButton("Test the connection")
        self.online_test.clicked.connect(self.test_online)
        self.online_sync_now = QPushButton("Sync now")
        self.online_sync_now.clicked.connect(self.sync_online)
        self.online_import = QPushButton("Import from an earlier RadiQ…")
        self.online_import.setToolTip("Take the link and the ad files of the RadiQ Bridge (or older RadiQ app) this PC used")
        self.online_import.clicked.connect(lambda: self.import_earlier())   # not clicked's checked flag as the folder
        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.online_test)
        row.addWidget(self.online_sync_now)
        row.addStretch()
        row.addWidget(self.online_import)
        self.online_test_result = hint("")
        self.online_widgets = (self.online_enabled, self.online_api, self.online_station, self.online_key, self.online_sync,
                               self.online_hard, self.online_unused, self.online_test, self.online_sync_now, self.online_import)
        for widget in self.online_widgets:
            widget.setEnabled(False)   # until the engine answers
        self.station_logo = QLabel()
        self.station_logo.setFixedSize(72, 72)
        self.station_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.station_text = QLabel("")
        self.station_text.setWordWrap(True)
        self.station_text.setTextFormat(Qt.TextFormat.RichText)
        self.station_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        station_row = QWidget()
        row = QHBoxLayout(station_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.station_logo)
        row.addWidget(self.station_text, 1)
        self.station_group = group("Station", station_row)
        self.station_group.hide()
        self.join_line = QLabel("")
        self.join_line.setWordWrap(True)
        self.join_line.setText(join_radiq.status_line(self.window.window_settings.get("join_request")))
        self.join_line.setVisible(bool(self.join_line.text()))
        join = QPushButton("Join RadiQ Online…")
        join.setToolTip("See the plans and ask RadiQ's team for the station's account (the website's request form)")
        join.clicked.connect(self.join_online)
        join_row = QWidget()
        row = QHBoxLayout(join_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(join)
        row.addWidget(self.join_line, 1)
        self.join_group = group("Not on RadiQ Online yet?", join_row,
                                hint("This player is free. RadiQ Online, for the clients, bookings, invoices and proof of play, "
                                     "is a subscription: choose a plan and send the station's details; RadiQ's team checks "
                                     "each station and gives you the account id and API key for here. Already have an "
                                     "account? Put its account id and API key in Account below and tick Link this player."))
        self.join_group.hide()   # until the engine says the player isn't linked (a linked one needs no request)
        return page(
            group("Status", self.online_status),
            self.station_group,
            self.join_group,
            group("Account", self.online_enabled, ("Address", self.online_api), ("Account id", self.online_station),
                  ("API key", key_row), buttons, self.online_test_result,
                  hint("The account id and the API key are the ones RadiQ Bridge's Settings › RadiQ Online uses (RadiQ "
                       "Online › Settings › API keys). The key is kept on this PC and never shown again."),
                  hint("Taking over from RadiQ Bridge (or the older RadiQ app)? Import from an earlier RadiQ… takes its "
                       "link and the ad files it downloaded, so nothing is typed or downloaded again; the breaks, programs "
                       "and clients come at the first sync. Its folder is only read.")),
            group("Sync and ad breaks", ("Sync every", self.online_sync),
                  hint("Each sync brings, in this order as RadiQ Bridge does: the station's profile, the clients, the "
                       "ads (each a client's) and the week of breaks (events), then the programs timetable, and "
                       "downloads the ads' audio."),
                  self.online_hard,
                  hint("Today's and tomorrow's breaks are kept on this PC: they air even when the internet is down, and "
                       "the proof of play waits here until RadiQ Online is back. They show in the Schedule (made by RadiQ "
                       "Online: change them there). While linked, RadiQ Bridge's own events in this player are turned "
                       "off, or every ad would air twice."),
                  self.online_unused,
                  hint("Deleted after a sync, a day after no ad, break, queued item or script uses them any more. Only "
                       "the ads this player downloaded: program recordings and call recordings are never touched.")),
            group("Missed ads", self.missed_line,
                  hint("Off by default. The Ads today tab always lists the missed ones, to play them late.")))

    def join_online(self):
        """Join RadiQ Online…: the plans and the request (or the one sent), then this page's line again. Its "link this
        player" (an account there already, or the request approved) comes back here, to the account id."""
        api = self.online_api.text().strip() or (self.online or {}).get("api_url")
        if self.window.show_join(api, from_options=True) == join_radiq.LINK:
            self.online_enabled.setChecked(True)
            self.online_station.setFocus()
        self.join_line.setText(join_radiq.status_line(self.window.window_settings.get("join_request")))
        self.join_line.setVisible(bool(self.join_line.text()))

    def online_body(self):
        return {"enabled": self.online_enabled.isChecked(), "api_url": self.online_api.text().strip() or "https://api.radiq.io/api",
                "station": self.online_station.text().strip(), "api_key": self.online_key.text().strip(),
                "sync_minutes": self.online_sync.value(), "hard_breaks": self.online_hard.isChecked(),
                "delete_unused": self.online_unused.isChecked()}

    def online_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.online_status.setText(f"⚠ The engine didn't answer: {error or 'no answer'}")
            return
        self.online = answer
        for widget in self.online_widgets:
            widget.setEnabled(True)
        self.online_enabled.setChecked(bool(answer.get("enabled")))
        self.online_api.setText(answer.get("api_url") or "")
        self.online_station.setText(answer.get("station") or "")
        self.online_key.clear()
        self.online_key.setPlaceholderText("Set (hidden): type a new one to change it" if answer.get("has_key") else "Not set")
        self.online_sync.setValue(int(answer.get("sync_minutes") or 5))
        self.online_hard.setChecked(answer.get("hard_breaks", True) is not False)
        self.online_unused.setChecked(answer.get("delete_unused", True) is not False)
        self.join_group.setVisible(not answer.get("enabled"))
        self.online_state_loaded(answer, None)

    def online_state_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        self.online_status.setText(online_status_text(answer.get("state") or {}))
        station = (answer.get("state") or {}).get("station")
        if station != getattr(self, "profile_asked", None):   # the first sync's, or another account's
            self.profile_asked = station
            if station:
                self.window.api.call("GET", "/online/profile", done=self.profile_loaded)
            else:
                self.station_group.hide()

    def profile_loaded(self, profile, error):
        """The station as RadiQ Online has it (name, slogan, contacts, logo)."""
        if error or not isinstance(profile, dict) or not profile.get("name"):
            return
        lines = [f"<b style='font-size:13pt'>{profile['name']}</b>"]
        if profile.get("slogan"):
            lines.append(f"<i>{profile['slogan']}</i>")
        contact = " · ".join(x for x in (profile.get("phone_number"), profile.get("email"), profile.get("address")) if x)
        if contact:
            lines.append(contact)
        self.station_text.setText("<br>".join(lines))
        logo = QPixmap(profile.get("logo_file") or "")
        if not logo.isNull():
            self.station_logo.setPixmap(logo.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.station_group.show()

    def test_online(self):
        self.online_test_result.setText("Testing…")

        def done(answer, error):
            if error or not isinstance(answer, dict):
                self.online_test_result.setText(f"⚠ {error or 'no answer'}")
            elif answer.get("connected") and not self.online_enabled.isChecked():
                self.online_test_result.setText(f"<span style='color:{theme.GREEN}'>● {answer.get('message')}.</span> "
                                                "Now tick <b>Link this player to RadiQ Online</b> and press Apply: "
                                                "the first sync starts at once.")
            elif answer.get("connected"):
                self.online_test_result.setText(f"<span style='color:{theme.GREEN}'>● {answer.get('message')}</span>")
            else:
                self.online_test_result.setText(f"<span style='color:{theme.AMBER}'>⚠ {answer.get('message')}</span>")

        self.window.api.call("POST", "/online/test", self.online_body(), done)

    def import_earlier(self, folder=None):
        """Import from an earlier RadiQ…: its folder picked, what it holds confirmed, its link tested, its ad files copied,
        then the link saved (the first sync starts)."""
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "The earlier RadiQ's folder (where its Radiq.exe is)", "C:\\")
            if not folder:
                return
        found = radiq_import.find(folder)
        if not found:
            self.online_test_result.setText(f"<span style='color:{theme.AMBER}'>⚠ No RadiQ data in that folder: pick the "
                                            "folder with the earlier RadiQ's Radiq.exe in it.</span>")
            return
        about = radiq_import.describe(found)
        if not about["link"]:
            self.online_test_result.setText(f"<span style='color:{theme.AMBER}'>⚠ That RadiQ was never linked to RadiQ Online "
                                            "(no account id and API key in it): fill them in here.</span>")
            return
        if getattr(self, "confirm_import", None) is not None:   # tests answer for the station
            yes = self.confirm_import(about)
        else:
            yes = QMessageBox.question(self, "Import from an earlier RadiQ?",
                                       radiq_import.summary(found, about) + chr(10) * 2 + "Link this player to that RadiQ Online account "
                                       "and copy its ad files here? The earlier RadiQ is left as it is.") == QMessageBox.StandardButton.Yes
        if not yes:
            return
        link = about["link"]
        self.online_api.setText(link["api_url"])
        self.online_station.setText(link["station"])
        self.online_key.setText(link["api_key"])
        self.online_enabled.setChecked(True)
        self.online_import.setEnabled(False)
        self.online_test_result.setText("Testing the earlier RadiQ's link…")

        def tested(answer, error):
            if error or not isinstance(answer, dict) or not answer.get("connected"):
                self.online_import.setEnabled(True)
                why = error or (answer or {}).get("message") or "no answer"
                self.online_test_result.setText(f"<span style='color:{theme.AMBER}'>⚠ The earlier RadiQ's link doesn't reach "
                                                f"RadiQ Online: {why}. Nothing was saved; check the fields above.</span>")
                return
            self.online_test_result.setText(f"Copying {len(about['ads'])} ad files…")
            self.window.api.call("POST", "/online/import-ads", {"ads": [{k: a[k] for k in ("id", "url", "file")} for a in about["ads"]]},
                                 copied, timeout=600000)

        def copied(answer, error):
            self.online_import.setEnabled(True)
            if error:
                answer = {"copied": 0, "had": 0, "problems": [error]}
            self.apply_online()
            parts = [f"{answer.get('copied', 0)} ad files copied"]
            if answer.get("had"):
                parts.append(f"{answer['had']} here already")
            if answer.get("problems"):
                parts.append(f"{len(answer['problems'])} not used (they download at the sync)")
            self.online_test_result.setText(
                f"<span style='color:{theme.GREEN}'>● Linked as the earlier RadiQ was: {', '.join(parts)}.</span> The first "
                "sync starts now. Close the earlier RadiQ (or turn its RadiQ Online sync off) so it doesn't air the same "
                "breaks too.")

        self.window.api.call("POST", "/online/test", self.online_body(), tested)

    def sync_online(self):
        if not (self.online or {}).get("enabled"):
            self.online_test_result.setText("Save the link first (tick Link this player, then Apply)")
            return
        self.window.api.call("POST", "/online/sync", {}, lambda _a, e: self.online_test_result.setText(
            f"⚠ {e}" if e else "Syncing…"))

    def apply_online(self):
        """Sends RadiQ Online's settings when they changed (a key left empty keeps the one saved)."""
        if self.online is None:
            return
        body = self.online_body()
        old = {k: self.online.get(k) for k in ("enabled", "api_url", "station", "sync_minutes", "hard_breaks", "delete_unused")}
        if {k: v for k, v in body.items() if k != "api_key"} == old and not body["api_key"]:
            return

        def done(answer, error):
            if error:
                QMessageBox.warning(self, "RadiQ Online", f"It wasn't saved: {error}")
                return
            self.online_loaded(answer, None)
            self.window.api.call("GET", "/online", done=self.window.show_online)   # its light, and the first link's window

        self.window.api.call("POST", "/online", body, done)

    def build_backup(self):
        self.backup_folder = QLineEdit()
        self.backup_folder.setPlaceholderText("The data folder's backups folder")
        browse = QPushButton("Choose…")
        browse.clicked.connect(self.choose_backup_folder)
        folder_row = QWidget()
        row = QHBoxLayout(folder_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.backup_folder, 1)
        row.addWidget(browse)
        self.backup_daily = QCheckBox("Back up every day by itself")
        self.backup_media = QCheckBox("Also the voice tracks, downloaded ads and call recordings (bigger)")
        self.backup_table = QTableWidget(0, 4)
        self.backup_table.setHorizontalHeaderLabels(["Made", "Why", "Files", "Size"])
        self.backup_table.verticalHeader().hide()
        self.backup_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.backup_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.backup_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.backup_table.horizontalHeader().setStretchLastSection(True)
        self.backup_table.setMinimumHeight(180)
        self.backup_table.itemSelectionChanged.connect(lambda: self.restore_button.setEnabled(self.backup_table.currentRow() >= 0))
        make = QPushButton("Back up now")
        make.setObjectName("primary")
        make.clicked.connect(self.make_backup)
        self.restore_button = QPushButton("Restore…")
        self.restore_button.setEnabled(False)
        self.restore_button.clicked.connect(self.restore_backup)
        open_folder = QPushButton("Open the folder")
        open_folder.clicked.connect(self.open_backup_folder)
        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        for button in (make, self.restore_button, open_folder):
            row.addWidget(button)
        row.addStretch()
        self.backup_note = hint("")
        return page(
            group("Where and when", ("Folder", folder_row), self.backup_daily, self.backup_media,
                  hint("Better on another drive or a USB disk: if this PC's disk fails, the backups are elsewhere. Kept: "
                       "a backup of each of the last 7 days, of each of the 4 weeks before, and 5 others.")),
            group("Backups", self.backup_table, buttons, self.backup_note,
                  hint("Restore puts a backup's files back: the engine restarts (a few seconds of silence) and starts from "
                       "them. A backup of how things are now is made first, so a restore can be undone.")))

    def recordings_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        self.recordings = answer.get("settings") or {}
        self.record_breaks.setEnabled(True)
        self.record_breaks.setChecked(self.recordings.get("enabled", True) is not False)
        self.record_days.setValue(int(self.recordings.get("keep_days") or 30))
        self.record_folder.setText(self.recordings.get("folder") or "")
        self.record_days.setEnabled(self.record_breaks.isChecked())
        self.record_folder_row.setEnabled(self.record_breaks.isChecked())

    def apply_recordings(self):
        if self.recordings is None:
            return
        body = {"enabled": self.record_breaks.isChecked(), "keep_days": self.record_days.value(),
                "folder": self.record_folder.text().strip() or None}

        def done(answer, error):
            if error:
                QMessageBox.warning(self, "Options", f"The break recordings' settings weren't saved: {error}")
            elif isinstance(answer, dict):
                self.recordings = answer.get("settings") or self.recordings

        self.window.api.call("POST", "/recordings/settings", body, done)

    def backups_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.backup_note.setText(f"⚠ {error or 'no answer'}")
            return
        self.backups = answer
        self.backup_folder.setText(answer.get("custom_folder") or "")
        self.backup_folder.setPlaceholderText(answer.get("folder") or "")
        self.backup_daily.setChecked(bool(answer.get("daily")))
        self.backup_media.setChecked(bool(answer.get("include_media")))
        self.show_backups(answer.get("backups") or [])

    def show_backups(self, backups):
        why = {"daily": "Daily", "manual": "By hand", "before restore": "Before a restore"}
        self.backup_table.setRowCount(len(backups))
        for r, b in enumerate(backups):
            made = (b.get("made_at") or "").replace("T", " ")[:16]
            size = b.get("size") or 0
            cells = [made, why.get(b.get("reason"), b.get("reason") or "") + (" (with media)" if b.get("include_media") else ""),
                     str(b.get("files") or 0), f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{max(1, size // 1024)} KB"]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, b.get("name"))
                self.backup_table.setItem(r, c, item)
        for column in range(self.backup_table.columnCount() - 1):   # the last fills the rest (not sized short of the edge)
            self.backup_table.resizeColumnToContents(column)
        self.restore_button.setEnabled(False)
        if not backups:
            self.backup_note.setText("No backups yet")

    def choose_backup_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Backup folder", self.backup_folder.text() or self.backup_folder.placeholderText())
        if folder:
            self.backup_folder.setText(str(Path(folder)))

    def backup_body(self):
        return {"folder": self.backup_folder.text().strip() or None, "daily": self.backup_daily.isChecked(),
                "include_media": self.backup_media.isChecked()}

    def apply_backup(self, then=None):
        """Sends the backup settings when they changed; `then` runs after (or at once)."""
        if self.backups is None:
            return then and then()
        old = {"folder": self.backups.get("custom_folder"), "daily": bool(self.backups.get("daily")),
               "include_media": bool(self.backups.get("include_media"))}
        if self.backup_body() == old:
            return then and then()

        def done(answer, error):
            if error:
                QMessageBox.warning(self, "Backup", f"The backup settings weren't saved: {error}")
                return
            self.backups_loaded(answer, None)
            if then:
                then()

        self.window.api.call("POST", "/backups", self.backup_body(), done)

    def make_backup(self):
        self.backup_note.setText("Backing up…")

        def made(answer, error):
            if error:
                self.backup_note.setText(f"⚠ {error}")
                return
            self.backup_note.setText(f"Backed up: {answer.get('files')} files")
            self.window.api.call("GET", "/backups", done=self.backups_loaded)

        self.apply_backup(lambda: self.window.api.call("POST", "/backups/make", {}, made, timeout=120000))

    def restore_backup(self):
        row = self.backup_table.currentRow()
        item = self.backup_table.item(row, 0) if row >= 0 else None
        if not item:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        if QMessageBox.question(self, "Restore", f"Put back the backup of {item.text()}? The engine restarts (a few "
                                "seconds of silence) with its settings, schedule and play log. A backup of how things "
                                "are now is made first.") != QMessageBox.StandardButton.Yes:
            return

        def staged(answer, error):
            if error:
                QMessageBox.warning(self, "Restore", f"It can't be restored: {error}")
                return
            self.window.await_restore(name)
            self.accept()

        self.window.api.call("POST", "/backups/restore", {"name": name}, staged, timeout=120000)

    def open_backup_folder(self):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        folder = self.backup_folder.text().strip() or self.backup_folder.placeholderText()
        Path(folder).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def this_pc_addresses(self):
        """This PC's network (IPv4) addresses, for RadiQ Bridge on another PC."""
        found = []
        for address in QNetworkInterface.allAddresses():
            if address.protocol() == QAbstractSocket.NetworkLayerProtocol.IPv4Protocol and not address.isLoopback():
                text = address.toString()
                if not text.startswith("169.254."):   # no network (Windows' own address)
                    found.append(text)
        return found

    def show_address(self):
        if self.radiq_network.isChecked():
            addresses = self.this_pc_addresses()
            text = ", ".join(addresses) if addresses else "this PC's network address"
            self.radiq_address.setText(f"{text}   (127.0.0.1 on this PC)")
            self.radiq_address.setProperty("copy", addresses[0] if addresses else "127.0.0.1")
        else:
            self.radiq_address.setText("127.0.0.1")
            self.radiq_address.setProperty("copy", "127.0.0.1")

    def copy_address(self):
        QGuiApplication.clipboard().setText(f"{self.radiq_address.property('copy') or '127.0.0.1'}:{self.radiq_port.value()}")
        self.note.setText("Copied the address and port")

    def password_edited(self, _text):
        self.password_changed = True

    def password_removed(self):
        self.radiq_password.clear()
        self.radiq_password.setPlaceholderText("None (removed when you save)")
        self.password_changed = True

    def connection_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.radiq_status.setText(f"⚠ The engine didn't answer: {error or 'no answer'}")
            return
        self.connection = answer
        for widget in (self.radiq_port, self.radiq_password, self.radiq_network, self.remove_password):
            widget.setEnabled(True)
        self.radiq_port.setValue(int(answer.get("port") or 9310))
        self.radiq_network.setChecked(bool(answer.get("allow_network")))
        self.radiq_password.clear()
        self.radiq_password.setPlaceholderText("Set (hidden): type a new one to change it" if answer.get("password_set")
                                               else "None")
        self.password_changed = False
        self.show_address()
        self.contact_loaded(answer, None)

    def contact_loaded(self, answer, error):
        """The status line: RadiQ Bridge's last contact (from the engine since it started)."""
        if error or not isinstance(answer, dict):
            return
        radiq = answer.get("radiq")
        if not radiq:
            text = (f"<span style='color:{theme.TEXT_DIM}'>○ Not connected yet: RadiQ Bridge hasn't been in touch "
                    "since the engine started.</span>")
        else:
            at = (radiq.get("at") or "")[11:19]
            ago = float(radiq.get("seconds_ago") or 0)
            where = "this PC" if radiq.get("from") in ("127.0.0.1", "::1") else radiq.get("from")
            if radiq.get("refused"):
                text = (f"<span style='color:{theme.AMBER}'>⚠ RadiQ Bridge was refused at {at} (from {where}): its "
                        "password is wrong or missing. Give it the same password as here.</span>")
            elif ago <= 120:
                text = f"<span style='color:{theme.GREEN}'>● Connected: RadiQ Bridge, last contact {at} (from {where})</span>"
            else:
                text = (f"<span style='color:{theme.TEXT_DIM}'>○ RadiQ Bridge was last in touch at {at} "
                        f"(from {where}), {int(ago // 60)} min ago</span>")
        self.radiq_status.setText(text)

    def apply_connection(self):
        """Sends what changed: the password at once; a new port or other PCs only with a restart of the engine
        (asked first; No keeps them as they were)."""
        if self.connection is None:
            return
        body = {}
        if self.password_changed:
            body["password"] = self.radiq_password.text()
        moved = (self.radiq_port.value() != int(self.connection.get("port") or 9310)
                 or self.radiq_network.isChecked() != bool(self.connection.get("allow_network")))
        if moved:
            answer = QMessageBox.question(
                self, "RadiQ Bridge", "The new port or address needs the engine to restart: the station is silent "
                "for a few seconds (if it was playing it plays on). Restart it now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Yes:
                body.update(port=self.radiq_port.value(), allow_network=self.radiq_network.isChecked())
            else:
                self.radiq_port.setValue(int(self.connection.get("port") or 9310))
                self.radiq_network.setChecked(bool(self.connection.get("allow_network")))
        if not body:
            return
        new_key = body.get("password")

        def done(answer, error):
            if error:
                QMessageBox.warning(self, "RadiQ Bridge", f"It wasn't changed: {error}")
                return
            if "password" in body:
                self.window.api.key = new_key or None   # the window's own calls use it from now on
            self.connection_loaded(answer, None)
            if "port" in body:
                self.window.restart_engine(ask=False)

        self.window.api.call("POST", "/connection", body, done)

    def build_appearance(self):
        self.theme_box = QComboBox()
        for key, name in theme.THEMES.items():
            self.theme_box.addItem(name, key)
        return page(group("Theme", ("Theme", self.theme_box),
                          hint("The window opens again in the new theme (the music doesn't stop).")))

    def build_output(self):
        self.device_box = QComboBox()
        self.device_box.setMinimumWidth(320)
        self.device_box.addItem("Loading…", "")
        self.headphones_box = QComboBox()
        self.headphones_box.setMinimumWidth(320)
        self.headphones_box.addItem("Loading…", "")
        self.delay = QSpinBox()
        self.delay.setRange(0, 1000)
        self.delay.setSuffix(" ms")
        self.crossfade = QDoubleSpinBox()
        self.crossfade.setRange(0, 6)
        self.crossfade.setSingleStep(0.5)
        self.crossfade.setDecimals(1)
        self.crossfade.setSuffix(" s")
        for spin in (self.delay, self.crossfade):
            spin.setMaximumWidth(160)
        self.restart_note = hint("")
        self.restart_note.setStyleSheet(f"color: {theme.AMBER};")
        return page(
            group("Sound card", ("Output", self.device_box), ("Extra delay", self.delay),
                  hint("Extra delay: how much later this card plays than Windows says, so the play log and "
                       "hard events match the sound (tools/latency_test.py measures it). Usually 0."),
                  hint("The output and the delay change when the engine starts again."),
                  self.restart_note),
            group("Between songs", ("Crossfade", self.crossfade), hint("0 s = gapless.")),
            group("Headphones", ("Output", self.headphones_box),
                  hint("For hearing the songs around a voice track while you record it (Voice tracks…). "
                       "Nothing played there goes on air; choose another output than the station's, "
                       "e.g. a USB headset. It changes at once.")))

    def build_files(self):
        self.trim = QCheckBox("Trim the silence at the start and end of every file")
        self.trim_level = QSpinBox()
        self.trim_level.setRange(-90, -20)
        self.trim_level.setSuffix(" dBFS")
        self.normalize = QCheckBox("Play every file at the same loudness")
        self.target = QDoubleSpinBox()
        self.target.setRange(-30, -6)
        self.target.setDecimals(1)
        self.target.setSuffix(" LUFS")
        self.limiter = QCheckBox("Limiter: nothing louder than -1 dBFS")
        self.limiter.setToolTip("On every file, and on the whole program (crossfades, jingles and the mic together)")
        self.processor = QComboBox()
        for name, label in (("off", "Off"), ("gentle", "Gentle"), ("standard", "Standard"), ("loud", "Loud")):
            self.processor.addItem(label, name)
        self.processor.setToolTip("Three bands (bass, voice, treble), each evened out on its own, before the limiter")
        self.auto_mix = QCheckBox("Start the next song where a song's fade-out begins")
        self.auto_mix_db = QComboBox()
        for db in (9, 12, 15, 18, 24):
            self.auto_mix_db.addItem(f"{db} dB under the song's loudness", float(db))
        self.auto_mix.toggled.connect(self.auto_mix_db.setEnabled)
        self.auto_mix_db.setMaximumWidth(260)
        self.intro_overlap = QDoubleSpinBox()
        self.intro_overlap.setRange(0.0, 8.0)
        self.intro_overlap.setSingleStep(0.5)
        self.intro_overlap.setDecimals(1)
        self.intro_overlap.setSuffix(" s")
        self.intro_overlap.setSpecialValueText("Off")
        self.intro_overlap.setMaximumWidth(160)
        self.intro_overlap.setToolTip("A song whose intro starts quietly (a fade-in) starts up to this much sooner, "
                                      "so it has risen as the song before fades. 0: off")
        self.auto_mix.toggled.connect(self.intro_overlap.setEnabled)
        self.trim.toggled.connect(self.trim_level.setEnabled)
        self.normalize.toggled.connect(self.target.setEnabled)
        self.trim_level.setMaximumWidth(160)
        self.target.setMaximumWidth(160)
        return page(
            group("Silence", self.trim, ("Quieter than", self.trim_level),
                  hint("Songs, ads and RadiQ's breaks then follow each other tightly.")),
            group("Loudness", self.normalize, ("Target", self.target), self.limiter,
                  hint("Each file is measured once (EBU R128). -16 LUFS suits most stations; a file is turned "
                       "up by at most 10 dB. The limiter turns down the loudest moments smoothly, so quiet "
                       "songs can be turned up further, loud MP3s don't distort, and a jingle or the mic over the music "
                       "doesn't clip.")),
            group("On-air processor", ("Processing", self.processor),
                  hint("Evens out the whole program in three bands (bass, voice, treble), so quiet and loud songs "
                       "sound closer and a bass-heavy song doesn't push the voice down. Gentle keeps most of the "
                       "music's dynamics; Loud is the most even and loudest. Leave it off if the stream or the "
                       "transmitter already has a processor.")),
            group("Mix points", self.auto_mix, ("Fade-out from", self.auto_mix_db), ("Quiet intros sooner by", self.intro_overlap),
                  hint("For songs in the music folders without a mix point of their own (Cue points… in the "
                       "Queue and Library). 15 dB suits most music; a lower number starts the next song sooner. "
                       "A song that fades in starts early (at most the seconds set), so its full sound comes as "
                       "the song before fades; one that starts loud starts as usual.")))

    def apply_start_with_windows(self):
        """Windows: Start with Windows is the player's Run entry: the window opens at logon and starts the engine
        with its watchdog. The engine's own Run entry (Start with Windows before 0.18) is taken away, so they
        don't both start. Elsewhere: the engine's start at login, as before."""
        wanted = self.start_with_windows.isChecked()
        if sys.platform != "win32":
            if self.start_with_windows.isEnabled() and wanted != self.window.start_with_windows.isChecked():
                self.window.set_start_with_windows(wanted)
                self.start_with_windows.setChecked(self.window.start_with_windows.isChecked())
            return
        if wanted != self.window.window_logon():
            error = self.window.set_window_logon(wanted)
            if error:
                QMessageBox.warning(self, "Start with Windows", f"It couldn't be changed: {error}")
        if self.window.start_with_windows.isChecked():
            self.window.set_start_with_windows(False)
        self.start_with_windows.setChecked(self.window.window_logon())

    # --- loading ---

    def load_window_page(self):
        settings = self.window.window_settings
        if sys.platform == "win32":   # on: the player's Run entry (or the engine's own, from before)
            self.start_with_windows.setChecked(self.window.window_logon() or self.window.start_with_windows.isChecked())
        else:
            self.start_with_windows.setChecked(self.window.start_with_windows.isChecked())
            self.start_with_windows.setEnabled(self.window.start_with_windows.isEnabled())
        self.show_splash.setChecked(bool(settings["show_splash"]))
        self.ask_close.setChecked(bool(settings["ask_before_close"]))
        self.engine_with_window.setChecked(bool(settings["engine_with_window"]))
        self.close_to_tray.setChecked(bool(settings["close_to_tray"]))
        self.restart_window.setChecked(bool(settings["restart_window"]))
        for key in ("confirm_stop", "confirm_clear_queue", "confirm_delete_event"):
            getattr(self, key).setChecked(bool(settings[key]))
        self.event_alert.setValue(int(settings["event_alert_seconds"]))
        self.show_scripts.setChecked(bool(settings.get("show_scripts")))
        self.missed_line.setChecked(bool(settings.get("missed_line")))
        self.script_mic.setChecked(bool(settings.get("script_mic")))
        self.script_mic.setEnabled(self.show_scripts.isChecked())
        self.script_dip.setChecked(bool(settings.get("script_dip")))
        self.script_dip_db.setValue(int(settings.get("script_dip_db") or 20))
        self.script_dip.setEnabled(self.show_scripts.isChecked())
        self.script_dip_db.setEnabled(self.show_scripts.isChecked() and self.script_dip.isChecked())
        self.check_updates.setChecked(bool(settings["check_updates"]))
        address = settings["update_address"] or ""
        self.update_address.setText("" if address == updates.DEFAULT_ADDRESS else address)
        self.theme_box.setCurrentIndex(max(0, self.theme_box.findData(settings["theme"])))
        for widget in (self.resume, self.keep_awake, self.device_box, self.headphones_box, self.delay, self.crossfade, self.trim, self.trim_level,
                       self.normalize, self.target, self.limiter, self.processor, self.auto_mix, self.auto_mix_db, self.intro_overlap,
                       self.resume_after_break, self.break_check, self.break_check_alert):
            widget.setEnabled(False)

    def engine_loaded(self, settings, error):
        if error or not isinstance(settings, dict):
            self.note.setText(f"⚠ The engine's settings couldn't be read: {error or 'no answer'}")
            return
        self.engine = settings
        for widget in (self.resume, self.keep_awake, self.device_box, self.headphones_box, self.delay, self.crossfade, self.trim, self.normalize, self.limiter, self.processor, self.auto_mix,
                       self.resume_after_break, self.break_check):
            widget.setEnabled(True)
        self.resume_after_break.setChecked(bool(settings.get("resume_after_break")))
        self.break_check.setValue(int(round(settings.get("break_check_minutes", 10) or 0)))
        self.break_check_alert.setChecked(settings.get("break_check_alert", True) is not False)
        self.break_check_alert.setEnabled(self.break_check.value() > 0)
        self.resume.setChecked(bool(settings.get("resume_on_start")))
        self.keep_awake.setChecked(settings.get("keep_awake", True) is not False)
        self.delay.setValue(int(round(settings.get("output_delay_ms") or 0)))
        self.crossfade.setValue(float(settings.get("crossfade_seconds") or 0))
        self.trim.setChecked(bool(settings.get("trim_silence")))
        self.trim_level.setValue(int(round(settings.get("silence_db") or -45)))
        self.trim_level.setEnabled(self.trim.isChecked())
        self.normalize.setChecked(bool(settings.get("normalize_loudness")))
        self.target.setValue(float(settings.get("loudness_target") or -16))
        self.target.setEnabled(self.normalize.isChecked())
        self.limiter.setChecked(settings.get("limiter", True) is not False)
        self.processor.setCurrentIndex(max(0, self.processor.findData(settings.get("processor") or "off")))
        self.auto_mix.setChecked(settings.get("auto_mix", True) is not False)
        db = float(settings.get("auto_mix_db") or 15)
        self.auto_mix_db.setCurrentIndex(min(range(self.auto_mix_db.count()), key=lambda i: abs(self.auto_mix_db.itemData(i) - db)))
        self.auto_mix_db.setEnabled(self.auto_mix.isChecked())
        self.intro_overlap.setValue(float(settings.get("intro_overlap", 4.0) or 0.0))
        self.intro_overlap.setEnabled(self.auto_mix.isChecked())
        self.show_restart(settings.get("restart_needed"))
        self.fill_devices()

    def devices_loaded(self, devices, error):
        self.devices = devices if isinstance(devices, list) else []
        self.fill_devices()

    def fill_devices(self):
        if self.engine is None or self.devices is None:
            return
        current = self.engine.get("device")
        self.device_box.clear()
        self.device_box.addItem("Windows' default output", None)
        for name in self.devices:
            self.device_box.addItem(name, name)
        self.device_box.addItem("None (a silent clock, for tests)", "null")
        if current:
            index = self.device_box.findData(current)
            if index < 0:   # a part of a name, as config.json allows
                index = next((n for n in range(1, self.device_box.count())
                              if current.lower() in (self.device_box.itemText(n) or "").lower()), -1)
            if index < 0:
                self.device_box.addItem(f"{current} (not found now)", current)
                index = self.device_box.count() - 1
            self.device_box.setCurrentIndex(index)
        current = self.engine.get("preview_device")
        self.headphones_box.clear()
        self.headphones_box.addItem("None (recording without hearing the songs)", None)
        for name in self.devices:
            self.headphones_box.addItem(name, name)
        if current:
            index = self.headphones_box.findData(current)
            if index < 0:
                index = next((n for n in range(1, self.headphones_box.count())
                              if current.lower() in (self.headphones_box.itemText(n) or "").lower()), -1)
            if index < 0:
                self.headphones_box.addItem(f"{current} (not found now)", current)
                index = self.headphones_box.count() - 1
            self.headphones_box.setCurrentIndex(index)

    def show_restart(self, needed):
        self.restart_note.setText("Saved, not in use yet: restart the engine (File › Restart the engine) "
                                  "for the new output or delay." if needed else "")

    def offer_restart(self):
        """After a new output or delay is saved: restart the engine now so it takes effect (No: it waits for the next
        start, the Output page says so)."""
        answer = QMessageBox.question(
            self.window if not self.isVisible() else self, "Restart to use the new output",
            "The new sound output is saved, but it takes effect only when the engine restarts.\n\n"
            "Restart it now? The station is silent for a few seconds; if it was playing it plays on.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
        if answer == QMessageBox.StandardButton.Yes:
            self.window.restart_engine(ask=False)

    # --- saving ---

    def apply(self, close):
        settings = dict(self.window.window_settings)
        settings.update(show_splash=self.show_splash.isChecked(), ask_before_close=self.ask_close.isChecked(),
                        engine_with_window=self.engine_with_window.isChecked(), close_to_tray=self.close_to_tray.isChecked(),
                        restart_window=self.restart_window.isChecked(),
                        confirm_stop=self.confirm_stop.isChecked(), confirm_clear_queue=self.confirm_clear_queue.isChecked(),
                        confirm_delete_event=self.confirm_delete_event.isChecked(), event_alert_seconds=self.event_alert.value(),
                        show_scripts=self.show_scripts.isChecked(), script_mic=self.script_mic.isChecked(),
                        missed_line=self.missed_line.isChecked(),
                        script_dip=self.script_dip.isChecked(), script_dip_db=self.script_dip_db.value(),
                        theme=self.theme_box.currentData(), check_updates=self.check_updates.isChecked(),
                        update_address=self.update_address.text().strip() or updates.DEFAULT_ADDRESS)
        theme_changed = settings["theme"] != self.saved_window["theme"]
        self.window.save_window_settings(settings)
        self.saved_window = dict(settings)
        self.apply_start_with_windows()
        self.apply_connection()
        self.apply_online()
        self.apply_backup()
        self.apply_recordings()

        def after(answer, error):
            if error:
                self.note.setText(f"⚠ {error}")
                QMessageBox.warning(self, "Options", f"The engine didn't take the sound settings: {error}")
                return
            self.engine = answer
            self.show_restart(answer.get("restart_needed"))
            self.note.setText("Saved")
            self.window.refresh_status()
            if close:
                self.accept()
            if theme_changed:
                self.window.offer_reopen()
            if output_changed and answer.get("restart_needed"):
                self.offer_restart()

        # the outputs as chosen; the lists not filled yet (the cards still being read) keep the engine's own (an empty
        # list read as "Windows' default output" and changed the station's card)
        device = self.device_box.currentData() if self.device_box.count() else (self.engine or {}).get("device")
        preview = self.headphones_box.currentData() if self.headphones_box.count() else (self.engine or {}).get("preview_device")
        # the sound card or its delay changed: used only once the engine starts again (asked after saving)
        output_changed = self.engine is not None and (
            (device or None) != (self.engine.get("device") or None)
            or self.delay.value() != int(round(self.engine.get("output_delay_ms") or 0)))

        if self.engine is not None:
            body = {"resume_on_start": self.resume.isChecked(), "keep_awake": self.keep_awake.isChecked(), "device": device, "preview_device": preview,
                    "output_delay_ms": self.delay.value(), "crossfade_seconds": self.crossfade.value(),
                    "trim_silence": self.trim.isChecked(), "silence_db": self.trim_level.value(),
                    "normalize_loudness": self.normalize.isChecked(), "loudness_target": self.target.value(),
                    "limiter": self.limiter.isChecked(), "processor": self.processor.currentData(), "auto_mix": self.auto_mix.isChecked(),
                    "auto_mix_db": self.auto_mix_db.currentData(),
                    "intro_overlap": self.intro_overlap.value(), "resume_after_break": self.resume_after_break.isChecked(),
                    "break_check_minutes": self.break_check.value(), "break_check_alert": self.break_check_alert.isChecked()}
            self.window.api.call("POST", "/settings", body, after)
        else:
            after({}, None)


def online_status_text(state):
    """RadiQ Online's link in a line or two (Options and the main window's light share it)."""
    if not state.get("enabled"):
        return f"<span style='color:{theme.TEXT_DIM}'>○ Not linked: the ads come from RadiQ Bridge, if it is used.</span>"
    when = (state.get("last_sync") or "")[11:16]
    lines = []
    if state.get("syncing"):
        lines.append(f"<span style='color:{theme.CYAN}'>⟳ Syncing with RadiQ Online…</span>")
    elif state.get("error"):
        lines.append(f"<span style='color:{theme.AMBER}'>⚠ {state['error']}</span>"
                     + (f"<br>The breaks from the last sync ({when}) still air." if when else ""))
    elif state.get("connected"):
        lines.append(f"<span style='color:{theme.GREEN}'>● Linked: last sync {when}</span>"
                     + (f" — {state['message']}" if state.get("message") else ""))
    else:
        lines.append(f"<span style='color:{theme.TEXT_DIM}'>○ Linked, not synced yet</span>")
    booked, ready = state.get("ads_booked"), state.get("ads_booked_ready")
    ads = (f"booked this week {ready} of {booked} on this PC ({state.get('ads', 0)} ads in all)" if booked is not None
           else f"ads ready {state.get('ads_ready', 0)} of {state.get('ads', 0)}")
    lines.append(f"Breaks: {state.get('breaks_today', 0)} today, {state.get('breaks_tomorrow', 0)} tomorrow · "
                 f"{state.get('clients', 0)} clients · {ads}")
    program = state.get("program_now")
    if program:
        who = ", ".join(program.get("presenters") or [])
        lines.append(f"On air now: {program.get('name')} ({program.get('start', '')[:5]} – {program.get('end', '')[:5]})"
                     + (f", {who}" if who else ""))
    if state.get("missing"):
        lines.append(f"<span style='color:{theme.AMBER}'>Not ready (left out of their breaks): "
                     f"{', '.join(state['missing'][:5])}{'…' if len(state['missing']) > 5 else ''}</span>")
    if state.get("plays_waiting"):
        lines.append(f"{state['plays_waiting']} plays waiting to be sent")
    if state.get("desktop_events_off"):
        lines.append(f"RadiQ Bridge's events turned off: {state['desktop_events_off']}")
    return "<br>".join(lines)
