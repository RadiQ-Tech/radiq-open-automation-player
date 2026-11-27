"""Join RadiQ Online (Settings, Options › RadiQ Online): the player is free; RadiQ Online (the clients, bookings, invoices
and proof of play) is a subscription. No sign-up here: the station picks a plan (RadiQ Online's GET plans/public, priced
for a country, as the website's pricing) and sends the website's own request form (POST request_demo: fullName,
stationName, location, email, mobile, message; kind trial or signup, plan) with source "radiq_player". RadiQ's team
checks each station (by listening to it on air) and makes its account. The request's token (answered once) is kept in
window.json (`join_request`), and its state is asked with GET request_demo/status (header X-Request-Token)."""
import json
import re
from datetime import datetime

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
                             QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

import theme

DEFAULT_API = "https://api.radiq.io/api"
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


def request_body(form, plan, trial, referral=""):
    """The website's request (a pricing card's), flagged as sent from the player."""
    body = {k: str(form.get(k) or "").strip() for k in FIELDS}
    body["message"] = body["message"] or None
    body.update({"kind": "trial" if trial else "signup", "plan": plan, "source": SOURCE, "currentSoftware": "RadiQ Player"})
    referral = re.sub(r"\s+", "", referral or "")
    if referral:
        body["referral_code"] = referral
    return body


def money(amount, currency):
    return f"{currency} {round(float(amount)):,}"


def price_text(tier):
    """"TZS 50,000 a month · TZS 540,000 a year" from the tier's prices (each for some months)."""
    parts = []
    for p in sorted(tier.get("prices") or [], key=lambda p: p.get("months") or 0):
        months = int(p.get("months") or 0)
        if months <= 0:
            continue
        if months == 1:
            parts.append(f"{money(p['price'], p['currency'])} a month")
        else:
            period = "a year" if months == 12 else f"for {months} months"
            parts.append(f"{money(p['price'], p['currency'])} {period} ({money(p['price'] / months, p['currency'])} a month)")
    return " · ".join(parts) or "Price on request"


def limits_text(tier):
    words = []
    for key, (one, many) in LIMIT_WORDS.items():
        if key in (tier.get("limits") or {}):
            v = tier["limits"][key]
            words.append(f"Unlimited {many}" if v is None else f"{v} {one if v == 1 else many}")
    return ", ".join(words)


def plan_html(tier, earlier, core, trial):
    """A plan's card: its name, tagline, prices, limits, the trial, and what it adds to the plan before it (the first
    lists what every plan has)."""
    lines = [f"<b style='font-size:12pt'>{tier.get('name')}</b>" + ("&nbsp; <span style='color:" + theme.CYAN
             + "'>Recommended</span>" if tier.get("recommended") else "")]
    if tier.get("tagline"):
        lines.append(f"<span style='color:{theme.TEXT_DIM}'>{tier['tagline']}</span>")
    lines.append(price_text(tier))
    if trial and trial.get("tier") == tier.get("code"):
        months = int(trial.get("months") or 1)
        lines.append(f"<span style='color:{theme.GREEN}'>{'1 month' if months == 1 else f'{months} months'} free, then as above</span>")
    extra = [limits_text(tier), (tier.get("support") or "")]
    lines.append(" · ".join(x for x in extra if x))
    before = {f.get("code") for f in (earlier or {}).get("features") or []}
    adds = [f.get("label") for f in tier.get("features") or [] if f.get("code") not in before]
    features = (list(core or []) if earlier is None else []) + adds
    if features:
        lead = "" if earlier is None else f"Everything in {earlier.get('name')}, and: "
        lines.append(f"<span style='color:{theme.TEXT_DIM}'>{lead}{'; '.join(features)}</span>")
    return "<br>".join(lines)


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
        self.resize(720, 760)
        self.saved = dict(saved) if isinstance(saved, dict) else None
        self.save_request = save
        self.web = Web(api, version, self)
        self.plans = None
        self.sending = False
        self.choice = QButtonGroup(self)
        self.choice.buttonToggled.connect(lambda *a: self.plan_chosen())
        layout = QVBoxLayout(self)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.pages.addWidget(self.build_form(linked))
        self.pages.addWidget(self.build_status())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_status)
        if (self.saved or {}).get("token"):
            self.show_status()
        else:
            self.load_plans("")

    # --- the plans and the form
    def build_form(self, linked):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        column = QVBoxLayout(body)
        column.setSpacing(10)
        intro = QLabel("RadiQ Player is free, for any station. <b>RadiQ Online</b> is where the station's clients, bookings, "
                       "invoices and proof of play live, linked to this player: its breaks then air here on their own. "
                       "Choose a plan and tell us about your station. RadiQ's team checks each request and contacts you, "
                       "usually within 24 hours; nothing is charged before you agree.")
        intro.setWordWrap(True)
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
        self.country_row = QWidget()
        country_row = QHBoxLayout(self.country_row)
        country_row.setContentsMargins(0, 0, 0, 0)
        country_row.addWidget(QLabel("Prices for"))
        self.country = QComboBox()
        self.country.setMinimumWidth(220)
        self.country.activated.connect(lambda *a: self.load_plans(self.country.currentData()))
        country_row.addWidget(self.country)
        country_row.addStretch()
        self.country_row.hide()   # until the plans come (and only with more than one country)
        column.addWidget(self.country_row)
        self.plans_box = QVBoxLayout()
        self.plans_box.setSpacing(8)
        self.plans_note = QLabel("Loading the plans…")
        self.plans_note.setWordWrap(True)
        self.plans_box.addWidget(self.plans_note)
        self.retry = QPushButton("Try again")
        self.retry.clicked.connect(lambda: self.load_plans(self.country.currentData() or ""))
        self.retry.hide()
        retry_row = QHBoxLayout()
        retry_row.addWidget(self.retry)
        retry_row.addStretch()
        self.plans_box.addLayout(retry_row)
        column.addLayout(self.plans_box)
        self.trial = QCheckBox("Start with the free trial")
        self.trial.hide()
        column.addWidget(self.trial)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.fields = {}
        for key, label, placeholder in (("fullName", "Full name *", "e.g. Amina Juma"),
                                        ("stationName", "Radio station name *", "e.g. Sauti FM 95.3"),
                                        ("location", "Location *", "e.g. Dodoma, Tanzania"),
                                        ("email", "E-mail address *", "you@station.com"),
                                        ("mobile", "Mobile number *", "+255 700 000 000")):
            edit = QLineEdit()
            edit.setPlaceholderText(placeholder)
            edit.textChanged.connect(self.clear_error)
            self.fields[key] = edit
            form.addRow(label, edit)
        self.referral = QLineEdit()
        self.referral.setPlaceholderText("Optional: from another station's referral link")
        form.addRow("Referral code", self.referral)
        self.message = QPlainTextEdit()
        self.message.setPlaceholderText("Optional: the station's frequency or stream link, its on-air hours, anything we should know")
        self.message.setFixedHeight(80)
        form.addRow("Message / notes", self.message)
        column.addLayout(form)
        column.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color:{theme.RED}")
        self.error.hide()
        outer.addWidget(self.error)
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
        outer.addLayout(row)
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
        chosen = self.chosen_plan()
        self.country.blockSignals(True)
        self.country.clear()
        for c in answer.get("countries") or []:
            self.country.addItem(f"{c.get('name')} ({c.get('currency')})", c.get("iso2"))
        index = self.country.findData((answer.get("priced") or {}).get("country"))
        self.country.setCurrentIndex(max(0, index))
        self.country_row.setVisible(self.country.count() > 1)
        self.country.blockSignals(False)
        for button in self.choice.buttons():
            self.choice.removeButton(button)
            button.parentWidget().deleteLater()
        self.plans_note.hide()
        tiers = answer["tiers"]
        trial = answer.get("trial") or None
        for i, tier in enumerate(tiers):
            card = QFrame()
            card.setObjectName("card")
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 10, 12, 10)
            pick = QRadioButton()
            pick.setProperty("plan", tier.get("code"))
            pick.setProperty("plan_name", tier.get("name"))
            self.choice.addButton(pick)
            row.addWidget(pick, 0, Qt.AlignmentFlag.AlignTop)
            text = QLabel(plan_html(tier, tiers[i - 1] if i else None, answer.get("core"), trial))
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.RichText)
            text.mousePressEvent = lambda event, pick=pick: pick.setChecked(True)
            row.addWidget(text, 1)
            self.plans_box.addWidget(card)
            if tier.get("code") == (chosen or (trial or {}).get("tier") or next((t.get("code") for t in tiers if t.get("recommended")), None)):
                pick.setChecked(True)
        self.plan_chosen()

    def chosen_plan(self):
        button = self.choice.checkedButton()
        return button.property("plan") if button else None

    def plan_chosen(self):
        trial = (self.plans or {}).get("trial") or {}
        plan = self.chosen_plan()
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
        body = request_body(self.form(), plan, trial, self.referral.text())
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
                     "station": body["stationName"], "sent_at": datetime.now().isoformat(timespec="seconds"), "state": "new"}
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
            self.load_plans("")
