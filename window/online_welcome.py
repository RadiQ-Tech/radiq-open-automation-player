"""The "Connected to RadiQ Online" window: shown once per RadiQ Online account, the first time this player is linked
to it and the station's profile arrives (the main window's `watch_first_link`). Like RadiQ Bridge's first connection
window, but the player fetches everything by itself and is the radio player: so the first sync is followed line by line
(GET /api/online's `step` and `downloads`), then what is needed to air the breaks, and where to go next."""
import html
from datetime import date

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import theme
from options import group, hint

# the sync's steps in their order (online.rs `fetch`), and the line each one fills
STEPS = ["profile", "clients", "ads", "week", "programs", "downloads"]
LINES = ["profile", "clients", "ads", "breaks", "programs"]
# the breaks are made from the week once the ads are on this PC: at the sync's end
BUSY_IN = {"profile": ("profile",), "clients": ("clients",), "ads": ("ads", "downloads"), "breaks": ("week", "downloads"), "programs": ("programs",)}
DONE_AFTER = {"profile": "profile", "clients": "clients", "ads": "downloads", "breaks": "downloads", "programs": "programs"}


def line_text(kind, text):
    mark, colour = {"ok": ("✓", theme.GREEN), "busy": ("⟳", theme.CYAN), "wait": ("○", theme.TEXT_DIM),
                    "warn": ("⚠", theme.AMBER), "error": ("⚠", theme.RED)}[kind]
    return f"<span style='color:{colour}'>{mark}</span>&nbsp; {text}"


def sync_lines(state, profile):
    """Each line of the first sync as (kind, text), from GET /api/online's state and the profile."""
    syncing = bool(state.get("syncing"))
    step = state.get("step")
    finished = not syncing and bool(state.get("last_sync"))
    done_steps = STEPS[:STEPS.index(step)] if syncing and step in STEPS else (STEPS if finished else [])
    lines = {}
    for key in LINES:
        done = DONE_AFTER[key] in done_steps or (key == "profile" and bool(profile))
        busy = syncing and step in BUSY_IN[key]
        lines[key] = ("ok" if done else "busy" if busy else "wait", "")
    name = (profile or {}).get("name") or state.get("station")
    lines["profile"] = (lines["profile"][0], f"The station's profile: <b>{html.escape(name)}</b>" if name and lines["profile"][0] == "ok"
                        else "The station's profile and logo")
    if lines["clients"][0] == "ok":
        count = state.get("clients", 0)
        lines["clients"] = ("ok", f"{count} client{'s' if count != 1 else ''}, the ads' advertisers")
    else:
        lines["clients"] = (lines["clients"][0], "The clients")
    downloads = state.get("downloads")
    ads, ready, missing = state.get("ads", 0), state.get("ads_ready", 0), state.get("missing") or []
    if lines["ads"][0] == "busy":
        text = (f"Downloading the ads' audio: {downloads[0]} of {downloads[1]}" if downloads
                else "The ads (their audio follows)")
    elif lines["ads"][0] == "ok":
        if missing:
            lines["ads"] = ("warn", "")
            shown = ", ".join(html.escape(m) for m in missing[:4]) + ("…" if len(missing) > 4 else "")
            text = (f"{ready} of {ads} ads ready. Not ready yet, left out of their breaks: {shown} "
                    "(tried again at each sync)")
        else:
            text = f"{ads} ads ready on this PC" if ads else "No ads in RadiQ Online yet"
    else:
        text = "The ads and their audio"
    lines["ads"] = (lines["ads"][0], text)
    if lines["breaks"][0] == "ok":
        nxt = state.get("next_break")
        text = f"Breaks: {state.get('breaks_today', 0)} today, {state.get('breaks_tomorrow', 0)} tomorrow"
        if nxt:
            day = "" if nxt["at"][:10] == date.today().isoformat() else " tomorrow"
            text += f" · the next at <b>{nxt['at'][11:16]}</b>{day} ({nxt['ads']} ad{'s' if nxt['ads'] != 1 else ''})"
        elif not state.get("breaks_today") and not state.get("breaks_tomorrow"):
            lines["breaks"] = ("warn", "")
            text += ": none scheduled in RadiQ Online yet"
    else:
        text = "The week of breaks"
    lines["breaks"] = (lines["breaks"][0], text)
    if lines["programs"][0] == "ok":
        count = state.get("programs", 0)
        now = state.get("program_now")
        text = f"Programs timetable: {count} program{'s' if count != 1 else ''}"
        if now:
            text += f" · on air now: {html.escape(now.get('name') or '')}"
    else:
        text = "The programs timetable"
    lines["programs"] = (lines["programs"][0], text)
    if finished and state.get("desktop_events_off"):
        lines["bridge"] = ("ok", f"RadiQ Bridge's events in this player turned off ({state['desktop_events_off']}), "
                                 "so no ad airs twice")
    return lines


class WelcomeDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.state = {}
        self.profile = None
        self.player_state = None
        self.hard = True
        self.setWindowTitle("Connected to RadiQ Online")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)   # above Options, if it is open
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(10)

        self.logo = QLabel()
        self.logo.setFixedSize(72, 72)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setStyleSheet("background: #ffffff; border-radius: 10px; padding: 4px;")
        self.logo.hide()
        title = QLabel("Connected to RadiQ Online")
        title.setStyleSheet("font-size: 15pt; font-weight: 600;")
        self.subtitle = QLabel("RadiQ Player is now linked to your station.")
        self.subtitle.setWordWrap(True)
        self.subtitle.setTextFormat(Qt.TextFormat.RichText)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch()
        names.addWidget(title)
        names.addWidget(self.subtitle)
        names.addStretch()
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(self.logo)
        top.addLayout(names, 1)
        layout.addLayout(top)
        layout.addWidget(hint("Not your station? Check the account id in Settings › Options › RadiQ Online."))

        self.labels = {}
        for key in LINES + ["bridge"]:
            label = QLabel("")
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.RichText)
            self.labels[key] = label
        self.labels["bridge"].hide()
        self.sync_note = QLabel("")
        self.sync_note.setWordWrap(True)
        self.sync_note.setTextFormat(Qt.TextFormat.RichText)
        self.retry = QPushButton("Try again")
        self.retry.clicked.connect(self.sync_again)
        self.retry.hide()
        layout.addWidget(group("Your station's data", *[self.labels[k] for k in LINES + ["bridge"]], self.sync_note,
                               self.retry))

        self.playing_label = QLabel("")
        self.playing_label.setWordWrap(True)
        self.playing_label.setTextFormat(Qt.TextFormat.RichText)
        self.play_button = QPushButton("Play")
        self.play_button.setIcon(theme.icon("play", theme.TEXT))
        self.play_button.clicked.connect(self.play)
        self.play_button.hide()
        self.hard_label = QLabel("")
        self.hard_label.setWordWrap(True)
        layout.addWidget(group("To air the breaks", self.playing_label, self.play_button, self.hard_label))

        self.ads_button = QPushButton("Ads today")
        self.ads_button.clicked.connect(lambda: self.go(self.window.show_ads_today_tab))
        events = QPushButton("Schedule")
        events.clicked.connect(lambda: self.go(self.window.show_events_tab))
        programs = QPushButton("Programs timetable")
        programs.clicked.connect(lambda: self.go(self.window.show_programs, later=True))
        phone = QPushButton("Pair the OnAir Phone…")
        phone.clicked.connect(lambda: self.go(self.window.show_onair_phone, later=True))
        self.done_button = QPushButton("Done")
        self.done_button.setObjectName("primary")
        self.done_button.setDefault(True)
        self.done_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        for button in (self.ads_button, events, programs, phone):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(self.done_button)
        layout.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    # --- following the first sync ---

    def refresh(self):
        api = self.window.api
        api.call("GET", "/online", done=self.loaded)
        api.call("GET", "/status", done=self.status_loaded)
        if not self.profile or not self.profile.get("logo_file"):
            api.call("GET", "/online/profile", done=self.profile_loaded)

    def loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        self.state = answer.get("state") or {}
        self.hard = answer.get("hard_breaks", True) is not False
        self.show_lines()

    def profile_loaded(self, profile, error):
        if error or not isinstance(profile, dict) or not profile.get("name"):
            return
        self.profile = profile
        slogan = f"<br><i>{html.escape(profile['slogan'])}</i>" if profile.get("slogan") else ""
        self.subtitle.setText(f"RadiQ Player is now linked to <b>{html.escape(profile['name'])}</b>.{slogan}")
        logo = QPixmap(profile.get("logo_file") or "")
        if not logo.isNull():
            self.logo.setPixmap(logo.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
            self.logo.show()
        self.show_lines()

    def status_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            return
        self.player_state = answer.get("state")
        self.show_lines()

    def show_lines(self):
        state = self.state
        for key, (kind, text) in sync_lines(state, self.profile).items():
            self.labels[key].setText(line_text(kind, text))
            self.labels[key].show()
        syncing = bool(state.get("syncing"))
        if syncing:
            note = line_text("busy", "Syncing with RadiQ Online… The first sync downloads every ad's audio, "
                                     "so it can take a few minutes. You can close this window: it carries on.")
        elif state.get("error"):
            note = line_text("error", html.escape(state["error"]) + ". The breaks already on this PC still air.")
        elif state.get("last_sync"):
            note = line_text("ok", f"Your station's data is on this PC ({state['last_sync'][11:16]}). It syncs again "
                                   "by itself every few minutes, and what airs goes back to RadiQ Online as proof of play.")
        else:
            note = line_text("busy", "Starting the first sync…")
        self.sync_note.setText(note)
        self.retry.setVisible(bool(state.get("error")) and not syncing)
        if self.player_state is None:
            self.playing_label.setText("")
        elif self.player_state == "playing":
            self.playing_label.setText(line_text("ok", "The player is playing: the breaks air at their times."))
        else:
            self.playing_label.setText(line_text("warn", "The player isn't playing. Breaks only air while it plays: "
                                                         "press Play when the station is ready."))
        self.play_button.setVisible(self.player_state not in (None, "playing"))
        self.hard_label.setText("Breaks start on the dot: the song on air fades out as the break begins." if self.hard
                                else "Breaks wait for the song on air to end, then start.")
        self.hard_label.setToolTip("Change it in Settings › Options › RadiQ Online")

    def sync_again(self):
        self.window.api.call("POST", "/online/sync", {}, lambda _a, _e: self.refresh())

    def play(self):
        self.window.api.call("POST", "/play", {}, lambda _a, _e: self.refresh())

    # --- where to go next ---

    def go(self, show, later=False):
        """Closes this window and Options (if open), then shows the main window's part asked for."""
        self.accept()
        for widget in self.window.findChildren(QDialog):
            if widget is not self and widget.isVisible() and type(widget).__name__ == "OptionsDialog":
                widget.reject()
        if later:   # a dialog of its own: after these have closed
            QTimer.singleShot(0, show)
        else:
            show()

    def done(self, result):
        self.timer.stop()
        super().done(result)
