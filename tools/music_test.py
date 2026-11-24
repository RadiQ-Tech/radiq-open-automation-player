"""Music scheduling against the engine (--device null, port 9394, a temp data folder): the queue fills
itself from the hour clock, categories in order, an empty category passed, songs and artists kept
apart, no gaps, an event cutting in, and nothing more once it is turned off; started and stopped by the
clocks (start_stop).

    python tools/music_test.py [--log]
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
from e2e_test import EXE, check, tagged_mp3, tone  # noqa: E402

PORT = 9394
API = f"http://127.0.0.1:{PORT}/api"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_music_"))
    music = work / "music"
    bongo, jingles = music / "Bongo", music / "Jingles"
    bongo.mkdir(parents=True)
    jingles.mkdir()
    # the tagged MP3s are silent, so trimming is off for this test
    for name, title, artist in (("a1", "Moyo", "Ally"), ("a2", "Nakupenda", "ally "), ("b", "Kamwambie", "Diamond"), ("c", "Sawa", "Zuchu")):
        tagged_mp3(bongo / f"{name}.mp3", title, artist)
    tone(jingles / "id1.wav", 0.5, rate=48000, freq=700)
    tone(jingles / "id2.wav", 0.5, rate=48000, freq=800)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"music_folders": [str(music)], "crossfade_seconds": 0, "trim_silence": False,
                                                  "normalize_loudness": False, "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(50):
            try:
                if not call("GET", "/library")[1].get("scanning") and call("GET", "/library")[1].get("count") == 6:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        setup = {
            "enabled": True,
            "categories": [{"name": "Bongo", "folders": [str(bongo)]}, {"name": "Jingles", "folders": [str(jingles)]},
                           {"name": "Taarab", "folders": [str(music / "Taarab")]}],
            "clocks": [{"name": "Day", "slots": ["Jingles", "Bongo", "Bongo", "Taarab"]}],
            "default_clock": "Day",
        }
        code, answer = call("POST", "/music", {**setup, "clocks": [{"name": "Day", "slots": ["Jingles", "Gospel"]}]})
        results.append(check("a clock with an unknown category is refused", code == 400 and "Gospel" in answer.get("error", ""), answer))
        code, answer = call("POST", "/music", setup)
        counts = {c["name"]: c["tracks"] for c in answer.get("categories", [])}
        results.append(check("the setup is saved, with the songs in each category", code == 200 and counts == {"Bongo": 4, "Jingles": 2, "Taarab": 0}
                             and answer.get("clock_now") == "Day", counts))

        call("POST", "/play")
        time.sleep(1.0)
        queue = call("GET", "/queue")[1]
        results.append(check("playing with an empty queue fills it (2 waiting)", len(queue) == 2 and all(q.get("category") for q in queue),
                             [(q["title"], q.get("category")) for q in queue]))
        status = call("GET", "/status")[1]
        results.append(check("the status shows the music clock", status.get("music") == {"enabled": True, "clock": "Day"}, status.get("music")))
        time.sleep(11.0)
        played = list(reversed(call("GET", "/played?limit=100")[1]))
        cats = [p.get("category") for p in played]
        results.append(check("categories follow the clock (Jingles, Bongo, Bongo; empty Taarab passed)",
                             len(cats) >= 9 and cats[:9] == ["Jingles", "Bongo", "Bongo"] * 3, cats))
        bongo_plays = [p["title"] for p in played if p.get("category") == "Bongo"]
        results.append(check("no Bongo song again before all 4 have played", len(set(bongo_plays[:4])) == 4, bongo_plays[:6]))
        artists = [t.split(" - ")[0].strip().lower() for t in bongo_plays[:3]]
        results.append(check("the same artist not twice in a row while others can play", artists[0] != artists[1] and artists[1] != artists[2], artists))
        jingle_plays = [p["title"] for p in played if p.get("category") == "Jingles"]
        results.append(check("jingles take turns", all(a != b for a, b in zip(jingle_plays, jingle_plays[1:])), jingle_plays))
        library = {t["path"]: t["seconds"] for t in call("GET", "/library")[1]["tracks"]}
        gaps = []
        for a, b in zip(played, played[1:]):
            gaps.append((datetime.fromisoformat(b["start_time"]) - datetime.fromisoformat(a["start_time"])).total_seconds() - library.get(a["file"], 0))
        worst = max((abs(g) for g in gaps), default=99)
        results.append(check("no dead air between them (each starts as the last ends)", worst < 0.03, f"worst {worst * 1000:.1f} ms"))

        # a RadiQ ad break (hard event) cuts in; the music goes on after it
        tone(work / "ad.wav", 1.5, rate=48000, freq=900)
        at = datetime.now().replace(microsecond=0) + timedelta(seconds=5)
        call("POST", "/events", {"name": "Ad break", "time": at.strftime("%H:%M:%S"), "files": [str(work / "ad.wav")], "hard": True})
        time.sleep((at - datetime.now()).total_seconds() + 4.0)
        recent = list(reversed(call("GET", "/played?limit=20")[1]))
        ad = next((i for i, p in enumerate(recent) if p.get("event_name") == "Ad break"), None)
        on_time = ad is not None and abs((datetime.fromisoformat(recent[ad]["start_time"]) - at).total_seconds()) < 0.002
        after = recent[ad + 1:] if ad is not None else []
        results.append(check("an event cuts in on time and the music goes on after it", on_time and len(after) >= 2 and all(p.get("category") for p in after),
                             [(p["title"], p.get("category") or p.get("event_name")) for p in recent[-6:]]))

        # Repeat playlist on: the scheduler's picks aren't put back in the queue (copies kept it full, so the
        # scheduler never picked again and a station heard the same two songs all evening)
        call("POST", "/repeat", {"value": "playlist"})
        before = len(call("GET", "/played?limit=100")[1])
        time.sleep(6.0)
        queue = call("GET", "/queue")[1]
        newer = list(reversed(call("GET", "/played?limit=100")[1]))[before:]
        bongo_new = [p["title"] for p in newer if p.get("category") == "Bongo"]
        call("POST", "/repeat", {"value": "off"})
        results.append(check("Repeat playlist: the clocks' songs aren't repeated, the scheduler still picks (2 waiting, all its own)",
                             len(queue) == 2 and all(q.get("auto") for q in queue) and len(newer) >= 4
                             and all(a != b for a, b in zip(bongo_new, bongo_new[1:])),
                             ([(q["title"], q.get("auto")) for q in queue], bongo_new)))

        call("POST", "/music/enabled", {"value": False})
        time.sleep(4.0)
        count = len(call("GET", "/played?limit=100")[1])
        time.sleep(2.0)
        after = call("GET", "/status")[1]
        results.append(check("turned off: the queue isn't filled again", len(call("GET", "/played?limit=100")[1]) == count and after.get("queue_length") == 0
                             and after.get("music", {}).get("enabled") is False, after.get("queue_length")))
        saved = json.loads((data / "music.json").read_text(encoding="utf-8"))
        results.append(check("music.json kept", saved.get("enabled") is False and len(saved.get("categories", [])) == 3))
        results.append(check("no underruns", after.get("underruns") == 0, after.get("underruns")))

        # started and stopped by the clocks (start_stop): the music starts on its own in a clock's hours
        call("POST", "/stop")
        time.sleep(0.5)
        now = datetime.now()
        hours = [now.hour, (now.hour + 1) % 24]   # this hour and the next (not over during the test)
        own = {**setup, "enabled": True, "start_stop": True, "grid": [{"hours": hours, "clock": "Day"}]}
        code, answer = call("POST", "/music", own)
        started = None
        for _ in range(40):
            time.sleep(0.1)
            if call("GET", "/status")[1].get("state") == "playing":
                started = True
                break
        log = (data / "engine.log").read_text(encoding="utf-8")
        results.append(check("start and stop by the clocks: in a clock's hours the music starts on its own",
                             code == 200 and answer.get("start_stop") is True and started and "music starts on its own" in log
                             and answer.get("clock_now") == "Day", (code, answer.get("start_stop"), started)))
        # pressing Stop in the clock's hours isn't undone
        call("POST", "/stop")
        time.sleep(2.0)
        stays = call("GET", "/status")[1].get("state")
        # outside the clocks' hours: nothing picked (not the default clock), and once what was queued has
        # played the player stops on its own
        away = [h for h in range(24) if h not in (now.hour, (now.hour + 1) % 24, (now.hour - 1) % 24)][:2]
        code, answer = call("POST", "/music", {**own, "grid": [{"hours": away, "clock": "Day"}]})
        tone(work / "by_hand.wav", 1.0, rate=48000, freq=600)
        before = len(call("GET", "/played?limit=500")[1])
        call("POST", "/queue", {"files": [str(work / "by_hand.wav")]})
        call("POST", "/play")
        time.sleep(3.0)
        status = call("GET", "/status")[1]
        new = list(reversed(call("GET", "/played?limit=500")[1]))[before:]
        log = (data / "engine.log").read_text(encoding="utf-8")
        results.append(check("...Stop in the hours stays stopped; outside them only what was queued plays, then it stops on its own "
                             "(no clock now, not the default)",
                             stays == "stopped" and [p["title"] for p in new] == ["by_hand"] and status.get("state") == "stopped"
                             and "music stops on its own" in log and answer.get("clock_now") is None,
                             (stays, [p["title"] for p in new], status.get("state"), answer.get("clock_now"))))
        # stopped by the clocks, nothing is on air: the dead-air alarm still goes off (told why); Stop ends it
        call("POST", "/silence", {"enabled": True, "seconds": 2, "threshold_db": -50, "skip": True})
        time.sleep(3.5)
        alarm = call("GET", "/silence")[1].get("state", {}).get("alarm")
        log = (data / "engine.log").read_text(encoding="utf-8")
        call("POST", "/stop")
        time.sleep(1.5)
        after_stop = call("GET", "/silence")[1].get("state", {}).get("alarm")
        # turned off (when_clocks_stop false): not watched
        call("POST", "/queue", {"files": [str(work / "by_hand.wav")]})
        call("POST", "/play")
        call("POST", "/silence", {"enabled": True, "seconds": 2, "threshold_db": -50, "skip": True, "when_clocks_stop": False})
        time.sleep(5.0)
        unwatched = call("GET", "/silence")[1].get("state", {}).get("alarm")
        results.append(check("...stopped by the clocks the dead-air alarm still goes off (\"the music stopped on its own\"); Stop "
                             "ends it; not with that option off",
                             alarm is True and "the music stopped on its own: no hour clock now" in log and after_stop is False
                             and unwatched is False, (alarm, after_stop, unwatched)))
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
