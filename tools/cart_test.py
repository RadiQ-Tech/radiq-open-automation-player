"""Jingle buttons (cart wall) against the engine (--device null, port 9391, a temp data folder): the
setup saved, a jingle over the music with the music dipped by duck_db (read on the output level
meter), back after it, the play log, stopping one, playing while paused, a missing file.

    python tools/cart_test.py [--log]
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

PORT = 9391
API = f"http://127.0.0.1:{PORT}/api"
MUSIC_DB = -12.3  # a tone at 8000 / 32768


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def level():
    return max(call("GET", "/status")[1]["level_db"])


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_carts_"))
    media = work / "media"
    media.mkdir()
    tone(media / "music.wav", 40.0, rate=48000, freq=440)
    tone(media / "whisper.wav", 2.0, rate=48000, freq=1000, amp=33)  # -60 dBFS: the output shows the music alone
    tone(media / "sweeper.wav", 1.5, rate=48000, freq=880)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"trim_silence": False, "normalize_loudness": False, "crossfade_seconds": 0,
                                                  "resume_on_start": False}), encoding="utf-8")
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
        carts = {"duck_db": -8, "carts": [{"button": 1, "name": "Station ID", "file": str(media / "whisper.wav"), "color": "#2563eb"},
                                          {"button": 2, "name": "", "file": str(media / "sweeper.wav")},
                                          {"button": 3, "name": "Gone", "file": str(media / "missing.wav")}]}
        code, answer = call("POST", "/carts", {**carts, "carts": carts["carts"] + [{"button": 1, "name": "again", "file": "x.wav"}]})
        results.append(check("a button set twice is refused", code == 400, answer))
        code, answer = call("POST", "/carts", carts)
        results.append(check("the jingle buttons are saved", code == 200 and [c["button"] for c in answer["carts"]] == [1, 2, 3]
                             and json.loads((data / "carts.json").read_text(encoding="utf-8"))["duck_db"] == -8))

        call("POST", "/queue", {"files": [str(media / "music.wav")]})
        call("POST", "/play")
        time.sleep(1.0)
        before = level()
        results.append(check("the music plays at its level", abs(before - MUSIC_DB) < 0.5, f"{before} dBFS"))

        call("POST", "/carts/1/play")
        time.sleep(0.8)
        dipped = level()
        status = call("GET", "/status")[1]
        results.append(check("a jingle dips the music by 8 dB", abs(dipped - (MUSIC_DB - 8)) < 0.7, f"{dipped} dBFS"))
        playing = [c for c in call("GET", "/carts")[1]["carts"] if c["playing"]]
        results.append(check("...and shows as playing, with its time left", status.get("carts_playing") == [1] and len(playing) == 1
                             and 0.5 < playing[0].get("remaining", 0) < 1.6, playing[0].get("remaining") if playing else None))
        time.sleep(2.0)
        after = level()
        results.append(check("the music comes back after it", abs(after - MUSIC_DB) < 0.5, f"{after} dBFS"))
        played = call("GET", "/played?limit=5")[1]
        jingle = next((p for p in played if p.get("category") == "Jingle button 1"), None)
        results.append(check("the jingle is in the play log", jingle is not None and jingle["title"] == "Station ID", jingle))
        results.append(check("...and the song went on", (call("GET", "/status")[1].get("now_playing") or {}).get("title") == "music"))

        call("POST", "/carts/2/play")
        time.sleep(0.4)
        call("POST", "/carts/2/stop")
        time.sleep(0.4)
        status = call("GET", "/status")[1]
        results.append(check("a jingle can be stopped", status.get("carts_playing") == [], status.get("carts_playing")))
        sweep = next((p for p in call("GET", "/played?limit=5")[1] if p.get("category") == "Jingle button 2"), {})
        results.append(check("...a button without a name shows the file name", sweep.get("title") == "sweeper", sweep.get("title")))

        call("POST", "/pause")
        time.sleep(0.3)
        call("POST", "/carts/2/play")
        time.sleep(0.5)
        status = call("GET", "/status")[1]
        results.append(check("jingles play while the music is paused", status.get("state") == "paused" and status.get("carts_playing") == [2]
                             and max(status["level_db"]) > -15, f"{status.get('state')}, {max(status['level_db'])} dBFS"))
        call("POST", "/carts/stop")
        call("POST", "/play")

        code, answer = call("POST", "/carts/3/play")
        results.append(check("a missing file is reported", code == 422 and "missing.wav" in answer.get("error", ""), answer.get("error")))
        code, answer = call("POST", "/carts/9/play")
        results.append(check("an empty button is reported", code == 404, answer.get("error")))

        call("POST", "/carts", {**carts, "duck_db": 0})
        time.sleep(0.5)
        call("POST", "/carts/1/play")
        time.sleep(0.8)
        flat = level()
        results.append(check("duck_db 0: the music doesn't dip", abs(flat - MUSIC_DB) < 0.5, f"{flat} dBFS"))
        results.append(check("no underruns", call("GET", "/status")[1].get("underruns") == 0))
    finally:
        engine.terminate()
        engine.wait(5)
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8"))
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
