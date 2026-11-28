"""Join RadiQ Online (Settings, Options › RadiQ Online): the player is free; RadiQ Online (the clients, bookings, invoices
and proof of play) is a subscription. No sign-up here: the station picks a plan (RadiQ Online's GET plans/public, priced
for a country, as the website's pricing) and sends the website's own request form (POST request_demo: fullName,
stationName, location, email, mobile, message; kind trial or signup, plan) with source "radiq_player". RadiQ's team
checks each station (by listening to it on air) and makes its account. The request's token (answered once) is kept in
window.json (`join_request`), and its state is asked with GET request_demo/status (header X-Request-Token)."""
import json
import re
import sys
from datetime import datetime

from PyQt6.QtCore import QDateTime, QLocale, QObject, Qt, QTimer, QTimeZone, QUrl
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

import theme

DEFAULT_API = "https://api.demo.radiq.io/api"   # as the engine's online::DEFAULT_API (the demo server for now)
SOURCE = "radiq_player"
LIMIT_WORDS = {"users": ("user", "users"), "studios": ("studio", "studios"), "phones": ("studio phone", "studio phones")}
FIELDS = ["fullName", "stationName", "location", "email", "mobile", "message"]
STATES = {
    "new": ("Sent", "CYAN", "RadiQ's team checks each station (usually by listening to it on air) and contacts you, "
            "most often within 24 hours, by phone or e-mail."),
    "contacted": ("In touch", "AMBER", "RadiQ's team is in touch with you about your station's account."),
    "registered": ("Approved", "GREEN", "Your station's RadiQ Online account is made. RadiQ's team gives you its account "
                   "id and API key: put them in Options › RadiQ Online and tick Link this player to RadiQ Online."),
    "closed": ("Not taken further", "RED", "RadiQ's team didn't take this request further. Write to sales@radiq.io if "
               "that is a mistake, or send a new request."),
}


def validate(form):
    """{field: why} for what the website's form refuses (its message is optional for a plan's request)."""
    errors = {}
    value = {k: str(form.get(k) or "").strip() for k in FIELDS}
    if len(value["fullName"]) < 2:
        errors["fullName"] = "Your full name is needed (2 letters at least)"
    if not value["stationName"]:
        errors["stationName"] = "The radio station's name is needed"
    if not value["location"]:
        errors["location"] = "The station's location is needed"
    if not value["email"]:
        errors["email"] = "An e-mail address is needed"
    elif not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value["email"]):
        errors["email"] = "That isn't an e-mail address"
    if not value["mobile"]:
        errors["mobile"] = "A mobile number is needed"
    elif not re.fullmatch(r"\+?[\d\s\-().]{7,20}", value["mobile"]):
        errors["mobile"] = "That isn't a mobile number"
    return errors


def request_body(form, plan, trial, referral="", months=1):
    """The website's request (a pricing card's), flagged as sent from the player; the billing period chosen goes in
    the message for RadiQ's team (the form has no field for it)."""
    body = {k: str(form.get(k) or "").strip() for k in FIELDS}
    if months and months != 1:
        body["message"] = (body["message"] + "\n\n" if body["message"] else "") + f"Billing preferred: {period_name(months).lower()}."
    body["message"] = body["message"] or None
    body.update({"kind": "trial" if trial else "signup", "plan": plan, "source": SOURCE, "currentSoftware": "RadiQ Player"})
    referral = re.sub(r"\s+", "", referral or "")
    if referral:
        body["referral_code"] = referral
    return body


def money(amount, currency):
    return f"{currency} {round(float(amount)):,}"


def period_name(months):
    return {1: "Monthly", 12: "Yearly"}.get(months, f"Every {months} months")


def periods(tiers):
    """The billing periods some plan is sold for (months), shortest first."""
    return sorted({int(p.get("months") or 0) for t in tiers for p in t.get("prices") or []} - {0})


def price_for(tier, months):
    """(a month's price, the period's total, % saved against paying monthly) for a plan billed every `months` months;
    None when it isn't sold for that period."""
    by = {int(p.get("months") or 0): p for p in tier.get("prices") or []}
    if months not in by:
        return None
    total = float(by[months]["price"])
    monthly = float(by[1]["price"]) if 1 in by else None
    saved = round(100 * (1 - total / (monthly * months))) if monthly and months > 1 else 0
    return total / months, total, max(saved, 0), by[months]["currency"]


def limit_lines(tier):
    """"5 users", "1 studio", "Unlimited users"... and the support."""
    out = []
    for key, (one, many) in LIMIT_WORDS.items():
        if key in (tier.get("limits") or {}):
            v = tier["limits"][key]
            out.append(f"Unlimited {many}" if v is None else f"{v} {one if v == 1 else many}")
    if tier.get("support"):
        out.append(f"Support: {tier['support'][0].lower()}{tier['support'][1:]}")
    return out


def short_feature(label):
    """A feature's name for the card ("Accounting: journal entries, ..." is "Accounting")."""
    label = str(label or "")
    return label.split(":")[0].strip() if ":" in label[:40] else label


def card_features(tier, earlier, core):
    """(lead, features): the first plan lists what every plan has and its own; each next one what it adds."""
    before = {f.get("code") for f in (earlier or {}).get("features") or []}
    adds = [f.get("label") for f in tier.get("features") or [] if f.get("code") not in before]
    if earlier is None:
        return "Includes", list(core or []) + adds
    return f"Everything in {earlier.get('name')}, plus", adds



def windows_region():
    """Windows' "Country or region" (Settings › Time & language › Region; asked when Windows was set up), as ISO 2."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
        geo = kernel.GetUserGeoID(16)   # GEOCLASS_NATION
        text = ctypes.create_unicode_buffer(8)
        return text.value.upper() if kernel.GetGeoInfoW(geo, 4, text, 8, 0) else ""   # GEO_ISO2
    except (OSError, AttributeError, ValueError):
        return ""


def code_of(territory):
    try:
        code = QLocale.territoryToCode(territory)
    except (TypeError, ValueError):
        return ""
    return code.upper() if code and len(code) == 2 and code not in ("ZZ", "001") else ""


def fits_clock(code, offset, now):
    """Whether some time zone of that country is at this PC's UTC offset now."""
    try:
        territory = QLocale.codeToTerritory(code)
    except (TypeError, ValueError):
        return False
    if code_of(territory) != code:
        return False
    return any(QTimeZone(z).offsetFromUtc(now) == offset for z in QTimeZone.availableTimeZoneIds(territory))


def guess_country(region=None, zone=None, locale=None):
    """Where this player is, for the plans' prices (ISO 2, or "" for RadiQ Online's own default). Nothing is asked of
    the internet: Windows' region, else the time zone's country, else the language's; one that doesn't match the PC's
    clock is passed over (a Tanzanian PC left on "United States" is at UTC+3, which no US time zone is)."""
    now = QDateTime.currentDateTime()
    system = QTimeZone.systemTimeZone()
    offset = system.offsetFromUtc(now)
    candidates = [windows_region() if region is None else region,
                  code_of(system.territory()) if zone is None else zone,
                  code_of(QLocale.system().territory()) if locale is None else locale]
    candidates = [c for c in candidates if c]
    for code in candidates:
        if fits_clock(code, offset, now):
            return code
    return (code_of(system.territory()) if zone is None else zone) or ""


LINK = 2   # the dialog's result: open Options › RadiQ Online (to link an account)
SALES = "sales@radiq.io"


def plans_error(status, error):
    """Why the plans aren't shown, in words a station can act on."""
    if status == 404:
        return (f"⚠ This RadiQ Online doesn't take requests from the player yet. Write to {SALES} with your station's "
                "name, location and the plan you want, or try again after the next update.")
    if not status:
        return "⚠ RadiQ Online couldn't be reached to show the plans. Check the internet, then press Try again."
    return f"⚠ The plans couldn't be loaded ({error or 'no plans in the answer'}). Press Try again in a moment."


def state_of(saved):
    """(title, colour, words) for the saved request's last known state (the colour from the theme in use)."""
    title, colour, words = STATES.get((saved or {}).get("state") or "new", STATES["new"])
    return title, getattr(theme, colour), words


def status_line(saved):
    """One line for Options › RadiQ Online: the request sent from here and where it is."""
    if not saved or not saved.get("token"):
        return ""
    title = state_of(saved)[0]
    sent = (saved.get("sent_at") or "")[:10]
    plan = saved.get("plan_name") or saved.get("plan") or ""
    return f"Request to join ({plan}{', free trial' if saved.get('kind') == 'trial' else ''}) sent {sent}: {title}"


class Web(QObject):
    """RadiQ Online's public endpoints; each reply held until it is done (see the window's Api)."""

    def __init__(self, api, version, parent=None):
        super().__init__(parent)
        self.api = (api or DEFAULT_API).rstrip("/")
        self.version = version
        self.net = QNetworkAccessManager(self)
        self.pending = {}

    def call(self, method, path, body=None, done=None, headers=None):
        request = QNetworkRequest(QUrl(f"{self.api}/{path}"))
        request.setRawHeader(b"Accept", b"application/json")
        request.setRawHeader(b"User-Agent", f"RadiQ-Player/{self.version}".encode())
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        for name, value in (headers or {}).items():
            request.setRawHeader(name.encode(), value.encode())
        request.setTransferTimeout(20000)
        if method == "POST":
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            reply = self.net.post(request, json.dumps(body or {}).encode())
        else:
            reply = self.net.get(request)

        def finished():
            self.pending.pop(id(reply), None)
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
            raw = bytes(reply.readAll())
            try:
                answer = json.loads(raw) if raw else None
            except ValueError:
                answer = None
            error = None
            if not status:
                error = f"RadiQ Online couldn't be reached ({reply.errorString()}). Check the internet and try again."
            elif status == 429:
                error = "Too many requests. Wait a minute and try again."
            elif status >= 400:
                error = (answer or {}).get("message") if isinstance(answer, dict) else None
                error = error or f"RadiQ Online refused it ({status})"
            reply.deleteLater()
            if done:
                done(status, answer, error)

        self.pending[id(reply)] = (reply, finished)
        reply.finished.connect(finished)


class JoinDialog(QDialog):
    """The plans and the request form, or the request already sent and its state."""

    def __init__(self, parent, api, saved, save, version="", linked=False):
        """saved: the request sent from here (window.json's join_request) or None; save(request) keeps it (None forgets)."""
        super().__init__(parent)
        self.setWindowTitle("Join RadiQ Online")
        self.fit_to_screen(parent)
        self.saved = dict(saved) if isinstance(saved, dict) else None
        self.save_request = save
        self.web = Web(api, version, self)
        self.plans = None
        self.sending = False
        self.choice = QButtonGroup(self)
        self.choice.buttonToggled.connect(lambda *a: self.plan_chosen())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)   # the bottom bar from edge to edge
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.pages.addWidget(self.build_form(linked))
        self.pages.addWidget(self.build_status())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_status)
        if (self.saved or {}).get("token"):
            self.show_status()
        else:
            self.load_plans(guess_country())   # priced where the player is; the station can choose another

    def fit_to_screen(self, parent):
        """960 x 860, but never taller or wider than the screen it opens on (with Windows' scaling at 125-150 %, 860
        was below the taskbar: the buttons out of sight)."""
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        room = screen.availableGeometry() if screen else None
        width, height = 960, 860
        if room is not None:
            width, height = min(width, room.width() - 40), min(height, room.height() - 60)
        self.resize(width, height)
        if room is not None and parent is None:
            self.move(room.center().x() - width // 2, room.top() + max(10, (room.height() - height) // 2 - 20))

    # --- the plans and the form
    def build_form(self, linked):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("join_scroll")   # the dialog's own background behind the plans (theme.py)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("join_body")
        column = QVBoxLayout(body)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(12)
        title = QLabel("Join RadiQ Online")
        title.setStyleSheet("font-size:17pt;font-weight:600")
        column.addWidget(title)
        intro = QLabel("RadiQ Player is free. <b>RadiQ Online</b> adds the station's clients, bookings, invoices and proof of "
                       "play, and sends its breaks to this player to air on their own. Choose a plan and tell us about your "
                       "station: RadiQ's team checks each request and contacts you, usually within 24 hours. Nothing is "
                       "charged before you agree.")
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color:{theme.TEXT_SOFT}")
        column.addWidget(intro)
        have = QLabel(f"<b>Already have a RadiQ Online account?</b> <a href='link' style='color:{theme.CYAN}'>Link this player to it</a>: "
                      "the account id and API key go in Options › RadiQ Online, no request needed.")
        have.setWordWrap(True)
        have.setTextFormat(Qt.TextFormat.RichText)
        have.linkActivated.connect(lambda *a: self.done(LINK))
        self.have_account = have
        column.addWidget(have)
        if linked:
            note = QLabel("This player is already linked to a RadiQ Online account. Send a request only for another station.")
            note.setWordWrap(True)
            note.setStyleSheet(f"color:{theme.AMBER}")
            column.addWidget(note)
        # the billing period (one price on each card) and the country the prices are for
        self.country_row = QWidget()
        top = QHBoxLayout(self.country_row)
        top.setContentsMargins(0, 4, 0, 0)
        self.period_bar = QHBoxLayout()
        self.period_bar.setSpacing(4)
        top.addLayout(self.period_bar)
        top.addStretch()
        top.addWidget(QLabel("Prices for"))
        self.country = QComboBox()
        self.country.setMinimumWidth(190)
        self.country.activated.connect(lambda *a: self.load_plans(self.country.currentData()))
        top.addWidget(self.country)
        self.country_row.hide()   # until the plans come
        column.addWidget(self.country_row)
        self.period = QButtonGroup(self)
        self.period.setExclusive(True)
        self.period.idToggled.connect(lambda i, on: on and self.period_changed())
        self.plans_box = QVBoxLayout()
        self.plans_box.setSpacing(8)
        self.plans_note = QLabel("Loading the plans…")
        self.plans_note.setWordWrap(True)
        self.plans_box.addWidget(self.plans_note)
        self.retry = QPushButton("Try again")
        self.retry.clicked.connect(lambda: self.load_plans(self.country.currentData() or guess_country()))
        self.retry.hide()
        retry_row = QHBoxLayout()
        retry_row.addWidget(self.retry)
        retry_row.addStretch()
        self.plans_box.addLayout(retry_row)
        self.cards_row = QHBoxLayout()
        self.cards_row.setSpacing(12)
        self.plans_box.addLayout(self.cards_row)
        column.addLayout(self.plans_box)
        self.trial = QCheckBox("Start with the free trial")
        self.trial.hide()
        column.addWidget(self.trial)
        # the station's details, two columns
        details = QLabel("Your station")
        details.setStyleSheet("font-size:12pt;font-weight:600;margin-top:6px")
        column.addWidget(details)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        self.fields = {}
        spots = (("fullName", "Full name *", "e.g. Amina Juma", 0, 0), ("stationName", "Radio station name *", "e.g. Sauti FM 95.3", 0, 1),
                 ("location", "Location *", "e.g. Dodoma, Tanzania", 2, 0), ("mobile", "Mobile number *", "+255 700 000 000", 2, 1),
                 ("email", "E-mail address *", "you@station.com", 4, 0))
        for key, label, placeholder, row, col in spots:
            edit = QLineEdit()
            edit.setPlaceholderText(placeholder)
            edit.textChanged.connect(self.clear_error)
            self.fields[key] = edit
            grid.addWidget(QLabel(label), row, col)
            grid.addWidget(edit, row + 1, col)
        self.referral = QLineEdit()
        self.referral.setPlaceholderText("Optional: from another station's referral link")
        grid.addWidget(QLabel("Referral code"), 4, 1)
        grid.addWidget(self.referral, 5, 1)
        self.message = QPlainTextEdit()
        self.message.setPlaceholderText("Optional: the station's frequency or stream link, its on-air hours, anything we should know")
        self.message.setFixedHeight(70)
        grid.addWidget(QLabel("Message / notes"), 6, 0)
        grid.addWidget(self.message, 7, 0, 1, 2)
        column.addLayout(grid)
        column.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        # the buttons in a bar of their own at the bottom, always in sight (the plans and the form scroll)
        footer = QFrame()
        footer.setObjectName("join_footer")
        bar = QVBoxLayout(footer)
        bar.setContentsMargins(24, 10, 24, 12)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color:{theme.RED}")
        self.error.hide()
        bar.addWidget(self.error)
        row = QHBoxLayout()
        private = QLabel("Your details go only to RadiQ's team.")
        private.setObjectName("muted")
        row.addWidget(private, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.send = QPushButton("Send the request")
        self.send.setObjectName("primary")
        self.send.setDefault(True)
        close.setAutoDefault(False)
        self.send.setEnabled(False)
        self.send.clicked.connect(self.send_request)
        row.addWidget(self.send)
        bar.addLayout(row)
        outer.addWidget(footer)
        return page

    def load_plans(self, country):
        self.plans_note.setText("Loading the plans…")
        self.plans_note.setStyleSheet("")
        self.plans_note.show()
        self.retry.hide()
        self.web.call("GET", "plans/public" + (f"?country={country}" if country else ""), done=self.plans_loaded)

    def plans_loaded(self, status, answer, error):
        if error or not isinstance(answer, dict) or not answer.get("tiers"):
            self.plans_note.setText(plans_error(status, error))
            self.plans_note.setStyleSheet(f"color:{theme.AMBER}")
            self.retry.setVisible(status != 404)
            self.country_row.setVisible(self.country.count() > 1)
            return
        self.plans = answer
        self.country.blockSignals(True)
        self.country.clear()
        for c in answer.get("countries") or []:
            self.country.addItem(f"{c.get('name')} ({c.get('currency')})", c.get("iso2"))
        self.country.setCurrentIndex(max(0, self.country.findData((answer.get("priced") or {}).get("country"))))
        self.country.blockSignals(False)
        self.country.setVisible(self.country.count() > 1)
        months = self.period.checkedButton().property("months") if self.period.checkedButton() else 1
        for button in self.period.buttons():
            self.period.removeButton(button)
            button.deleteLater()
        sold = periods(answer["tiers"]) or [1]
        for m in sold:
            button = QPushButton(period_name(m))
            button.setCheckable(True)
            button.setProperty("months", m)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.period.addButton(button, m)
            self.period_bar.addWidget(button)
        self.period.blockSignals(True)
        self.period.button(months if months in sold else sold[0]).setChecked(True)
        self.period.blockSignals(False)
        self.mark_period()
        self.country_row.show()
        self.plans_note.hide()
        self.draw_cards()

    def period_changed(self):
        self.mark_period()
        self.draw_cards()

    def mark_period(self):
        for button in self.period.buttons():
            button.setStyleSheet(f"background:{theme.SELECTION};border:1px solid {theme.CYAN};color:{theme.TEXT_STRONG};font-weight:600"
                                 if button.isChecked() else "")

    def months(self):
        button = self.period.checkedButton()
        return int(button.property("months")) if button else 1

    def draw_cards(self):
        """A card per plan for the billing period chosen: its name, a month's price, the limits, its main features
        (the rest behind "+ n more"), and Choose."""
        answer = self.plans or {}
        tiers = answer.get("tiers") or []
        trial = answer.get("trial") or {}
        chosen = self.chosen_plan() or trial.get("tier") or next((t.get("code") for t in tiers if t.get("recommended")), None)
        for button in self.choice.buttons():
            self.choice.removeButton(button)
        while self.cards_row.count():
            item = self.cards_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.cards = {}
        months = self.months()
        for i, tier in enumerate(tiers):
            card = self.make_card(tier, tiers[i - 1] if i else None, answer.get("core"), trial, months)
            self.cards_row.addWidget(card, 1)
        button = next((b for b in self.choice.buttons() if b.property("plan") == chosen), None)
        if button:
            button.setChecked(True)
        self.plan_chosen()

    def make_card(self, tier, earlier, core, trial, months):
        code = tier.get("code")
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumWidth(230)
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(6)
        head = QHBoxLayout()
        name = QLabel(tier.get("name") or code)
        name.setStyleSheet("font-size:14pt;font-weight:600;border:none")
        head.addWidget(name)
        head.addStretch()
        if tier.get("recommended"):
            badge = QLabel("Recommended")
            badge.setStyleSheet(f"color:{theme.CYAN};border:1px solid {theme.CYAN};border-radius:9px;padding:1px 8px;font-size:8pt")
            head.addWidget(badge)
        box.addLayout(head)
        if tier.get("tagline"):
            tag = QLabel(tier["tagline"])
            tag.setWordWrap(True)
            tag.setStyleSheet(f"color:{theme.TEXT_DIM};border:none")
            box.addWidget(tag)
        price = price_for(tier, months)
        if price:
            per_month, total, saved, currency = price
            amount = QLabel(f"<span style='font-size:20pt;font-weight:700'>{money(per_month, currency)}</span>"
                            f"<span style='color:{theme.TEXT_DIM}'>&nbsp;/ month</span>")
            billed = ("Billed monthly" if months == 1 else f"{money(total, currency)} billed {period_name(months).lower()}"
                      + (f" · <span style='color:{theme.GREEN}'>save {saved}%</span>" if saved else ""))
        else:
            amount = QLabel(f"<span style='font-size:13pt'>Not sold {period_name(months).lower()}</span>")
            billed = "Choose another billing period above"
        amount.setTextFormat(Qt.TextFormat.RichText)
        amount.setStyleSheet("border:none;margin-top:4px")
        box.addWidget(amount)
        note = QLabel(billed)
        note.setTextFormat(Qt.TextFormat.RichText)
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.TEXT_DIM};border:none;font-size:9pt")
        box.addWidget(note)
        if trial.get("tier") == code:
            n = int(trial.get("months") or 1)
            free = QLabel(f"{'First month' if n == 1 else f'First {n} months'} free")
            free.setStyleSheet(f"color:{theme.GREEN};border:none;font-size:9pt")
            box.addWidget(free)
        line = QFrame()
        line.setObjectName("hline")
        box.addWidget(line)
        for text in limit_lines(tier):
            box.addWidget(self.tick(text, theme.TEXT_SOFT))
        lead, features = card_features(tier, earlier, core)
        if features:
            head2 = QLabel(lead)
            head2.setWordWrap(True)
            head2.setStyleSheet(f"color:{theme.TEXT_DIM};border:none;font-size:9pt;margin-top:6px")
            box.addWidget(head2)
            shown = 4
            for text in features[:shown]:
                box.addWidget(self.tick(short_feature(text), theme.TEXT))
            if len(features) > shown:
                more = QLabel("\n".join(f"✓  {f}" for f in features[shown:]))
                more.setWordWrap(True)
                more.setStyleSheet(f"color:{theme.TEXT};border:none")
                more.hide()
                toggle = QLabel()
                toggle.setTextFormat(Qt.TextFormat.RichText)
                toggle.setStyleSheet("border:none")
                words = (f"<a href='more' style='color:{theme.CYAN}'>+ {len(features) - shown} more</a>",
                         f"<a href='more' style='color:{theme.CYAN}'>Show less</a>")
                toggle.setText(words[0])

                def flip(*a, more=more, toggle=toggle, words=words):
                    more.setVisible(more.isHidden())
                    toggle.setText(words[1] if not more.isHidden() else words[0])
                toggle.linkActivated.connect(flip)
                box.addWidget(more)
                box.addWidget(toggle)
        box.addStretch()
        pick = QPushButton(f"Choose {tier.get('name') or code}")
        pick.setCheckable(True)
        pick.setCursor(Qt.CursorShape.PointingHandCursor)
        pick.setProperty("plan", code)
        pick.setProperty("plan_name", tier.get("name"))
        pick.setEnabled(price is not None)
        self.choice.addButton(pick)
        box.addWidget(pick)
        card.mousePressEvent = lambda event, pick=pick: pick.isEnabled() and pick.setChecked(True)
        self.cards[code] = card
        return card

    @staticmethod
    def tick(text, colour):
        label = QLabel(f"<span style='color:{theme.GREEN}'>✓</span>&nbsp; {text}")
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setStyleSheet(f"color:{colour};border:none")
        return label

    def chosen_plan(self):
        button = self.choice.checkedButton()
        return button.property("plan") if button else None

    def plan_chosen(self):
        trial = (self.plans or {}).get("trial") or {}
        plan = self.chosen_plan()
        for button in self.choice.buttons():
            on = button.isChecked()
            button.setText("✓ Chosen" if on else f"Choose {button.property('plan_name')}")
            button.setObjectName("primary" if on else "")
            button.style().unpolish(button)
            button.style().polish(button)
        for code, card in getattr(self, "cards", {}).items():
            card.setStyleSheet(f"QFrame#card {{ border: 2px solid {theme.CYAN}; }}" if code == plan else "")
        offered = bool(plan) and trial.get("tier") == plan
        months = int(trial.get("months") or 1)
        self.trial.setText(f"Start with the free trial ({'1 month' if months == 1 else f'{months} months'}, from the day the account is made)")
        self.trial.setVisible(offered)
        self.trial.setChecked(offered)
        self.send.setEnabled(bool(plan) and not self.sending)

    def form(self):
        form = {k: e.text() for k, e in self.fields.items()}
        form["message"] = self.message.toPlainText()
        return form

    def clear_error(self):
        self.error.hide()

    def send_request(self):
        plan = self.chosen_plan()
        errors = validate(self.form())
        if not plan:
            errors = {"plan": "Choose a plan", **errors}
        if errors:
            self.error.setText("⚠ " + "; ".join(errors.values()))
            self.error.show()
            first = next((k for k in errors if k in self.fields), None)
            if first:
                self.fields[first].setFocus()
            return
        trial = not self.trial.isHidden() and self.trial.isChecked()
        body = request_body(self.form(), plan, trial, self.referral.text(), self.months())
        name = self.choice.checkedButton().property("plan_name")
        self.sending = True
        self.send.setEnabled(False)
        self.send.setText("Sending…")

        def done(status, answer, error):
            self.sending = False
            self.send.setText("Send the request")
            self.send.setEnabled(True)
            token = (answer or {}).get("request_token") if isinstance(answer, dict) else None
            if error or not token:
                self.error.setText(f"⚠ It wasn't sent: {error or 'RadiQ Online gave no request number'}")
                self.error.show()
                return
            saved = {"token": token, "api": self.web.api, "plan": plan, "plan_name": name, "kind": body["kind"],
                     "station": body["stationName"], "months": self.months(), "sent_at": datetime.now().isoformat(timespec="seconds"), "state": "new"}
            self.keep(saved)
            self.show_status()

        self.web.call("POST", "request_demo", body, done)

    # --- the request sent
    def keep(self, saved):
        self.saved = saved
        self.save_request(saved)

    def build_status(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setSpacing(12)
        self.status_title = QLabel("")
        self.status_title.setTextFormat(Qt.TextFormat.RichText)
        column.addWidget(self.status_title)
        self.status_text = QLabel("")
        self.status_text.setWordWrap(True)
        self.status_text.setTextFormat(Qt.TextFormat.RichText)
        self.status_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.status_text)
        self.status_checked = QLabel("")
        self.status_checked.setObjectName("muted")
        column.addWidget(self.status_checked)
        column.addStretch()
        row = QHBoxLayout()
        self.again = QPushButton("Send a new request…")
        self.again.clicked.connect(self.new_request)
        row.addWidget(self.again)
        row.addStretch()
        self.check = QPushButton("Check again")
        self.check.clicked.connect(self.check_status)
        row.addWidget(self.check)
        self.link = QPushButton("Options › RadiQ Online…")
        self.link.setObjectName("primary")
        self.link.clicked.connect(lambda: self.done(LINK))   # the window opens the page
        row.addWidget(self.link)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        column.addLayout(row)
        return page

    def show_status(self):
        self.pages.setCurrentIndex(1)
        self.draw_status()
        self.check_status()
        self.timer.start(60000)

    def draw_status(self):
        saved = self.saved or {}
        title, colour, words = state_of(saved)
        self.status_title.setText(f"<span style='font-size:15pt;color:{colour}'>● {title}</span>")
        plan = saved.get("plan_name") or saved.get("plan") or ""
        trial = ", starting with the free trial" if saved.get("kind") == "trial" else ""
        if (saved.get("months") or 1) != 1:
            trial += f", billed {period_name(saved['months']).lower()}"
        self.status_text.setText(
            f"<b>{saved.get('station') or 'Your station'}</b>: a request to join RadiQ Online on the <b>{plan}</b> plan{trial}, "
            f"sent {(saved.get('sent_at') or '').replace('T', ' ')[:16]}.<br><br>{words}")
        self.link.setVisible(saved.get("state") == "registered")

    def check_status(self):
        saved = self.saved or {}
        if not saved.get("token"):
            return
        self.check.setEnabled(False)
        self.status_checked.setText("Asking RadiQ Online…")
        web = self.web if (saved.get("api") or self.web.api) == self.web.api else Web(saved.get("api"), self.web.version, self)

        def done(status, answer, error):
            self.check.setEnabled(True)
            if status == 404:
                self.status_checked.setText("RadiQ Online no longer knows this request: send a new one.")
                return
            request = (answer or {}).get("request") if isinstance(answer, dict) else None
            if error or not isinstance(request, dict):
                self.status_checked.setText(f"⚠ {error or 'No answer'}: the state above is the last one known.")
                return
            current = dict(self.saved or {})
            if request.get("state") in STATES and request.get("state") != current.get("state"):
                current["state"] = request["state"]
                self.keep(current)
            self.draw_status()
            self.status_checked.setText(f"Checked {datetime.now().strftime('%H:%M')} (again each minute while this is open)")

        web.call("GET", "request_demo/status", done=done, headers={"X-Request-Token": saved["token"]})

    def new_request(self):
        """The form again, filled with the station's name; the request sent is forgotten here (RadiQ's team keeps it)."""
        saved = self.saved or {}
        self.timer.stop()
        self.keep(None)
        self.fields["stationName"].setText(saved.get("station") or "")
        self.pages.setCurrentIndex(0)
        if self.plans is None:
            self.load_plans(guess_country())
