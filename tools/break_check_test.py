"""The check before each break (--device null, port 9338, a temp data folder, a local webhook on 9337): an event due
within `break_check_minutes` (Options › Events, 10 by default) has every file checked: there, not empty, decoding to
its end. The problems in the status (`break_checks`), told once to the silence alarm's people (the webhook here);
mended, the problem goes; an event further off isn't checked; 0 turns it off.

    python tools/break_check_test.py [engine exe]
"""
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9338
HOOK_PORT = 9337
API = f"http://127.0.0.1:{PORT}/api"
HOOKS = []


class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        HOOKS.append(json.loads(body or b"{}"))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(condition, seconds):
    end = time.time() + seconds
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.5)
    return None


def cut_short(path, seconds, kept, rate=44100):
    """A WAV whose header says `seconds` but holds only `kept` of them (a download cut off)."""
    tone(path, kept, rate=rate)
    data = bytearray(path.read_bytes())
    struct.pack_into("<I", data, 40, int(seconds * rate) * 4)          # the data chunk's size
    struct.pack_into("<I", data, 4, 36 + int(seconds * rate) * 4)      # the RIFF size
    path.write_bytes(bytes(data))


def problems_of(name):
    for b in call("GET", "/status")[1].get("break_checks") or []:
        if b.get("name") == name:
            return b
    return None


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_breakcheck_"))
    media, data = work / "media", work / "data"
    media.mkdir()
    data.mkdir()
    tone(media / "good.wav", 3)
    (media / "empty.wav").write_bytes(b"")
    cut_short(media / "cut.wav", 30, 2)
    (data / "config.json").write_text(json.dumps({
        "crossfade_seconds": 0, "trim_silence": False, "normalize_loudness": False, "resume_on_start": False,
        "silence_alert": {"webhook": f"http://127.0.0.1:{HOOK_PORT}/hook"}}), encoding="utf-8")
    hook = ThreadingHTTPServer(("127.0.0.1", HOOK_PORT), Hook)
    threading.Thread(target=hook.serve_forever, daemon=True).start()
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        wait(lambda: call("GET", "/status")[0] == 200, 10)
        settings = call("GET", "/settings")[1]
        results.append(check("on by default: 10 minutes before, told to the alarm's people",
                             settings.get("break_check_minutes") == 10 and settings.get("break_check_alert") is True, settings))
        soon = (datetime.now() + timedelta(minutes=5)).strftime("%H:%M:%S")
        far = (datetime.now() + timedelta(minutes=40)).strftime("%H:%M:%S")
        files = [str(media / n) for n in ("good.wav", "missing.wav", "empty.wav", "cut.wav")]
        call("POST", "/events", {"source": "radiq", "name": "Break soon", "time": soon, "files": files, "hard": True})
        call("POST", "/events", {"source": "radiq", "name": "Break later", "time": far, "files": [str(media / "missing.wav")], "hard": True})
        call("POST", "/events", {"name": "Local news", "time": soon, "files": [str(media / "missing.wav")], "hard": True})
        found = wait(lambda: problems_of("Break soon"), 25) or {}
        reasons = {Path(p["file"]).name: p["reason"] for p in found.get("problems", []) if p.get("file")}
        results.append(check("a break in 5 minutes: the missing, empty and cut-short files found, the good one not",
                             set(reasons) == {"missing.wav", "empty.wav", "cut.wav"} and "missing" in reasons["missing.wav"]
                             and "empty" in reasons["empty.wav"] and "only 0:02 of 0:30" in reasons["cut.wav"]
                             and 200 < found.get("in_seconds", 0) <= 300, reasons))
        results.append(check("...a break 40 minutes off isn't checked yet", problems_of("Break later") is None))
        results.append(check("...nor the station's own (Local) item, its file missing too: only RadiQ Online's breaks are checked",
                             problems_of("Local news") is None))
        told = wait(lambda: [h for h in HOOKS if h.get("event") == "break_problem"], 10) or []
        time.sleep(16)   # another round: told once
        again = [h for h in HOOKS if h.get("event") == "break_problem"]
        results.append(check("...told once to the silence alarm's people (the webhook): the break, its time, each problem",
                             len(told) == 1 and len(again) == 1 and "Break soon" in told[0].get("message", "")
                             and "missing: the file is missing" in told[0].get("message", "") and soon[:5] in told[0].get("message", ""),
                             [h.get("message") for h in again]))
        # mended: the files put right, the problem goes
        tone(media / "missing.wav", 2)
        tone(media / "empty.wav", 2)
        tone(media / "cut.wav", 2)
        mended = wait(lambda: problems_of("Break soon") is None, 25)
        results.append(check("...the files put right: the break's problem goes", bool(mended)))
        # off
        (media / "missing.wav").unlink()
        wait(lambda: problems_of("Break soon"), 25)
        call("POST", "/settings", {"break_check_minutes": 0})
        off = wait(lambda: not call("GET", "/status")[1].get("break_checks"), 25)
        results.append(check("0 minutes: off (nothing checked)", bool(off)))
        code = call("POST", "/settings", {"break_check_minutes": 500})[0]
        results.append(check("...more than 120 minutes refused", code == 400))
    finally:
        try:
            call("POST", "/quit", {})
        except OSError:
            pass
        try:
            engine.wait(10)
        except subprocess.TimeoutExpired:
            engine.kill()
        hook.shutdown()
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
