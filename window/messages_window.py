"""Tools › Messages: listeners' SMS and calls, for presenters to read in the player instead of on the station's phone
(RadiQ Bridge's Messages window: Dialogs/Tools/messages_window.py and Controllers/listener_messages.py).

Each message is a card - the listener's initials in their own colour, their name and number, when, and the message in
large type - newest at the top. New ones (since the window started) are outlined in cyan until they're clicked, "Mark
all as read" is pressed, or the window is closed; the status bar says how many are waiting. The messages come from the
main window's OnAir Phone feed (`StudioWindow.phone_feed`), so this window only asks for the feed sooner while it is
open. Each message belongs to a programme of RadiQ Online's timetable: the one whose code starts the SMS ("KBS
salamu…"), else the one on air when it came.
"""
import re
import zlib
from datetime import datetime, time, timedelta

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

import onair_phone
import theme

# --- the inbox (RadiQ Bridge's listener_messages) ---

KINDS = {"sms.received": "sms", "call.ended": "call"}
LIMIT = 500                   # the newest kept; older ones drop off the bottom
FILTERS = ("all", "sms", "call")
ALL_PROGRAMMES = "*"
OUTSIDE_PROGRAMMES = ""
ON_AIR = "@on_air"            # the programme box's "On air now"
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# a listener's colour, the same each time for the same number: readable with white initials on any theme
AVATAR_COLOURS = ("#0ea5e9", "#6366f1", "#8b5cf6", "#ec4899", "#f97316", "#14b8a6", "#22c55e", "#eab308",
                  "#3b82f6", "#a855f7")
TEXT_SIZES = (10, 11, 12, 14, 16, 18, 21, 24)     # the message's point size: A- / A+ step through these
DEFAULT_TEXT_SIZE = 12
AVATAR = 40
REFRESH_TIMES_MS = 30000
FEED_MS = 3000                # the feed asked this often while the window is open (else the main window's 10 s)


def event_time(event):
    """When it happened, in local time (aware)."""
    at = onair_phone.parse_time(event.get("at") or event.get("received_at"))
    return at.astimezone() if at else None


class Message:
    """One SMS or call, ready to show."""

    def __init__(self, event, new=False):
        self.event = event
        self.id = event.get("id")
        self.kind = KINDS[event.get("type")]
        self.number = event.get("number") or ""
        self.name = (event.get("listener") or "").strip()
        self.at = event_time(event)
        self.text = (event.get("text") or "").strip() if self.kind == "sms" else onair_phone.call_text(event)
        self.new = new
        self.programme = None
        # a call RadiQ OnAir recorded (said on the call, or by a later "call.recording" event): Play next
        self.recording = self.kind == "call" and bool(event.get("recording"))

    @property
    def missed(self):
        return self.kind == "call" and self.text in ("Missed call", "Rejected call")

    @property
    def sender(self):
        return self.name or self.number or "Unknown number"

    def matches(self, words):
        haystack = f"{self.name} {self.number} {self.text}".lower()
        return all(word in haystack for word in words)


def is_message(event):
    return event.get("type") in KINDS


def sort_key(message):
    return message.at.timestamp() if message.at else 0.0


def in_programme(message, programme):
    if programme == ALL_PROGRAMMES:
        return True
    if programme == OUTSIDE_PROGRAMMES:
        return message.programme is None
    return message.programme is not None and message.programme.key == programme


def parse_clock(value):
    try:
        parts = [int(part) for part in str(value).split(":")[:3]]
        return time(*parts) if len(parts) >= 2 else None
    except (TypeError, ValueError):
        return None


class Programme:
    """A programme of the timetable: name, code, days and hours. One that ends at or before its start runs past
    midnight (22:00-02:00): its early hours count to the day it started."""

    def __init__(self, name, code="", days=(), start=None, end=None):
        self.name = (name or "").strip() or "Programme"
        self.code = (code or "").strip()
        self.key = f"{self.name}|{self.code}"
        if isinstance(days, str):
            days = days.split(",")
        self.days = {day.strip().lower() for day in days or () if day and day.strip()}
        self.start, self.end = parse_clock(start), parse_clock(end)

    @property
    def label(self):
        return f"{self.name} ({self.code})" if self.code else self.name

    def on_air(self, at):
        if self.start is None or self.end is None:
            return False
        clock, day = at.time(), DAYS[at.weekday()]
        if self.start < self.end:
            return day in self.days and self.start <= clock < self.end
        yesterday = DAYS[(at.weekday() - 1) % 7]
        return (day in self.days and clock >= self.start) or (yesterday in self.days and clock < self.end)


class Programmes:
    def __init__(self, programmes):
        self.programmes = list(programmes)
        self.by_code = {p.code.lower(): p for p in self.programmes if p.code}

    def on_air(self, at=None):
        at = (at or datetime.now().astimezone()).astimezone().replace(tzinfo=None)
        return next((p for p in self.programmes if p.on_air(at)), None)

    def of(self, message):
        # an SMS that starts with a programme's code ("KBS salamu...") is for that programme; anything else belongs to
        # the programme on air when it came
        if message.kind == "sms" and self.by_code:
            first = re.split(r"[\s:.,;#\-]+", message.text, maxsplit=1)[0].lower()
            if first in self.by_code:
                return self.by_code[first]
        return self.on_air(message.at) if message.at else None


def programmes_from(answer):
    """GET /api/online/programs' answer as Programmes."""
    found = (answer or {}).get("programs") or [] if isinstance(answer, dict) else []
    return Programmes([Programme(p.get("name"), p.get("code") or "", p.get("days") or [], p.get("start"), p.get("end"))
                       for p in found if isinstance(p, dict)])


class Inbox:
    """The messages, newest first, and which of them are new."""

    def __init__(self, limit=LIMIT, programmes=None):
        self.limit = limit
        self.messages = []
        self.ids = set()
        self.programmes = programmes or Programmes([])

    def set_programmes(self, programmes):
        self.programmes = programmes
        for message in self.messages:
            message.programme = programmes.of(message)

    def add(self, events, new=True):
        """Events from the feed (oldest first); returns the messages added. Ids already seen are skipped. A call's
        recording that comes after the call marks it (`recorded` lists those)."""
        added = []
        self.recorded = []
        for event in events or []:
            if event.get("type") == "call.recording" and event.get("call"):
                for message in self.messages + added:
                    if message.id == event.get("call") and not message.recording:
                        message.recording = True
                        self.recorded.append(message)
                continue
            if not is_message(event) or event.get("id") in self.ids:
                continue
            message = Message(event, new=new)
            message.programme = self.programmes.of(message)
            self.ids.add(message.id)
            added.append(message)
        if added:
            self.messages = sorted(self.messages + added, key=sort_key, reverse=True)
            for dropped in self.messages[self.limit:]:
                self.ids.discard(dropped.id)
            del self.messages[self.limit:]
        return added

    @property
    def unread(self):
        return sum(1 for message in self.messages if message.new)

    def mark_read(self, message_id=None):
        changed = False
        for message in self.messages:
            if message.new and (message_id is None or message.id == message_id):
                message.new = False
                changed = True
        return changed

    def shown(self, kind="all", search="", programme=ALL_PROGRAMMES):
        words = [word for word in (search or "").lower().split() if word]
        return [m for m in self.messages if (kind == "all" or m.kind == kind) and m.matches(words) and in_programme(m, programme)]

    def programme_counts(self):
        counts, order = {}, []
        for message in self.messages:
            key = message.programme.key if message.programme else OUTSIDE_PROGRAMMES
            if key not in counts:
                counts[key] = [message.programme, 0]
                order.append(key)
            counts[key][1] += 1
        return [tuple(counts[key]) for key in order]

    def counts(self):
        return {kind: sum(1 for m in self.messages if kind == "all" or m.kind == kind) for kind in FILTERS}


def initials(name):
    letters = [part[0] for part in name.split() if part and part[0].isalpha()]
    return "".join(letters[:2]).upper()


def avatar_colour(key):
    return AVATAR_COLOURS[zlib.crc32((key or "?").encode("utf-8")) % len(AVATAR_COLOURS)]


def when_text(at, now=None):
    """"Just now", "5 min ago", "2:05 PM", "Yesterday 6:20 PM", "20 Oct 9:15 AM"."""
    if at is None:
        return ""
    now = now or datetime.now().astimezone()
    ago = now - at
    clock = f"{at:%I:%M %p}".lstrip("0")
    if timedelta(0) <= ago < timedelta(minutes=1):
        return "Just now"
    if timedelta(0) <= ago < timedelta(hours=1):
        return f"{int(ago.total_seconds() // 60)} min ago"
    if at.date() == now.date():
        return clock
    if at.date() == (now - timedelta(days=1)).date():
        return f"Yesterday {clock}"
    return f"{at:%d %b} {clock}"


# --- the window ---

def card_style():
    return f"""
#message_card {{ background: rgba(128,128,128,20); border: 1px solid rgba(128,128,128,50); border-radius: 10px; }}
#message_card[new="true"] {{ background: rgba(0,200,245,24); border: 1px solid {theme.CYAN}; }}
#messages_content {{ background: transparent; }}
#message_card QLabel {{ background: transparent; border: none; }}
#message_card QLabel#new_pill {{ background: {theme.CYAN}; color: #08111f; border-radius: 8px; padding: 0 7px; font-weight: bold; }}
"""


def avatar_pixmap(message, size=AVATAR):
    """A circle in the listener's colour with their initials, or a person when there's no name."""
    ratio = 2
    pixmap = QPixmap(size * ratio, size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(avatar_colour(message.number or message.name)))
    painter.drawEllipse(QRectF(0, 0, size, size))
    letters = initials(message.name)
    painter.setPen(QColor("white"))
    painter.setBrush(QColor("white"))
    if letters:
        font = QFont()
        font.setBold(True)
        font.setPixelSize(int(size * 0.38))
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, letters)
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(size / 2, size * 0.38), size * 0.15, size * 0.15)
        painter.drawChord(QRectF(size * 0.24, size * 0.58, size * 0.52, size * 0.5), 0, 180 * 16)
    painter.end()
    return pixmap


def call_colour(message):
    if message.missed:
        return theme.RED
    if message.event.get("direction") == "outgoing":
        return theme.BLUE
    return theme.GREEN


def call_glyph(colour, size=14):
    """A small handset in the call's colour: red missed, green answered, blue outgoing."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(colour), size * 0.22)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawArc(QRectF(size * 0.15, size * 0.15, size * 0.7, size * 0.7), 200 * 16, 140 * 16)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(QPointF(size * 0.22, size * 0.62), size * 0.13, size * 0.13)
    painter.drawEllipse(QPointF(size * 0.78, size * 0.62), size * 0.13, size * 0.13)
    painter.end()
    return pixmap


class MessageCard(QFrame):
    """One SMS or call. Clicking a new one marks it read."""

    def __init__(self, message, text_size, on_click, on_play=None):
        super().__init__()
        self.message = message
        self.on_click = on_click
        self.setObjectName("message_card")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 14, 10)
        layout.setSpacing(12)
        avatar = QLabel()
        avatar.setPixmap(avatar_pixmap(message))
        avatar.setFixedSize(AVATAR, AVATAR)
        layout.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = QLabel(message.sender)
        name_font = QFont()
        name_font.setBold(True)
        name_font.setPointSizeF(max(text_size - 1.5, 9))
        name.setFont(name_font)
        name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(name)
        if message.name and message.number:
            number = QLabel(message.number)
            number.setStyleSheet(f"color: {theme.TEXT_DIM};")
            number.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            top.addWidget(number)
        top.addStretch()
        self.pill = QLabel("NEW")
        self.pill.setObjectName("new_pill")
        pill_font = QFont()
        pill_font.setPointSizeF(7.5)
        pill_font.setBold(True)
        self.pill.setFont(pill_font)
        self.pill.setFixedHeight(16)
        top.addWidget(self.pill)
        self.when = QLabel()
        self.when.setStyleSheet(f"color: {theme.TEXT_DIM};")
        top.addWidget(self.when)
        column.addLayout(top)
        body_font = QFont()
        body_font.setPointSizeF(text_size)
        if message.kind == "sms":
            self.body = QLabel(message.text or "(an empty SMS)")
            self.body.setWordWrap(True)
            self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.body.setFont(body_font)
            self.body.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            column.addWidget(self.body)
        else:
            colour = call_colour(message)
            row = QHBoxLayout()
            row.setSpacing(6)
            glyph = QLabel()
            glyph.setPixmap(call_glyph(colour, int(text_size + 4)))
            row.addWidget(glyph)
            self.body = QLabel(message.text)
            body_font.setPointSizeF(max(text_size - 1, 9))
            self.body.setFont(body_font)
            self.body.setStyleSheet(f"color: {colour};")
            row.addWidget(self.body)
            row.addStretch()
            self.play = None
            if message.recording and on_play:
                # the call's recording, put next in the queue to play on air (from RadiQ Online)
                self.play = QPushButton("Play next")
                self.play.setIcon(theme.icon("play-next"))
                self.play.setToolTip("Put the call's recording next in the queue, to play it on air")
                self.play.clicked.connect(lambda: on_play(self))
                row.addWidget(self.play)
            column.addLayout(row)
        layout.addLayout(column, 1)
        self.refresh()

    def refresh(self):
        self.setProperty("new", "true" if self.message.new else "false")
        self.pill.setVisible(self.message.new)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.message.new else Qt.CursorShape.ArrowCursor)
        self.style().unpolish(self)
        self.style().polish(self)
        self.refresh_time()

    def refresh_time(self):
        # "KBS · 5 min ago": the programme's code (its name in the tooltip) and when it came
        programme = self.message.programme
        when = when_text(self.message.at)
        label = programme.code or programme.name if programme else ""
        self.when.setText(f"{label} · {when}" if label and when else label or when)
        tip = [programme.name] if programme else []
        if self.message.at:
            tip.append(f"{self.message.at:%A %d %B %Y, %H:%M:%S}")
        self.when.setToolTip("\n".join(tip))

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if self.message.new:
            self.on_click(self)


class MessagesWindow(QDialog):
    """Tools › Messages (RadiQ Bridge's). Kept (hidden) by the main window from its first feed, so it gathers the day's
    messages and counts the new ones even while closed."""
    unread_changed = pyqtSignal(int)

    def __init__(self, window):
        super().__init__(None)   # a window of its own (presenters keep it beside the player, or on another screen)
        self.window = window
        self.inbox = Inbox()
        self.paired = None
        self.loaded = False
        self.kind = "all"
        self.programme = ALL_PROGRAMMES
        self.on_air_key = None
        self.cards = []
        size = (getattr(window, "window_settings", None) or {}).get("messages_text_size")
        self.text_size = size if size in TEXT_SIZES else DEFAULT_TEXT_SIZE
        self.build()
        self.times_timer = QTimer(self)
        self.times_timer.setInterval(REFRESH_TIMES_MS)
        self.times_timer.timeout.connect(self.refresh_times)
        self.feed_timer = QTimer(self)
        self.feed_timer.setInterval(FEED_MS)
        self.feed_timer.timeout.connect(self.ask_feed)
        self.load_programmes()

    def build(self):
        self.setWindowTitle("Messages")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.resize(600, 760)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(10)
        title_row = QHBoxLayout()
        title = QVBoxLayout()
        title.setSpacing(2)
        heading = QLabel("Messages")
        heading.setStyleSheet("font-size: 15pt; font-weight: 700;")
        title.addWidget(heading)
        intro = QLabel("Listeners' SMS and calls to the station's phone, as RadiQ OnAir receives them. The newest is at the top.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        title.addWidget(intro)
        title_row.addLayout(title, 1)
        self.live = QLabel()
        title_row.addWidget(self.live, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(title_row)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons = {}
        for kind in FILTERS:
            button = QPushButton()
            button.setCheckable(True)
            button.setMinimumHeight(28)
            button.clicked.connect(lambda _checked=False, k=kind: self.set_kind(k))
            self.filter_group.addButton(button)
            self.filter_buttons[kind] = button
            tools.addWidget(button)
        self.filter_buttons["all"].setChecked(True)
        tools.addStretch()
        self.smaller = QPushButton("A−")
        self.smaller.setToolTip("Smaller text")
        self.smaller.clicked.connect(lambda: self.step_text_size(-1))
        self.bigger = QPushButton("A+")
        self.bigger.setToolTip("Bigger text, easier to read from the mic")
        self.bigger.clicked.connect(lambda: self.step_text_size(1))
        for button in (self.smaller, self.bigger):
            button.setStyleSheet("padding: 4px 8px;")
            button.setMinimumSize(40, 28)
            tools.addWidget(button)
        self.update_size_buttons()
        layout.addLayout(tools)

        find = QHBoxLayout()
        find.setSpacing(6)
        self.programme_box = QComboBox()
        self.programme_box.setMinimumHeight(28)
        self.programme_box.setMinimumWidth(220)
        self.programme_box.setToolTip("A programme's messages: those sent while it was on air, or that start with its code "
                                      "(e.g. \"KBS salamu…\")")
        self.programme_box.activated.connect(self.on_programme_chosen)
        find.addWidget(self.programme_box)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search a name, number or words")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(28)
        self.search.textChanged.connect(lambda _text: self.show_messages())
        find.addWidget(self.search, 1)
        layout.addLayout(find)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("plain_scroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.content.setObjectName("messages_content")
        self.content.setStyleSheet(card_style())
        self.list_layout = QVBoxLayout(self.content)
        self.list_layout.setContentsMargins(0, 0, 6, 0)
        self.list_layout.setSpacing(8)
        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color: {theme.TEXT_DIM}; padding: 40px 20px;")
        self.list_layout.addWidget(self.empty)
        self.pair_button = QPushButton("Pair a phone…")
        self.pair_button.setObjectName("primary")
        self.pair_button.clicked.connect(lambda: self.window.show_onair_phone())
        self.list_layout.addWidget(self.pair_button, 0, Qt.AlignmentFlag.AlignHCenter)
        self.list_layout.addStretch()
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll, 1)

        bottom = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setStyleSheet(f"color: {theme.TEXT_DIM};")
        bottom.addWidget(self.summary, 1)
        self.read_button = QPushButton("Mark all as read")
        self.read_button.clicked.connect(self.mark_all_read)
        bottom.addWidget(self.read_button)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        self.show_messages()

    # --- the feed, from the main window ---

    def set_paired(self, paired):
        if paired != self.paired:
            self.paired = paired
            self.show_messages()

    def add_events(self, events, new=True):
        """The feed's events: the first answer (the last day's) as history (new=False), later ones as new."""
        added = self.inbox.add(events, new=new)
        first = not self.loaded
        self.loaded = True
        if first and not new:
            self.show_messages()
        elif added:
            self.insert_cards(added)
        else:
            self.show_state()
        if self.inbox.recorded:
            self.show_messages()     # a call's recording came: its Play next
        if any(message.new for message in added):
            self.unread_changed.emit(self.inbox.unread)

    def ask_feed(self):
        self.window.ask_phone_feed()

    # --- showing ---

    def programme_filter(self):
        if self.programme == ON_AIR:
            return self.on_air_key or OUTSIDE_PROGRAMMES
        return self.programme

    def shown_messages(self):
        return self.inbox.shown(self.kind, self.search.text(), self.programme_filter())

    def show_messages(self):
        for card in self.cards:
            self.list_layout.removeWidget(card)
            card.deleteLater()
        self.cards = []
        for message in self.shown_messages():
            card = MessageCard(message, self.text_size, self.on_card_clicked, self.play_recording)
            self.list_layout.insertWidget(self.list_layout.count() - 3, card)
            self.cards.append(card)
        self.show_state()

    def insert_cards(self, added):
        """New messages at the top, without drawing the others again."""
        for message in sorted(added, key=sort_key):
            shown = self.shown_messages()
            if message not in shown:
                continue
            position = shown.index(message)
            card = MessageCard(message, self.text_size, self.on_card_clicked, self.play_recording)
            self.list_layout.insertWidget(position, card)
            self.cards.insert(position, card)
        kept = set(id(m) for m in self.inbox.messages)
        for card in [c for c in self.cards if id(c.message) not in kept]:
            self.cards.remove(card)
            self.list_layout.removeWidget(card)
            card.deleteLater()
        if self.cards and self.scroll.verticalScrollBar().value() < 60:
            self.scroll.verticalScrollBar().setValue(0)
        self.show_state()

    def show_state(self):
        counts = self.inbox.counts()
        names = {"all": "All", "sms": "SMS", "call": "Calls"}
        for kind, button in self.filter_buttons.items():
            button.setText(f"{names[kind]}  {counts[kind]}" if counts[kind] else names[kind])
        if self.paired is False:
            self.empty.setText("No phone is paired yet.\n\nPair RadiQ OnAir on the station's phone, and listeners' SMS and "
                               "calls will appear here as they arrive.")
        elif not self.loaded:
            self.empty.setText("Loading the messages…")
        elif not self.inbox.messages:
            self.empty.setText("No messages in the last day yet.\n\nNew SMS and calls appear here a few seconds after they "
                               "reach the station's phone.")
        elif not self.cards and self.search.text().strip():
            self.empty.setText("Nothing matches the search.")
        elif not self.cards and self.programme != ALL_PROGRAMMES:
            self.empty.setText("No messages for this programme in the last day.")
        elif not self.cards:
            self.empty.setText("Nothing to show.")
        self.empty.setVisible(not self.cards)
        self.pair_button.setVisible(self.paired is False)
        self.fill_programmes()
        unread = self.inbox.unread
        self.read_button.setEnabled(unread > 0)
        total = len(self.inbox.messages)
        self.summary.setText(f"{total} message{'s' if total != 1 else ''} in the last day" + (f" · {unread} new" if unread else "")
                             if total else "")
        if self.paired:
            self.live.setText(f"<span style='color:{theme.GREEN};'>●</span> Live")
            self.live.setToolTip("New messages appear within a few seconds")
        else:
            self.live.setText(f"<span style='color:{theme.TEXT_DIM};'>●</span> Not connected")
            self.live.setToolTip("No phone paired: Settings › OnAir Phone…")

    def refresh_times(self):
        for card in self.cards:
            card.refresh_time()
        on_air = self.inbox.programmes.on_air()
        key = on_air.key if on_air else None
        if key != self.on_air_key:
            self.on_air_key = key
            if self.programme == ON_AIR:
                self.show_messages()
            else:
                self.fill_programmes()

    # --- programmes ---

    def load_programmes(self):
        def got(answer, error):
            if error:
                return
            self.inbox.set_programmes(programmes_from(answer))
            on_air = self.inbox.programmes.on_air()
            self.on_air_key = on_air.key if on_air else None
            self.show_messages()

        self.window.api.call("GET", "/online/programs", done=got)

    def fill_programmes(self):
        box = self.programme_box
        box.blockSignals(True)
        box.clear()
        box.addItem("All programmes", ALL_PROGRAMMES)
        on_air = self.inbox.programmes.on_air()
        box.addItem(f"On air now: {on_air.name}" if on_air else "On air now (no programme)", ON_AIR)
        listed = {ALL_PROGRAMMES, ON_AIR}
        for programme, count in self.inbox.programme_counts():
            key = programme.key if programme else OUTSIDE_PROGRAMMES
            box.addItem(f"{programme.label if programme else 'Outside programmes'}  ·  {count}", key)
            if programme:
                box.setItemData(box.count() - 1, programme.name, Qt.ItemDataRole.ToolTipRole)
            listed.add(key)
        if self.programme not in listed:
            names = {p.key: p.label for p in self.inbox.programmes.programmes}
            box.addItem(names.get(self.programme, "Outside programmes") + "  ·  0", self.programme)
        box.setCurrentIndex(max(box.findData(self.programme), 0))
        box.blockSignals(False)

    def on_programme_chosen(self, index):
        self.programme = self.programme_box.itemData(index)
        self.show_messages()

    # --- a call's recording ---

    def play_recording(self, card):
        """Play next: the call's recording from RadiQ Online (through the engine), then next in the queue."""
        call_id = card.message.id
        card.play.setEnabled(False)
        self.summary.setText("Getting the call's recording from RadiQ Online…")

        def queued(_answer, error):
            card.play.setEnabled(True)
            self.summary.setText(f"⚠ {error}" if error else f"The call from {card.message.sender} is next in the queue")

        def got(answer, error):
            if error or not (answer or {}).get("path"):
                card.play.setEnabled(True)
                self.summary.setText(f"⚠ The recording didn't come: {error or 'no recording'}")
                return
            self.window.api.call("POST", "/queue", {"files": [answer["path"]], "next": True}, queued)

        self.window.api.call("GET", f"/online/phone/recordings/{call_id}", done=got, timeout=130000)

    # --- read / unread ---

    def on_card_clicked(self, card):
        if self.inbox.mark_read(card.message.id):
            card.refresh()
            self.after_read()

    def mark_all_read(self):
        if self.inbox.mark_read():
            for card in self.cards:
                card.refresh()
            self.after_read()

    def after_read(self):
        self.show_state()
        self.unread_changed.emit(self.inbox.unread)

    # --- filter and text size ---

    def set_kind(self, kind):
        self.kind = kind
        self.show_messages()

    def update_size_buttons(self):
        index = TEXT_SIZES.index(self.text_size)
        self.smaller.setEnabled(index > 0)
        self.bigger.setEnabled(index < len(TEXT_SIZES) - 1)

    def step_text_size(self, step):
        index = TEXT_SIZES.index(self.text_size) + step
        if 0 <= index < len(TEXT_SIZES):
            self.text_size = TEXT_SIZES[index]
            self.update_size_buttons()
            settings = dict(getattr(self.window, "window_settings", None) or {})
            if settings:
                settings["messages_text_size"] = self.text_size
                self.window.save_window_settings(settings)
            self.show_messages()

    # --- open / close ---

    def showEvent(self, event):
        super().showEvent(event)
        self.load_programmes()
        self.refresh_times()
        self.times_timer.start()
        self.feed_timer.start()
        self.ask_feed()

    def hideEvent(self, event):
        # closing the window: what was in it has been seen
        self.times_timer.stop()
        self.feed_timer.stop()
        if not self.isMinimized():
            self.mark_all_read()
        super().hideEvent(event)
