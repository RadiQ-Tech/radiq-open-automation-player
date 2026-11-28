"""RadiQ Online linked directly (--device null, port 9345, a temp data folder) against a fake RadiQ Online on
this PC (9344, the endpoints RadiQ Desktop uses): the link test, the key kept, ads downloaded and checked, the week
of breaks made the player's events (today's and tomorrow's), a program from its recording on this PC, a mention's script shown at its time
(reported aired once read), the programs timetable (the program on air named in each play), RadiQ OnAir (the studio phone: its calls
through the engine, a recording, the client SMS told each break's expected time), a break on air and its proof of
play (ad, booking line, break time, the real start), the status report, "unchanged", a
changed schedule, RadiQ Desktop's events turned off, the proof of play kept while RadiQ Online is down, unlinking;
the window's Options › RadiQ Online page and the bottom bar's light (hidden, offscreen). Nothing goes to the real
RadiQ Online.

    python tools/online_test.py [engine.exe] [--log]
"""
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone, when  # noqa: E402

PORT, FAKE = 9345, 9344
GRACE = 4   # seconds an unused ad file waits before it is deleted (a day in use)
API = f"http://127.0.0.1:{PORT}/api"
STATION, KEY = "st1", "secret-key"
ONLINE = f"http://127.0.0.1:{FAKE}/api"
ROOT = Path(__file__).resolve().parent.parent
DATA_NAME = "RadiQ Player (development)"
KEEP = []


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class Fake(BaseHTTPRequestHandler):
    """RadiQ Online: /api/st1/... with x-api-key, and the ad files under /files/."""
    files = {}            # name -> bytes
    ads = []
    blocks = []
    programs = []
    version = "v1"
    asked_versions = []
    asked = []            # the paths asked for, in order
    clients = []
    plays, statuses, downloads = [], [], []
    down = False          # played/ads answers 503
    offline = False       # every request answers 503 (no internet)
    # RadiQ OnAir
    terms_accepted = []
    devices = []
    feed = []             # events with received_at
    corrections = []
    alert_sms = []
    sms_settings = {"enabled": False, "notice_minutes": 2, "language": "sw", "template": "Tangazo lako {ad} litarushwa baada ya dakika {minutes}.",
                    "custom": False, "templates": {"sw": "Tangazo lako {ad} litarushwa baada ya dakika {minutes}.", "en": "Your ad {ad} airs in {minutes} minutes."},
                    "defaults": {"sw": "Tangazo lako {ad} litarushwa baada ya dakika {minutes}.", "en": "Your ad {ad} airs in {minutes} minutes."},
                    "languages": {"sw": "Kiswahili", "en": "English"}, "station": "Radio Test"}
    saved_sms = []
    phone_paths = []

    def reply(self, code, body):
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        self.send_response(code)
        self.send_header("Content-Type", "application/json" if not isinstance(body, bytes) else "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def route(self, method):
        if Fake.offline:
            return self.reply(503, {"message": "offline"})
        url = urllib.parse.urlsplit(self.path)
        if url.path.startswith("/files/"):
            name = urllib.parse.unquote(url.path[len("/files/"):])
            Fake.downloads.append(name)
            return self.reply(200, Fake.files[name]) if name in Fake.files else self.reply(404, {"message": "no"})
        moved = url.path.endswith("/") and url.path.startswith("/api/")   # as Laravel: a path ending in "/" moved
        if moved or url.path.startswith("/old/api/"):                    # or an address moved elsewhere
            self.send_response(301)
            self.send_header("Location", (url.path.rstrip("/") if moved else url.path[len("/old"):]) + (f"?{url.query}" if url.query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        prefix = f"/api/{STATION}/"
        if not url.path.startswith(prefix):
            return self.reply(404, {"message": "Not found"})
        if self.headers.get("x-api-key") != KEY:
            return self.reply(401, {"message": "Unauthorized"})
        path, query = url.path[len(prefix):], urllib.parse.parse_qs(url.query)
        Fake.asked.append(path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}") if method in ("POST", "PUT") else None
        if path.startswith("phone/"):
            Fake.phone_paths.append((method, path))
            return self.phone(method, path, query, body)
        if path == "desktop/connection":
            return self.reply(200, {"message": "Station successfully connected"})
        if path == "radiostation/desktop_api":
            return self.reply(200, {"radio_station": {"radio_station": "Radio Test FM", "slogan": "Sauti yako", "address": "Dar es Salaam",
                                                      "email": "info@radiotest.example", "phone_number": "+255700111222",
                                                      "logo": f"http://127.0.0.1:{FAKE}/files/station logo.png"}})
        if path == "users/client/desktop_api":
            return self.reply(200, {"clients": Fake.clients})
        if path == "program/desktop_api":
            return self.reply(200, {"programs": Fake.programs})
        if path == "ads/desktop_api":
            return self.reply(200, {"ads": Fake.ads})
        if path == "event/desktop_api/blocks":
            asked = query.get("version", [None])[0]
            Fake.asked_versions.append(asked)
            if asked == Fake.version:
                return self.reply(200, {"scope": "week", "version": Fake.version, "unchanged": True})
            return self.reply(200, {"scope": "week", "version": Fake.version, "blocks": Fake.blocks})
        if path == "played/ads":
            if Fake.down:
                return self.reply(503, {"message": "down"})
            Fake.plays.extend(body["plays"])
            return self.reply(200, {"accepted": [p["uuid"] for p in body["plays"]], "rejected": []})
        if path == "desktop/status":
            Fake.statuses.append(body)
            return self.reply(200, {"status": "ok"})
        return self.reply(404, {"message": "Not found"})

    def phone(self, method, path, query, body):
        if (method, path) == ("GET", "phone/station-terms"):
            return self.reply(200, {"version": "1.2", "title": "OnAir Phone terms", "sections": [{"heading": "Recordings",
                                    "body": ["Calls may be recorded."]}], "accepted": None, "current": bool(Fake.terms_accepted)})
        if (method, path) == ("POST", "phone/station-terms"):
            if body.get("version") != "1.2":
                return self.reply(409, {"message": "These terms have changed - read the current version"})
            Fake.terms_accepted.append(body)
            return self.reply(200, {"status": "ok", "version": "1.2"})
        if (method, path) == ("POST", "phone/pairing"):
            if not Fake.terms_accepted:
                return self.reply(409, {"message": "Accept the OnAir Phone terms first", "terms_required": True})
            return self.reply(200, {"code": "ABCD-EFGH", "expires_in": 600})
        if (method, path) == ("GET", "phone/status"):
            return self.reply(200, {"devices": Fake.devices})
        if method == "DELETE" and path.startswith("phone/devices/"):
            Fake.devices = [d for d in Fake.devices if d["device_id"] != path.rsplit("/", 1)[1]]
            return self.reply(200, {"status": "ok"})
        if (method, path) == ("GET", "phone/feed"):
            since = query.get("since", [None])[0]
            since = datetime.fromisoformat(since) if since else None
            events = [e for e in Fake.feed if since is None or datetime.fromisoformat(e["received_at"]) > since]
            return self.reply(200, {"events": events, "now": datetime.now().astimezone().isoformat()})
        if method == "GET" and path.startswith("phone/recordings/"):
            if path.endswith("/call-2"):
                data = Fake.files["soda.wav"]
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Disposition", 'attachment; filename="call-2.wav"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return None
            return self.reply(404, {"message": "This call has no recording"})
        if (method, path) == ("GET", "phone/sms-settings"):
            return self.reply(200, Fake.sms_settings)
        if (method, path) == ("PUT", "phone/sms-settings"):
            Fake.saved_sms.append(body)
            Fake.sms_settings = {**Fake.sms_settings, "enabled": body["enabled"], "notice_minutes": body["notice_minutes"]}
            return self.reply(200, {"status": "ok", **Fake.sms_settings})
        if (method, path) == ("GET", "phone/sms-jobs"):
            return self.reply(200, {"jobs": [{"id": "j1", "block": 10, "client": "Soda Ltd", "ad": "Soda", "number": "+255711000000",
                                              "status": "delivered", "air_at": datetime.now().astimezone().isoformat(), "corrected": True}]})
        if (method, path) == ("POST", "phone/alert-sms"):
            if not Fake.devices:
                return self.reply(409, {"message": "No OnAir Phone is paired: pair the studio phone first (Tools > OnAir Phone)"})
            Fake.alert_sms.append(body)
            return self.reply(200, {"queued": len(body["numbers"])})
        if (method, path) == ("POST", "phone/sms-jobs/correct"):
            Fake.corrections.append({**body, "told_at": time.time()})
            return self.reply(200, {"changed": 1})
        return self.reply(404, {"message": "Not found"})

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def log_message(self, *args):
        pass


def wait(condition, seconds):
    end = time.time() + seconds
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.1)
    return None


def online_events():
    return [e for e in call("GET", "/events")[1] if e.get("source") == "radiq-online"]


EARLIER = {}   # the earlier RadiQ's install folder (made in main)


def make_earlier(work):
    """An earlier RadiQ as the older RadiQ app keeps it (its watchdog package): <folder>/_internal/radiq_app/_internal/
    {Database/settings.db (shelve), Database/radiq.db, files/ads}. Its file paths are another PC's (the folder was
    moved), so the files are found in files/ads; a broken one is refused by the engine."""
    import shelve
    import sqlite3
    folder = work / "radiq_app_old"
    root = folder / "_internal" / "radiq_app" / "_internal"
    (root / "Database").mkdir(parents=True)
    (root / "files" / "ads").mkdir(parents=True)
    (folder / "Radiq.exe").write_bytes(b"")
    with shelve.open(str(root / "Database" / "settings.db"), flag="c") as saved:
        saved["radiq_online"] = {"account_id": STATION, "api_url": ONLINE + "/", "api_key": KEY}
        saved["app"] = {"installed_version": "1.0.0"}
    (root / "files" / "ads" / "1739869473_soda.wav").write_bytes(Fake.files["soda.wav"])
    (root / "files" / "ads" / "1739869999_broken.mp3").write_bytes(Fake.files["broken.mp3"])
    db = sqlite3.connect(root / "Database" / "radiq.db")
    db.execute("CREATE TABLE radio (id INTEGER PRIMARY KEY, name TEXT)")
    db.execute("INSERT INTO radio (name) VALUES ('Radio Test FM')")
    db.execute("CREATE TABLE ad (id INTEGER PRIMARY KEY, online_id INTEGER, title TEXT, file_path TEXT, file_url TEXT)")
    files = f"http://127.0.0.1:{FAKE}/files"
    old = "C:/radiq_app/_internal/radiq_app/_internal/files/ads/".replace("/", chr(92))   # another PC's paths
    db.executemany("INSERT INTO ad (online_id, title, file_path, file_url) VALUES (?, ?, ?, ?)", [
        (1, "Soda", old + "1739869473_soda.wav", f"{files}/soda.wav"),
        (3, "Broken", old + "1739869999_broken.mp3", f"{files}/broken.mp3"),
        (9, "Gone", old + "gone.mp3", f"{files}/gone.mp3")])
    db.execute("CREATE TABLE eventrunninglog (id INTEGER PRIMARY KEY, date TEXT)")
    db.execute("INSERT INTO eventrunninglog (date) VALUES ('2026-03-03')")
    db.commit()
    db.close()
    EARLIER["folder"] = folder
    return folder


def window_checks(appdata, results):
    """Options › RadiQ Online and the light, against the engine (linked at this point)."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["APPDATA"] = str(appdata)
    (appdata / DATA_NAME).mkdir(parents=True)
    (appdata / DATA_NAME / "window.json").write_text(json.dumps({"show_splash": False, "show_scripts": True, "script_dip": True}))
    sys.path.insert(0, str(ROOT / "window"))
    import radiq_player_window as w
    import theme
    theme.use("dark")
    from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox
    app = QApplication(sys.argv)
    w.StudioWindow.start_engine = lambda self: None
    w.window_at_logon = lambda name=None: False
    w.set_window_at_logon = lambda on, name=None: None
    w.StudioWindow.set_start_with_windows = lambda self, on: self.start_with_windows.setChecked(False)
    w.StudioWindow.show_start_with_windows = lambda self: self.start_with_windows.setChecked(False)
    told = []
    QMessageBox.warning = lambda parent, title, text, *a, **k: told.append(text)
    QMessageBox.information = lambda parent, title, text, *a, **k: told.append(text)
    window = w.StudioWindow(f"http://127.0.0.1:{PORT}", None, w.options.load_window_settings(appdata / DATA_NAME / "window.json"))

    def pump(condition, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.03)
        return False

    lit = pump(lambda: window.online_button.isVisibleTo(window) and "RadiQ Online" in window.online_button.text())
    results.append(check("the bottom bar's light: RadiQ Online, green when linked, what it holds in its tip",
                         lit and window.online_button.text().startswith("●") and "Breaks:" in window.online_button.toolTip(),
                         (window.online_button.text(), window.online_button.toolTip())))
    dialog = w.options.OptionsDialog(window, "RadiQ Online")
    loaded = pump(lambda: dialog.online is not None and "Linked" in dialog.online_status.text())
    station = pump(lambda: dialog.station_group.isVisibleTo(dialog) and "Radio Test FM" in dialog.station_text.text())
    results.append(check("...the station shown on the page (name, slogan, contacts, logo); its name in the window's title",
                         station and "Sauti yako" in dialog.station_text.text() and dialog.station_logo.pixmap() is not None
                         and not dialog.station_logo.pixmap().isNull() and "Radio Test FM" in window.windowTitle(),
                         (dialog.station_text.text(), window.windowTitle())))
    results.append(check("linked: no Join RadiQ Online (the Settings menu, the Options page)",
                         not window.join_action.isVisible() and dialog.join_group.isHidden()))
    window.show_online({"state": {"enabled": False}}, None)   # as an unlinked player's status: offered again
    offered = window.join_action.isVisible()
    window.show_online({"state": {"enabled": True}}, None)
    results.append(check("...not linked: Join RadiQ Online offered again", offered and not window.join_action.isVisible()))
    results.append(check("Options › RadiQ Online: the settings shown (the key hidden, never given back), the state",
                         loaded and dialog.page_title.text() == "RadiQ Online" and dialog.online_enabled.isChecked()
                         and dialog.online_station.text() == STATION and dialog.online_api.text() == ONLINE
                         and dialog.online_key.text() == "" and "Set" in dialog.online_key.placeholderText()
                         and dialog.online_unused.isChecked()
                         and "today" in dialog.online_status.text(),
                         (dialog.online_status.text(), dialog.online_key.placeholderText())))
    dialog.test_online()
    tested = pump(lambda: "successfully connected" in dialog.online_test_result.text())
    dialog.online_key.setText("wrong")
    dialog.test_online()
    refused = pump(lambda: "refused the API key" in dialog.online_test_result.text())
    dialog.online_key.clear()
    results.append(check("...Test the connection: with the key kept here, and a wrong one typed refused", tested and refused,
                         dialog.online_test_result.text()))
    # Import from an earlier RadiQ…: no RadiQ in a folder said; the earlier one's link tested, its files copied, saved
    # through the button, as the station does (the folder from the dialog)
    picked = [str(appdata), str(EARLIER["folder"])]
    w.options.QFileDialog.getExistingDirectory = lambda *a, **k: picked.pop(0)
    dialog.online_import.click()
    no_radiq = "No RadiQ data" in dialog.online_test_result.text()
    shown = []
    dialog.confirm_import = lambda about: shown.append(about) or True
    dialog.online_import.click()
    done = pump(lambda: "Linked as the earlier RadiQ was" in dialog.online_test_result.text(), 20.0)
    results.append(check("Options › RadiQ Online › Import from an earlier RadiQ…: a folder without one told; the earlier one's "
                         "link filled in, tested and saved, its ad files copied (here already), the earlier RadiQ to close told",
                         no_radiq and done and len(shown) == 1 and dialog.online_station.text() == STATION
                         and dialog.online_api.text() == ONLINE and dialog.online_enabled.isChecked()
                         and "here already" in dialog.online_test_result.text()
                         and "Close the earlier RadiQ" in dialog.online_test_result.text(),
                         dialog.online_test_result.text()))
    # the studio phone: its light, the window's three tabs, pairing after the terms, a recording queued
    light = pump(lambda: window.phone_button.isVisibleTo(window) and "battery low" in window.phone_button.text(), 15.0)
    results.append(check("the bottom bar's OnAir Phone light: amber with what's wrong (battery low, not charging)",
                         light, (window.phone_button.text(), window.phone_button.toolTip())))
    phone = w.onair_phone.OnAirPhoneDialog(window)
    first_tab = (phone.tabs.tabText(phone.tabs.currentIndex()), [phone.tabs.tabText(i) for i in range(phone.tabs.count())])
    results.append(check("Settings › OnAir Phone: Phones (pairing) the first tab, open at it; then Client SMS (listeners' messages "
                         "are in Tools › Messages)",
                         first_tab == ("Phones", ["Phones", "Client SMS"]), first_tab))
    box = window.inbox_window()
    fed = pump(lambda: len(box.inbox.messages) == 2 and phone.jobs_table.rowCount() == 1 and phone.sms_settings is not None, 25.0)
    box.show_messages()
    listed = [(m.sender, m.number, m.text) for m in box.inbox.messages]
    results.append(check("Messages: listeners' SMS and calls (newest first, the listener's name); OnAir Phone: today's client SMS, "
                         "its wording with a preview",
                         fed and listed == [("+255712000222", "+255712000222", "Incoming call, 2:15"),
                                            ("Juma", "+255712000111", "Salamu kwa wote")]
                         and phone.jobs_table.item(0, 4).text() == "Delivered · time corrected"
                         and "Radio" not in phone.sms_preview.text() and "Vodacom Bundles" in phone.sms_preview.text(),
                         (listed, phone.sms_preview.text())))
    # Pair a phone: the terms window first (RadiQ Bridge's): Accept only with a name and the tick
    phone.pair()
    terms = pump(lambda: phone.terms_dialog is not None and phone.terms_dialog.isVisible()
                 and "Calls may be recorded" in phone.terms_dialog.text.toPlainText())
    dialog = phone.terms_dialog
    dialog.name.setText("Asha Mohamed")
    without_tick = dialog.accept_button.isEnabled()
    dialog.role.setText("Station manager")
    dialog.agree.setChecked(True)
    with_tick = dialog.accept_button.isEnabled()
    not_paired_yet = not phone.pairing.isVisibleTo(phone) and not Fake.terms_accepted
    dialog.accept_button.click()
    paired = pump(lambda: phone.pairing.isVisibleTo(phone) and phone.pair_code.text() == "ABCD-EFGH" and bool(phone.qr.matrix))
    accepted = Fake.terms_accepted[-1] if Fake.terms_accepted else {}
    results.append(check("Pair a phone: the terms window first (no code yet; Accept only with a name and the tick), accepted in a "
                         "name and role (with this PC's), then the QR code and the code",
                         terms and not without_tick and with_tick and not_paired_yet and paired
                         and accepted.get("accepted_by") == "Asha Mohamed" and accepted.get("role") == "Station manager"
                         and accepted.get("version") == "1.2" and accepted.get("computer"), (terms, paired, accepted)))
    # Terms and privacy ›: once accepted, to read (no Accept)
    phone.terms_dialog = None
    phone.terms_link.linkActivated.emit("#")
    read_only = pump(lambda: phone.terms_dialog is not None and phone.terms_dialog.isVisible())
    reading = phone.terms_dialog
    results.append(check("...Terms and privacy ›: the accepted terms to read (Close, no Accept)",
                         read_only and reading.accept_button is None, read_only))
    if reading:
        reading.reject()
    # a recorded call's Play next (Messages): its recording next in the queue; an SMS has none
    call_card = next((c for c in box.cards if c.message.kind == "call"), None)
    sms_card = next((c for c in box.cards if c.message.kind == "sms"), None)
    enabled = bool(call_card and call_card.play and call_card.play.isEnabled()) and not getattr(sms_card, "play", None)
    if call_card and call_card.play:
        call_card.play.click()
    def recording_taken():   # queued next; or already on air or played, if the song before it ended meanwhile
        on_air = (call("GET", "/status")[1].get("now_playing") or {}).get("file") or ""
        return (any(Path(q["file"]).name == "call-2.wav" for q in call("GET", "/queue")[1]) or Path(on_air).name == "call-2.wav"
                or any(Path(p.get("file") or "").name == "call-2.wav" for p in call("GET", "/played?limit=5")[1]))

    queued = pump(recording_taken, 10.0)
    results.append(check("...Messages: a recorded call's Play next puts its recording next in the queue", enabled and queued,
                         (enabled, box.summary.text())))
    phone.sms_enabled.setChecked(True)
    phone.sms_minutes.setValue(3)
    phone.save_sms()
    saved = pump(lambda: bool(Fake.saved_sms))
    results.append(check("...the client SMS turned on, 3 min before: saved in RadiQ Online", saved and Fake.saved_sms[-1]["enabled"] is True
                         and Fake.saved_sms[-1]["notice_minutes"] == 3 and Fake.saved_sms[-1]["template"] is None, Fake.saved_sms))
    phone.close()
    # a listener's call rings, then an SMS: the bar and the footer (after the main window's first feed: the day's history)
    pump(lambda: getattr(window, "phone_fed", False), 25.0)
    stamp = datetime.now().astimezone()
    Fake.feed.append({"id": "ring-3", "type": "call.ringing", "at": stamp.isoformat(), "received_at": stamp.isoformat(),
                      "number": "+255712000333", "listener": "Neema", "calls_week": 2, "sms_week": 1})
    Fake.feed.append({"id": "sms-4", "type": "sms.received", "at": stamp.isoformat(), "received_at": stamp.isoformat(),
                      "number": "+255712000444", "text": "Wimbo mzuri!"})
    rang = pump(lambda: window.call_bar.isVisibleTo(window) and "Neema" in window.call_bar.text(), 25.0)
    sms = pump(lambda: window.sms_bar.isVisibleTo(window) and "Wimbo mzuri" in window.sms_bar.text(), 5.0)
    results.append(check("the main window: a ringing call in the bar (with this week's calls), a new SMS on its own line",
                         rang and "Called twice and sent 1 SMS this week" in window.call_bar.text() and sms,
                         (window.call_bar.text(), window.sms_bar.text())))
    # Messages (RadiQ Bridge's window): the day's as cards, the new SMS outlined and counted in the status bar
    counted = pump(lambda: "1 new" in window.messages_button.text() and window.messages_action.iconText() == " Messages (1)", 5.0)
    window.sms_bar.click()
    box = window.messages
    shown = pump(lambda: box.isVisible() and len(box.cards) >= 3, 5.0)
    first = box.cards[0] if box.cards else None
    senders = [c.message.sender for c in box.cards]
    box.filter_buttons["call"].click()
    calls = [c.message.kind for c in box.cards]
    box.filter_buttons["all"].click()
    box.search.setText("salamu")
    found = [c.message.sender for c in box.cards]
    box.search.setText("")
    size = box.text_size
    box.bigger.click()
    bigger = box.text_size > size and window.window_settings.get("messages_text_size") == box.text_size
    first = box.cards[0] if box.cards else None
    first_new = bool(first and first.message.new and first.pill.isVisibleTo(first))
    box.close()
    read = pump(lambda: box.inbox.unread == 0 and window.messages_button.text() == "✉ Messages", 3.0)
    results.append(check("Messages (Ctrl+Shift+M, the SMS line's click): the day's SMS and calls as cards, newest first and new "
                         "outlined (counted in the status bar and the toolbar's Messages), Calls only, a search, A+ kept; closed: read",
                         counted and shown and senders[0] == "+255712000444" and first_new and set(calls) == {"call"}
                         and found == ["Juma"] and bigger and read, (counted, shown, first_new, bigger, read, senders, calls, found, window.messages_button.text())))
    ended = datetime.now().astimezone()
    Fake.feed.append({"id": "end-5", "type": "call.ended", "at": ended.isoformat(), "received_at": ended.isoformat(),
                      "number": "+255712000333", "direction": "incoming", "answered": True, "duration_s": 20})
    gone = pump(lambda: not window.call_bar.isVisibleTo(window), 25.0)
    results.append(check("...the bar goes when the call ends", gone, window.call_bar.text()))

    # the status bar says when it synced; Tools › RadiQ Online ads… lists them (Not ready: why), the selected one's details
    window.api.call("GET", "/online", done=window.show_online)
    bar = pump(lambda: "synced" in window.online_button.text(), 5.0) and window.online_button.text()
    ads_window = w.online_ads.OnlineAdsDialog(window)
    pump(lambda: ads_window.table.rowCount() >= 6, 5.0)
    titles = [ads_window.table.item(r, 0).text().split("  ·  ")[0] for r in range(ads_window.table.rowCount())]
    not_ready = next(b for b in ads_window.chips.buttons() if b.text() == "Not ready")
    not_ready.click()
    pump(lambda: False, 0.3)
    shown_not_ready = [ads_window.table.item(r, 0).text() for r in range(ads_window.table.rowCount())]
    next(b for b in ads_window.chips.buttons() if b.text() == "All").click()
    ads_window.search.setText("bank")
    ads_window.table.selectRow(0)
    pump(lambda: False, 0.3)
    details = (ads_window.ad_title.text(), ads_window.ad_client.text(), ads_window.fields["length"].text(),
               ads_window.listen_button.isVisibleTo(ads_window), ads_window.summary.text())
    ads_window.close()
    results.append(check("the status bar: RadiQ Online synced at its time; Tools › RadiQ Online ads…: every ad (booked first), "
                         "Not ready shows the one that couldn't download, a search, the selected one's details and Listen",
                         bool(bar) and len(titles) == 6 and titles[-1] in ("Old offer", "Read me", "Show", "Broken")
                         and shown_not_ready == ["Broken"] and details[0] == "Bank" and details[1] == "Benki Yetu"
                         and details[2] == "0:13" and details[3] and "booked this week on this PC" in details[4],
                         (bar, titles, shown_not_ready, details)))
    window.side_tabs.setCurrentWidget(window.ads_page)
    shown = pump(lambda: window.ads_table.rowCount() >= 5 and window.ads_table.isVisibleTo(window))
    cells = [[window.ads_table.item(r, c).text() for c in range(5)] for r in range(window.ads_table.rowCount())]
    late_row = any(c[3] == "Played late" and c[1].startswith("Soda") for c in cells)
    results.append(check("the Ads today tab (right column): each ad (its client), its break, Played / Read / Missed / Played late, "
                         "sent; the day's counts",
                         shown and window.side_tabs.tabText(window.side_tabs.currentIndex()) == "Ads today"
                         and any(c[3] == "Played" and c[4] == "✓ Sent" and c[1].startswith("Bank") and "Benki Yetu" in c[1] for c in cells)
                         and any(c[3] == "Read" for c in cells) and any(c[3] == "Missed" for c in cells) and late_row
                         and int((re.search(r"(\d+)</b> played", window.ads_summary.text()) or [0, 0])[1]) >= 5 and "missed" in window.ads_summary.text(),
                         (cells, window.ads_summary.text())))
    # the line across the window about missed ads: off by default (Options › RadiQ Online › Missed ads); turned on,
    # linked directly only; ✕ hides it until more are missed
    window.show_missed_banner(call("GET", "/online/today")[1])
    off_by_default = not window.window_settings.get("missed_line") and not window.missed_banner.isVisibleTo(window)
    dialog = w.options.OptionsDialog(window, "RadiQ Online")
    unticked = not dialog.missed_line.isChecked()
    dialog.missed_line.setChecked(True)
    dialog.apply(False)
    dialog.close()
    results.append(check("the missed-ads line: off by default (not shown); Options › RadiQ Online › Missed ads turns it on",
                         off_by_default and unticked and window.window_settings.get("missed_line") is True,
                         (off_by_default, unticked, window.window_settings.get("missed_line"))))
    window.show_missed_banner(call("GET", "/online/today")[1])
    banner = pump(lambda: window.missed_banner.isVisibleTo(window), 12.0)
    banner_text = window.missed_text.text()
    window.hide_missed_banner()
    window.ads_shown = None
    window.refresh_lists()
    pump(lambda: False, 2.5)
    stays_hidden = not window.missed_banner.isVisibleTo(window)
    window.missed_hidden = 0
    window.online_linked = False
    window.show_missed_banner(call("GET", "/online/today")[1])
    unlinked_hidden = not window.missed_banner.isVisibleTo(window)
    window.online_linked = True
    window.show_missed_banner(call("GET", "/online/today")[1])
    back = window.missed_banner.isVisibleTo(window)
    results.append(check("a line across the main window about missed ads (how many, which breaks); ✕ hides it until more; "
                         "not when RadiQ Online isn't linked",
                         banner and "1 ad missed today" in banner_text and "break" in banner_text and stays_hidden and unlinked_hidden and back,
                         (banner, banner_text, stays_hidden, unlinked_hidden, back)))
    # Play next on a missed ad, from the window: the buttons only with a missed one chosen; then "To play late"
    off_before = not window.missed_next.isEnabled()
    missed_row = next(r for r in range(window.ads_table.rowCount()) if window.ads_table.item(r, 3).text() == "Missed")
    window.ads_table.selectRow(missed_row)
    on_after = window.missed_next.isEnabled() and window.missed_now.isEnabled()
    window.play_missed(False)
    marked = pump(lambda: any(window.ads_table.item(r, 3).text() == "To play late" for r in range(window.ads_table.rowCount())), 8.0)
    late_queued = [q for q in call("GET", "/queue")[1] if (q.get("event_name") or "").endswith("(late)")]
    results.append(check("...a missed ad chosen there: Play next / Play now (off until one is chosen); Play next queues it "
                         "(\"(late)\") and the list says To play late",
                         off_before and on_after and marked and len(late_queued) == 1 and "to play late" in window.ads_summary.text()
                         and "reported to RadiQ Online" in window.missed_note.text(),
                         (off_before, on_after, marked, [q.get("event_name") for q in late_queued], window.missed_note.text())))
    for q in late_queued:
        call("DELETE", f"/queue/{q['id']}")
    # the line's Play them next: every missed ad (asks first), then the line goes
    pump(lambda: any(window.ads_table.item(r, 3).text() == "Missed" for r in range(window.ads_table.rowCount())), 12.0)
    real_question = w.QMessageBox.question
    w.QMessageBox.question = lambda *a, **k: w.QMessageBox.StandardButton.Yes
    window.play_all_missed()
    w.QMessageBox.question = real_question
    gone = pump(lambda: not window.missed_banner.isVisibleTo(window), 12.0)
    all_queued = [q for q in call("GET", "/queue")[1] if (q.get("event_name") or "").endswith("(late)")]
    results.append(check("...its Play them next: every missed ad after what is on air, then the line goes",
                         gone and len(all_queued) == 1, (gone, [q.get("event_name") for q in all_queued])))
    for q in all_queued:
        call("DELETE", f"/queue/{q['id']}")
    table = w.ProgramsDialog(window)
    listed = pump(lambda: table.table.rowCount() == 2)
    grid = table.table
    today_col = datetime.now().weekday()
    slots = [grid.verticalHeaderItem(r).text() for r in range(grid.rowCount())]
    cells = [[grid.item(r, c).text() for c in range(7)] for r in range(grid.rowCount())]
    news_row = next((r for r, row in enumerate(cells) if row[0].startswith("News")), None)
    live = grid.item(news_row, today_col) if news_row is not None else None
    results.append(check("Tools › Programs timetable: a week as RadiQ Bridge shows it (the days across, a row per time "
                         "slot), each day's cells the program and its presenters; today's marked, the one on air in green "
                         "(bold); on air now said",
                         listed and len(slots) == 2 and all(" – " in s for s in slots)
                         and all(c == "Morning Show" + chr(10) + "Asha" for c in cells[1 - news_row])
                         and all(c == "News" + chr(10) + "Juma Ali" for c in cells[news_row])
                         and "today" in grid.horizontalHeaderItem(today_col).text() and live.font().bold()
                         and live.foreground().color().name().lower() == w.theme.GREEN.lower()
                         and "On air now: News" in table.now_label.text() and "Juma Ali" in table.now_label.text(),
                         (slots, cells, table.now_label.text())))
    table.close()
    # Schedule › Plays: a RadiQ Online break's ads by their names (not 2-bank.wav), each with its file in the tip
    def plays_cell():
        t = window.events_table
        for r in range(t.rowCount()):
            if t.item(r, 3) and t.item(r, 3).text().startswith("Ad break") and t.item(r, 6).text().startswith("Bank,"):
                return t.item(r, 6)
        return None
    named = pump(lambda: plays_cell() is not None, 15.0)
    cell = plays_cell()
    results.append(check("Schedule › Plays: a RadiQ Online break's ads by RadiQ Online's names, each with its file in the tip; its Type Break",
                         named and cell.text() == "Bank, Soda" and "1: Bank  (2-bank.wav)" in cell.toolTip()
                         and window.events_table.item(cell.row(), 4).text() == "Break",
                         cell and (cell.text(), cell.toolTip())))
    # a jingle group for a program: picked from the timetable, then shown while its program is on air
    pump(lambda: bool(window.cart_groups))
    picked = {}

    def run_group_dialog(self):
        pump(lambda: self.program.count() == 3 and self.program.isEnabled())
        picked["listed"] = [self.program.itemText(i) for i in range(self.program.count())]
        lay = self.layout()
        picked["first"] = lay.indexOf(self.program) < lay.indexOf(self.name) and self.program.isVisibleTo(self)
        self.program.setCurrentIndex(self.program.findData(2))
        picked["name"] = self.name.text()
        return QDialog.DialogCode.Accepted

    w.CartGroupDialog.exec = run_group_dialog
    window.add_cart_group()
    saved = pump(lambda: any(g.get("program") == 2 for g in call("GET", "/carts")[1].get("groups", [])))
    groups = call("GET", "/carts")[1].get("groups", [])
    results.append(check("Add a group: the programs from RadiQ Online to pick from; News picked names it News jingles, kept with "
                         "its program",
                         saved and picked.get("name") == "News jingles" and len(picked.get("listed", [])) == 3
                         and picked["listed"][0].startswith("None") and any(t.startswith("News") for t in picked["listed"])
                         and [g["name"] for g in groups][-1] == "News jingles",
                         (picked, [(g["name"], g.get("program")) for g in groups])))
    window.online_linked = False   # not linked: no program list; renaming keeps the program it had
    unlinked = w.CartGroupDialog(window, "Rename this group", "News jingles", 2)
    hidden = not unlinked.program.isVisibleTo(unlinked) and not unlinked.program_label.isVisibleTo(unlinked)
    unlinked.name.setText("News jingles 2")
    kept_program = unlinked.chosen()
    unlinked.deleteLater()
    window.online_linked = True
    results.append(check("...the program first in the window; not linked, no program list (renaming keeps a group's program)",
                         picked.get("first") is True and hidden and kept_program == ("News jingles 2", 2),
                         (picked.get("first"), hidden, kept_program)))
    news = len(window.cart_groups) - 1
    now_id = (call("GET", "/online")[1]["state"].get("program_now") or {}).get("id")
    window.cart_group_chosen(0)
    window.program_seen = None                      # before News began
    window.follow_program({"program_now": {"id": 2}})
    on_news = window.cart_group
    window.follow_program({"program_now": {"id": 1}})   # Morning Show: no group of its own
    back = window.cart_group
    window.cart_group_chosen(news)                       # picked by hand during Morning Show: kept
    window.follow_program({"program_now": {"id": 1}})
    kept = window.cart_group
    window.cart_group_chosen(0)
    window.window_settings["carts_follow_program"] = False
    window.follow_program({"program_now": {"id": 2}})
    off = window.cart_group
    window.window_settings["carts_follow_program"] = True
    results.append(check("...shown when its program starts (the program on air from the engine), back to the first group "
                         "after it; one picked by hand kept until the next program; not when turned off",
                         now_id == 2 and on_news == news and back == 0 and kept == news and off == 0
                         and window.cart_group_box.currentText().endswith("Radio jingles"),
                         (now_id, on_news, back, kept, off, news)))
    # a group for a program not on air now (another time or day): not left shown, its program's days and time said
    told_later = []
    real_information = w.QMessageBox.information
    w.QMessageBox.information = lambda parent, title, text, *a, **k: told_later.append(text)

    def pick_morning(self):
        pump(lambda: self.program.count() == 3 and self.program.isEnabled())
        self.program.setCurrentIndex(self.program.findData(1))
        return QDialog.DialogCode.Accepted

    w.CartGroupDialog.exec = pick_morning
    window.follow_program({"program_now": {"id": 2}})   # News on air
    window.add_cart_group()
    w.QMessageBox.information = real_information
    morning = [i for i, g in enumerate(window.cart_groups) if g.get("program") == 1]
    results.append(check("...a group made for a program not on air now isn't left shown (News's group back), told when it "
                         "shows; the programs listed with their days",
                         len(morning) == 1 and window.cart_group == news and len(told_later) == 1
                         and "Morning Show" in told_later[0] and "Every day" in told_later[0]
                         and all("Every day" in t for t in picked["listed"][1:]),
                         (morning, window.cart_group, news, told_later, picked.get("listed"))))
    dialog.online_sync.setValue(9)
    dialog.apply(False)
    saved = pump(lambda: call("GET", "/online")[1].get("sync_minutes") == 9)
    state = call("GET", "/online")[1]
    results.append(check("...Save: the change kept, the key left as it was", saved and state.get("has_key") is True and not told,
                         (state.get("sync_minutes"), state.get("has_key"), told)))
    dialog.close()
    # a script of the station's own (a .txt event): shown full-size at its time, a tab with its name
    pump(lambda: False, 2.0)   # the mention aired a moment ago may be shown first (within its minute): closed
    if getattr(window, "script_window", None) is not None:
        window.script_window.close()
    script_file = appdata / "Weather.txt"
    script_file.write_text("Sunny in Dar es Salaam, 31 degrees.", encoding="utf-8")
    due = datetime.now() + timedelta(seconds=4)
    from reportlab.pdfgen import canvas   # a real PDF script (a mention's): Qt's viewer once crashed drawing one
    pdf = canvas.Canvas(str(appdata / "Soda mention.pdf"))
    pdf.drawString(72, 720, "Soda: cold and sweet, at every shop.")
    pdf.save()
    call("POST", "/events", {"name": "Weather", "time": due.strftime("%H:%M:%S"), "files": [str(script_file), str(appdata / "Soda mention.pdf")]})
    early = pump(lambda: getattr(window, "script_window", None) is not None and window.script_window.isVisible(), 2.0)
    shown = pump(lambda: getattr(window, "script_window", None) is not None and window.script_window.isVisible(), 10.0)
    sw = getattr(window, "script_window", None)
    tab = sw.tabs.widget(0) if sw and sw.tabs.count() else None
    pump(lambda: False, 1.0)   # the PDF drawn
    pdf_tab = sw.tabs.widget(1) if sw and sw.tabs.count() > 1 else None
    results.append(check("the window: a script opens at its time (not before), a tab each (its text, a PDF drawn); the mic left alone",
                         not early and shown and sw.tabs.tabText(0) == "Weather" and "Sunny" in tab.toPlainText()
                         and sw.tabs.tabText(1) == "Soda mention" and getattr(pdf_tab, "document_", None) is not None
                         and pdf_tab.document_.pageCount() == 1
                         and "Weather" in sw.heading.text() and not sw.opened_mic,
                         (early, shown, sw and sw.tabs.count(), sw and sw.heading.text())))
    dipped = pump(lambda: call("GET", "/status")[1].get("script_dip_db") == -20, 5.0)
    note = sw.note.text()
    weather = next((x for x in call("GET", "/scripts")[1] if x.get("name") == "Weather"), {})
    sw.done_reading()
    lifted = pump(lambda: call("GET", "/status")[1].get("script_dip_db") is None, 5.0)
    marked = pump(lambda: next((x for x in call("GET", "/scripts")[1] if x.get("name") == "Weather"), {}).get("read") is True, 5.0)
    results.append(check("...the music 20 dB lower while it is shown (Options › Events, turned on here: off by default), back up at "
                         "Done reading, which marks the script read (not before)",
                         dipped and lifted and "20 dB lower" in note and weather.get("read") is False and marked and not sw.isVisible(),
                         (dipped, lifted, note, weather.get("read"), marked)))
    # the first link's window: not for the account linked before the window opened, then once for another
    first_key = f"{ONLINE}|{STATION}"
    results.append(check("the first link's window: not shown for an account already linked when the window opened (only remembered)",
                         getattr(window, "welcome", None) is None and first_key in window.window_settings.get("online_welcomed", []),
                         window.window_settings.get("online_welcomed")))
    other = f"http://localhost:{FAKE}/api"   # the same fake RadiQ Online at another address: another account here
    linking = w.options.OptionsDialog(window, "RadiQ Online")
    linking.show()
    pump(lambda: linking.online is not None)
    linking.online_enabled.setChecked(False)
    linking.online_api.setText(other)
    linking.test_online()
    told_to_tick = pump(lambda: "Now tick" in linking.online_test_result.text(), 10.0)
    results.append(check("...Test the connection with Link not ticked: connected, and told to tick it and press Apply",
                         told_to_tick, linking.online_test_result.text()))
    linking.online_enabled.setChecked(True)
    linking.apply(False)
    opened = pump(lambda: getattr(window, "welcome", None) is not None and window.welcome.isVisible(), 20.0)
    welcome = getattr(window, "welcome", None)
    finished = opened and pump(lambda: "is on this PC" in welcome.sync_note.text() and "ads ready" in welcome.labels["ads"].text()
                                       and "Breaks:" in welcome.labels["breaks"].text() and welcome.player_state is not None, 30.0)
    texts = {k: v.text() for k, v in welcome.labels.items()} if welcome else {}
    playing_ok = welcome is not None and (("air at their times" in welcome.playing_label.text()) if welcome.player_state == "playing"
                                          else ("isn't playing" in welcome.playing_label.text() and welcome.play_button.isVisibleTo(welcome)))
    results.append(check("...linked to another account: Connected to RadiQ Online with the station's name and logo, the first sync "
                         "line by line (profile, ads ready, breaks and the next one, programs), whether it plays, breaks on the dot",
                         finished and "Radio Test FM" in welcome.subtitle.text() and welcome.logo.isVisibleTo(welcome)
                         and "Radio Test FM" in texts["profile"] and "2 clients" in texts["clients"] and "today" in texts["breaks"] and "Programs timetable: 2 programs" in texts["programs"]
                         and playing_ok and "on the dot" in welcome.hard_label.text() and "Radio Test FM" in linking.station_text.text(),
                         (texts, welcome and welcome.sync_note.text(), welcome and welcome.subtitle.text(), linking.station_text.text())))
    welcome.ads_button.click()
    gone = pump(lambda: not welcome.isVisible() and not linking.isVisible())
    results.append(check("...Ads today: this window and Options closed, the Ads today tab shown; the account remembered",
                         gone and window.side_tabs.currentWidget() is window.ads_page
                         and f"{other}|{STATION}" in window.window_settings.get("online_welcomed", []),
                         (gone, window.side_tabs.currentIndex(), window.window_settings.get("online_welcomed"))))
    window.welcome = None
    window.show_online({**call("GET", "/online")[1]}, None)
    pump(lambda: False, 2.0)
    results.append(check("...not shown again for that account", window.welcome is None, None))
    KEEP.append(dict(locals()))   # Qt objects kept until os._exit


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_online_"))
    data = work / "data"
    data.mkdir()
    for name, seconds, freq in (("soda.wav", 1.0, 500), ("bank.wav", 1.2, 600)):
        tone(work / name, seconds, rate=48000, freq=freq)
        Fake.files[name] = (work / name).read_bytes()
    Fake.files["broken.mp3"] = b"this is not audio" * 100
    Fake.files["script.pdf"] = b"%PDF-1.4 a script"
    import base64   # a 1x1 PNG: the station's logo
    Fake.files["station logo.png"] = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    tone(work / "show.wav", 3.0, rate=48000, freq=300)      # a program's recording, already on this PC
    tone(work / "song.wav", 60.0, rate=48000, freq=200)
    files = f"http://127.0.0.1:{FAKE}/files"
    Fake.ads = [
        {"id": 1, "title": "Soda", "category": "jingle", "file_url": f"{files}/soda.wav", "studio_path": None, "client_id": 7},
        {"id": 2, "title": "Bank", "category": "jingle", "file_url": f"{files}/bank.wav", "studio_path": None, "client_id": 8},
        {"id": 3, "title": "Broken", "category": "jingle", "file_url": f"{files}/broken.mp3", "studio_path": None},
        {"id": 4, "title": "Show", "category": "program", "file_url": None, "studio_path": str(work / "show.wav")},
        {"id": 5, "title": "Read me", "category": "mention", "file_url": f"{files}/script.pdf", "studio_path": None},
        {"id": 6, "title": "Old offer", "category": "jingle", "file_url": f"{files}/old.wav", "studio_path": None, "client_id": 7},
    ]
    Fake.clients = [{"id": 7, "display_name": "Soda Ltd", "has_agent": False, "agents": [],
                     "user": {"email": "soda@example.com", "phone_number": "+255700000007"}},
                    {"id": 8, "display_name": "Benki Yetu", "has_agent": False, "agents": [],
                     "user": {"email": "bank@example.com", "phone_number": "+255700000008"}}]
    now = datetime.now()
    if now.hour == 23 and now.minute >= 55:   # the breaks must stay today
        time.sleep((60 - now.minute) * 60 - now.second + 5)
        now = datetime.now()
    today, tomorrow, later = now.date(), now.date() + timedelta(days=1), now.date() + timedelta(days=3)
    on_air = now + timedelta(seconds=25)
    day = lambda d: d.strftime("%a")
    Fake.blocks = [
        {"id": 10, "day": day(today), "date": str(today), "time": on_air.strftime("%H:%M:%S"), "events": [
            {"ad_id": 2, "transaction_detail_id": 21, "ad_duration": "12.5"}, {"ad_id": 1, "transaction_detail_id": 11},
            {"ad_id": 3, "transaction_detail_id": 31}, {"ad_id": 5, "transaction_detail_id": 51}]},
        {"id": 11, "day": day(today), "date": str(today), "time": "23:59", "events": [
            {"ad_id": 1, "transaction_detail_id": 12}, {"ad_id": 4, "transaction_detail_id": 41, "start_time": "23:59:30"}]},
        {"id": 12, "day": day(tomorrow), "date": str(tomorrow), "time": "08:00", "events": [{"ad_id": 2, "transaction_detail_id": 22}]},
        {"id": 13, "day": day(later), "date": str(later), "time": "08:00", "events": [{"ad_id": 1, "transaction_detail_id": 13}]},
    ]
    every = "monday,tuesday,wednesday,thursday,friday,saturday,sunday"
    hm = lambda t: t.strftime("%H:%M")
    Fake.programs = [
        {"id": 1, "name": "Morning Show", "code": "MS", "days": every, "start_time": hm(now - timedelta(hours=1)),
         "end_time": hm(now + timedelta(hours=2)), "presenters": [{"display_name": "Asha", "email": "asha@example.com",
                                                                   "phone_number": "+255700000000"}]},
        {"id": 2, "name": "News", "code": "", "days": every, "start_time": hm(now - timedelta(minutes=5)),
         "end_time": hm(now + timedelta(minutes=20)), "presenters": [{"display_name": "", "first_name": "Juma", "last_name": "Ali"}]},
    ]
    aware = lambda t: t.astimezone().isoformat()
    Fake.devices = [{"device_id": "dev-1", "name": "Studio phone", "app_version": "0.6.0", "paired_at": aware(now - timedelta(days=3)),
                     "last_seen_at": aware(now), "online": True, "status": {"battery": 15, "charging": False, "signal": 3, "network": "wifi"}}]
    Fake.feed = [
        {"id": "sms-1", "type": "sms.received", "at": aware(now - timedelta(hours=1)), "received_at": aware(now - timedelta(hours=1)),
         "number": "+255712000111", "listener": "Juma", "text": "Salamu kwa wote"},
        {"id": "call-2", "type": "call.ended", "at": aware(now - timedelta(minutes=30)), "received_at": aware(now - timedelta(minutes=30)),
         "number": "+255712000222", "direction": "incoming", "answered": True, "duration_s": 135, "recording": True},
    ]
    fake = ThreadingHTTPServer(("127.0.0.1", FAKE), Fake)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    (data / "config.json").write_text(json.dumps({"crossfade_seconds": 0, "trim_silence": False, "normalize_loudness": False,
                                                  "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              env=dict(os.environ, RADIQ_UNUSED_GRACE_SECONDS=str(GRACE)),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        wait(lambda: call("GET", "/status")[0] == 200, 10)
        code, answer = call("GET", "/online")
        results.append(check("not linked at first: the address to RadiQ Online's, no key",
                             code == 200 and answer.get("enabled") is False and answer.get("has_key") is False
                             and answer.get("api_url") == "https://api.demo.radiq.io/api", answer))
        setup = {"enabled": True, "api_url": ONLINE, "station": STATION, "api_key": KEY, "sync_minutes": 5}
        wrong = call("POST", "/online/test", {**setup, "api_key": "nope"})[1]
        right = call("POST", "/online/test", setup)[1]
        nobody = call("POST", "/online/test", {**setup, "station": "other"})[1]
        moved = call("POST", "/online/test", {**setup, "api_url": f"http://127.0.0.1:{FAKE}/old/api"})[1]
        results.append(check("the link test: a wrong key refused, another station unknown, the right one connected; "
                             "through an address that answers 301 (followed, as RadiQ Bridge does)",
                             wrong.get("connected") is False and "API key" in wrong.get("message", "")
                             and nobody.get("connected") is False and right == {"connected": True, "message": "Station successfully connected"}
                             and moved == right, (wrong, nobody, right, moved)))
        # RadiQ Desktop's event (its RadiQ Player adapter) before the link: turned off by it
        desktop = {"name": "Desktop break", "time": "23:58", "files": [str(work / "soda.wav")], "source": "radiq"}
        desktop_id = call("POST", "/events", desktop)[1].get("id")
        bad = [call("POST", "/online", {**setup, "station": ""})[0], call("POST", "/online", {**setup, "api_url": "ftp://x"})[0]]
        # taking over from an earlier RadiQ: its link read, its ad files copied in, not downloaded again at the sync
        sys.path.insert(0, str(ROOT / "window"))
        import radiq_import
        earlier = make_earlier(work)
        found = radiq_import.find(earlier)
        about = radiq_import.describe(found) if found else {}
        by_db = radiq_import.find(found / "Database") if found else None
        none_here = radiq_import.find(work / "data")
        imported = call("POST", "/online/import-ads", {"ads": [{k: a[k] for k in ("id", "url", "file")} for a in about.get("ads", [])]})[1]
        again = call("POST", "/online/import-ads", {"ads": [{k: a[k] for k in ("id", "url", "file")} for a in about.get("ads", [])]})[1]
        results.append(check("an earlier RadiQ (the older app's folder): found from its install folder and its Database, not "
                             "in another; its link read (address, account, key); its ad files found where the folder is now "
                             "(one gone left out); copied in under the download's name, a broken one refused; again: here already",
                             found is not None and by_db == found and none_here is None
                             and about.get("link") == {"api_url": ONLINE, "station": STATION, "api_key": KEY}
                             and about.get("station") == "Radio Test FM" and about.get("version") == "1.0.0" and about.get("plays") == 1
                             and [a["id"] for a in about.get("ads", [])] == [1, 3]
                             and imported.get("copied") == 1 and len(imported.get("problems", [])) == 1
                             and "broken" in imported["problems"][0] and again.get("had") == 1 and again.get("copied") == 0
                             and (data / "online" / "ads" / "1-soda.wav").is_file(),
                             (found, about, imported, again)))
        Fake.asked.clear()
        Fake.downloads.clear()
        code, answer = call("POST", "/online", setup)
        results.append(check("linked: saved, the key never given back; refused without a station or with a bad address",
                             code == 200 and answer.get("enabled") is True and answer.get("has_key") is True and "api_key" not in answer
                             and bad == [400, 400], (code, bad, {k: v for k, v in answer.items() if k != "state"})))
        state = wait(lambda: (s := call("GET", "/online")[1].get("state", {})).get("last_sync") and not s.get("syncing") and s, 30) or {}
        events = online_events()
        by_name = {e["name"]: e for e in events}
        brk = by_name.get(f"Ad break {on_air.strftime('%H:%M')}", {})
        ads_dir = data / "online" / "ads"
        kept = sorted(p.name for p in ads_dir.iterdir()) if ads_dir.exists() else []
        results.append(check("...the first sync used the imported file (soda.wav not downloaded), downloaded the others",
                             "soda.wav" not in Fake.downloads and "bank.wav" in Fake.downloads, Fake.downloads))
        results.append(check("synced: the ad files downloaded and checked (the broken one not kept, told missing)",
                             state.get("connected") is True and state.get("ads") == 6 and "Broken" in state.get("missing", [])
                             and kept == ["1-soda.wav", "2-bank.wav", "5-script.pdf"], (state, kept)))
        order = [p for p in Fake.asked if p in ("radiostation/desktop_api", "users/client/desktop_api", "ads/desktop_api",
                                                "event/desktop_api/blocks", "program/desktop_api")]
        results.append(check("the sync's order, as RadiQ Bridge's: the station's profile, the clients, the ads, the week of "
                             "events, then the programs timetable; the clients kept",
                             order[:5] == ["radiostation/desktop_api", "users/client/desktop_api", "ads/desktop_api",
                                           "event/desktop_api/blocks", "program/desktop_api"] and state.get("clients") == 2,
                             (order, state.get("clients"))))
        results.append(check("today's and tomorrow's breaks are the player's events, in the break's order (not the broken "
                             "ad); not the rest of the week",
                             [Path(f).name for f in brk.get("files", [])] == ["2-bank.wav", "1-soda.wav"] and brk.get("hard") is True
                             and brk.get("start_date") == str(today) and brk.get("end_date") == str(today)
                             and "Ad break 08:00" in by_name and by_name["Ad break 08:00"]["start_date"] == str(tomorrow)
                             and len([e for e in events if e["name"].startswith("Ad break")]) == 3
                             and state.get("breaks_today") == 2 and state.get("breaks_tomorrow") == 1,
                             [(e["name"], e["start_date"], [Path(f).name for f in e["files"]]) for e in events]))
        mention = by_name.get("Mention: Read me", {})
        results.append(check("a mention is an event of its own at its time, its script the file (a screen event)",
                             [Path(f).name for f in mention.get("files", [])] == ["5-script.pdf"] and mention.get("plays") is False
                             and mention.get("time") == on_air.strftime("%H:%M:%S") and mention.get("titles") == ["Read me"],
                             mention))
        programs = call("GET", "/online/programs")[1]
        names = {p["name"]: p for p in programs.get("programs", [])}
        saved = (data / "online" / "state.json").read_text(encoding="utf-8")
        results.append(check("the programs timetable synced: days, times, presenters' names only (no e-mail or phone kept); "
                             "on air now the shorter one inside the other (as RadiQ Online)",
                             set(names) == {"Morning Show", "News"} and programs.get("now") == 2
                             and names["Morning Show"]["presenters"] == ["Asha"] and names["News"]["presenters"] == ["Juma Ali"]
                             and len(names["News"]["days"]) == 7 and state.get("program_now", {}).get("name") == "News"
                             and "asha@example.com" not in saved and "+255700000000" not in saved,
                             (programs, state.get("program_now"))))
        profile = call("GET", "/online/profile")[1]
        results.append(check("the station's profile synced (name, slogan, contacts) and its logo downloaded; the status report "
                             "says when the last backup was (none yet)",
                             profile.get("name") == "Radio Test FM" and profile.get("slogan") == "Sauti yako"
                             and Path(profile.get("logo_file") or "-").read_bytes() == Fake.files["station logo.png"]
                             and state.get("station") == "Radio Test FM" and "last_backup" in (Fake.statuses[-1] if Fake.statuses else {"last_backup": 0}),
                             profile))
        show = by_name.get("Show", {})
        results.append(check("a program plays from its recording on this PC at its own time",
                             show.get("files") == [str(work / "show.wav")] and show.get("time") == "23:59:30"
                             and show.get("category") == "program", show))
        # GET /api/online/ads: every ad as kept here (RadiQ Bridge's Ads window): downloaded or why not, its client,
        # length (from its bookings), size, how often booked this week and when it plays next
        listed = {a["title"]: a for a in call("GET", "/online/ads")[1].get("ads", [])}
        bank, soda_ad = listed.get("Bank", {}), listed.get("Soda", {})
        results.append(check("RadiQ Online's ads listed (GET /api/online/ads): downloaded (size, when), not downloaded with "
                             "why, not booked this week (not downloaded), a program's recording found; client, length, "
                             "booked, next; the status counts only the booked ones",
                             sorted(listed) == ["Bank", "Broken", "Old offer", "Read me", "Show", "Soda"]
                             and bank.get("state") == "ready" and bank.get("seconds") == 12.5 and (bank.get("size") or 0) > 1000
                             and bank.get("client") == "Benki Yetu" and bank.get("booked_week", 0) >= 1 and bool(bank.get("next"))
                             and listed["Broken"]["state"] == "problem" and listed["Broken"].get("problem")
                             and listed["Old offer"]["state"] == "not_booked" and listed["Old offer"]["booked_week"] == 0
                             and listed["Show"]["state"] == "ready" and soda_ad.get("client") == "Soda Ltd"
                             and call("GET", "/online")[1]["state"].get("ads_booked") == 5,
                             {k: (v.get("state"), v.get("seconds"), v.get("booked_week"), v.get("client")) for k, v in listed.items()}))
        # ad files no longer used: an old one deleted after the grace (noted first), one in the queue kept, the ads' kept
        old_file, queued_file = ads_dir / "9-old.wav", ads_dir / "8-queued.wav"
        shutil.copy(work / "soda.wav", old_file)
        shutil.copy(work / "soda.wav", queued_file)
        call("POST", "/queue", {"files": [str(queued_file)]})

        def synced_again():
            # a sync asked for earlier (linking, the steps before) finishes first: idle for a moment, then this one
            quiet = time.time()
            while time.time() - quiet < 2.0:
                if call("GET", "/online")[1]["state"].get("syncing"):
                    quiet = time.time()
                time.sleep(0.1)
            before = call("GET", "/online")[1]["state"].get("last_sync")
            time.sleep(1.1)   # last_sync is to the second
            call("POST", "/online/sync")
            return wait(lambda: (s := call("GET", "/online")[1]["state"]).get("last_sync") != before and not s.get("syncing") and s, 20) or {}

        synced_again()
        noted = json.loads((data / "online" / "unused.json").read_text(encoding="utf-8")) if (data / "online" / "unused.json").exists() else {}
        kept_first = old_file.exists()
        time.sleep(GRACE)
        after = synced_again()
        results.append(check("ad files no longer used: noted at a sync, deleted once unused long enough (told in the sync's "
                             "message); one in the queue and the ads' own kept",
                             kept_first and str(old_file) in noted and str(queued_file) not in noted and not old_file.exists()
                             and queued_file.exists() and (ads_dir / "1-soda.wav").exists() and (ads_dir / "2-bank.wav").exists()
                             and "1 old ad file deleted" in (after.get("message") or ""),
                             (kept_first, list(noted), old_file.exists(), after.get("message"))))
        shutil.copy(work / "soda.wav", old_file)
        call("POST", "/online", {**setup, "api_key": "", "delete_unused": False})
        synced_again()
        time.sleep(GRACE)
        synced_again()
        results.append(check("...turned off (it is on unless turned off): nothing deleted",
                             old_file.exists() and call("GET", "/online")[1].get("delete_unused") is False, old_file.exists()))
        call("POST", "/online", {**setup, "api_key": ""})
        for item in call("GET", "/queue")[1]:   # the queue as it was for what follows
            if item.get("file") == str(queued_file):
                call("DELETE", f"/queue/{item['id']}")
        desk = next((e for e in call("GET", "/events")[1] if e["id"] == desktop_id), {})
        refused = call("POST", "/events", {**desktop, "name": "Another"})
        edit = call("PUT", f"/events/{brk.get('id')}", {**brk, "name": "Mine"})[0]
        delete = call("DELETE", f"/events/{brk.get('id')}")[0]
        results.append(check("RadiQ Desktop's events turned off (every ad would air twice), a new one refused; a break "
                             "from RadiQ Online can't be changed or deleted here",
                             desk.get("enabled") is False and refused[0] == 409 and edit == 409 and delete == 409,
                             (desk.get("enabled"), refused, edit, delete)))
        wait(lambda: Fake.statuses, 20)
        status = Fake.statuses[-1] if Fake.statuses else {}
        recording = (status.get("recordings") or [{}])[0]
        results.append(check("the status report: this PC, player radiqplayer, the program's recording found and its length",
                             status.get("player", {}).get("name") == "radiqplayer" and status.get("send_play_logs") is True
                             and recording.get("ad_id") == 4 and recording.get("found") is True and recording.get("seconds") == 3,
                             status))

        # the break on air: its proof of play, with the real start times
        call("POST", "/queue", {"files": [str(work / "song.wav")]})
        call("POST", "/play")
        sent = wait(lambda: len([p for p in Fake.plays if p["status"] == "played"]) >= 2 and Fake.plays, 60)   # the mention: once read
        played = [p for p in call("GET", "/played?limit=20")[1] if p.get("event_name", "").startswith("Ad break")]
        log = {Path(p["file"]).name: when(p["start_time"]) for p in played}
        rows = [p for p in Fake.plays if p["status"] == "played"][:2]
        read = [p for p in Fake.plays if p["ad_id"] == 5]
        at = lambda row: datetime.fromisoformat(row["played_at"]).replace(tzinfo=None)
        results.append(check("the break aired and its proof of play went: each ad, its booking line, break time and "
                             "program, status played, player radiqplayer, the start to the millisecond",
                             bool(sent) and [r["ad_id"] for r in rows] == [2, 1] and [r["transaction_detail_id"] for r in rows] == [21, 11]
                             and all(r["break_time"] == on_air.strftime("%H:%M") and r["status"] == "played" and r["player"] == "radiqplayer"
                                     and r["program"] == "News" for r in rows)
                             and abs((at(rows[0]) - log.get("2-bank.wav", datetime.min)).total_seconds()) < 0.002
                             and abs((at(rows[1]) - log.get("1-soda.wav", datetime.min)).total_seconds()) < 0.002
                             and len({r["uuid"] for r in rows}) == 2,
                             (rows, log)))
        # its recording (on by default) names the ads by their RadiQ Online names, not their files
        take = wait(lambda: next((t for t in call("GET", "/recordings")[1].get("recordings", [])
                                  if t.get("name") == f"Ad break {on_air.strftime('%H:%M')}"), None), 20) or {}
        results.append(check("the break's recording names its ads as RadiQ Online does (Bank, Soda), not by file",
                             [i.get("title") for i in take.get("items", [])][:2] == ["Bank", "Soda"],
                             [(i.get("title"), Path(i.get("file", "")).name) for i in take.get("items", [])]))
        script = (call("GET", "/scripts")[1] or [{}])[-1]
        unread = list(read)   # shown, not yet read: nothing reported
        code, first = call("POST", f"/scripts/{script.get('id')}/read", {})
        wait(lambda: any(p["ad_id"] == 5 for p in Fake.plays), 10)
        again = call("POST", f"/scripts/{script.get('id')}/read", {})[1]
        time.sleep(1.5)
        read = [p for p in Fake.plays if p["ad_id"] == 5]
        results.append(check("...the mention's script shown at its time (GET /api/scripts, status' script), reported aired "
                             "only once the presenter read it (Done reading: POST /api/scripts/{id}/read), at the time it was "
                             "shown; once; an unknown script 404",
                             unread == [] and code == 200 and first.get("reported") is True and again.get("reported") is False
                             and call("POST", "/scripts/999999/read", {})[0] == 404
                             and len(read) == 1 and read[0]["status"] == "aired" and read[0]["transaction_detail_id"] == 51
                             and read[0]["program"] == "News"
                             and at(read[0]) == on_air.replace(microsecond=0) and script.get("titles") == ["Read me"]
                             and [Path(f).name for f in script.get("files", [])] == ["5-script.pdf"]
                             and call("GET", "/status")[1].get("script", {}).get("id") == script.get("id"),
                             (unread, first, again, read, script)))
        told = [c for c in Fake.corrections if c["block"] == 10]
        expected = [round((on_air - datetime.fromtimestamp(c["told_at"])).total_seconds()) for c in told]
        results.append(check("the client SMS: RadiQ Online told the break's expected time (block, date, seconds to air) once",
                             len(told) == 1 and told[0]["date"] == str(today) and abs(told[0]["air_in"] - expected[0]) <= 2,
                             (Fake.corrections, expected)))
        waiting = wait(lambda: call("GET", "/online")[1]["state"]["plays_waiting"] == 0, 10)
        results.append(check("...and none waits once RadiQ Online took them", bool(waiting)))

        # the silence alarm's SMS by the studio phone: no SMS account, RadiQ Online queues it for the paired phone
        saved = call("GET", "/silence")[1]
        code, _ = call("POST", "/silence", {**saved, "sms": {"provider": "onair", "to": ["+255711000001", "+255711000002"]}})
        tested = call("POST", "/silence/test", {})[1]
        devices, Fake.devices = Fake.devices, []
        unpaired = call("POST", "/silence/test", {})[1]
        Fake.devices = devices
        sent = Fake.alert_sms[:1]
        results.append(check("the silence alarm's SMS by the OnAir Phone: saved without an account, the test alert sent through "
                             "RadiQ Online to both numbers (POST phone/alert-sms); with no phone paired its reason told",
                             code == 200 and tested.get("sms") == "sent" and len(Fake.alert_sms) == 1
                             and sent[0]["numbers"] == ["+255711000001", "+255711000002"] and "test alert" in sent[0]["text"]
                             and "No OnAir Phone is paired" in str(unpaired.get("sms")),
                             (code, tested, unpaired, Fake.alert_sms)))
        call("POST", "/silence", saved)

        # synced again: "unchanged" (the version held is sent), the events kept as they were
        ids = sorted(e["id"] for e in online_events())
        call("POST", "/online/sync")
        wait(lambda: len(Fake.asked_versions) >= 2, 20)
        time.sleep(1.0)
        results.append(check("synced again: the version held is asked for, \"unchanged\", the events kept",
                             Fake.asked_versions[-1] == "v1" and sorted(e["id"] for e in online_events()) == ids,
                             (Fake.asked_versions, ids)))
        # the schedule changed: tomorrow's break gone, the late one changed (its id kept)
        late = next(e for e in online_events() if e["name"] == "Ad break 23:59")
        Fake.version = "v2"
        Fake.blocks = [b for b in Fake.blocks if b["id"] != 12]
        Fake.blocks[1]["events"] = [{"ad_id": 2, "transaction_detail_id": 23}, {"ad_id": 1, "transaction_detail_id": 12}]
        call("POST", "/online/sync")
        changed = wait(lambda: (e := {x["name"]: x for x in online_events()}) and "Ad break 08:00" not in e and e, 20) or {}
        new_late = changed.get("Ad break 23:59", {})
        results.append(check("a changed schedule: a break gone, a changed one updated in place (same id, the new order)",
                             new_late.get("id") == late["id"] and [Path(f).name for f in new_late.get("files", [])] == ["2-bank.wav", "1-soda.wav"],
                             (sorted(changed), new_late)))

        # RadiQ Online down: the proof of play waits on this PC (plays.json), and goes once it is back
        Fake.down = True
        before = len(Fake.plays)
        call("POST", f"/events/{late['id']}/run", {})
        held = wait(lambda: call("GET", "/online")[1]["state"]["plays_waiting"] >= 2, 20)
        def saved():
            try:
                return json.loads((data / "online" / "plays.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):   # being replaced this moment
                return []
        on_disk = wait(lambda: len(saved()) >= 2 and saved(), 5) or []
        Fake.down = False
        call("POST", "/online/sync")
        gone = wait(lambda: len(Fake.plays) >= before + 2 and call("GET", "/online")[1]["state"]["plays_waiting"] == 0, 30)
        results.append(check("RadiQ Online down: the proof of play kept on this PC, sent once it's back",
                             bool(held) and len(on_disk) >= 2 and bool(gone) and [p["ad_id"] for p in Fake.plays[before:before + 2]] == [2, 1],
                             (held, len(on_disk), gone)))

        # today's ads: what aired (sent), and a break gone by without its ad (missed)
        past = datetime.now() - timedelta(minutes=10)
        if past.date() == today:
            Fake.version = "v3"
            Fake.blocks.append({"id": 14, "day": day(today), "date": str(today), "time": past.strftime("%H:%M:%S"),
                                "events": [{"ad_id": 1, "transaction_detail_id": 15}]})
            call("POST", "/online/sync")
        ads = wait(lambda: (t := call("GET", "/online/today")[1]) and t["counts"]["missed"] >= 1 and t, 20) or {}
        aired = [p for p in ads.get("plays", []) if p["status"] in ("played", "aired")]
        missed = [p for p in ads.get("plays", []) if p["status"] == "missed"]
        results.append(check("today's ads (GET /api/online/today): each one aired, sent to RadiQ Online, the mention read; a "
                             "break gone by without its ad missed; newest first",
                             past.date() != today or (ads["counts"]["played"] == 4 and ads["counts"]["aired"] == 1
                             and ads["counts"]["waiting"] == 0 and all(p["sent"] is True for p in aired)
                             and any(p["title"] == "Soda" and p["break_time"] == past.strftime("%H:%M") for p in missed)
                             and [p["at"][:19] for p in ads["plays"]] == sorted((p["at"][:19] for p in ads["plays"]), reverse=True)),
                             ads))
        # a missed ad played late, by hand: next (queued, to play late), then now; reported as played, the break's time
        soda = next((p for p in missed if p["title"] == "Soda" and p["break_time"] == past.strftime("%H:%M")), None)
        if soda:
            sent_before = len(Fake.plays)
            call("POST", "/stop")
            code, queued = call("POST", "/online/missed/play", {"plays": [{"key": soda["key"], "ad_id": soda["ad_id"], "detail": soda["detail"]}]})
            listed = call("GET", "/online/today")[1]
            marked = next((p for p in listed["plays"] if p.get("key") == soda["key"] and p.get("ad_id") == soda["ad_id"]), {})
            in_queue = [q for q in call("GET", "/queue")[1] if (q.get("event_name") or "").endswith("(late)")]
            again = call("POST", "/online/missed/play", {"plays": [{"key": soda["key"], "ad_id": soda["ad_id"], "detail": soda["detail"]}]})[0]
            # now: it plays at once
            for q in in_queue:
                call("DELETE", f"/queue/{q['id']}")
            code_now, answer_now = call("POST", "/online/missed/play", {"plays": [{"key": soda["key"], "ad_id": soda["ad_id"], "detail": soda["detail"]}], "now": True})
            started = datetime.now()
            row = wait(lambda: next((p for p in Fake.plays[sent_before:] if p["ad_id"] == 1 and p["transaction_detail_id"] == 15), None), 20)
            after = call("GET", "/online/today")[1]
            results.append(check("a missed ad played late by hand (POST /api/online/missed/play): queued next as \"(late)\", listed to "
                                 "play late, not twice; now: on air at once and reported played, its break's time and the real time; "
                                 "no longer missed",
                                 code == 200 and queued.get("queued") == 1 and marked.get("status") == "queued" and listed["counts"]["queued"] == 1
                                 and len(in_queue) == 1 and again == 409 and code_now == 200 and answer_now.get("now") is True and bool(row)
                                 and row["status"] == "played" and row["break_time"] == past.strftime("%H:%M")
                                 and abs((datetime.fromisoformat(row["played_at"]).replace(tzinfo=None) - started).total_seconds()) < 3
                                 and not any(p["status"] == "missed" and p.get("detail") == 15 for p in after["plays"]),
                                 (code, queued, marked.get("status"), len(in_queue), again, code_now, answer_now, row)))
            call("POST", "/stop")
            # another break gone by without its ad, for the window's Ads today (missed, then Play next there)
            Fake.version = "v4"
            Fake.blocks.append({"id": 15, "day": day(today), "date": str(today), "time": (past + timedelta(minutes=1)).strftime("%H:%M:%S"),
                                "events": [{"ad_id": 2, "transaction_detail_id": 16}]})
            call("POST", "/online/sync")
            wait(lambda: call("GET", "/online/today")[1]["counts"]["missed"] >= 1, 20)
            # a restart without internet: the missed ad listed at once (the breaks from the copy here), those that
            # aired still not missed
            before = call("GET", "/online/today")[1]["counts"]
            call("POST", "/quit", {})
            engine.wait(10)
            Fake.offline = True
            engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                                      env=dict(os.environ, RADIQ_UNUSED_GRACE_SECONDS=str(GRACE)),
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            started = time.monotonic()
            wait(lambda: call("GET", "/status")[0] == 200, 10)
            at_once = wait(lambda: call("GET", "/online/today")[1]["counts"]["missed"] >= 1, 5)
            seconds = time.monotonic() - started
            after = call("GET", "/online/today")[1]["counts"]
            Fake.offline = False
            call("POST", "/online/sync")   # back online: a clean sync for what follows
            wait(lambda: (st := call("GET", "/online")[1]["state"]) and not st.get("syncing") and not st.get("error") and st.get("connected"), 30)
            # the check before a break: an ad booked in a break in 3 minutes whose file isn't ready is named (and RadiQ Online asked again)
            soon = datetime.now() + timedelta(minutes=3)
            if soon.date() == today:
                Fake.version = "v5"
                Fake.blocks.append({"id": 16, "day": day(today), "date": str(today), "time": soon.strftime("%H:%M:%S"),
                                    "events": [{"ad_id": 2, "transaction_detail_id": 17}, {"ad_id": 3, "transaction_detail_id": 18}]})
                call("POST", "/online/sync")
                news = wait(lambda: (s := call("GET", "/online")[1]["state"]) and not s.get("syncing") and s.get("new_events") and s, 20) or {}
                results.append(check("a sync names what it brought that is new (its message, the state's new_events)",
                                     f"Ad break {soon.strftime('%H:%M')}" in (news.get("new_events") or [])
                                     and f"1 new: Ad break {soon.strftime('%H:%M')}" in (news.get("message") or ""),
                                     (news.get("new_events"), news.get("message"))))
                checked = wait(lambda: next((b for b in call("GET", "/status")[1].get("break_checks") or []
                                             if b.get("name") == f"Ad break {soon.strftime('%H:%M')}"), None), 40) or {}
                results.append(check("the check before a break: a booked ad not downloaded (left out of it) is named, the others not",
                                     checked.get("online") is True and [p["title"] for p in checked.get("problems", [])] == ["Broken"]
                                     and "downloaded" in checked["problems"][0]["reason"], checked))
            # booked just before its time: the sync brings it 40 s after its time, and it plays at once (hard), reported
            # with its break's time; one 10 minutes late (block 14 above) wasn't
            just = datetime.now() - timedelta(seconds=40)
            if just.date() == today:
                sent_before = len(Fake.plays)
                call("POST", "/play")
                Fake.version = "v6"
                Fake.blocks.append({"id": 17, "day": day(today), "date": str(today), "time": just.strftime("%H:%M:%S"),
                                    "events": [{"ad_id": 1, "transaction_detail_id": 19}]})
                synced = datetime.now()
                call("POST", "/online/sync")
                row = wait(lambda: next((p for p in Fake.plays[sent_before:] if p["transaction_detail_id"] == 19), None), 30) or {}
                results.append(check("a break that comes with a sync after its time (booked a moment before it) plays at once, "
                                     "reported with its break's time",
                                     row.get("status") == "played" and row.get("break_time") == just.strftime("%H:%M")
                                     and 0 <= (datetime.fromisoformat(row["played_at"]).replace(tzinfo=None) - synced).total_seconds() < 10, row))
                call("POST", "/stop")
            results.append(check("after a restart without internet, today's missed ads are listed at once (from the copy on "
                                 "this PC), the ones that aired not",
                                 bool(at_once) and seconds < 6 and after["missed"] == before["missed"] and after["played"] == before["played"],
                                 (before, after, round(seconds, 1))))

        # RadiQ OnAir through the engine (the key stays in it)
        status_code, status = call("GET", "/online/phone/status")
        feed_code, feed = call("GET", "/online/phone/feed?limit=50")
        pair_code, pair = call("POST", "/online/phone/pairing", {})
        own = call("GET", "/online/phone/pair")[0]
        other = call("GET", "/online/ads/desktop_api")[0]
        results.append(check("RadiQ OnAir through the engine: the phones and the feed; pairing refused until the terms are "
                             "accepted; the phone's own calls not passed",
                             status_code == 200 and status["devices"][0]["name"] == "Studio phone" and feed_code == 200
                             and [e["id"] for e in feed["events"]] == ["sms-1", "call-2"] and pair_code == 409
                             and "terms" in pair.get("error", "") and own == 404 and other == 404 and ("GET", "phone/pair") not in Fake.phone_paths,
                             (status_code, feed_code, pair_code, pair, own, other)))
        rec_code, rec = call("GET", "/online/phone/recordings/call-2")
        none_code, _ = call("GET", "/online/phone/recordings/call-9")
        results.append(check("a call's recording saved on this PC (its kind from RadiQ Online's file name); none: 404",
                             rec_code == 200 and rec["path"].endswith("call-2.wav") and Path(rec["path"]).read_bytes() == Fake.files["soda.wav"]
                             and none_code == 404, (rec_code, rec, none_code)))

        window_checks(work / "appdata", results)

        # unlinked: its breaks go, RadiQ Desktop's event back on
        code, answer = call("POST", "/online", {**setup, "enabled": False, "api_key": ""})
        desk = next((e for e in call("GET", "/events")[1] if e["id"] == desktop_id), {})
        results.append(check("unlinked: its breaks removed, RadiQ Desktop's event back on, the key kept",
                             code == 200 and not online_events() and desk.get("enabled") is True and answer.get("has_key") is True,
                             (code, len(online_events()), desk.get("enabled"))))
        status = call("GET", "/status")[1]
        results.append(check("no underruns", status.get("underruns") == 0, status.get("underruns")))
    finally:
        engine.terminate()
        engine.wait(5)
        fake.shutdown()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8"))
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.stdout.flush()
    os._exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
