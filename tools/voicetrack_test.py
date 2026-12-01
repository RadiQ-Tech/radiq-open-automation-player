"""Voice tracking against the engine (--device null, port 9386, a temp data folder), recorded from the
built-in "test-tone" input: recording to a WAV, the list, a voice track put after the song on air,
starting over its end and the next song starting over the voice's end, to the millisecond.

    python tools/voicetrack_test.py [--log]
"""
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.error
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9386
API = f"http://127.0.0.1:{PORT}/api"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def peak_of(path):
    with wave.open(path, "rb") as w:
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
    values = struct.unpack(f"<{len(frames) // 2}h", frames)
    return max(abs(v) for v in values) / 32768, rate


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_vt_"))
    tone(work / "a.wav", 5.0, rate=48000, freq=440)
    tone(work / "b.wav", 4.0, rate=48000, freq=550)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"trim_silence": False, "normalize_loudness": False, "crossfade_seconds": 1, "resume_on_start": False,
                                                  "input": {"device": "test-tone"}}), encoding="utf-8")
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
        time.sleep(0.5)
        code, answer = call("POST", "/voicetracks/record", {"name": "Link one"})
        results.append(check("recording starts", code == 200 and answer.get("recording") is True, answer))
        code2, again = call("POST", "/voicetracks/record", {"name": "two"})
        results.append(check("...only one at a time", code2 == 409, again.get("error")))
        results.append(check("the status shows it", call("GET", "/status")[1]["mic"]["recording"] is True))
        time.sleep(2.0)
        code, track = call("POST", "/voicetracks/stop")
        seconds = track.get("seconds") or 0
        # 2 s between the test's two requests; a slow answer to either only makes it longer (2.29 s once here, 2.22 s on
        # GitHub's Mac)
        results.append(check("stopping gives the file and its length (~2 s)", code == 200 and 1.9 <= seconds <= 2.5, track))
        peak, rate = peak_of(track["file"]) if code == 200 else (0, 0)
        results.append(check("the WAV holds the input (-20 dBFS, 48 kHz)", abs(peak - 0.1) < 0.005 and rate == 48000, f"peak {peak:.3f}, {rate} Hz"))
        listed = call("GET", "/voicetracks")[1]
        exact = (listed["files"] or [{}])[0].get("seconds") or seconds
        results.append(check("it is listed", listed["recording"] is None and listed["files"] and listed["files"][0]["file"] == track.get("file")
                             and "Link one" in listed["files"][0]["name"], listed["files"][:1]))

        # A on air, B queued; the voice track put after A while A plays
        call("POST", "/queue", {"files": [str(work / "a.wav"), str(work / "b.wav")]})
        call("POST", "/play")
        time.sleep(1.0)
        a_id = call("GET", "/status")[1]["now_playing"]["id"]
        # B is scheduled by now (A's decoder reached its end at once): it has to be taken back
        code, answer = call("POST", "/queue", {"files": [track["file"]], "after": a_id, "voice_track": {"overlap_before": 2, "overlap_after": 0.5}})
        status = call("GET", "/status")[1]
        queue = [q["title"] for q in call("GET", "/queue")[1]]
        results.append(check("a voice track is put after the song on air (it is next, then B)", code == 200 and (status.get("next") or {}).get("title") == Path(track["file"]).stem
                             and queue[-1:] == ["b"], (status.get("next"), queue)))
        time.sleep(6.0)
        plays = {p["title"]: p for p in call("GET", "/played?limit=5")[1]}
        vt = plays.get(Path(track["file"]).stem)
        start = lambda p: datetime.fromisoformat(p["start_time"])  # noqa: E731
        if vt and "a" in plays and "b" in plays:
            over = (start(vt) - start(plays["a"])).total_seconds()
            next_in = (start(plays["b"]) - start(vt)).total_seconds()
        else:
            over = next_in = None
        results.append(check("it starts 2 s before the song ends (5 - 2 = 3.000 s)", over is not None and abs(over - 3.0) < 0.002, over and f"{over:.4f} s"))
        results.append(check("the next song starts 0.5 s before it ends", next_in is not None and abs(next_in - (exact - 0.5)) < 0.002,
                             next_in and f"{next_in:.4f} s (voice {exact:.4f} s)"))
        results.append(check("it is in the play log as a voice track", vt is not None and vt.get("category") == "Voice track", vt))

        # editing a recording: trimmed to 0.5-1.5 s and 6 dB louder (Cue points and level)
        code, answer = call("POST", "/cues", {"file": track["file"], "cue_in": 0.5, "cue_out": 1.5, "gain_db": 25})
        results.append(check("a level past 20 dB is refused", code == 400, answer.get("error")))
        code, answer = call("POST", "/cues", {"file": track["file"], "cue_in": 0.5, "cue_out": 1.5, "gain_db": 6})
        results.append(check("the trim and the level are saved", code == 200 and answer.get("gain_db") == 6 and answer.get("cue_out") == 1.5, answer))
        call("POST", "/stop")
        call("POST", "/queue/clear", {})
        time.sleep(2.0)  # the level meter falls back (else it still shows what was stopped)
        call("POST", "/queue", {"files": [track["file"], str(work / "b.wav")]})
        call("POST", "/play")
        # read before B comes in at 0.5 s (the trimmed 1 s voice, half of it under the crossfade): at 0.6 s a slow PC
        # read the voice and B together (-7.6 dBFS on GitHub's Mac), as if the 6 dB had been added twice
        time.sleep(0.3)
        louder = max(call("GET", "/status")[1]["level_db"])
        results.append(check("it plays 6 dB louder (-20 + 6 = -14 dBFS)", abs(louder + 14) < 0.5, f"{louder} dBFS"))
        time.sleep(2.0)
        plays = sorted(call("GET", "/played?limit=2")[1], key=lambda p: p["start_time"])
        gap = (start(plays[1]) - start(plays[0])).total_seconds() if len(plays) == 2 else None
        # 1.0 s long after the trim; the 1 s crossfade is at most half of it: B starts 0.5 s in
        results.append(check("it plays trimmed (1 s: the next song 0.5 s after it, with the crossfade)", gap is not None and abs(gap - 0.5) < 0.005,
                             gap and f"{gap:.4f} s"))
        call("POST", "/cues", {"file": track["file"]})
        code, answer = call("POST", "/queue", {"files": [str(work / "a.wav")], "after": 999999})
        results.append(check("after an item that isn't there: 404", code == 404, answer.get("error")))

        # hearing the songs while recording, on the headphones output ("null": timed, no sound)
        call("POST", "/stop")
        call("POST", "/queue/clear", {})
        time.sleep(2.0)  # the level meter falls back
        a, b = str(work / "a.wav"), str(work / "b.wav")
        code, answer = call("POST", "/preview", {"file": a})
        results.append(check("no headphones output set: the preview is refused", code == 409 and "headphones" in answer.get("error", ""), answer.get("error")))
        code, answer = call("POST", "/settings", {"preview_device": "null"})
        results.append(check("the headphones output is set", code == 200 and answer.get("preview_device") == "null", answer.get("preview_device")))
        quiet = max(call("GET", "/status")[1]["level_db"])
        code, answer = call("POST", "/preview", {"file": a, "from": -2})
        time.sleep(0.6)
        status = call("GET", "/status")[1]
        heard = (status.get("preview") or {}).get("before")
        results.append(check("a song plays on the headphones (from 2 s before its end), not on air",
                             code == 200 and answer.get("from") == 3.0 and heard is not None and 0.4 < heard < 0.9 and max(status["level_db"]) <= quiet,
                             f"from {answer.get('from')}, {heard} s in, on air {max(status['level_db'])} dBFS (before {quiet})"))
        time.sleep(1.8)
        results.append(check("...and stops at its end", (call("GET", "/status")[1].get("preview") or {}).get("before") is None))
        # a long song (10 minutes at 8 kHz): it starts near its end at once (the decoder jumps there)
        period = b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * k / 16))) for k in range(16))
        with wave.open(str(work / "long.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(period * (600 * 8000 // 16))
        call("POST", "/preview", {"file": str(work / "long.wav"), "from": -5})
        time.sleep(0.4)
        heard = (call("GET", "/status")[1].get("preview") or {}).get("before")
        results.append(check("a 10-minute song starts near its end at once", heard is not None and heard > 0.25, heard))
        call("POST", "/preview/stop")

        code, answer = call("POST", "/voicetracks/next")
        results.append(check("the song after can't start when not recording", code == 409, answer.get("error")))
        asked = time.time()
        code, answer = call("POST", "/voicetracks/record", {"name": "With songs", "before": a, "after": b, "lead": 3, "overlap_before": 1})
        results.append(check("recording with the songs waits for the song before (talk in 3 - 1 = 2 s)", code == 200 and answer.get("waiting") and answer.get("talk_in") == 2.0, answer))
        started, heard = None, None
        while time.time() - asked < 4:
            status = call("GET", "/status")[1]
            if status["mic"]["recording"]:
                started, heard = time.time() - asked, (status.get("preview") or {}).get("before")
                break
            time.sleep(0.02)
        # where the song is when the recording starts (what the presenter hears), not the wall clock since asking:
        # a slow PC takes a moment to open the song (GitHub's macOS runner: 0.26 s); within one engine tick
        results.append(check("the recording starts 1 s before the song before ends (2 s into the 3 s lead)",
                             started is not None and started < 3.0 and heard is not None and 1.95 <= heard <= 2.35,
                             started and f"{started:.2f} s after asking, the song at {heard} s"))
        time.sleep(1.0)
        code, answer = call("POST", "/voicetracks/next")
        time.sleep(0.6)
        after = (call("GET", "/status")[1].get("preview") or {}).get("after")
        results.append(check("the song after starts on the headphones when asked", code == 200 and after is not None and after > 0.3, after))
        code, done = call("POST", "/voicetracks/stop")
        time.sleep(0.1)
        overlap = done.get("overlap_after")
        results.append(check("stopping gives the overlap after: how long the song after played under the voice", code == 200 and overlap is not None and 0.5 <= overlap <= 0.9,
                             f"{overlap} s of {done.get('seconds')} s"))
        status = call("GET", "/status")[1].get("preview") or {}
        results.append(check("...and the headphones stop", status.get("before") is None and status.get("after") is None, status))
        # hearing a voice track in its place: the song before's last 3 s, the voice 1 s before it ends, the song after
        # 0.5 s before the voice ends (where each will start on air); the stages and where the other one was then
        tone(work / "v.wav", 3.0, rate=48000, freq=660)
        code, answer = call("POST", "/voicetracks/listen", {"file": str(work / "v.wav"), "before": a, "after": b, "lead": 3,
                                                           "overlap_before": 1, "overlap_after": 0.5})
        seen, at_voice, at_after, slowest = [], None, None, 0.0
        asked = time.time()
        while time.time() - asked < 9:
            sent = time.time()
            preview = call("GET", "/status")[1].get("preview") or {}
            slowest = max(slowest, time.time() - sent)
            stage = preview.get("listening")
            if stage and (not seen or seen[-1] != stage):
                seen.append(stage)
                if stage == "voice":
                    at_voice = preview.get("before")   # the song before, as the voice started
                if stage == "after":
                    at_after = preview.get("after")    # the voice, as the song after started
            if stage == "after" or (seen and stage is None):
                break
            time.sleep(0.02)
        results.append(check("hearing a voice track in its place: the song before, the voice 1 s before it ends (2 s into "
                             "the 3 s), the song after 0.5 s before the voice ends (2.5 s into it)",
                             code == 200 and answer.get("voice_in") == 2.0 and seen == ["before", "voice", "after"]
                             and at_voice is not None and 1.9 <= at_voice <= 2.35 and at_after is not None and 2.4 <= at_after <= 2.85,
                             (answer, seen, at_voice, at_after, f"slowest status {slowest:.2f} s")))
        call("POST", "/voicetracks/listen", {"file": str(work / "v.wav")})
        time.sleep(0.4)
        alone = (call("GET", "/status")[1].get("preview") or {})
        call("POST", "/preview/stop")
        time.sleep(0.2)
        stopped = (call("GET", "/status")[1].get("preview") or {})
        bad = [call("POST", "/voicetracks/listen", {})[0], call("POST", "/voicetracks/listen", {"file": str(work / "none.wav")})[0],
               call("POST", "/voicetracks/listen", {"file": str(work / "v.wav"), "lead": 99})[0]]
        results.append(check("...without songs the voice at once; Stop ends it; refused: no file, a missing one, a lead of 99 s",
                             alone.get("listening") == "voice" and alone.get("after", 0) > 0.2 and stopped.get("listening") is None
                             and stopped.get("after") is None and bad == [400, 404, 400], (alone, stopped, bad)))
        call("POST", "/voicetracks/record", {"name": "Called off", "before": a, "lead": 5})
        time.sleep(0.3)
        code, answer = call("POST", "/voicetracks/stop")
        mic = call("GET", "/status")[1]["mic"]
        results.append(check("stopped while waiting: called off, nothing recorded", code == 200 and answer.get("cancelled") and not mic["recording"], answer))

        call("POST", "/input", {"device": None})
        code, answer = call("POST", "/voicetracks/record", {"name": "x"})
        results.append(check("no input: can't record", code == 409, answer.get("error")))
        # deleting a recording: not while it is in the queue, nor a file that isn't a voice track recorded here
        call("POST", "/stop")
        call("POST", "/queue/clear", {})
        call("POST", "/cues", {"file": track["file"], "cue_in": 0.5})
        call("POST", "/queue", {"files": [track["file"]]})
        code, answer = call("POST", "/voicetracks/delete", {"file": track["file"]})
        results.append(check("Delete: refused while it is in the queue", code == 409 and Path(track["file"]).is_file(), answer.get("error")))
        call("POST", "/queue/clear", {})
        code, answer = call("POST", "/voicetracks/delete", {"file": track["file"]})
        listed = [f["file"] for f in call("GET", "/voicetracks")[1]["files"]]
        cue = call("GET", "/cues?file=" + urllib.parse.quote(track["file"]))[1]
        results.append(check("...then deleted: the file gone, not listed, its cue points gone", code == 200 and not Path(track["file"]).exists()
                             and track["file"] not in listed and cue.get("cue_in") is None, (answer, cue.get("cue_in"))))
        code, answer = call("POST", "/voicetracks/delete", {"file": str(work / "a.wav")})
        code2, answer2 = call("POST", "/voicetracks/delete", {"file": track["file"]})
        results.append(check("...a song (not a voice track recorded here) refused, one already gone 404",
                             code == 400 and (work / "a.wav").is_file() and code2 == 404, (answer.get("error"), answer2.get("error"))))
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
