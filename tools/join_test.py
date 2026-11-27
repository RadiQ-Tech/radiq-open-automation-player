"""Join RadiQ Online (the window only; no engine): the plans read from a fake RadiQ Online (port 9333: GET plans/public,
POST request_demo, GET request_demo/status), the form's checks, the request sent as the website's (source radiq_player,
the plan, the trial), its token kept and its state followed (sent, approved: Options › RadiQ Online… shown; unknown),
a refused one told, and Options › RadiQ Online's line. Offscreen.

    python tools/join_test.py
"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "window"))
sys.path.insert(0, str(ROOT / "tools"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
from e2e_test import check  # noqa: E402

PORT = 9333
BASE = f"http://127.0.0.1:{PORT}/api"
TOKEN = "t" * 40


def plans(country):
    currency, rate = ("USD", 0.0004) if country == "XX" else ("TZS", 1)
    tier = lambda code, name, month, features: {   # noqa: E731
        "code": code, "name": name, "tagline": f"{name} stations", "recommended": code == "growth", "support": "E-mail",
        "limits": {"users": 3 if code == "starter" else None, "studios": 1},
        "features": [{"code": f, "label": f.title()} for f in features],
        "prices": [{"months": 12, "price": month * 10.8 * rate, "currency": currency},
                   {"months": 1, "price": month * rate, "currency": currency}]}
    return {"tiers": [tier("starter", "Starter", 50000, ["ads"]), tier("growth", "Growth", 100000, ["ads", "phone"])],
            "addons": [], "core": ["Proof of play"], "priced": {"country": country or "TZ", "currency": currency},
            "countries": [{"iso2": "TZ", "name": "Tanzania", "currency": "TZS"},
                          {"iso2": "XX", "name": "Other countries", "currency": "USD"}],
            "trial": {"tier": "growth", "months": 1}}


STATE = {"state": "new", "sent": [], "asked": [], "refuse": False, "countries": []}


class Server(BaseHTTPRequestHandler):
    def answer(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/plans/public":
            STATE["countries"].append((parse_qs(url.query).get("country") or [""])[0])
            return self.answer(200, plans((parse_qs(url.query).get("country") or [""])[0]))
        if url.path == "/api/request_demo/status":
            STATE["asked"].append(self.headers.get("X-Request-Token"))
            if self.headers.get("X-Request-Token") != TOKEN or STATE["state"] == "gone":
                return self.answer(404, {"status": "error", "message": "No such request."})
            return self.answer(200, {"status": "success", "request": {"state": STATE["state"], "kind": "trial"}})
        self.answer(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        STATE["sent"].append(body)
        if STATE["refuse"]:
            return self.answer(422, {"status": "error", "message": "That plan is not available. Please choose a plan again."})
        self.answer(200, {"status": "success", "message": "Thank you!", "request_token": TOKEN})

    def log_message(self, *a):
        pass


def main():
    results = []
    import join_radiq as j
    results.append(check("the form's checks: names, e-mail, mobile; the message optional",
                         set(j.validate({"fullName": "A", "email": "x@", "mobile": "12"})) == {"fullName", "stationName", "location", "email", "mobile"}
                         and not j.validate({"fullName": "Amina Juma", "stationName": "Sauti FM", "location": "Dodoma",
                                             "email": "a@b.co", "mobile": "+255 700 000 000"})))
    body = j.request_body({"fullName": " Amina ", "message": " "}, "growth", True, " AB 12 ")
    results.append(check("the request: the website's fields, trial, source radiq_player, the referral without spaces",
                         body["fullName"] == "Amina" and body["message"] is None and body["kind"] == "trial" and body["plan"] == "growth"
                         and body["source"] == "radiq_player" and body["referral_code"] == "AB12", body))
    tier = plans("")["tiers"][0]
    results.append(check("a plan's prices by period (a month's, the total, % saved), its limits and short feature names",
                         j.price_for(tier, 12) == (45000, 540000, 10, "TZS") and j.price_for(tier, 1)[2] == 0 and j.price_for(tier, 3) is None
                         and j.limit_lines(tier) == ["3 users", "1 studio", "Support: e-mail"] and j.periods(plans("")["tiers"]) == [1, 12]
                         and j.short_feature("Accounting: journal entries") == "Accounting",
                         (j.price_for(tier, 12), j.limit_lines(tier))))
    body = j.request_body({"message": "95.3 FM"}, "growth", False, "", 12)
    results.append(check("the billing period chosen goes in the message", body["message"] == "95.3 FM\n\nBilling preferred: yearly.", body["message"]))

    server = ThreadingHTTPServer(("127.0.0.1", PORT), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    from PyQt6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    import theme
    theme.use("dark")
    app.setStyleSheet(theme.stylesheet())

    def pump(until, seconds=10):
        end = time.time() + seconds
        while time.time() < end and not until():
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()

    results.append(check("where the player is (no internet asked): Windows' region; one the clock doesn't fit (a Tanzanian PC left "
                         "on United States) passed over for the time zone's country; nothing known, RadiQ Online's default",
                         j.guess_country(region="KE", zone="TZ", locale="US") == "KE" and j.guess_country(region="US", zone="TZ", locale="US") == "TZ"
                         and j.guess_country(region="", zone="", locale="KE") == "KE" and j.guess_country(region="", zone="", locale="GB") == "" and j.guess_country(region="", zone="", locale="") == ""
                         and len(j.guess_country()) in (0, 2), j.guess_country()))
    kept = []
    dialog = j.JoinDialog(None, BASE, None, kept.append, "9.9.9")
    pump(lambda: dialog.choice.buttons())
    names = [b.property("plan") for b in dialog.choice.buttons()]
    results.append(check("the plans asked for where the player is", STATE["countries"][:1] == [j.guess_country()], STATE["countries"][:1]))
    results.append(check("the plans shown, the trial's plan chosen and its free month offered",
                         names == ["starter", "growth"] and dialog.chosen_plan() == "growth" and not dialog.trial.isHidden()
                         and dialog.trial.isChecked() and dialog.send.isEnabled(), (names, dialog.chosen_plan())))
    dialog.choice.buttons()[0].setChecked(True)
    results.append(check("another plan: no trial", dialog.trial.isHidden(), dialog.chosen_plan()))
    dialog.country.setCurrentIndex(dialog.country.findData("XX"))
    dialog.load_plans("XX")
    usd = lambda: [l.text() for l in dialog.findChildren(j.QLabel) if "USD" in l.text() and not l.isHidden() and l.window() is dialog]   # noqa: E731
    pump(lambda: any("USD 20<" in x for x in usd()))
    app.processEvents()
    results.append(check("prices for another country (its currency), the plan chosen kept",
                         any("USD 20<" in x for x in usd()) and dialog.chosen_plan() == "starter"
                         and len(dialog.choice.buttons()) == 2, dialog.chosen_plan()))
    dialog.period.button(12).setChecked(True)
    app.processEvents()
    texts = [l.text() for card in dialog.cards.values() for l in card.findChildren(j.QLabel)]
    results.append(check("Yearly: each card a month's price billed yearly and what it saves, the plan chosen kept, its card marked",
                         any("USD 18<" in x for x in texts) and any("USD 216 billed yearly" in x and "save 10%" in x for x in texts)
                         and dialog.chosen_plan() == "starter" and "border" in dialog.cards["starter"].styleSheet()
                         and dialog.cards["growth"].styleSheet() == "", dialog.chosen_plan()))
    dialog.choice.buttons()[1].setChecked(True)
    dialog.send_request()
    results.append(check("an empty form isn't sent: told what is missing", not STATE["sent"] and not dialog.error.isHidden()
                         and "full name" in dialog.error.text(), dialog.error.text()))
    for key, value in {"fullName": "Amina Juma", "stationName": "Sauti FM", "location": "Dodoma, Tanzania",
                       "email": "amina@sauti.fm", "mobile": "+255 700 000 000"}.items():
        dialog.fields[key].setText(value)
    dialog.message.setPlainText("95.3 FM")
    STATE["refuse"] = True
    dialog.send_request()
    pump(lambda: STATE["sent"] and not dialog.sending)
    results.append(check("refused by RadiQ Online: its reason told, nothing kept", not kept and "not available" in dialog.error.text()
                         and dialog.pages.currentIndex() == 0, dialog.error.text()))
    STATE["refuse"] = False
    dialog.send_request()
    pump(lambda: kept and STATE["asked"])
    sent = STATE["sent"][-1]
    results.append(check("sent: the plan, the trial, from the player; the token kept, the status page asked",
                         sent.get("plan") == "growth" and sent.get("kind") == "trial" and sent.get("source") == "radiq_player"
                         and sent.get("message") == "95.3 FM\n\nBilling preferred: yearly." and kept[-1]["months"] == 12 and kept[-1]["token"] == TOKEN and kept[-1]["station"] == "Sauti FM"
                         and dialog.pages.currentIndex() == 1 and "Sent" in dialog.status_title.text() and dialog.link.isHidden(),
                         (sent, kept[-1:])))
    results.append(check("Options' line for it", j.status_line(kept[-1]).startswith("Request to join (Growth, free trial) sent ")
                         and j.status_line(kept[-1]).endswith(": Sent") and j.status_line(None) == "", j.status_line(kept[-1])))
    dialog.close()

    STATE["state"] = "registered"
    again = j.JoinDialog(None, BASE, kept[-1], kept.append, "9.9.9")
    pump(lambda: kept[-1]["state"] == "registered")
    results.append(check("opened again: the request's state asked, approved, Options › RadiQ Online… offered",
                         again.pages.currentIndex() == 1 and "Approved" in again.status_title.text() and not again.link.isHidden()
                         and kept[-1]["state"] == "registered", (again.status_title.text(), kept[-1].get("state"))))
    STATE["state"] = "gone"
    again.check_status()
    pump(lambda: "no longer" in again.status_checked.text())
    results.append(check("a request RadiQ Online no longer knows: said so, the last state kept",
                         "no longer knows" in again.status_checked.text() and kept[-1]["state"] == "registered", again.status_checked.text()))
    again.new_request()
    results.append(check("Send a new request…: the form again with the station's name, the old one forgotten here",
                         again.pages.currentIndex() == 0 and again.fields["stationName"].text() == "Sauti FM" and kept[-1] is None))
    again.close()

    # an older RadiQ Online without plans/public (404), and nothing listening: said in words, the empty country box hidden
    old = j.JoinDialog(None, BASE.replace("/api", "/old"), None, kept.append, "9.9.9")
    pump(lambda: "Loading" not in old.plans_note.text())
    results.append(check("RadiQ Online without the plans yet: told to write to sales, no Try again, no empty country box",
                         "sales@radiq.io" in old.plans_note.text() and old.retry.isHidden() and old.country_row.isHidden()
                         and not old.send.isEnabled(), old.plans_note.text()))
    old.close()
    down = j.JoinDialog(None, f"http://127.0.0.1:{PORT - 1}/api", None, kept.append, "9.9.9")
    pump(lambda: "Loading" not in down.plans_note.text())
    results.append(check("not reachable: check the internet, Try again offered", "couldn't be reached" in down.plans_note.text()
                         and not down.retry.isHidden() and down.country_row.isHidden(), down.plans_note.text()))
    down.web.api = BASE
    down.retry.click()
    pump(lambda: down.choice.buttons())
    results.append(check("Try again: the plans come", len(down.choice.buttons()) == 2 and down.retry.isHidden()
                         and not down.country_row.isHidden()))
    down.have_account.linkActivated.emit("link")
    results.append(check("an account already: 'Link this player to it' takes you to Options › RadiQ Online",
                         down.result() == j.LINK, down.result()))

    passed = sum(bool(r) for r in results)
    print(f"\n{passed}/{len(results)} passed")
    server.shutdown()
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
