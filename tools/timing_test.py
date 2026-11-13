"""Timing the music to RadiQ's events (--device null, port 9379, a temp data folder): with music
scheduling on, the songs before a hard event are picked so the music reaches it on time (fillers for
the last seconds), and a soft event plays on time instead of waiting for a song to end.

    python tools/timing_test.py [--log]
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone, when  # noqa: E402

PORT = 9379
API = f"http://127.0.0.1:{PORT}/api"
SONGS = [7.0, 8.5, 10.0, 11.5, 13.0]
FILLERS = [1.0, 1.5, 2.0]
MAX_OVERRUN = 1.0


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def run_up_to(event_name, at, hard, ad, lengths, results):
    """Sets an event at `at`, waits until it has played, and checks the music before it."""
    code, event = call("POST", "/events", {"name": event_name, "time": at.strftime("%H:%M:%S"), "files": [str(ad)], "hard": hard})
    if code != 200:
        results.append(check(f"{event_name}: saved", False, event))
        return
    time.sleep(max(0.0, (at - datetime.now()).total_seconds()) + 4.0)
    plays = sorted(call("GET", "/played?limit=40")[1], key=lambda p: p["start_time"])
    ev = next((p for p in plays if p.get("event_name") == event_name), None)
    before = [p for p in plays if ev and when(p["start_time"]) < when(ev["start_time"]) and not p.get("event_name")]
    if not (ev and before):
        results.append(check(f"{event_name}: played after the music", False, [p["title"] for p in plays]))
        return
    last = before[-1]
    ends = when(last["start_time"]) + timedelta(seconds=lengths[Path(last["file"]).name])
    off = (ends - at).total_seconds()
    started = (when(ev["start_time"]) - at).total_seconds()
    tail = [(p["title"], p.get("category")) for p in before[-4:]]
    kind = "hard" if hard else "soft"
    results.append(check(f"{event_name} ({kind}): the music before it ends on time (within -0.6/+{MAX_OVERRUN:.0f} s of it)",
                         -0.6 <= off <= MAX_OVERRUN + 0.05, f"ends {off:+.2f} s; the last items: {tail}"))
    if hard:
        results.append(check(f"{event_name}: starts on the second", abs(started) < 0.005, f"{started * 1000:+.1f} ms"))
    else:
        results.append(check(f"{event_name}: starts within a second of its time (not after a whole song)", -1.0 <= started <= MAX_OVERRUN + 0.6,
                             f"{started:+.2f} s"))


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_timing_"))
    songs, fillers, media = work / "music" / "Songs", work / "music" / "Fillers", work / "media"
    for folder in (songs, fillers, media):
        folder.mkdir(parents=True)
    lengths = {}
    for n, seconds in enumerate(SONGS):
        for copy in "ab":
            name = f"song{n}{copy}.wav"
            tone(songs / name, seconds, rate=48000, freq=300 + 40 * n)
            lengths[name] = seconds
    for n, seconds in enumerate(FILLERS):
        name = f"id{n}.wav"
        tone(fillers / name, seconds, rate=48000, freq=900 + 50 * n)
        lengths[name] = seconds
    tone(media / "ad.wav", 2.0, rate=48000, freq=1200)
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
                if not library.get("scanning") and library.get("count") == len(lengths):
                    break
            except Exception:
                pass
            time.sleep(0.1)
        setup = {
            "enabled": True, "keep_queued": 2, "song_separation_minutes": 0, "artist_separation_minutes": 0,
            "categories": [{"name": "Songs", "folders": [str(songs)]}, {"name": "Fillers", "folders": [str(fillers)]}],
            "clocks": [{"name": "Day", "slots": ["Songs"]}], "default_clock": "Day",
            "timing": {"to_events": True, "filler": "Nowhere", "max_overrun_seconds": MAX_OVERRUN},
        }
        code, answer = call("POST", "/music", setup)
        results.append(check("a filler category that doesn't exist is refused", code == 400 and "Nowhere" in answer.get("error", ""), answer))
        setup["timing"]["filler"] = "Fillers"
        code, answer = call("POST", "/music", setup)
        results.append(check("the timing is saved", code == 200 and answer.get("timing", {}).get("filler") == "Fillers", answer.get("timing")))
        call("POST", "/play")
        time.sleep(1.0)
        at = (datetime.now() + timedelta(seconds=50)).replace(microsecond=0)
        run_up_to("News", at, True, media / "ad.wav", lengths, results)
        at = (datetime.now() + timedelta(seconds=45)).replace(microsecond=0)
        run_up_to("Mention", at, False, media / "ad.wav", lengths, results)
        status = call("GET", "/status")[1]
        results.append(check("the music goes on after the events", status.get("state") == "playing" and bool((status.get("now_playing") or {}).get("title")),
                             (status.get("now_playing") or {}).get("title")))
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
