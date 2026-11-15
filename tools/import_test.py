"""Cue points from other players, against the engine (--device null, port 9359, a temp data folder):
mAirList's .mmd file beside a song (read by itself, again when it changes; points set here come first;
cleared here, it isn't used), and RadioBOSS's database imported (read from a copy with its write-ahead
log, files not found, points that don't fit, points set here kept unless replaced).

    python tools/import_test.py [--log]
"""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "window"))
import cue_import  # noqa: E402
import cue_test  # noqa: E402
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9359
cue_test.API = f"http://127.0.0.1:{PORT}/api"
call, gap, shown, cues = cue_test.call, cue_test.gap, cue_test.shown, cue_test.cues


def mmd(path, markers):
    lines = "".join(f'<Marker Type="{kind}" Position="{position:.3f}"/>' for kind, position in markers)
    text = f'<?xml version="1.0" encoding="UTF-8"?>\n<PlaylistItem Class="File"><Markers>{lines}</Markers></PlaylistItem>'
    Path(str(path) + ".mmd").write_text(text, encoding="utf-8")


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_import_"))
    media = work / "media"
    media.mkdir()
    for name, seconds, freq in (("a", 12.0, 440), ("b", 2.0, 660), ("c", 10.0, 550), ("d", 10.0, 330), ("e", 10.0, 500)):
        tone(media / f"{name}.wav", seconds, rate=48000, freq=freq)
    a, b, c, d, e = (media / f"{n}.wav" for n in "abcde")
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"crossfade_seconds": 0, "trim_silence": False, "normalize_loudness": False,
                                                  "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    held = None
    try:
        for _ in range(100):
            try:
                call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)

        # 1. mAirList: the .mmd beside the song
        mmd(a, [("CueIn", 1.0), ("Ramp1", 3.0), ("StartNext", 6.0)])
        info = cues(a)
        results.append(check("mAirList's .mmd is read: cue in 1 s, mix (StartNext) 6 s",
                             info.get("source") == "mairlist" and info.get("cue_in") == 1.0 and info.get("mix") == 6.0, info))
        g = gap(a, b, 6.0)
        results.append(check("...and played: the next starts 5.000 s after", g is not None and abs(g - 5.0) < 0.002, shown(g)))
        time.sleep(1.1)  # a new time on the .mmd
        mmd(a, [("FadeOut", 8.0)])
        g = gap(a, b, 9.0)
        results.append(check("changed in mAirList (no StartNext: its FadeOut, 8 s): read again", g is not None and abs(g - 8.0) < 0.002, shown(g)))
        call("POST", "/cues", {"file": str(a), "mix": 3.0})
        info = cues(a)
        g = gap(a, b, 4.0)
        results.append(check("points set here come first (mix 3 s)", info.get("source") == "own" and g is not None and abs(g - 3.0) < 0.002, shown(g)))
        call("POST", "/cues", {"file": str(a)})
        info = cues(a)
        results.append(check("cleared here: mAirList's aren't used either", info.get("source") is None and info.get("mix") is None
                             and info.get("plays_with_mix") is None, info))

        # 2. RadioBOSS: its database, in WAL mode with the rows still in the log (RadioBOSS running)
        call("POST", "/cues", {"file": str(e), "mix": 2.0})
        database = work / "djsoft" / "tracks.db"
        database.parent.mkdir()
        held = sqlite3.connect(str(database))
        held.execute("PRAGMA journal_mode=WAL")
        held.execute("PRAGMA wal_autocheckpoint=0")
        held.execute("CREATE TABLE tracks2 (track_id INTEGER PRIMARY KEY, fn TEXT UNIQUE NOT NULL, intro INT, outro INT, cuein INT, "
                     "cueout INT, fadein INT, fadeout INT, mixpoint INT, level DOUBLE)")
        rows = [(str(c).lower(), 500, -1, -1, 4500),          # cue in 0.5, mix 4.5
                (str(d).lower(), -1, -1, 3000, -1),           # no mix point: its fade-out at 3 s
                (str(e).lower(), -1, -1, -1, 6000),           # points set here: kept
                (str(media / "gone.wav").lower(), 1000, -1, -1, 5000),
                (str(b).lower(), -1, 99000, -1, -1),          # cue out past the end
                (str(media / "plain.wav").lower(), -1, -1, -1, -1)]
        held.executemany("INSERT INTO tracks2 (fn, cuein, cueout, fadeout, mixpoint) VALUES (?, ?, ?, ?, ?)", rows)
        held.commit()
        wal = Path(str(database) + "-wal")
        found = cue_import.read_radioboss(database)
        results.append(check("RadioBOSS's database read from a copy, rows still in its log (5 with points)",
                             wal.is_file() and wal.stat().st_size > 0 and len(found) == 5, f"{len(found)} found"))
        by_file = {Path(f["file"]).name: f for f in found}
        results.append(check("milliseconds to seconds, -1 none, the fade-out as the mix when there's no mix point",
                             by_file.get("c.wav", {}).get("cue_in") == 0.5 and by_file["c.wav"].get("mix") == 4.5
                             and by_file.get("d.wav", {}).get("mix") == 3.0 and by_file["d.wav"].get("cue_in") is None, by_file.get("d.wav")))
        code, answer = call("POST", "/cues/import", {"cues": found, "from": "RadioBOSS"})
        results.append(check("imported 2, kept 1 (set here), 1 not found, 1 refused (past the end)",
                             code == 200 and (answer.get("imported"), answer.get("kept"), answer.get("missing"), answer.get("refused")) == (2, 1, 1, 1),
                             answer))
        g = gap(c, b, 5.0)
        results.append(check("RadioBOSS's points played: cue in 0.5 s, mix 4.5 s: the next 4.000 s after", g is not None and abs(g - 4.0) < 0.002, shown(g)))
        g = gap(d, b, 4.0)
        results.append(check("its fade-out at 3 s: the next 3.000 s after", g is not None and abs(g - 3.0) < 0.002, shown(g)))
        results.append(check("the song with points set here kept them (mix 2 s)", cues(e).get("mix") == 2.0, cues(e).get("mix")))
        code, answer = call("POST", "/cues/import", {"cues": found, "replace": True, "from": "RadioBOSS"})
        results.append(check("with Replace, it takes RadioBOSS's (mix 6 s)", answer.get("imported") == 3 and cues(e).get("mix") == 6.0, answer))
        # 3. RadioBOSS's database copied from another PC: its paths are that PC's; a song is found by its file
        # name in the music folders here when one song there has it (not when two do)
        library = work / "library"
        (library / "old" / "a").mkdir(parents=True)
        (library / "old" / "b").mkdir(parents=True)
        tone(library / "Moved Song.wav", 10.0, rate=48000)
        tone(library / "old" / "a" / "twice.wav", 10.0, rate=48000)
        tone(library / "old" / "b" / "twice.wav", 10.0, rate=48000)
        call("POST", "/library/folders", {"folders": [str(library)]})
        for _ in range(100):
            info = call("GET", "/library")[1]
            if not info.get("scanning") and info.get("count") == 3:
                break
            time.sleep(0.1)
        other_pc = [{"file": "E:\\Old PC\\Music\\moved song.wav", "mix": 7.0},   # another letter, folder and case
                    {"file": "E:\\Old PC\\Music\\twice.wav", "mix": 7.0},
                    {"file": "E:\\Old PC\\Music\\never here.wav", "mix": 7.0}]
        code, answer = call("POST", "/cues/import", {"cues": other_pc, "from": "RadioBOSS"})
        results.append(check("from another PC: a song found by its name in the music folders (1), not one whose name is "
                             "in two folders, nor one that isn't there (2 not found)",
                             code == 200 and (answer.get("imported"), answer.get("by_name"), answer.get("missing")) == (1, 1, 2)
                             and cues(library / "Moved Song.wav").get("mix") == 7.0, (answer, cues(library / "Moved Song.wav").get("mix"))))
        code, answer = call("POST", "/cues/import", {"cues": "x"})
        results.append(check("a wrong request is refused", code == 400, answer.get("error")))
    finally:
        if held:
            held.close()
        engine.kill()
        engine.wait()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
