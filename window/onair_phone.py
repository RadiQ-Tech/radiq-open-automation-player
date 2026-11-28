"""RadiQ OnAir, the station's studio phone, as RadiQ Player sees it (like RadiQ Desktop's Tools › OnAir Phone).

The phone and this PC never talk directly: the phone sends listeners' SMS and calls, and a health report, to RadiQ
Online; the player asks RadiQ Online for them through the engine (/api/online/phone/..., the key stays there).
Pairing: the station accepts the OnAir Phone terms once, then a QR code holds RadiQ Online's address and a one-time
code. Client SMS: RadiQ Online sends each client an SMS from the phone a few minutes before their ad; the engine tells
it when each break is really expected (phone/sms-jobs/correct), so the SMS goes on time.

The text helpers are RadiQ Desktop's (Controllers/studio_phone.py), so both say the same things.
"""
from collections import deque
from datetime import datetime, timedelta
from html import escape

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
                             QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QTableWidget,
                             QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

import theme

LOW_BATTERY = 20
FEED_OVERLAP = timedelta(seconds=2)
RING_FRESH = timedelta(seconds=90)
SMS_REPORTS = ("sms.sent", "sms.delivered", "sms.failed")
GSM_CHARACTERS = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                     "ÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà^{}\\[~]|€")


# --- text (as RadiQ Desktop's) ---

def parse_time(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def local(text):
    at = parse_time(text)
    return at.astimezone() if at and at.tzinfo else at


def last_seen_text(device, now=None):
    seen = parse_time(device.get("last_seen_at"))
    if not seen:
        return "never seen"
    now = now or datetime.now(seen.tzinfo)
    minutes = int((now - seen).total_seconds() // 60)
    at = seen.astimezone() if seen.tzinfo else seen
    if minutes < 1:
        return "seen just now"
    if minutes < 60:
        return f"last seen {minutes} min ago"
    if at.date() == datetime.now().date():
        return f"last seen at {at:%H:%M}"
    return f"last seen {at:%d %b %H:%M}"


def problems(device):
    status = device.get("status") or {}
    found = []
    battery, charging = status.get("battery"), status.get("charging")
    if isinstance(battery, int) and battery <= LOW_BATTERY and not charging:
        found.append(f"battery low ({battery}%)")
    elif charging is False:
        found.append("not charging")
    found += [str(p).replace("_", " ") for p in status.get("problems") or []]
    outbox = status.get("outbox")
    if isinstance(outbox, int) and outbox > 0:
        found.append(f"{outbox} waiting to send")
    return found


def health_text(device):
    status = device.get("status") or {}
    parts = []
    battery = status.get("battery")
    if isinstance(battery, int):
        parts.append(f"battery {battery}%" + (", charging" if status.get("charging") else ""))
    if isinstance(status.get("signal"), int):
        parts.append(f"signal {status['signal']}/4")
    if status.get("network"):
        parts.append(str(status["network"]))
    recordings = status.get("recordings") or {}
    if recordings.get("on"):
        waiting = recordings.get("waiting") or 0
        parts.append("recordings on" + (f", {waiting} waiting" if waiting else ""))
    sms = status.get("sms") or {}
    if sms.get("waiting"):
        next_at = local(sms.get("next_at"))
        parts.append(f"client SMS: {sms['waiting']} waiting" + (f", next {next_at:%H:%M}" if next_at else ""))
    version = status.get("version") or device.get("app_version")
    if version:
        parts.append(f"app {version}")
    return " · ".join(parts)


def phone_name(device):
    return device.get("name") or (device.get("status") or {}).get("model") or "OnAir Phone"


def light(devices):
    """The bottom bar's light: (kind ok/warn/error, text, tip), or None when no phone is paired."""
    if not devices:
        return None
    online = [d for d in devices if d.get("online")]
    if not online:
        newest = devices[0]
        return ("error", "OnAir Phone: silent",
                f"{phone_name(newest)}: {last_seen_text(newest)}. Check that RadiQ OnAir runs and has internet.")
    lines, first = [], None
    for device in online:
        found = problems(device)
        first = first or (found[0] if found else None)
        health = health_text(device)
        lines.append(f"{phone_name(device)}: " + (", ".join(found) if found else "online") + (f" ({health})" if health else ""))
    if first:
        return "warn", f"OnAir Phone: {first}", "\n".join(lines)
    return "ok", "OnAir Phone", "\n".join(lines)


def caller(event):
    number = event.get("number") or "unknown number"
    name = event.get("client") if event.get("type") in SMS_REPORTS else event.get("listener")
    return f"{name} ({number})" if name else number


def sms_report_text(event):
    ad = event.get("ad") or "their ad"
    kind = event.get("type")
    if kind == "sms.delivered":
        return f"Client SMS delivered: {ad}"
    if kind == "sms.failed":
        return f"Client SMS not sent ({event.get('reason') or 'failed'}): {ad}"
    return f"Client SMS sent: {ad}"


def duration_text(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


def call_text(event):
    if event.get("type") == "call.ringing":
        return "Ringing"
    if event.get("type") == "call.recording":
        return f"Recording ({duration_text(event.get('duration_s'))})"
    direction, answered = event.get("direction"), event.get("answered")
    if direction == "outgoing":
        return f"Outgoing call, {duration_text(event.get('duration_s'))}" if answered else "Outgoing call, not answered"
    if direction == "rejected":
        return "Rejected call"
    if direction == "missed" or not answered:
        return "Missed call"
    return f"Incoming call, {duration_text(event.get('duration_s'))}"


def columns(event):
    if event.get("type") == "sms.received":
        return caller(event), (event.get("text") or "").strip()
    if event.get("type") in SMS_REPORTS:
        return caller(event), sms_report_text(event)
    return caller(event), call_text(event)


def describe(event):
    who, what = columns(event)
    kind = event.get("type")
    if kind == "sms.received":
        return f"SMS from {who}: {what}" if what else f"SMS from {who}"
    if kind == "call.ringing":
        return f"Phone ringing: {who}"
    if kind in SMS_REPORTS:
        return sms_report_text(event).replace("Client SMS", f"SMS to {who}", 1)
    if kind == "call.recording":
        return f"Recording of the call with {who} ({duration_text(event.get('duration_s'))})"
    seconds = duration_text(event.get("duration_s"))
    return {"Missed call": f"Missed call from {who}", "Rejected call": f"Rejected call from {who}",
            "Outgoing call, not answered": f"Call to {who}, not answered"}.get(what) or (
        f"Call to {who}, {seconds}" if event.get("direction") == "outgoing" else f"Call from {who}, {seconds}")


def ringing_now(event, now=None):
    if event.get("type") != "call.ringing":
        return False
    at = local(event.get("at"))
    now = now or datetime.now().astimezone()
    return at is not None and at.tzinfo is not None and now - at <= RING_FRESH


def recent(event, seconds):
    """It happened in the last `seconds` (by the phone's time)."""
    at = local(event.get("at"))
    return at is not None and at.tzinfo is not None and datetime.now().astimezone() - at <= timedelta(seconds=seconds)


def times(count):
    return "once" if count == 1 else "twice" if count == 2 else f"{count} times"


def call_history(event):
    calls, sms = event.get("calls_week"), event.get("sms_week")
    if calls is None:
        return ""
    sms_text = f"sent {sms} SMS" if sms else ""
    if not calls:
        return f"First call this week, {sms_text}" if sms_text else "First call this week"
    return f"Called {times(calls)}{' and ' + sms_text if sms_text else ''} this week"


def same_call(ringing, ended):
    if not ringing or ended.get("type") != "call.ended" or ended.get("number") != ringing.get("number"):
        return False
    rang, started = local(ringing.get("at")), local(ended.get("at"))
    return rang is None or started is None or started >= rang - timedelta(seconds=30)


def sms_parts(text):
    """(characters, SMS it takes): 160 / 153 a part in GSM characters, 70 / 67 in Unicode."""
    text = text or ""
    single, part = (160, 153) if all(c in GSM_CHARACTERS for c in text) else (70, 67)
    length = len(text)
    if length <= single:
        return length, 1 if length else 0
    return length, -(-length // part)


def render_sms(template, ad="Vodacom Bundles", client="Vodacom", station="", minutes=2, time="08:30"):
    text = template or ""
    for key, value in (("{ad}", ad), ("{client}", client), ("{station}", station), ("{minutes}", str(minutes)), ("{time}", time)):
        text = text.replace(key, value or "")
    return text.strip()


class FeedCursor:
    """Where the last feed check got to (RadiQ Online's own time, never this PC's), so each check gets what's new."""
    LIMIT = 200

    def __init__(self):
        self.since = None
        self.seen = deque(maxlen=1000)

    def query(self):
        if not self.since:
            return f"limit={self.LIMIT}"
        since = parse_time(self.since)
        text = (since - FEED_OVERLAP).isoformat() if since else self.since
        from urllib.parse import quote
        return f"limit={self.LIMIT}&since={quote(text)}"

    def take(self, answer):
        events = [e for e in (answer or {}).get("events") or [] if e.get("id") not in self.seen]
        for event in events:
            self.seen.append(event.get("id"))
        returned = (answer or {}).get("events") or []
        if len(returned) >= self.LIMIT and returned[-1].get("received_at"):
            self.since = returned[-1]["received_at"]
        elif (answer or {}).get("now"):
            self.since = answer["now"]
        return events


# --- the QR code ---

class QrCode(QWidget):
    """The pairing link as a QR code (segno), black on white with its quiet zone."""

    def __init__(self, text=""):
        super().__init__()
        self.setMinimumSize(240, 240)
        self.matrix = []
        self.set_text(text)

    def set_text(self, text):
        self.matrix = []
        if text:
            try:
                import segno
                self.matrix = [list(row) for row in segno.make(text, error="m", micro=False).matrix]
            except Exception:   # noqa: BLE001  (no segno: the code is shown as text below)
                self.matrix = []
        self.update()

    def paintEvent(self, _event):
        if not self.matrix:
            return
        painter = QPainter(self)
        count = len(self.matrix) + 8   # a quiet zone of 4 modules each side
        side = min(self.width(), self.height())
        cell = side / count
        left, top = (self.width() - side) / 2, (self.height() - side) / 2
        painter.fillRect(QRectF(left, top, side, side), QColor("#FFFFFF"))
        for y, row in enumerate(self.matrix):
            for x, dark in enumerate(row):
                if dark:
                    painter.fillRect(QRectF(left + (x + 4) * cell, top + (y + 4) * cell, cell + 0.5, cell + 0.5), QColor("#000000"))
        painter.end()


# --- the window ---

def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.verticalHeader().hide()
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.horizontalHeader().setStretchLastSection(True)
    widget.setWordWrap(True)
    return widget


def fit_columns(widget):
    """Each column but the last as wide as its text; the last fills the rest (resizeColumnsToContents sized the last
    too, and Qt then left it short of the table's edge, the rows ending mid-table)."""
    for column in range(widget.columnCount() - 1):
        widget.resizeColumnToContents(column)


def hint(text):
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


def terms_html(terms):
    """RadiQ Online's terms (PhoneTerms) as HTML: headings, paragraphs, "- " lines as bullets (RadiQ Bridge's)."""
    parts = []
    for section in terms.get("sections") or []:
        parts.append(f"<h3>{escape(section.get('heading') or '')}</h3>")
        bullets = []
        for paragraph in section.get("body") or []:
            if paragraph.startswith("- "):
                bullets.append(f"<li>{escape(paragraph[2:])}</li>")
                continue
            if bullets:
                parts.append(f"<ul>{''.join(bullets)}</ul>")
                bullets = []
            parts.append(f"<p>{escape(paragraph)}</p>")
        if bullets:
            parts.append(f"<ul>{''.join(bullets)}</ul>")
    return "".join(parts)


def accepted_text(accepted):
    """"Accepted by Amina (Station manager) on 21 Oct 2026, version 2026-10-21"."""
    if not accepted:
        return ""
    try:
        at = datetime.fromisoformat(accepted.get("at")).astimezone().strftime("%d %b %Y")
    except (TypeError, ValueError):
        at = ""
    who = accepted.get("by") or "someone"
    if accepted.get("role"):
        who += f" ({accepted['role']})"
    return f"Accepted by {who}" + (f" on {at}" if at else "") + f", version {accepted.get('version')}"


class OnAirTermsDialog(QDialog):
    """The OnAir Phone terms (RadiQ Bridge's window). To accept, before the station's first phone is paired and again
    when they change: the person's name and role and a tick, for the station. Or just to read, once accepted."""

    def __init__(self, parent, terms, station="", read_only=False):
        super().__init__(parent)
        self.terms = terms
        self.setWindowTitle("OnAir Phone - Terms and privacy")
        self.resize(680, 720)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(10)
        station = station or "the station"
        title = QLabel(escape(terms.get("title") or "Terms and privacy"))
        title.setStyleSheet("font-size: 15pt; font-weight: 700;")
        layout.addWidget(title)
        intro = ("These terms say what OnAir Phone collects, how it's kept, and what the station must do - for "
                 "example tell callers when calls are recorded.")
        if not read_only:
            intro += f" Someone responsible for {station} reads and accepts them before its first phone is paired."
        layout.addWidget(hint(intro))
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        # the Help windows' look (the stylesheet leaves text browsers white)
        self.text.setStyleSheet(f"QTextBrowser {{ background: {theme.PANEL}; color: {theme.TEXT}; border: 1px solid {theme.LINE};"
                                f" border-radius: 8px; padding: 12px 18px; }}")
        self.text.setHtml(terms_html(terms))
        layout.addWidget(self.text, 1)
        accepted = terms.get("accepted")
        buttons = QHBoxLayout()
        buttons.addStretch()
        if read_only or terms.get("current"):
            done = hint(accepted_text(accepted) or "Accepted.")
            done.setStyleSheet(f"color:{theme.GREEN};")
            layout.addWidget(done)
            close = QPushButton("Close")
            close.clicked.connect(self.reject)
            buttons.addWidget(close)
            self.name = self.role = self.agree = self.accept_button = None
        else:
            if accepted:
                layout.addWidget(hint(f"These terms have changed since they were accepted ({accepted_text(accepted)})."))
            form = QFormLayout()
            self.name = QLineEdit()
            self.name.setPlaceholderText("Full name")
            self.role = QLineEdit()
            self.role.setPlaceholderText("e.g. Station manager")
            form.addRow("Your name", self.name)
            form.addRow("Your role", self.role)
            layout.addLayout(form)
            self.agree = QCheckBox(f"I have read these terms and accept them on behalf of {station}")
            layout.addWidget(self.agree)
            self.accept_button = QPushButton("Accept")
            self.accept_button.setObjectName("primary")
            self.accept_button.setEnabled(False)
            self.accept_button.clicked.connect(self.accept)
            cancel = QPushButton("Cancel")
            cancel.clicked.connect(self.reject)
            buttons.addWidget(self.accept_button)
            buttons.addWidget(cancel)
            self.name.textChanged.connect(self.update_button)
            self.agree.toggled.connect(self.update_button)
        layout.addLayout(buttons)

    def update_button(self):
        self.accept_button.setEnabled(len(self.name.text().strip()) >= 2 and self.agree.isChecked())

    def accepted_by(self):
        return (self.name.text().strip(), self.role.text().strip()) if self.name else ("", "")


class OnAirPhoneDialog(QDialog):
    """Settings › OnAir Phone: the paired phones (pair with a QR code after the terms, unpair) and the client SMS before
    their ads (its wording and today's). Listeners' SMS and calls are in Tools › Messages (messages_window.py)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.api = window.api
        self.setWindowTitle("OnAir Phone")
        self.resize(900, 760)   # room for today's client SMS under their settings
        layout = QVBoxLayout(self)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        # not linked: what OnAir Phone needs, and the next step (the phone talks to RadiQ Online, never to this PC)
        self.link_banner = QFrame()
        self.link_banner.setObjectName("link_banner")
        self.link_banner.setStyleSheet(f"QFrame#link_banner {{ background: {theme.CARD}; border: 1px solid {theme.LINE}; "
                                       f"border-left: 3px solid {theme.AMBER}; border-radius: 8px; }}")
        banner = QHBoxLayout(self.link_banner)
        banner.setContentsMargins(12, 10, 10, 10)
        banner.setSpacing(10)
        self.link_text = QLabel("<b>Link this player to RadiQ Online first.</b> The studio phone sends listeners' SMS and calls "
                                "to the station's RadiQ Online account, and the player gets them from there: a phone can be "
                                "paired once the player is linked to it.")
        self.link_text.setWordWrap(True)
        self.link_text.setTextFormat(Qt.TextFormat.RichText)
        self.link_text.setStyleSheet("border: none; background: transparent;")
        banner.addWidget(self.link_text, 1)
        steps = QVBoxLayout()
        steps.setSpacing(4)
        self.link_button = QPushButton("Link this player…")
        self.link_button.setObjectName("primary")
        self.link_button.setToolTip("The station has a RadiQ Online account: its account id and API key (Options › RadiQ Online)")
        self.link_button.clicked.connect(self.link_online)
        self.join_button = QPushButton("Join RadiQ Online…")
        self.join_button.setToolTip("No account yet: the plans, and a request for the station's account")
        self.join_button.clicked.connect(self.join_online)
        steps.addWidget(self.link_button)
        steps.addWidget(self.join_button)
        banner.addLayout(steps)
        self.link_banner.hide()
        layout.addWidget(self.link_banner)
        self.linked = None   # not known until the engine says (check_link)
        self.tabs = QTabWidget()
        # pairing first: the messages and calls come from a paired phone
        self.phones_page = self.build_phones()
        self.tabs.addTab(self.phones_page, "Phones")
        self.tabs.addTab(self.build_sms(), "Client SMS")
        layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self.pairing_left = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.ticks = 0
        self.check_link()

    # --- RadiQ Online linked? ---

    def check_link(self):
        """The engine's RadiQ Online link: the phones and client SMS are only asked for once it is linked."""
        def got(answer, error):
            state = (answer or {}).get("state") if isinstance(answer, dict) else None
            if error:
                self.status.setText(f"<span style='color:{theme.AMBER}'>⚠ The engine didn't answer: {error}</span>")
                return
            self.apply_link(bool(state and state.get("enabled")))

        self.api.call("GET", "/online", done=got)

    def apply_link(self, linked):
        first = self.linked is None
        changed = linked != self.linked
        self.linked = linked
        self.link_banner.setVisible(not linked)
        for widget in (self.pair_button, self.terms_link):
            widget.setEnabled(linked)
        if not linked:
            self.unpair_button.setEnabled(False)
        self.tabs.setTabEnabled(1, linked)   # Client SMS: RadiQ Online sends them from the phone
        if not linked:
            self.tabs.setCurrentWidget(self.phones_page)
            self.status.setText(f"<span style='color:{theme.AMBER}'>○ Not linked to RadiQ Online: no phone can be paired yet</span>")
            self.phones_note.setText("Link this player to the station's RadiQ Online account (above), then Pair a phone.")
        elif changed:
            if not first:
                self.phones_note.setText("✓ Linked to RadiQ Online: Pair a phone, and scan the code with RadiQ OnAir.")
            self.load_phones()
            self.load_sms()

    def link_online(self):
        """Options › RadiQ Online (the account id and key), then the link checked again."""
        self.window.show_options("RadiQ Online")
        self.check_link()

    def join_online(self):
        self.window.show_join()
        self.check_link()

    # --- phones ---

    def build_phones(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        left = QVBoxLayout()
        self.phones_table = table(["Phone", "State", "Health"])
        left.addWidget(self.phones_table, 1)
        row = QHBoxLayout()
        self.pair_button = QPushButton("Pair a phone…")
        self.pair_button.setObjectName("primary")
        self.pair_button.clicked.connect(self.pair)
        self.unpair_button = QPushButton("Unpair")
        self.unpair_button.setToolTip("A lost or replaced phone stops being accepted by RadiQ Online")
        self.unpair_button.clicked.connect(self.unpair)
        row.addWidget(self.pair_button)
        row.addWidget(self.unpair_button)
        row.addStretch()
        # the OnAir Phone terms: what's collected, and the station's duties (e.g. telling callers about recordings)
        self.terms_link = QLabel(f"<a href='#' style='color:{theme.CYAN}; text-decoration:none;'>Terms and privacy ›</a>")
        self.terms_link.linkActivated.connect(lambda _href: self.show_terms())
        row.addWidget(self.terms_link)
        left.addLayout(row)
        self.phones_note = hint("Install RadiQ OnAir on the studio phone, then Pair a phone and scan the code with it. "
                                "The phone sends listeners' SMS and calls to RadiQ Online; they show in Tools › Messages.")
        left.addWidget(self.phones_note)
        layout.addLayout(left, 3)
        self.pairing = QWidget()
        side = QVBoxLayout(self.pairing)
        self.qr = QrCode()
        side.addWidget(self.qr, 1)
        self.pair_code = QLabel("")
        self.pair_code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pair_code.setStyleSheet("font-size: 16pt; font-weight: 700; letter-spacing: 2px;")
        self.pair_code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.pair_code)
        self.pair_left = hint("")
        self.pair_left.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.pair_left)
        self.pairing.hide()
        layout.addWidget(self.pairing, 2)
        self.terms_dialog = None
        return page

    def load_phones(self):
        self.api.call("GET", "/online/phone/status", done=self.phones_loaded, timeout=30000)

    def phones_loaded(self, answer, error):
        if error:
            self.status.setText(f"<span style='color:{theme.AMBER}'>⚠ {error}</span>")
            return
        devices = (answer or {}).get("devices") or []
        self.devices = devices
        self.phones_table.setRowCount(len(devices))
        for r, d in enumerate(devices):
            found = problems(d) if d.get("online") else []
            state = ("online" if not found else ", ".join(found)) if d.get("online") else last_seen_text(d)
            for c, text in enumerate([phone_name(d), state, health_text(d)]):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, d.get("device_id"))
                item.setForeground(QColor(theme.GREEN if d.get("online") and not found else theme.AMBER if d.get("online") else theme.RED))
                self.phones_table.setItem(r, c, item)
        fit_columns(self.phones_table)
        self.unpair_button.setEnabled(bool(devices))
        shown = light(devices)
        colour = {"ok": theme.GREEN, "warn": theme.AMBER, "error": theme.RED}.get(shown[0]) if shown else theme.TEXT_DIM
        self.status.setText(f"<span style='color:{colour}'>● {shown[1]}</span>" if shown else
                            f"<span style='color:{theme.TEXT_DIM}'>○ No phone paired yet</span>")
        if self.pairing.isVisible() and any(parse_time(d.get("paired_at")) and parse_time(d.get("paired_at")) > self.pairing_started for d in devices):
            self.pairing.hide()
            self.phones_note.setText("✓ The phone is paired")

    def station(self):
        return getattr(self.window, "station_name", None) or "the station"

    def pair(self):
        """Pair a phone: RadiQ Online linked first; the terms (as RadiQ Bridge: accepted once, and again when they change),
        then the code."""
        self.tabs.setCurrentWidget(self.phones_page)
        if not self.linked:
            self.apply_link(False)
            return
        self.phones_note.setText("Checking the OnAir Phone terms…")

        def got(terms, error):
            if error or not isinstance(terms, dict):
                self.phones_note.setText(f"⚠ The terms didn't come: {error or 'no answer'}")
                return
            if terms.get("current"):
                self.request_code()
                return
            self.ask_terms(terms, then_pair=True)

        self.api.call("GET", "/online/phone/station-terms", done=got, timeout=30000)

    def ask_terms(self, terms, then_pair=False):
        """The terms window to accept (opened, not exec'd). Accepted: sent to RadiQ Online, then the code."""
        dialog = OnAirTermsDialog(self, terms, self.station())
        self.terms_dialog = dialog

        def accepted():
            name, role = dialog.accepted_by()
            self.phones_note.setText("Saving the acceptance…")

            def done(_answer, error):
                if error:
                    self.phones_note.setText(f"⚠ Not accepted: {error}")
                    return
                if then_pair:
                    self.request_code()
                else:
                    self.phones_note.setText("Thank you - the OnAir Phone terms are accepted.")

            self.api.call("POST", "/online/phone/station-terms", {"version": terms.get("version"), "accepted_by": name,
                                                                 "role": role or None}, done, timeout=30000)

        def refused():
            if then_pair:
                self.phones_note.setText("Not paired: the station accepts the OnAir Phone terms before its first phone.")

        dialog.accepted.connect(accepted)
        dialog.rejected.connect(refused)
        dialog.open()

    def show_terms(self):
        """Terms and privacy ›: to read them (accepted), or to accept them (not yet, or changed since)."""
        def got(terms, error):
            if error or not isinstance(terms, dict):
                self.phones_note.setText(f"⚠ The terms didn't come: {error or 'no answer'}")
                return
            if terms.get("current"):
                self.terms_dialog = OnAirTermsDialog(self, terms, self.station(), read_only=True)
                self.terms_dialog.open()
            else:
                self.ask_terms(terms)

        self.api.call("GET", "/online/phone/station-terms", done=got, timeout=30000)

    def request_code(self):
        def got(answer, error):
            if error:
                if "terms" in str(error).lower():
                    self.phones_note.setText("Not paired: the terms must be accepted first.")
                else:
                    QMessageBox.warning(self, "OnAir Phone", f"No pairing code: {error}")
                return
            self.pairing.show()
            self.qr.set_text(answer.get("link") or "")
            self.pair_code.setText(answer.get("code") or "")
            self.pairing_left = int(answer.get("expires_in") or 600)
            self.pairing_started = datetime.now().astimezone()
            self.phones_note.setText("Open RadiQ OnAir on the phone and scan the code (or type the code shown under it).")

        self.api.call("POST", "/online/phone/pairing", {}, got, timeout=30000)

    def unpair(self):
        row = self.phones_table.currentRow()
        item = self.phones_table.item(row if row >= 0 else 0, 0)
        if not item:
            return
        name, device = item.text(), item.data(Qt.ItemDataRole.UserRole)
        if QMessageBox.question(self, "OnAir Phone", f"Unpair {name}? RadiQ Online stops accepting it; to use it again, "
                                "pair it again.") != QMessageBox.StandardButton.Yes:
            return
        self.api.call("DELETE", f"/online/phone/devices/{device}", None,
                      lambda _a, e: (QMessageBox.warning(self, "OnAir Phone", f"Not unpaired: {e}") if e else self.load_phones()))

    # --- client SMS ---

    def build_sms(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.sms_enabled = QCheckBox("Send each client an SMS from the phone before their ad airs")
        self.sms_minutes = QSpinBox()
        self.sms_minutes.setRange(1, 60)
        self.sms_minutes.setSuffix(" min before")
        self.sms_minutes.setMaximumWidth(160)
        self.sms_language = QComboBox()
        self.sms_language.currentIndexChanged.connect(self.language_changed)
        self.sms_template = QPlainTextEdit()
        self.sms_template.setMaximumHeight(90)
        self.sms_template.setToolTip("Empty: RadiQ's wording (shown faintly) is sent. Type here to send your own.")
        self.sms_template.textChanged.connect(self.show_preview)
        self.sms_preview = hint("")
        layout.addWidget(self.sms_enabled)
        form.addRow("Notice", self.sms_minutes)
        form.addRow("Language", self.sms_language)
        form.addRow("Message", self.sms_template)
        form.addRow("", self.sms_preview)
        layout.addLayout(form)
        row = QHBoxLayout()
        words = hint("{ad} the ad, {client} the client, {station} the station, {minutes} the notice, {time} when it airs. "
                     "The player tells RadiQ Online when each break is really expected, so the SMS goes the set minutes before it.")
        row.addWidget(words, 1)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.clicked.connect(self.save_sms)
        row.addWidget(save, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(row)
        self.sms_note = hint("")
        layout.addWidget(self.sms_note)
        layout.addWidget(QLabel("Today's client SMS"))
        self.jobs_table = table(["Airs", "Client", "Ad", "Number", "How it went"])
        layout.addWidget(self.jobs_table, 1)
        self.sms_settings = None
        return page

    def load_sms(self):
        self.api.call("GET", "/online/phone/sms-settings", done=self.sms_loaded, timeout=30000)
        self.api.call("GET", "/online/phone/sms-jobs", done=self.jobs_loaded, timeout=30000)

    def sms_loaded(self, answer, error):
        if error or not isinstance(answer, dict):
            self.sms_note.setText(f"⚠ {error or 'no settings'}")
            return
        self.sms_settings = answer
        self.sms_enabled.setChecked(bool(answer.get("enabled")))
        self.sms_minutes.setValue(int(answer.get("notice_minutes") or 2))
        self.sms_language.blockSignals(True)
        self.sms_language.clear()
        for code, name in (answer.get("languages") or {"sw": "Kiswahili", "en": "English"}).items():
            self.sms_language.addItem(str(name), code)
        self.sms_language.setCurrentIndex(max(0, self.sms_language.findData(answer.get("language"))))
        self.sms_language.blockSignals(False)
        self.sms_template.setPlainText(answer.get("template") or "" if answer.get("custom") else "")
        self.sms_template.setPlaceholderText((answer.get("defaults") or {}).get(answer.get("language"), ""))
        self.show_preview()

    def language_changed(self, _index):
        if not self.sms_settings:
            return
        code = self.sms_language.currentData()
        default = (self.sms_settings.get("defaults") or {}).get(code, "")
        current = (self.sms_settings.get("templates") or {}).get(code, "")
        self.sms_template.setPlainText(current if current and current != default else "")
        self.sms_template.setPlaceholderText(default)

    def show_preview(self):
        if not self.sms_settings:
            return
        own = bool(self.sms_template.toPlainText().strip())
        wording = ("Your own wording." if own else
                   "RadiQ's wording (shown faintly): type in the box to send your own; empty it to go back.")
        template = self.sms_template.toPlainText().strip() or self.sms_template.placeholderText()
        text = render_sms(template, station=self.sms_settings.get("station") or "", minutes=self.sms_minutes.value())
        length, count = sms_parts(text)
        self.sms_preview.setText(wording + chr(10) + f"A client gets: “{text}”  ({length} characters, {count} SMS)")

    def save_sms(self):
        body = {"enabled": self.sms_enabled.isChecked(), "notice_minutes": self.sms_minutes.value(),
                "language": self.sms_language.currentData() or "sw", "template": self.sms_template.toPlainText().strip() or None}

        def done(answer, error):
            if error:
                self.sms_note.setText(f"⚠ {error}")
                return
            self.sms_loaded(answer, None)
            self.sms_note.setText("Saved: the phone follows at once")

        self.api.call("PUT", "/online/phone/sms-settings", body, done, timeout=30000)

    def jobs_loaded(self, answer, error):
        if error:
            return
        jobs = (answer or {}).get("jobs") or []
        self.jobs_table.setRowCount(len(jobs))
        upcoming = None   # the first SMS for an ad still to air: the list opens there, not at the morning's
        for r, j in enumerate(jobs):
            at = local(j.get("air_at"))
            # RadiQ Online's states (queued, on_phone, sent, delivered, failed, missed, cancelled) in words
            state = {"delivered": "Delivered", "sent": "Sent", "failed": f"Not sent ({j.get('reason') or 'failed'})",
                     "queued": "Waiting for the phone", "pending": "Waiting for the phone",
                     "on_phone": "On the phone, to send at its time",
                     "missed": f"Not sent: {j.get('reason') or 'the phone did not send it in time'}",
                     "cancelled": "Cancelled (the ad left the break)"}.get(j.get("status"), j.get("status") or "")
            if j.get("corrected"):
                state += " · time corrected"
            if upcoming is None and at and at.replace(tzinfo=None) >= datetime.now() - timedelta(minutes=10):
                upcoming = r
            colour = {"delivered": theme.GREEN, "failed": theme.RED, "missed": theme.RED, "cancelled": theme.TEXT_DIM}.get(j.get("status"))
            for c, text in enumerate([at.strftime("%H:%M") if at else "", j.get("client") or "", j.get("ad") or "",
                                      j.get("number") or "", state]):
                item = QTableWidgetItem(text)
                if c == 4 and colour:
                    item.setForeground(QColor(colour))
                self.jobs_table.setItem(r, c, item)
        fit_columns(self.jobs_table)
        target = upcoming if upcoming is not None else len(jobs) - 1   # none still to air: the latest
        if target >= 0:
            # once the table is laid out (scrolling before it is drawn does nothing)
            QTimer.singleShot(0, lambda: self.jobs_table.item(target, 0) and self.jobs_table.scrollToItem(
                self.jobs_table.item(target, 0), QAbstractItemView.ScrollHint.PositionAtTop))

    # --- each second ---

    def tick(self):
        self.ticks += 1
        if self.pairing_left > 0:
            self.pairing_left -= 1
            self.pair_left.setText(f"The code works for {self.pairing_left // 60}:{self.pairing_left % 60:02d} more")
            if self.pairing_left == 0:
                self.qr.set_text("")
                self.pair_code.setText("")
                self.pair_left.setText("The code expired: Pair a phone for a new one")
        if not self.linked:
            if self.ticks % 10 == 0:
                self.check_link()   # linked meanwhile (from the main window's Settings, say)
            return
        if self.ticks % 15 == 0:
            self.load_phones()
        if self.ticks % 60 == 0:
            self.api.call("GET", "/online/phone/sms-jobs", done=self.jobs_loaded, timeout=30000)

    def closeEvent(self, event):
        self.timer.stop()
        super().closeEvent(event)
