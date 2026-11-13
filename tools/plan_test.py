"""Voice tracking ahead against the engine (--device null, port 9372, a temp data folder): an hour's
plan made from the clock, refused hours, made again, a voice track put in and its times, then the
hour's music queued from the plan (what was planned to be over already passed), and deleted.

A long file in the queue makes the next song's expected start fall in the next hour, so the plan is
taken into the queue without waiting for the hour.

    python tools/plan_test.py [--log]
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
import wave
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9372
API = f"http://127.0.0.1:{PORT}/api"
SONG = 30.0


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def silent(path, seconds, rate=8000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(2 * int(seconds * rate)))


def at(text):
    return datetime.fromisoformat(text)


def main():
    # not too near the top of the hour: the plan is for the next one and must be made before it
    now = datetime.now()
    hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if (hour - now).total_seconds() < 120:
        print(f"waiting for {hour:%H:%M} to pass...")
        time.sleep((hour - now).total_seconds() + 2)
        hour += timedelta(hours=1)
    hour_text = hour.strftime("%Y-%m-%dT%H:%M")

    work = Path(tempfile.mkdtemp(prefix="radiq_plan_"))
    pop, long_folder = work / "music" / "Pop", work / "music" / "Long"
    pop.mkdir(parents=True)
    long_folder.mkdir()
    for i in range(6):
        tone(pop / f"song{i}.wav", SONG, rate=8000, channels=1, freq=300 + 100 * i)
    tone(work / "link.wav", 5.0, rate=8000, channels=1, freq=1000)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"music_folders": [str(work / "music")], "crossfade_seconds": 0, "trim_silence": False,
                                                  "normalize_loudness": False, "resume_on_start": False, "auto_mix": False,
                                                  "silence_alert": {"enabled": False}}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(100):
            try:
                if call("GET", "/library")[1].get("count") == 6:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        setup = {"enabled": True, "keep_queued": 2, "song_separation_minutes": 2,
                 "categories": [{"name": "Pop", "folders": [str(pop)]}],
                 "clocks": [{"name": "Day", "slots": ["Pop"]}], "default_clock": "Day"}
        code, answer = call("POST", "/music", setup)
        results.append(check("music scheduling set up", code == 200, answer.get("error")))

        code, answer = call("POST", "/plan", {"hour": hour.strftime("%Y-%m-%dT%H:30"), "make": True})
        results.append(check("an hour not at :00 is refused", code == 400, answer.get("error")))
        code, answer = call("POST", "/plan", {"hour": (hour - timedelta(hours=1)).strftime("%Y-%m-%dT%H:00"), "make": True})
        results.append(check("an hour that has begun is refused", code == 400, answer.get("error")))

        code, plan = call("POST", "/plan", {"hour": hour_text, "make": True})
        items = plan.get("items", [])
        starts = [at(i["starts_at"]) for i in items]
        steps = {round((b - a).total_seconds(), 3) for a, b in zip(starts, starts[1:])}
        results.append(check("the plan is made from the clock: 30 s songs from the top of the hour to its end",
                             code == 200 and len(items) == 120 and starts[0] == hour and steps == {SONG}
                             and all(i["category"] == "Pop" for i in items), f"{len(items)} items, steps {steps}, {plan.get('ends_at')}"))
        files = [i["file"] for i in items]
        near = min((j - i for i in range(len(files)) for j in range(i + 1, min(i + 6, len(files))) if files[i] == files[j]), default=None)
        results.append(check("the song rule kept in the plan (a song not again within 2 minutes: 4 songs)", near is None or near >= 4, near))
        code, answer = call("POST", "/plan", {"hour": hour_text, "make": True})
        results.append(check("making it again without \"replace\" is refused", code == 409, answer.get("error")))
        code, plan = call("POST", "/plan", {"hour": hour_text, "make": True, "replace": True})
        results.append(check("...and made again with it", code == 200 and len(plan.get("items", [])) == 120))
        listed = call("GET", "/plans")[1]
        results.append(check("the plans are listed", [p["hour"] for p in listed] == [hour_text] and listed[0]["items"] == 120, listed))

        # a link put in after the third song (index 2): it starts 2 s before that song ends
        items = [{k: i[k] for k in ("file", "title", "category", "voice") if i.get(k) is not None} for i in plan["items"]]
        link = {"file": str(work / "link.wav"), "voice": {"overlap_before": 31, "overlap_after": 0}}
        code, answer = call("POST", "/plan", {"hour": hour_text, "items": items[:3] + [link] + items[3:]})
        results.append(check("a voice track with a 31 s overlap is refused", code == 400, answer.get("error")))
        link["voice"]["overlap_before"] = 2.0
        code, saved = call("POST", "/plan", {"hour": hour_text, "items": items[:3] + [link] + items[3:]})
        got = saved.get("items", [])
        ok = code == 200 and len(got) == 121 and got[3].get("voice") == {"overlap_before": 2.0, "overlap_after": 0.0} and got[3]["category"] == "Voice track" and got[3]["title"]
        times = [round((at(got[k]["starts_at"]) - hour).total_seconds(), 3) for k in (2, 3, 4)] if ok else None
        results.append(check("the voice track is saved: starts 2 s before the song ends, the next song as it ends", ok and times == [60.0, 88.0, 93.0], times))
        stored = json.loads((data / "plans.json").read_text(encoding="utf-8"))
        results.append(check("plans.json kept", len(next(iter(stored.values()), {}).get("items", [])) == 121))

        # another song in place of one (item 5): the same category, not its neighbours
        code, answer = call("POST", "/plan", {"hour": hour_text, "repick": 3})
        results.append(check("a voice track can't be picked again", code == 400, answer.get("error")))
        code, again = call("POST", "/plan", {"hour": hour_text, "repick": 5})
        new = again.get("items", [{}] * 121)
        results.append(check("another song is picked in place of one (same category, not its neighbours)",
                             code == 200 and new[5]["file"] != got[5]["file"] and new[5]["category"] == "Pop"
                             and new[5]["file"] not in (new[4]["file"], new[6]["file"]) and [i["file"] for i in new[:5]] == [i["file"] for i in got[:5]],
                             (Path(got[5]["file"]).name, Path(new[5]["file"]).name)))
        got = new

        # the next two hours at once; each follows on from the one before (no song again across the hour)
        nxt = hour + timedelta(hours=1)
        code, answer = call("POST", "/plan", {"hour": nxt.strftime("%Y-%m-%dT%H:%M"), "make": True, "hours": 2})
        made = answer.get("hours", [])
        results.append(check("two hours planned at once", code == 200 and [h["made"] for h in made] == [True, True], made))
        code, answer = call("POST", "/plan", {"hour": nxt.strftime("%Y-%m-%dT%H:%M"), "make": True, "hours": 2})
        results.append(check("...again without \"replace\": both passed, kept", code == 200 and [h["made"] for h in answer.get("hours", [])] == [False, False], answer))
        first = call("GET", f"/plan?hour={urllib.parse.quote(nxt.strftime('%Y-%m-%dT%H:%M'))}")[1]["items"][0]["file"]
        last = [i["file"] for i in got[-3:]]
        results.append(check("the next hour's first song isn't one of this hour's last three", first not in last, (Path(first).name, [Path(f).name for f in last])))
        results.append(check("three hours are listed", len(call("GET", "/plans")[1]) == 3))
        for k in (1, 2):
            call("DELETE", f"/plan?hour={urllib.parse.quote((hour + timedelta(hours=k)).strftime('%Y-%m-%dT%H:%M'))}")

        # a long file runs into the hour, ending 62 s past it: items 0 and 1 are over by then
        long_seconds = (hour - datetime.now()).total_seconds() + 62.0
        silent(long_folder / "long.wav", long_seconds)
        call("POST", "/queue", {"files": [str(long_folder / "long.wav")]})
        call("POST", "/play")
        time.sleep(1.5)
        queue = call("GET", "/queue")[1]
        shown = [(q["title"], q.get("category"), bool(q.get("voice"))) for q in queue]
        results.append(check("the hour's music comes from the plan: the third song, then the voice track",
                             len(queue) == 2 and queue[0]["file"] == got[2]["file"] and queue[1].get("voice") and not queue[0].get("auto"), shown))
        log = (data / "engine.log").read_text(encoding="utf-8")
        results.append(check("what was planned to be over already passed (2 items)", "2 item(s) passed" in log))
        code, plan = call("GET", f"/plan?hour={urllib.parse.quote(hour_text)}")
        results.append(check("the plan shows it is on air", code == 200 and plan.get("on_air") and plan.get("taken") == 4, plan.get("taken")))
        code, answer = call("POST", "/plan", {"hour": hour_text, "items": items})
        results.append(check("a plan on air can't be changed", code == 409, answer.get("error")))
        code, answer = call("DELETE", f"/plan?hour={urllib.parse.quote(hour_text)}")
        code2, _ = call("GET", f"/plan?hour={urllib.parse.quote(hour_text)}")
        results.append(check("deleted", code == 200 and code2 == 404))
        code, answer = call("GET", "/plan")
        results.append(check("no hour= is a 400", code == 400, answer.get("error")))
        status = call("GET", "/status")[1]
        results.append(check("no underruns", status.get("underruns") == 0, status.get("underruns")))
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
