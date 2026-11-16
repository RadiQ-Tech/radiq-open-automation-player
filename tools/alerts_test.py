"""Alerts (--device null, port 9369, a temp data folder): e-mail to a fake SMTP server (9368), SMS to a
fake Africa's Talking gateway (9367, also the webhook and fake Beem, NextSMS, Twilio, Infobip and a web-address
gateway), and listening to the station's stream: the
engine streams to a small relay on this PC (9366, Icecast-like) and listens to it back like a listener;
the relay then sends silence, the real stream again, and goes down.

    python tools/alerts_test.py [--log]
"""
import base64
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9369
API = f"http://127.0.0.1:{PORT}/api"
SMTP_PORT, GATEWAY_PORT, RELAY_PORT, CLOSED_PORT = 9368, 9367, 9366, 9365


def call(method, path, body=None, timeout=40):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def serve(port, handler):
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(10)

    def loop():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=handler, args=(conn,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return server


class FakeSmtp:
    """Plain SMTP with AUTH PLAIN/LOGIN; keeps each mail (sender, recipients, login, text)."""

    def __init__(self):
        self.mails = []
        self.server = serve(SMTP_PORT, self.session)

    def session(self, conn):
        f = conn.makefile("rb")
        send = lambda line: conn.sendall(line.encode() + b"\r\n")  # noqa: E731
        send("220 fake ESMTP")
        mail = {"to": [], "login": None}
        while True:
            line = f.readline().decode("latin-1").rstrip("\r\n")
            if not line:
                break
            verb = line.split(" ")[0].upper()
            if verb in ("EHLO", "HELO"):
                send("250-fake")
                send("250 AUTH PLAIN LOGIN")
            elif verb == "AUTH":
                parts = line.split(" ")
                if parts[1].upper() == "PLAIN":
                    if len(parts) < 3:
                        send("334 ")
                        parts.append(f.readline().decode().strip())
                    _, user, password = base64.b64decode(parts[2]).decode().split("\x00")
                else:
                    send("334 VXNlcm5hbWU6")
                    user = base64.b64decode(f.readline().strip()).decode()
                    send("334 UGFzc3dvcmQ6")
                    password = base64.b64decode(f.readline().strip()).decode()
                mail["login"] = (user, password)
                send("235 ok")
            elif verb == "MAIL":
                mail["from"] = line.split(":", 1)[1].strip(" <>")
                send("250 ok")
            elif verb == "RCPT":
                mail["to"].append(line.split(":", 1)[1].strip(" <>"))
                send("250 ok")
            elif verb == "DATA":
                send("354 go on")
                text = b""
                while not text.endswith(b"\r\n.\r\n"):
                    chunk = f.readline()
                    if not chunk:
                        break
                    text += chunk
                mail["text"] = text.decode("utf-8", "replace")
                self.mails.append(mail)
                mail = {"to": [], "login": None}
                send("250 queued")
            elif verb == "QUIT":
                send("221 bye")
                break
            else:
                send("250 ok")
        conn.close()


class Gateway(BaseHTTPRequestHandler):
    """Africa's Talking's messaging (POST /version1/messaging, apiKey KEY) and the webhook (POST /hook)."""
    sms, hooks = [], []

    other = []   # (path, Authorization header, body) of the other services' requests

    def do_GET(self):   # "Other": the web address with the number and the text in it
        Gateway.other.append((self.path, None, None))
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if not self.path.startswith(("/hook", "/version1")):
            Gateway.other.append((self.path, self.headers.get("Authorization"), body))
            auth = str(self.headers.get("Authorization"))
            if auth.startswith("Basic "):
                auth = base64.b64decode(auth[6:]).decode()
            self.send_response(401 if "WRONG" in auth else 200)
            self.end_headers()
            return
        if self.path == "/hook":
            Gateway.hooks.append(json.loads(body))
            self.send_response(200)
            self.end_headers()
            return
        form = {k: v[0] for k, v in urllib.parse.parse_qs(body).items()}
        Gateway.sms.append({"form": form, "key": self.headers.get("apiKey")})
        ok = self.headers.get("apiKey") == "KEY"
        self.send_response(201 if ok else 401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"SMSMessageData":{"Message":"Sent to 1/1"}}' if ok else b"The supplied authentication is invalid")

    def log_message(self, *args):
        pass


class Relay:
    """The engine streams in (SOURCE /live); listeners GET /live: the stream as it comes ("relay"),
    silence ("silent": what the engine streamed before it played, again and again, in real time), or
    nothing ("down": 503)."""

    def __init__(self):
        self.mode = "relay"
        self.silence = bytearray()
        self.recording = True
        self.queues = []
        self.lock = threading.Lock()
        self.server = serve(RELAY_PORT, self.handle)

    def set(self, mode):
        self.mode = mode  # on the same connection; "down" hangs up

    def handle(self, conn):
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = conn.recv(1)
            if not chunk:
                return conn.close()
            head += chunk
        if head.startswith(b"SOURCE") or head.startswith(b"PUT"):
            conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
            while True:
                try:
                    data = conn.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                with self.lock:
                    if self.recording:
                        self.silence += data
                    for q in self.queues:
                        q.append(data)
        mode = self.mode
        if mode == "down":
            conn.sendall(b"HTTP/1.0 503 Service Unavailable\r\n\r\n")
            return conn.close()
        conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: audio/mpeg\r\n\r\n")
        queue = []
        with self.lock:
            self.queues.append(queue)
        started, sent = time.time(), 0
        try:
            while self.mode != "down":
                if self.mode == "silent":
                    with self.lock:
                        queue[:] = []  # the station's sound doesn't get through
                    if sent < (time.time() - started + 1.0) * 16000:  # 128 kbit/s
                        at = sent % len(self.silence)
                        conn.sendall(bytes(self.silence[at:at + 4000]))
                        sent += len(self.silence[at:at + 4000])
                        continue
                else:
                    started, sent = time.time(), 0
                    with self.lock:
                        chunks, queue[:] = list(queue), []
                    for c in chunks:
                        conn.sendall(c)
                time.sleep(0.02)
        except OSError:
            pass
        with self.lock:
            self.queues = [q for q in self.queues if q is not queue]
        conn.close()


def wait_for(what, seconds):
    end = time.time() + seconds
    while time.time() < end:
        value = what()
        if value:
            return value
        time.sleep(0.25)
    return what()


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_alerts_"))
    media = work / "media"
    media.mkdir()
    tone(media / "music.wav", 150.0, rate=48000, freq=440, amp=8000)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"normalize_loudness": False, "crossfade_seconds": 0, "resume_on_start": False,
                                                  "trim_silence": False}), encoding="utf-8")
    smtp, relay = FakeSmtp(), Relay()
    gateway = ThreadingHTTPServer(("127.0.0.1", GATEWAY_PORT), Gateway)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    stream = lambda: call("GET", "/silence")[1]["state"]["stream"]  # noqa: E731
    try:
        for _ in range(50):
            try:
                call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        email = {"server": "127.0.0.1", "port": SMTP_PORT, "security": "none", "user": "radio@test.tz", "password": "secret",
                 "to": ["studio@test.tz", " ", "boss@test.tz"]}
        sms = {"username": "radiq", "api_key": "KEY", "to": ["+255712345678"], "sender_id": "RadiQ",
               "url": f"http://127.0.0.1:{GATEWAY_PORT}/version1/messaging"}
        setup = {"enabled": True, "seconds": 4, "threshold_db": -50, "skip": False, "webhook": f"http://127.0.0.1:{GATEWAY_PORT}/hook",
                 "email": email, "sms": sms}
        code, answer = call("POST", "/silence", setup)
        shown = answer.get("email", {}), answer.get("sms", {})
        results.append(check("e-mail and SMS saved; the password and the API key aren't given back",
                             code == 200 and "password" not in shown[0] and shown[0].get("has_password") is True
                             and "api_key" not in shown[1] and shown[1].get("has_api_key") is True, answer))
        bad = [call("POST", "/silence", {**setup, "email": {**email, "to": ["nobody"]}}),
               call("POST", "/silence", {**setup, "sms": {**sms, "to": ["0712345678"]}}),
               call("POST", "/silence", {**setup, "email": {**email, "security": "tls"}}),
               call("POST", "/silence", {**setup, "listen_url": "ftp://x/live"})]
        results.append(check("refused: a bad address, a number without +255, an unknown security, a stream not http",
                             all(c == 400 for c, _ in bad), [a.get("error") for _, a in bad]))

        code, answer = call("POST", "/silence/test")
        mail = smtp.mails[-1] if smtp.mails else {}
        text = sms_form = None
        if Gateway.sms:
            sms_form = Gateway.sms[-1]["form"]
        results.append(check("a test alert: sent by e-mail, SMS and the webhook",
                             code == 200 and answer == {"webhook": "sent", "email": "sent", "sms": "sent"}, answer))
        text = mail.get("text", "")
        results.append(check("the e-mail: logged in, from the sender, to both, the subject and text say it's a test",
                             mail.get("login") == ("radio@test.tz", "secret") and mail.get("from") == "radio@test.tz"
                             and mail.get("to") == ["studio@test.tz", "boss@test.tz"] and "Subject: RadiQ Player" in text
                             and "test alert" in text and "Content-Type: text/plain; charset=utf-8" in text, mail))
        results.append(check("the SMS: the account, the number, the sender name, the API key",
                             sms_form is not None and sms_form.get("username") == "radiq" and sms_form.get("to") == "+255712345678"
                             and sms_form.get("from") == "RadiQ" and "test alert" in sms_form.get("message", "")
                             and Gateway.sms[-1]["key"] == "KEY", Gateway.sms[-1:] and Gateway.sms[-1]))
        results.append(check("the webhook: event test", Gateway.hooks[-1:] and Gateway.hooks[-1].get("event") == "test", Gateway.hooks[-1:]))

        # the window sends the setup back without the secrets: they are kept
        shown_email = {k: v for k, v in answer_email.items() if k != "has_password"} if (answer_email := shown[0]) else {}
        shown_sms = {k: v for k, v in shown[1].items() if k != "has_api_key"}
        call("POST", "/silence", {**setup, "email": shown_email, "sms": shown_sms})
        code, answer = call("POST", "/silence/test")
        results.append(check("sent back without the password and key: kept (sent again)",
                             answer.get("email") == "sent" and answer.get("sms") == "sent" and smtp.mails[-1].get("login") == ("radio@test.tz", "secret"), answer))
        call("POST", "/silence", {**setup, "email": {**email, "port": CLOSED_PORT}, "sms": {**sms, "api_key": "WRONG"}, "webhook": None})
        code, answer = call("POST", "/silence/test")
        results.append(check("errors told: no SMTP server, the gateway refusing the key; no webhook set",
                             isinstance(answer.get("email"), str) and answer["email"] != "sent" and "401" in str(answer.get("sms"))
                             and answer.get("webhook") is None, answer))

        # the other SMS services, each to its fake (the address in place of theirs): the request each expects
        local = f"http://127.0.0.1:{GATEWAY_PORT}"
        two = ["+255712345678", "+255687000111"]
        basic = lambda user, key: "Basic " + base64.b64encode(f"{user}:{key}".encode()).decode()
        services = {
            "beem": {"username": "BKEY", "api_key": "BSECRET", "sender_id": "RADIO", "url": local},
            "nextsms": {"username": "nuser", "api_key": "npass", "sender_id": "RADIO", "url": local},
            "twilio": {"username": "AC123", "api_key": "TTOKEN", "sender_id": "+15005550006", "url": local},
            "infobip": {"api_key": "IKEY", "sender_id": "RADIO", "url": local},
            "other": {"url": local + "/send?u=x&to={to}&text={message}"},
        }
        sent = {}
        for provider, fields in services.items():
            Gateway.other.clear()
            call("POST", "/silence", {**setup, "webhook": None, "email": {}, "sms": {"provider": provider, "to": two, **fields}})
            _, answer = call("POST", "/silence/test")
            sent[provider] = (answer.get("sms"), list(Gateway.other))
        _, shown = call("GET", "/silence")
        ok = all(answer == "sent" for answer, _ in sent.values())
        beem = sent["beem"][1][0]
        beem_body = json.loads(beem[2])
        ok_beem = (beem[0] == "/v1/send" and beem[1] == basic("BKEY", "BSECRET") and beem_body["source_addr"] == "RADIO"
                   and [r["dest_addr"] for r in beem_body["recipients"]] == ["255712345678", "255687000111"]
                   and "test alert" in beem_body["message"])
        nxt = sent["nextsms"][1][0]
        ok_next = (nxt[0] == "/api/sms/v1/text/single" and nxt[1] == basic("nuser", "npass")
                   and json.loads(nxt[2])["to"] == ["255712345678", "255687000111"] and json.loads(nxt[2])["from"] == "RADIO")
        twi = sent["twilio"][1]
        forms = [{k: v[0] for k, v in urllib.parse.parse_qs(body).items()} for _, _, body in twi]
        ok_twilio = (len(twi) == 2 and twi[0][0] == "/2010-04-01/Accounts/AC123/Messages.json" and twi[0][1] == basic("AC123", "TTOKEN")
                     and [f["To"] for f in forms] == two and forms[0]["From"] == "+15005550006")
        inf = sent["infobip"][1][0]
        message = json.loads(inf[2])["messages"][0]
        ok_infobip = (inf[0] == "/sms/2/text/advanced" and inf[1] == "App IKEY" and message["from"] == "RADIO"
                      and message["destinations"] == [{"to": "255712345678"}, {"to": "255687000111"}])
        oth = sent["other"][1]
        query = [urllib.parse.parse_qs(urllib.parse.urlsplit(path).query) for path, _, _ in oth]
        ok_other = (len(oth) == 2 and [q["to"][0] for q in query] == two and "test alert" in query[0]["text"][0])
        results.append(check("other SMS services: Beem (Basic key:secret, dest_addr 255…), NextSMS (Basic, to, from), Twilio "
                             "(one per number, To/From/Body), Infobip (App key, destinations), a web address ({to}, {message}, GET each)",
                             ok and ok_beem and ok_next and ok_twilio and ok_infobip and ok_other
                             and shown.get("sms", {}).get("provider") == "other",
                             {k: v[0] for k, v in sent.items()} if not ok else (ok_beem, ok_next, ok_twilio, ok_infobip, ok_other)))
        call("POST", "/silence", {**setup, "webhook": None, "email": {},
                                  "sms": {"provider": "twilio", "to": two, **services["twilio"], "api_key": "WRONG"}})
        _, answer = call("POST", "/silence/test")
        bad = [call("POST", "/silence", {**setup, "sms": {"provider": "other", "to": two, "url": local + "/send?to={to}"}}),
               call("POST", "/silence", {**setup, "sms": {"provider": "infobip", "to": two, "api_key": "K"}}),
               call("POST", "/silence", {**setup, "sms": {"provider": "twilio", "to": two, "username": "AC1", "api_key": "T"}}),
               call("POST", "/silence", {**setup, "sms": {"provider": "pigeon", "to": two, "username": "x"}})]
        results.append(check("...Twilio refusing the token told per number; refused: an address without {message}, Infobip "
                             "without its base URL, Twilio without From, an unknown service",
                             "Twilio refused the account details (401)" in str(answer.get("sms")) and "+255687000111" in str(answer.get("sms"))
                             and all(c == 400 for c, _ in bad), (answer, [a.get("error") for _, a in bad])))
        call("POST", "/silence", {**setup, "webhook": None})

        # listening to the stream
        code, _ = call("POST", "/stream", {"enabled": True, "kind": "icecast", "host": "127.0.0.1", "port": RELAY_PORT, "mount": "/live",
                                           "password": "hackme", "bitrate": 128})
        code, answer = call("POST", "/silence", {**setup, "listen_url": f"http://127.0.0.1:{RELAY_PORT}/live"})
        results.append(check("the stream to listen to is saved", code == 200 and answer.get("listen_url", "").endswith("/live"), answer.get("error")))
        time.sleep(4.0)  # the engine streams silence while stopped: the relay keeps it
        relay.recording = False
        stopped = stream()
        results.append(check("stopped: listening, but no alarm (only while playing)", stopped["listening"] and not stopped["alarm"]
                             and len(relay.silence) > 30000, (stopped, len(relay.silence))))
        call("POST", "/queue", {"files": [str(media / "music.wav")]})
        call("POST", "/play")
        heard = wait_for(lambda: (s := stream())["connected"] and s["level_db"] > -25 and s, 20)
        results.append(check("it hears the station on the stream (MP3 from the engine, through the relay)",
                             bool(heard) and not heard["alarm"], heard or stream()))
        mails_before, sms_before = len(smtp.mails), len(Gateway.sms)
        call("POST", "/silence", {**setup, "listen_url": f"http://127.0.0.1:{RELAY_PORT}/live"})  # the alerts work again
        time.sleep(1.0)
        relay.set("silent")
        started = time.time()
        alarm = wait_for(lambda: (s := stream())["alarm"] and s, 20)
        took = time.time() - started
        state = call("GET", "/silence")[1]["state"]
        results.append(check("the stream goes silent: the alarm after about 4 s (the engine's own output is fine)",
                             bool(alarm) and 3.5 < took < 12 and alarm["connected"] and not state["alarm"], (round(took, 1), alarm, state["alarm"])))
        got = wait_for(lambda: len(smtp.mails) > mails_before and len(Gateway.sms) > sms_before, 15)
        sent = smtp.mails[-1]["text"] if got else ""
        results.append(check("...told by e-mail and SMS: listeners hear nothing",
                             bool(got) and "stream silent" in sent and "stream silent" in Gateway.sms[-1]["form"]["message"], sent[-200:]))
        status_error = call("GET", "/status")[1].get("last_error") or ""
        results.append(check("...and in the status", status_error.startswith("stream silent"), status_error))
        relay.set("relay")
        back = wait_for(lambda: not stream()["alarm"], 20)
        got = wait_for(lambda: "sound back on the stream" in Gateway.sms[-1]["form"]["message"], 10)
        results.append(check("the stream back: the alarm off, told", bool(back) and bool(got), Gateway.sms[-1]["form"]["message"]))
        relay.set("down")
        down = wait_for(lambda: (s := stream())["alarm"] and s, 25)
        got = wait_for(lambda: "stream down" in Gateway.sms[-1]["form"]["message"], 10)
        results.append(check("the stream down (503): the alarm says it can't be heard",
                             bool(down) and not down["connected"] and bool(got), (down, Gateway.sms[-1]["form"]["message"])))
        relay.set("relay")
        back = wait_for(lambda: not stream()["alarm"], 25)
        results.append(check("...and back", bool(back), stream()))
        call("POST", "/stop")
        call("POST", "/silence", {**setup, "listen_url": None})
        s = call("GET", "/silence")[1]["state"]["stream"]
        results.append(check("not listening when there's no stream to listen to", s == {"listening": False}, s))
        status = call("GET", "/status")[1]
        results.append(check("no underruns", status.get("underruns") == 0, status.get("underruns")))
    finally:
        engine.terminate()
        engine.wait(5)
        gateway.shutdown()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8"))
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    shutil.rmtree(work, ignore_errors=True)
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
