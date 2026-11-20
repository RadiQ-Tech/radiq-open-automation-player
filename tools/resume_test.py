"""A song cut by a break carries on after it (--device null, port 9339, a temp data folder; config
`resume_after_break`, Options › Events): off by default (the next song after the break); on, the song cut comes
back right after the ads, from 2 s before where it was cut (the play log's `resumed`, the status' `now_playing`),
then the queue goes on; not when less than 30 s of it was left.

    python tools/resume_test.py [engine exe]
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

PORT = 9339
API = f"http://127.0.0.1:{PORT}/api"
AD = 3.0
FADE = 0.5   # HARD_FADE_SECONDS: the song fades out over this, ending as the break starts


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def round_break(songs, after, name, media):
    """Plays `songs` (paths) with a hard break about `after` s into the first; returns the break's time and the plays
    from the first song on, in order."""
    call("POST", "/stop")
    call("POST", "/queue/clear")
    time.sleep(0.5)
    since = datetime.now()
    call("POST", "/queue", {"files": [str(s) for s in songs]})
    call("POST", "/play")
    time.sleep(0.3)
    at = (datetime.now() + timedelta(seconds=after)).replace(microsecond=0) + timedelta(seconds=1)
    call("POST", "/events", {"name": name, "time": at.strftime("%H:%M:%S"), "files": [str(media / "ad.wav")], "hard": True})
    time.sleep(max(0.0, (at - datetime.now()).total_seconds()) + 1.0)
    during = call("GET", "/status")[1].get("next") or {}   # while the ad plays: what comes next (lined up)
    time.sleep(AD + 1.5)
    plays = sorted(call("GET", "/played?limit=30")[1], key=lambda p: p["start_time"])
    return at, [p for p in plays if when(p["start_time"]) >= since], during


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_resume_"))
    media, data = work / "media", work / "data"
    media.mkdir()
    data.mkdir()
    for name, seconds, freq in [("long.wav", 90, 440.0), ("next.wav", 20, 550.0), ("short.wav", 40, 660.0), ("after.wav", 20, 330.0)]:
        tone(media / name, seconds, freq=freq)
    tone(media / "ad.wav", AD, freq=880.0)
    (data / "config.json").write_text(json.dumps({"crossfade_seconds": 0, "trim_silence": False, "normalize_loudness": False,
                                                  "auto_mix": False, "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(100):
            try:
                call("GET", "/status")
                break
            except OSError:
                time.sleep(0.1)
        results.append(check("off by default (GET /api/settings)", call("GET", "/settings")[1].get("resume_after_break") is False))

        # off: the next song after the break
        at, plays, _ = round_break([media / "long.wav", media / "next.wav"], 8, "Break off", media)
        names = [Path(p["file"]).name for p in plays]
        results.append(check("off: the next song after the break, the cut one not again", names[:3] == ["long.wav", "ad.wav", "next.wav"]
                             and not any(p.get("resumed") for p in plays), names))

        # on: the song cut carries on after the ads, then the queue
        code, settings = call("POST", "/settings", {"resume_after_break": True})
        results.append(check("turned on (POST /api/settings)", code == 200 and settings.get("resume_after_break") is True, settings))
        at, plays, during = round_break([media / "long.wav", media / "next.wav"], 10, "Break on", media)
        names = [Path(p["file"]).name for p in plays]
        if names[:3] == ["long.wav", "ad.wav", "long.wav"]:
            first, ad, again = plays[0], plays[1], plays[2]
            cut = (at - when(first["start_time"])).total_seconds() - FADE
            expected = cut - 2.0
            gap = (when(again["start_time"]) - when(ad["start_time"])).total_seconds() - AD
            results.append(check("on: the song cut comes back right after the ads, from 2 s before where it was cut",
                                 abs((again.get("resumed") or 0) - expected) < 0.1 and abs(gap) < 0.05 and not first.get("resumed"),
                                 f"resumed {again.get('resumed')} s (cut at {cut:.2f} s), {gap * 1000:+.0f} ms after the ad"))
            now = call("GET", "/status")[1].get("now_playing") or {}
            results.append(check("...on air carrying on: the status says from where, the rest of the song's length",
                                 Path(now.get("file") or "").name == "long.wav" and abs((now.get("resumed") or 0) - expected) < 0.1
                                 and abs(now.get("duration", 0) - (90 - (again.get("resumed") or 0))) < 0.3,
                                 {k: now.get(k) for k in ("title", "resumed", "position", "duration")}))
            results.append(check("...during the ads it is next (the status' next), from where (resume)",
                                 Path(during.get("file") or "").name == "long.wav" and abs((during.get("resume") or 0) - expected) < 0.1,
                                 during))
            queued = [Path(q["file"]).name for q in call("GET", "/queue")[1]]
            results.append(check("...then the queue goes on (the next song after it)", queued[:1] == ["next.wav"], queued))
        else:
            results.append(check("on: the song cut comes back right after the ads", False, names))

        # on, but less than 30 s left: the next song
        at, plays, _ = round_break([media / "short.wav", media / "after.wav"], 15, "Break late", media)
        names = [Path(p["file"]).name for p in plays]
        log = (data / "engine.log").read_text(encoding="utf-8", errors="replace") if (data / "engine.log").exists() else ""
        results.append(check("on, less than 30 s of it left: the next song after the break", names[:3] == ["short.wav", "ad.wav", "after.wav"]
                             and "the next song after it" in log, names))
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
