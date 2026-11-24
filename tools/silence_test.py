"""Dead-air alarm against the engine (--device null, port 9390, a temp data folder; a local web server on
port 9389 stands in for the webhook): a song with a long silence inside is skipped, the fallback
folder plays when nothing is left (a different song each time), the webhook is told when the silence
starts and ends, no alarm while paused, and a GET webhook with {message}.

    python tools/silence_test.py [--log]
"""
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9390
HOOK_PORT = 9389
API = f"http://127.0.0.1:{PORT}/api"
HOOKS = []


class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        HOOKS.append(("POST", self.path, json.loads(body or b"{}"), time.time()))
        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        HOOKS.append(("GET", urllib.parse.unquote(self.path), None, time.time()))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def gap_song(path, sound=1.0, silence=8.0, rate=48000):
    # a tone, a long silence, a tone
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        beep = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) * 2 for i in range(int(sound * rate)))
        w.writeframes(beep + bytes(4 * int(silence * rate)) + beep)


def played():
    return list(reversed(call("GET", "/played?limit=50")[1]))


def start_of(play):
    return datetime.fromisoformat(play["start_time"])


def main():
    server = HTTPServer(("127.0.0.1", HOOK_PORT), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    work = Path(tempfile.mkdtemp(prefix="radiq_silence_"))
    media = work / "media"
    (media / "fallback").mkdir(parents=True)
    gap_song(media / "gap.wav")
    tone(media / "after.wav", 2.0, rate=48000, freq=550)
    tone(media / "fallback" / "fb1.wav", 1.5, rate=48000, freq=660)
    tone(media / "fallback" / "fb2.wav", 1.5, rate=48000, freq=770)
    data = work / "data"
    data.mkdir()
    alert = {"seconds": 3, "fallback": str(media / "fallback"), "webhook": f"http://127.0.0.1:{HOOK_PORT}/hook"}
    (data / "config.json").write_text(json.dumps({"trim_silence": False, "normalize_loudness": False, "crossfade_seconds": 0,
                                                  "resume_on_start": False, "silence_alert": alert}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(50):
            try:
                call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        code, answer = call("POST", "/silence", {**alert, "seconds": 1})
        results.append(check("a 1 s alarm is refused (2-600 s)", code == 400, answer.get("error")))
        code, answer = call("GET", "/silence")
        results.append(check("the setup is read from config.json", answer.get("seconds") == 3 and answer.get("threshold_db") == -50 and answer.get("skip") is True,
                             {k: answer.get(k) for k in ("seconds", "threshold_db", "skip")}))

        # A. a song with 8 s of silence inside: skipped 3 s into it
        call("POST", "/queue", {"files": [str(media / "gap.wav"), str(media / "after.wav")]})
        call("POST", "/play")
        time.sleep(6.0)
        plays = played()
        gap = next((p for p in plays if p["title"] == "gap"), None)
        after = next((p for p in plays if p["title"] == "after"), None)
        took = (start_of(after) - start_of(gap)).total_seconds() if gap and after else None
        results.append(check("a song silent for 3 s is skipped (1 s sound + 3 s silence)", took is not None and 4.0 <= took <= 4.5,
                             f"next song {took:.2f} s after it started" if took else plays))
        kinds = [h[2]["event"] for h in HOOKS if h[0] == "POST"]
        results.append(check("the webhook is told: silence, then sound back", kinds[:2] == ["silence", "sound_back"], kinds))
        first = next((h[2] for h in HOOKS if h[0] == "POST"), {})
        results.append(check("...with a message naming this PC", "RadiQ Player" in first.get("message", "") and first.get("seconds", 0) >= 3, first.get("message")))

        # B. nothing left to play: the fallback folder, a different song the second time
        time.sleep(9.0)
        plays = played()
        fallbacks = [p for p in plays if p.get("category") == "Fallback"]
        wait = (start_of(fallbacks[0]) - start_of(after)).total_seconds() - 2.0 if fallbacks and after else None
        results.append(check("when nothing is left, the fallback folder plays (after 3 s of silence)", wait is not None and 3.0 <= wait <= 3.5,
                             f"{wait:.2f} s after the last song ended" if wait is not None else [p["title"] for p in plays]))
        results.append(check("...and next time another song of it", len(fallbacks) >= 2 and fallbacks[0]["file"] != fallbacks[1]["file"],
                             [p["title"] for p in fallbacks]))

        # C. paused: no alarm
        call("POST", "/pause")
        count = len(HOOKS)
        time.sleep(4.0)
        status = call("GET", "/status")[1]
        results.append(check("no alarm while paused", status["silence"]["alarm"] is False and status["silence"]["silent_seconds"] == 0.0 and len(HOOKS) == count, status["silence"]))

        # D. nothing to play and no fallback: the alarm stays; a GET webhook with {message}
        call("POST", "/silence", {**alert, "fallback": None, "webhook": f"http://127.0.0.1:{HOOK_PORT}/get?text={{message}}"})
        call("POST", "/stop")
        call("POST", "/queue/clear", {})
        call("POST", "/play")
        time.sleep(4.0)
        status = call("GET", "/status")[1]
        results.append(check("the alarm stays on while it is silent", status["silence"]["alarm"] is True and (status.get("last_error") or "").startswith("silence"),
                             status["silence"]))
        gets = [h[1] for h in HOOKS if h[0] == "GET"]
        results.append(check("a webhook with {message} is called with GET", len(gets) == 1 and "text=RadiQ Player" in gets[0] and "nothing on air" in gets[0], gets))
        call("POST", "/queue", {"files": [str(media / "after.wav")]})
        time.sleep(1.0)
        status = call("GET", "/status")[1]
        results.append(check("...and goes off when sound is back", status["silence"]["alarm"] is False and not status.get("last_error"), status["silence"]))
        results.append(check("no underruns", status.get("underruns") == 0))
        if sys.platform == "win32":
            # dead air from the PC itself: Windows isn't let sleep or turn the screen off while the engine runs
            def execution_state():
                import ctypes
                value = ctypes.c_ulong()
                ctypes.windll.powrprof.CallNtPowerInformation(16, None, 0, ctypes.byref(value), 4)   # SystemExecutionState
                return value.value & 3   # ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            awake = execution_state()
            call("POST", "/settings", {"keep_awake": False})
            time.sleep(0.5)
            let_sleep = execution_state()
            call("POST", "/settings", {"keep_awake": True})
            time.sleep(0.5)
            results.append(check("the PC is kept awake while the engine runs (no standby, screen on); off lets Windows decide",
                                 awake == 3 and let_sleep == 0 and execution_state() == 3
                                 and call("GET", "/settings")[1].get("keep_awake") is True, (awake, let_sleep)))
    finally:
        engine.terminate()
        engine.wait(5)
        server.shutdown()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8"))
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
