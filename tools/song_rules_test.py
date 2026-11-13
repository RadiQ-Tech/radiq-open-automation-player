"""Per-song music rules (--device null, port 9376, a temp data folder): a rested song is never
picked, a power song comes round more often than the others, and with "at most 1 of a tempo in a
row" slow and fast songs take turns; the song rules API refuses wrong values.

    python tools/song_rules_test.py [--log]
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9376
API = f"http://127.0.0.1:{PORT}/api"
PLAY_SECONDS = 45


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_rules_"))
    songs = work / "music" / "Songs"
    songs.mkdir(parents=True)
    files = []
    for n in range(8):
        path = songs / f"s{n}.wav"
        tone(path, 1.0, rate=48000, freq=300 + 50 * n)
        files.append(str(path))
    power, rested = files[0], files[1]
    slow, fast = [files[0], files[2], files[3], files[4]], files[5:]
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"music_folders": [str(work / "music")], "crossfade_seconds": 0, "trim_silence": False,
                                                  "normalize_loudness": False, "auto_mix": False, "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(100):
            try:
                library = call("GET", "/library")[1]
                if not library.get("scanning") and library.get("count") == len(files):
                    break
            except Exception:
                pass
            time.sleep(0.1)
        code, answer = call("POST", "/songs", {"files": [power], "rotation": "often"})
        results.append(check("a rotation that doesn't exist is refused", code == 400, answer))
        code, answer = call("POST", "/songs", {"files": [power]})
        results.append(check("nothing to change is refused", code == 400, answer))
        ok = all(call("POST", "/songs", body)[0] == 200 for body in (
            {"files": [power], "rotation": "power"}, {"files": [rested], "rotation": "rested"},
            {"files": slow, "tempo": "slow"}, {"files": fast, "tempo": "fast"}))
        got = call("GET", "/songs?file=" + urllib.request.quote(power))[1]
        results.append(check("the rules are saved", ok and got.get("rotation") == "power" and got.get("tempo") == "slow", got))
        tracks = {t["path"]: t for t in call("GET", "/library")[1]["tracks"]}
        results.append(check("the library shows them", tracks[rested].get("rotation") == "rested" and tracks[fast[0]].get("tempo") == "fast",
                             (tracks[rested].get("rotation"), tracks[fast[0]].get("tempo"))))
        setup = {
            "enabled": True, "keep_queued": 2, "song_separation_minutes": 180, "artist_separation_minutes": 0, "max_same_tempo": 1,
            "categories": [{"name": "Songs", "folders": [str(songs)], "song_separation_minutes": 0}],
            "clocks": [{"name": "Day", "slots": ["Songs"]}], "default_clock": "Day",
            "timing": {"to_events": False},
        }
        code, answer = call("POST", "/music", setup)
        results.append(check("the music setup with a category's own separation and the tempo rule is saved",
                             code == 200 and answer.get("max_same_tempo") == 1 and answer["categories"][0].get("song_separation_minutes") == 0, answer))
        call("POST", "/play")
        time.sleep(PLAY_SECONDS)
        call("POST", "/stop")
        plays = [p["file"] for p in sorted(call("GET", "/played?limit=200")[1], key=lambda p: p["start_time"])]
        names = [Path(f).stem for f in plays]
        counts = Counter(names)
        results.append(check(f"music played ({len(plays)} songs)", len(plays) >= 25, names))
        results.append(check("the rested song is never picked", rested not in plays, counts))
        others = [counts[Path(f).stem] for f in slow[1:]]
        results.append(check("the power song comes round more often than the other slow songs", counts[Path(power).stem] > max(others), counts))
        tempos = ["slow" if f in slow else "fast" for f in plays]
        twice = sum(1 for a, b in zip(tempos, tempos[1:]) if a == b)
        results.append(check("slow and fast take turns (never two of a tempo in a row)", twice == 0, "".join(t[0] for t in tempos)))

        # smooth tempo changes: slow (s2, s3), medium (s4, s6), fast (s5, s7); no slow straight to fast or back
        slow2, medium, fast2 = [files[2], files[3]], [files[4], files[6]], [files[5], files[7]]
        ok = all(call("POST", "/songs", body)[0] == 200 for body in (
            {"files": [power], "rotation": "rested"}, {"files": slow2, "tempo": "slow"}, {"files": medium, "tempo": "medium"},
            {"files": fast2, "tempo": "fast"}))
        code, answer = call("POST", "/music", {**setup, "max_same_tempo": 0, "song_separation_minutes": 0, "smooth_tempo": True})
        results.append(check("the smooth tempo rule is saved", ok and code == 200 and answer.get("smooth_tempo") is True, answer.get("smooth_tempo")))
        before = len(call("GET", "/played?limit=500")[1])
        call("POST", "/queue/clear", {})
        call("POST", "/play")
        time.sleep(PLAY_SECONDS)
        call("POST", "/stop")
        later = sorted(call("GET", "/played?limit=500")[1], key=lambda p: p["start_time"])[before:]
        letter = {**{f: "s" for f in slow2}, **{f: "m" for f in medium}, **{f: "f" for f in fast2}}
        run = "".join(letter.get(p["file"], "?") for p in later)
        jumps = sum(1 for a, b in zip(run, run[1:]) if {a, b} == {"s", "f"})
        results.append(check("smooth: never slow straight to fast or back (a medium between)", len(run) >= 20 and jumps == 0 and "m" in run, run))

        # moods: s0-s2 Love, s3 and s4 party, the rest none (no tempo, all in rotation)
        love, party = files[0:3], files[3:5]
        code, answer = call("POST", "/songs", {"files": love, "mood": "x" * 31})
        results.append(check("a mood that is too long is refused", code == 400 and "30" in answer.get("error", ""), answer))
        ok = all(call("POST", "/songs", body)[0] == 200 for body in (
            {"files": files, "rotation": "normal", "tempo": None, "mood": ""}, {"files": love, "mood": " Love "}, {"files": party, "mood": "party"}))
        got = call("GET", "/songs?file=" + urllib.request.quote(love[0]))[1]
        tracks = {t["path"]: t for t in call("GET", "/library")[1]["tracks"]}
        results.append(check("moods are saved (trimmed) and shown in the library", ok and got.get("mood") == "Love" and tracks[party[0]].get("mood") == "party"
                             and tracks[files[6]].get("mood") is None, (got, tracks[party[0]].get("mood"))))
        night = {**setup, "max_same_tempo": 0, "song_separation_minutes": 0, "smooth_tempo": False,
                 "clocks": [{"name": "Day", "slots": ["Songs"], "moods": ["love"]}, {"name": "Sunday", "slots": ["Songs"], "moods": ["Worship"]}]}
        code, answer = call("POST", "/music", night)
        moods = call("GET", "/moods")[1].get("moods")
        results.append(check("a clock's moods are saved; /api/moods lists the songs' and the clocks'", code == 200 and answer["clocks"][0].get("moods") == ["love"]
                             and moods == ["Love", "party", "Worship"], (answer.get("error"), moods)))

        def play(seconds):
            before = len(call("GET", "/played?limit=500")[1])
            call("POST", "/queue/clear", {})
            call("POST", "/play")
            time.sleep(seconds)
            call("POST", "/stop")
            return [p["file"] for p in sorted(call("GET", "/played?limit=500")[1], key=lambda p: p["start_time"])[before:]]
        mood_of = {**{f: "L" for f in love}, **{f: "P" for f in party}}
        run = "".join(mood_of.get(f, "-") for f in play(25))
        results.append(check("the clock's mood (love) is preferred: only love songs", len(run) >= 12 and set(run) == {"L"}, run))
        code, answer = call("POST", "/music", {**night, "clocks": [{"name": "Day", "slots": ["Songs"]}], "max_same_mood": 1})
        run = "".join(mood_of.get(f, "-") for f in play(25))
        twice = sum(1 for a, b in zip(run, run[1:]) if a == b and a != "-")
        results.append(check("at most 1 of a mood in a row: never two love or two party songs together", code == 200 and len(run) >= 12 and twice == 0
                             and "L" in run and "P" in run, run))
        code, answer = call("POST", "/music", {**night, "max_same_mood": 11})
        results.append(check("max_same_mood over 10 is refused", code == 400, answer))
        status = call("GET", "/status")[1]
        results.append(check("no underruns", status.get("underruns") == 0, status.get("underruns")))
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
