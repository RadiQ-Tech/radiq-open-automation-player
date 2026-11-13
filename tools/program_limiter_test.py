"""The program limiter (--device null, port 9378, a temp data folder): loud music with a loud jingle
over it (no dip) would go above full scale; with the limiter on, the output stays at -1 dBFS (read on
the output level meter) and `limiting_db` shows it working; the music alone is left as it is; with
the limiter off the sum clips at full scale.

    python tools/program_limiter_test.py [--log]
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9378
API = f"http://127.0.0.1:{PORT}/api"
LOUD = 26000  # -2.0 dBFS
LOUD_DB = -2.0


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def status():
    return call("GET", "/status")[1]


def during_jingle():
    """Plays the jingle and reads the loudest level and limiting while it plays."""
    call("POST", "/carts/1/play")
    most, limiting = -100.0, 0.0
    for _ in range(12):
        time.sleep(0.1)
        s = status()
        most, limiting = max(most, max(s["level_db"])), min(limiting, s.get("limiting_db", 0.0))
    return most, limiting


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_plimit_"))
    media = work / "media"
    media.mkdir()
    tone(media / "music.wav", 40.0, rate=48000, freq=440, amp=LOUD)
    tone(media / "jingle.wav", 1.5, rate=48000, freq=554, amp=LOUD)
    tone(media / "quiet.wav", 20.0, rate=48000, freq=440, amp=1037)  # -30 dBFS
    data = work / "data"
    data.mkdir()
    # the files' own limiter doesn't touch them (below -1 dBFS): only the sum goes above it
    (data / "config.json").write_text(json.dumps({"trim_silence": False, "normalize_loudness": False, "crossfade_seconds": 0,
                                                  "resume_on_start": False, "limiter": True}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(50):
            try:
                status()
                break
            except Exception:
                time.sleep(0.1)
        code, answer = call("POST", "/carts", {"duck_db": 0, "carts": [{"button": 1, "name": "Loud", "file": str(media / "jingle.wav")}]})
        results.append(check("a jingle that doesn't dip the music is saved", code == 200, answer))
        call("POST", "/queue", {"files": [str(media / "music.wav")]})
        call("POST", "/play")
        time.sleep(1.0)
        s = status()
        results.append(check("the music alone is left as it is (-2 dBFS)", abs(max(s["level_db"]) - LOUD_DB) < 0.2 and s.get("limiting_db") == 0,
                             f"{max(s['level_db'])} dBFS, limiting {s.get('limiting_db')} dB"))

        most, limiting = during_jingle()
        results.append(check("music and jingle together: the output stays at -1 dBFS", -1.3 <= most <= -0.95, f"{most} dBFS"))
        results.append(check("the limiter shows how much it turns down", limiting <= -2.0, f"{limiting} dB"))
        time.sleep(2.5)
        s = status()
        results.append(check("after the jingle: the music at its level, no limiting", abs(max(s["level_db"]) - LOUD_DB) < 0.2 and s.get("limiting_db") == 0,
                             f"{max(s['level_db'])} dBFS, limiting {s.get('limiting_db')} dB"))

        code, _ = call("POST", "/settings", {"limiter": False})
        most, limiting = during_jingle()
        results.append(check("with the limiter off the sum clips at full scale", code == 200 and most >= -0.05 and limiting == 0,
                             f"{most} dBFS, limiting {limiting} dB"))
        off = call("GET", "/status")[1].get("limiter")
        call("POST", "/settings", {"limiter": True})
        on = call("GET", "/status")[1].get("limiter")
        results.append(check("the status says whether it is on (for the window's meter)", off is False and on is True, (off, on)))

        # the on-air processor: three bands, each evened out (the tones here are in the mid band)
        def level_of(name, settle=3.5):
            call("POST", "/stop")
            call("POST", "/queue/clear", {})
            time.sleep(settle)  # the level meter falls 20 dB a second
            call("POST", "/queue", {"files": [str(media / name)]})
            call("POST", "/play")
            time.sleep(2.5)
            s = status()
            return max(s["level_db"]), s.get("processor") or {}
        code, answer = call("POST", "/settings", {"processor": "huge"})
        results.append(check("a processor preset that doesn't exist is refused", code == 400, answer.get("error")))
        quiet_off, _ = level_of("quiet.wav")
        loud_off, _ = level_of("music.wav")
        code, answer = call("POST", "/settings", {"processor": "standard"})
        quiet_on, _ = level_of("quiet.wav")
        loud_on, proc = level_of("music.wav")
        red = proc.get("reduction_db") or [0, 0, 0]
        results.append(check("standard: a quiet song comes up (the make-up, 4 dB), a loud one goes down",
                             code == 200 and answer.get("processor") == "standard" and abs(quiet_on - quiet_off - 4.0) < 0.7 and loud_on < loud_off - 5,
                             f"quiet {quiet_off} -> {quiet_on}, loud {loud_off} -> {loud_on} dBFS"))
        results.append(check("...28 dB apart in, much less apart out; only the mid band turns down", loud_off - quiet_off > 27 and loud_on - quiet_on < 18
                             and proc.get("preset") == "standard" and red[1] < -8 and red[0] > -1 and red[2] > -1, (loud_on - quiet_on, proc)))
        call("POST", "/settings", {"processor": "off"})
        back, proc = level_of("music.wav")
        results.append(check("off again: the song as it was", abs(back - loud_off) < 0.2 and proc.get("preset") == "off", f"{back} dBFS"))
        call("POST", "/stop")
        time.sleep(1.0)
        s = status()
        results.append(check("no underruns", s.get("underruns") == 0, s.get("underruns")))
    finally:
        engine.terminate()
        engine.wait(5)
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8"))
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    shutil.rmtree(work, ignore_errors=True)
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
