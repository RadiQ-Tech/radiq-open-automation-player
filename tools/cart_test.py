"""Jingle buttons (cart wall) against the engine (--device null, port 9391, a temp data folder): the
setup saved, a jingle over the music with the music dipped by duck_db (read on the output level
meter), back after it, the play log, stopping one, playing while paused, a missing file.

    python tools/cart_test.py [--log]
"""
import json
from datetime import datetime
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


def group_checks(media, results):
    """Groups of buttons, the jingles' volume and each one's, a button's own dip, looping."""
    tone(media / "loop.wav", 1.0, rate=48000, freq=660)
    tone(media / "long_whisper.wav", 5.0, rate=48000, freq=1000, amp=33)  # -60 dBFS, long enough to change its dip
    music, sweeper, whisper = (str(media / f) for f in ("music.wav", "sweeper.wav", "whisper.wav"))
    setup = {"duck_db": -8, "volume_db": 0, "groups": [
        {"name": "Radio jingles", "carts": [{"button": 1, "name": "Station ID", "file": whisper}, {"button": 2, "name": "", "file": sweeper}]},
        {"name": "Program 1", "carts": [{"button": 1, "name": "Quieter", "file": sweeper, "volume_db": -6},
                                        {"button": 2, "name": "Deep dip", "file": str(media / "long_whisper.wav"), "duck_db": -20},
                                        {"button": 3, "name": "Bed", "file": str(media / "loop.wav"), "loop": True}]}]}
    code, answer = call("POST", "/carts", setup)
    groups = answer.get("groups") or []
    results.append(check("groups of jingles are saved, each with its buttons", code == 200 and [g["name"] for g in groups] == ["Radio jingles", "Program 1"]
                         and [c["button"] for c in groups[1]["carts"]] == [1, 2, 3] and groups[1]["carts"][2].get("loop") is True
                         and [c["button"] for c in answer["carts"]] == [1, 2], [g.get("name") for g in groups]))
    bad = {**setup, "groups": [setup["groups"][0], {"name": "x", "carts": [{"button": 1, "name": "", "file": sweeper, "volume_db": 20}]}]}
    code, answer = call("POST", "/carts", bad)
    results.append(check("...a volume out of range is refused", code == 400, answer.get("error")))

    # the jingles alone (paused): their volume and each one's
    call("POST", "/pause")
    time.sleep(0.6)
    call("POST", "/carts/1/2/play")
    time.sleep(0.6)
    plain = level()
    call("POST", "/carts/stop")
    time.sleep(1.2)
    call("POST", "/carts/2/1/play")
    time.sleep(0.6)
    quieter = level()
    status = call("GET", "/status")[1]
    results.append(check("a button of group 2 plays, 6 dB quieter by its own volume", status.get("carts_playing") == [[2, 1]]
                         and abs(plain - MUSIC_DB) < 0.5 and abs(quieter - (MUSIC_DB - 6)) < 0.5, f"{plain} -> {quieter} dBFS"))
    call("POST", "/carts/stop")
    call("POST", "/carts", {**setup, "volume_db": -10})
    time.sleep(1.2)
    call("POST", "/carts/1/2/play")
    time.sleep(0.6)
    turned = level()
    results.append(check("the jingles' volume turns them all down (-10 dB)", abs(turned - (MUSIC_DB - 10)) < 0.5, f"{turned} dBFS"))
    # changed while it plays: it turns at once (the meter falls 20 dB a second, so going up is read)
    call("POST", "/carts", {**setup, "volume_db": 0})
    time.sleep(0.4)
    louder = level()
    results.append(check("...changed while a jingle plays, it turns at once (-10 -> 0 dB)", abs(louder - MUSIC_DB) < 0.5, f"{turned} -> {louder} dBFS"))
    call("POST", "/carts/stop")
    # a group's own volume: only its jingles
    own = {**setup, "groups": [setup["groups"][0], {**setup["groups"][1], "volume_db": -10}]}
    code, answer = call("POST", "/carts", own)
    time.sleep(1.2)
    call("POST", "/carts/1/2/play")
    time.sleep(0.6)
    first = level()
    call("POST", "/carts/stop")
    time.sleep(1.2)
    call("POST", "/carts/2/1/play")
    time.sleep(0.6)
    second = level()
    results.append(check("a group's own volume (-10 dB) turns only its jingles", code == 200 and answer["groups"][1]["volume_db"] == -10
                         and answer["groups"][0]["volume_db"] == 0 and abs(first - MUSIC_DB) < 0.5 and abs(second - (MUSIC_DB - 16)) < 0.5,
                         f"group 1: {first}, group 2 (its own -10, the button's -6): {second} dBFS"))
    call("POST", "/carts/stop")
    call("POST", "/carts", setup)
    played = call("GET", "/played?limit=10")[1]
    results.append(check("...the play log says which group", any(p.get("category") == "Jingle button 1 (Program 1)" for p in played),
                         [p.get("category") for p in played[:3]]))

    # a button's own dip over the music
    call("POST", "/play")
    time.sleep(1.2)
    call("POST", "/carts/2/2/play")
    time.sleep(1.6)   # the dip goes down gradually
    deep = level()
    results.append(check("a button with its own dip dips the music 20 dB (the others 8)", abs(deep - (MUSIC_DB - 20)) < 0.7, f"{deep} dBFS"))
    lighter = {**setup, "groups": [setup["groups"][0], {**setup["groups"][1], "carts": [
        c if c["button"] != 2 else {**c, "duck_db": -4} for c in setup["groups"][1]["carts"]]}]}
    call("POST", "/carts", lighter)
    time.sleep(0.8)
    light = level()
    results.append(check("...its dip changed while it plays: the music comes up to it at once (-4 dB)", abs(light - (MUSIC_DB - 4)) < 0.7,
                         f"{deep} -> {light} dBFS"))
    call("POST", "/carts", setup)
    call("POST", "/carts/stop")
    time.sleep(1.0)

    # looping: again and again without a gap, until stopped
    before = len(call("GET", "/played?limit=200")[1])
    call("POST", "/carts/2/3/play")
    time.sleep(3.6)
    status = call("GET", "/status")[1]
    rounds = [p for p in reversed(call("GET", "/played?limit=200")[1][:len(call("GET", "/played?limit=200")[1]) - before])
              if p.get("title") == "Bed"]
    gaps = [(when(b["start_time"]) - when(a["start_time"])).total_seconds() for a, b in zip(rounds, rounds[1:])]
    results.append(check("a looping jingle plays again and again, each round 1.000 s after the last", [2, 3] in status.get("carts_playing", [])
                         and len(rounds) >= 3 and all(abs(g - 1.0) < 0.002 for g in gaps), [round(g, 4) for g in gaps]))
    call("POST", "/carts/2/3/stop")
    time.sleep(1.5)
    status = call("GET", "/status")[1]
    after = [p for p in call("GET", "/played?limit=200")[1][:len(call("GET", "/played?limit=200")[1]) - before] if p.get("title") == "Bed"]
    results.append(check("...stopped, it stops (no round after)", status.get("carts_playing") == [] and len(after) == len(rounds),
                         (status.get("carts_playing"), len(after), len(rounds))))
    call("POST", "/stop")


def when(text):
    return datetime.fromisoformat(text)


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
        results.append(check("...and shows as playing, with its time left", status.get("carts_playing") == [[1, 1]] and len(playing) == 1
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
        results.append(check("jingles play while the music is paused", status.get("state") == "paused" and status.get("carts_playing") == [[1, 2]]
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
        call("POST", "/carts/stop")
        # a script being read (a mention shown): the music down until Done reading (the meter falls ~20 dB/s: 3 s each)
        time.sleep(1.0)
        code, answer = call("POST", "/scripts/dip", {"db": -20})
        time.sleep(3.0)
        dipped, shown = level(), call("GET", "/status")[1].get("script_dip_db")
        call("POST", "/scripts/dip", {"db": 0})
        time.sleep(1.5)
        back, cleared = level(), call("GET", "/status")[1].get("script_dip_db", "missing")
        call("POST", "/scripts/dip", {"db": -60})
        time.sleep(4.5)
        silent = level()
        call("POST", "/scripts/dip", {"db": 0})
        time.sleep(1.5)
        wrong = [call("POST", "/scripts/dip", {"db": 5})[0], call("POST", "/scripts/dip", {})[0]]
        results.append(check("a script read: the music 20 dB lower until lifted, back up after; -60 silent; wrong values refused",
                             code == 200 and answer.get("db") == -20 and shown == -20 and abs(dipped - (MUSIC_DB - 20)) < 1.0
                             and abs(back - MUSIC_DB) < 0.5 and cleared is None and silent < MUSIC_DB - 60 and wrong == [400, 400],
                             (dipped, back, silent, shown, cleared, wrong)))
        group_checks(media, results)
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
