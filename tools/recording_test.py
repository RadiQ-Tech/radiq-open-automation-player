"""Recordings of each break (--device null, port 9336, a temp data folder): on by default; a break of two ads over a song
is recorded to an MP3 from 5 s before it to 5 s after it (`recordings/<date>/`), with the list of what played at which
second beside it; the sound in it is the break's (read back with the waveform: the song, the loud ad, the quiet ad, the
song after); GET /api/recordings lists it; the settings (keep days, folder) saved and refused when wrong.

    python tools/recording_test.py [engine exe]
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9336
API = f"http://127.0.0.1:{PORT}/api"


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


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_recording_"))
    media, data = work / "media", work / "data"
    media.mkdir()
    data.mkdir()
    tone(media / "song.wav", 40, amp=8000)            # 0.24 of full scale
    tone(media / "after.wav", 30, freq=550.0, amp=8000)
    tone(media / "loud ad.wav", 3, freq=880.0, amp=16000)   # 0.49
    tone(media / "quiet ad.wav", 3, freq=660.0, amp=4000)   # 0.12
    old = data / "recordings" / "2020-01-01"   # older than the days kept: deleted when the engine starts (then hourly)
    old.mkdir(parents=True)
    (old / "000000 Old break.mp3").write_bytes(b"x")
    (data / "config.json").write_text(json.dumps({"crossfade_seconds": 0, "trim_silence": False, "normalize_loudness": False,
                                                  "limiter": False, "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        wait(lambda: call("GET", "/status")[0] == 200, 10)
        first = call("GET", "/recordings")[1]
        results.append(check("on by default, kept 30 days, none yet; a day older than that deleted", first.get("settings", {}).get("enabled") is True
                             and first["settings"].get("keep_days") == 30 and first.get("recordings") == []
                             and bool(wait(lambda: not old.exists(), 5)), first))
        call("POST", "/queue", {"files": [str(media / "song.wav"), str(media / "after.wav")]})
        call("POST", "/play")
        at = (datetime.now() + timedelta(seconds=9)).replace(microsecond=0)
        call("POST", "/events", {"source": "radiq", "name": "Break 1", "time": at.strftime("%H:%M:%S"), "hard": True,
                                 "files": [str(media / "loud ad.wav"), str(media / "quiet ad.wav")]})
        found = wait(lambda: call("GET", "/recordings")[1].get("recordings"), (at - datetime.now()).total_seconds() + 20) or []
        take = found[0] if found else {}
        items = take.get("items", [])
        offsets = [round(i.get("at_seconds") or 0, 2) for i in items]
        results.append(check("the break recorded: from 5 s before it to 5 s after (16 s), its two ads listed at 5 s and 8 s",
                             len(found) == 1 and take.get("name") == "Break 1" and abs(take.get("seconds", 0) - 16) < 1.0
                             and [Path(i["file"]).name for i in items] == ["loud ad.wav", "quiet ad.wav"]
                             and len(offsets) == 2 and abs(offsets[0] - 5) < 0.4 and abs(offsets[1] - 8) < 0.4
                             and Path(take.get("file", "")).exists() and Path(take["file"]).parent.name == datetime.now().strftime("%Y-%m-%d"),
                             {k: take.get(k) for k in ("name", "seconds", "file")} | {"offsets": offsets}))
        if take:
            code, wave = call("GET", f"/waveform?points={int(take['seconds'] * 10)}&file={urllib.parse.quote(take['file'])}")
            peaks = wave.get("peaks", []) if code == 200 else []
            per = len(peaks) / max(wave.get("seconds", 1), 0.1) if peaks else 10
            level = lambda a, b: max(peaks[int(a * per):int(b * per)] or [0])
            parts = [round(level(0.5, 4.0), 2), round(level(5.5 + offsets[0] - 5, 7.5 + offsets[0] - 5), 2),
                     round(level(8.5 + offsets[1] - 8, 10.5 + offsets[1] - 8), 2), round(level(11.8, 15.0), 2)]
            results.append(check("...the sound in it is the break's: the song before, the loud ad, the quiet ad, the song after",
                                 abs(parts[0] - 0.24) < 0.05 and abs(parts[1] - 0.49) < 0.06 and abs(parts[2] - 0.12) < 0.04
                                 and abs(parts[3] - 0.24) < 0.05, parts))
        # a break that starts while another is still on air (cut into it): one recording, both breaks named
        at = (datetime.now() + timedelta(seconds=6)).replace(microsecond=0)
        call("POST", "/events", {"source": "radiq", "name": "Break A", "time": at.strftime("%H:%M:%S"), "hard": True, "files": [str(media / "loud ad.wav")]})
        call("POST", "/events", {"source": "radiq", "name": "Break B", "time": (at + timedelta(seconds=2)).strftime("%H:%M:%S"), "hard": True,
                                 "files": [str(media / "quiet ad.wav")]})
        joined = wait(lambda: next((t for t in call("GET", "/recordings")[1].get("recordings", []) if "Break A" in t.get("name", "")), None),
                      (at - datetime.now()).total_seconds() + 20) or {}
        results.append(check("a break starting while another is on air: one recording, both named (\"Break A + Break B\")",
                             joined.get("name") == "Break A + Break B" and len(joined.get("items", [])) == 2,
                             (joined.get("name"), [i.get("title") for i in joined.get("items", [])])))
        # the station's own (Local) item: plays, but isn't recorded (break recordings are RadiQ Online's)
        at = (datetime.now() + timedelta(seconds=6)).replace(microsecond=0)
        call("POST", "/events", {"name": "Local news", "time": at.strftime("%H:%M:%S"), "hard": True, "files": [str(media / "quiet ad.wav")]})
        played = wait(lambda: any(p.get("event_name") == "Local news" for p in call("GET", "/played?limit=20")[1] or []),
                      (at - datetime.now()).total_seconds() + 10)
        time.sleep(3 + 6)
        names = [t.get("name", "") for t in call("GET", "/recordings")[1].get("recordings", [])]
        results.append(check("the station's own (Local) item plays but isn't recorded", bool(played) and not any("Local" in n for n in names),
                             (bool(played), names)))
        # the settings
        code, answer = call("POST", "/recordings/settings", {"keep_days": 60, "folder": str(work / "proof")})
        wrong = [call("POST", "/recordings/settings", body)[0] for body in ({"keep_days": 0}, {"kbps": 100}, {"enabled": "yes"})]
        results.append(check("the settings: kept days and another folder saved; wrong values refused",
                             code == 200 and answer["settings"]["keep_days"] == 60 and (work / "proof").is_dir()
                             and json.loads((data / "config.json").read_text(encoding="utf-8"))["recordings"]["keep_days"] == 60
                             and wrong == [400, 400, 400], (answer.get("settings"), wrong)))
        call("POST", "/recordings/settings", {"enabled": False})
        call("POST", "/stop")
        call("POST", "/queue/clear")
        call("POST", "/queue", {"files": [str(media / "song.wav")]})
        call("POST", "/play")
        at = (datetime.now() + timedelta(seconds=6)).replace(microsecond=0)
        call("POST", "/events", {"source": "radiq", "name": "Break 2", "time": at.strftime("%H:%M:%S"), "hard": True, "files": [str(media / "quiet ad.wav")]})
        time.sleep((at - datetime.now()).total_seconds() + 3 + 8)
        results.append(check("turned off: a break isn't recorded", call("GET", "/recordings")[1].get("recordings") == []))
        results.append(check("no underruns", call("GET", "/status")[1].get("underruns") == 0))
    finally:
        try:
            call("POST", "/quit", {})
        except OSError:
            pass
        try:
            engine.wait(10)
        except subprocess.TimeoutExpired:
            engine.kill()
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
