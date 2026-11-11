"""End-to-end check of the engine without a sound card (--device null): playlist, crossfade timing,
a hard event to the millisecond, a soft event, a missing file, and the play log.

    python tools/e2e_test.py [path to radiq-engine(.exe)]

Uses a temporary data folder and port 9399; nothing is played aloud.
"""
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ROOT / "engine" / "target" / "release" / ("radiq-engine.exe" if sys.platform == "win32" else "radiq-engine")
PORT = 9399
API = f"http://127.0.0.1:{PORT}/api"


def tone(path, seconds, rate=44100, channels=2, freq=440.0):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            v = int(8000 * math.sin(2 * math.pi * freq * i / rate))
            frames += struct.pack("<h", v) * channels
        w.writeframes(bytes(frames))


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def when(text):
    return datetime.fromisoformat(text)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    return ok


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_e2e_"))
    media = work / "media"
    media.mkdir()
    tone(media / "a.wav", 3.0)                        # 44.1 kHz: resampled to 48 kHz
    tone(media / "b.wav", 4.0, rate=48000, freq=550)  # same rate: no resampling
    tone(media / "c.wav", 3.0, channels=1, freq=660)  # mono
    tone(media / "long.wav", 20.0, freq=330)
    tone(media / "ad.wav", 2.0, freq=880)
    tone(media / "soft.wav", 1.0, freq=990)
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(work / "data"), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=open(work / "engine_stderr.txt", "w"))
    results = []
    try:
        for _ in range(50):
            try:
                status = call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        results.append(check("engine answers", status.get("name") == "RadiQ Player", status.get("output")))

        # 1. playlist with a 1 s crossfade
        call("POST", "/crossfade", {"value": 1.0})
        call("POST", "/queue", {"files": [str(media / f) for f in ("a.wav", "b.wav", "c.wav")]})
        call("POST", "/play")
        time.sleep(9.5)
        played = list(reversed(call("GET", "/played?limit=10")))
        titles = [p["title"] for p in played]
        results.append(check("three songs played in order", titles == ["a", "b", "c"], titles))
        if len(played) == 3:
            gap1 = (when(played[1]["start_time"]) - when(played[0]["start_time"])).total_seconds()
            gap2 = (when(played[2]["start_time"]) - when(played[1]["start_time"])).total_seconds()
            results.append(check("b starts 1 s before a ends (3 - 1 = 2.000 s)", abs(gap1 - 2.0) < 0.002, f"{gap1:.4f} s"))
            results.append(check("c starts 1 s before b ends (4 - 1 = 3.000 s)", abs(gap2 - 3.0) < 0.002, f"{gap2:.4f} s"))

        # 2. a hard event interrupts a long song exactly on time
        call("POST", "/queue", {"files": [str(media / "long.wav"), str(media / "c.wav")]})
        time.sleep(1.0)
        at = (datetime.now() + timedelta(seconds=5)).replace(microsecond=0)
        event = call("POST", "/events", {"name": "Ad break", "time": at.strftime("%H:%M:%S"), "files": [str(media / "ad.wav")], "hard": True, "category": "jingle"})
        results.append(check("event saved", "id" in event, event))
        time.sleep((at - datetime.now()).total_seconds() + 3.0)
        ad = next((p for p in call("GET", "/played?limit=10") if p["title"] == "ad"), None)
        if check("the event played", ad is not None):
            off = (when(ad["start_time"]) - at).total_seconds() * 1000
            results.append(check("the event started on time (within 2 ms)", abs(off) < 2.0, f"{off:+.2f} ms"))
            results.append(check("the play is marked with its event", ad.get("event_name") == "Ad break"))
        else:
            results.append(False)
        status = call("GET", "/status")
        results.append(check("after the event the queue goes on (c)", (status.get("now_playing") or {}).get("title") == "c", (status.get("now_playing") or {}).get("title")))

        # 3. a soft event waits for the current song
        call("POST", "/queue", {"files": [str(media / "long.wav")]})
        time.sleep(3.5)
        soft_at = (datetime.now() + timedelta(seconds=2)).replace(microsecond=0)
        call("POST", "/events", {"name": "Soft", "time": soft_at.strftime("%H:%M:%S"), "files": [str(media / "soft.wav")], "hard": False})
        time.sleep(4.0)
        status = call("GET", "/status")
        results.append(check("a soft event doesn't cut the song", (status.get("now_playing") or {}).get("title") == "long"))
        results.append(check("...it is next", (status.get("next") or {}).get("title") == "soft", status.get("next")))

        # 4. a missing file is skipped and reported
        call("POST", "/queue", {"files": [str(media / "missing.wav"), str(media / "c.wav")], "next": True})
        call("POST", "/next")
        time.sleep(1.0)
        status = call("GET", "/status")
        results.append(check("a missing file is skipped", (status.get("now_playing") or {}).get("title") == "c", (status.get("now_playing") or {}).get("title")))
        results.append(check("...and reported", "missing.wav" in (status.get("last_error") or ""), status.get("last_error")))

        # 5. stop, the log on disk, underruns
        call("POST", "/stop")
        time.sleep(0.6)
        log = (work / "data" / "playlog.jsonl").read_text(encoding="utf-8").splitlines()
        results.append(check("plays are written to playlog.jsonl", len(log) >= 5, f"{len(log)} lines"))
        results.append(check("no underruns", status.get("underruns") == 0, status.get("underruns")))
        results.append(check("stopped", call("GET", "/status").get("state") == "stopped"))
    finally:
        engine.terminate()
        engine.wait(5)
        print((work / "data" / "engine.log").read_text(encoding="utf-8") if "--log" in sys.argv else "")
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
