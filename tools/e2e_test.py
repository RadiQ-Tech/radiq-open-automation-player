"""End-to-end check of the engine without a sound card (--device null): playlist, crossfade timing,
a hard event to the millisecond, a soft event, a missing file, and the play log.

    python tools/e2e_test.py [path to radiq-engine(.exe)] [--device NAME] [--volume 0-100] [--log]

Uses a temporary data folder and port 9399. Without --device nothing is played aloud (--device null);
with it the tones play on that sound card (part of its name, e.g. "Speaker"), at --volume (default 30).
"""
import json
import os
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import wave
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# RADIQ_ENGINE_EXE: test another build (e.g. while the window here runs target/release)
EXE = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else Path(os.environ["RADIQ_ENGINE_EXE"]) if os.environ.get("RADIQ_ENGINE_EXE") else ROOT / "engine" / "target" / "release" / ("radiq-engine.exe" if sys.platform == "win32" else "radiq-engine")
PORT = 9399


def clocks():
    """The steady clock and the wall clock read together, just as the wall clock ticks (on Windows it
    moves in steps of up to 16 ms)."""
    start = time.time()
    while (wall := time.time()) == start:
        pass
    return time.perf_counter(), wall


def option(flag, default):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv[:-1] else default


DEVICE = option("--device", "null")
VOLUME = int(option("--volume", "30"))
API = f"http://127.0.0.1:{PORT}/api"


def tone(path, seconds, rate=44100, channels=2, freq=440.0, amp=8000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            v = int(amp * math.sin(2 * math.pi * freq * i / rate))
            frames += struct.pack("<h", v) * channels
        w.writeframes(bytes(frames))


def padded(path, before, seconds, after, rate=48000, freq=500.0):
    # silence, a tone, silence
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        quiet = bytes(4)  # one silent stereo frame
        frames = bytearray(quiet * int(before * rate))
        for i in range(int(seconds * rate)):
            frames += struct.pack("<h", int(8000 * math.cos(2 * math.pi * freq * i / rate))) * 2
        frames += quiet * int(after * rate)
        w.writeframes(bytes(frames))


def peaky(path, seconds, rate=48000):
    # a quiet tone (-27 dBFS) with a 1 ms click near full scale (-0.8 dBFS) twice a second: its
    # loudness asks for a boost, its peaks allow none without a limiter
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            click = i % (rate // 2) < rate // 1000
            v = (30000 if (i // 24) % 2 else -30000) if click else int(1500 * math.sin(2 * math.pi * 1000 * i / rate))
            frames += struct.pack("<h", v) * 2
        w.writeframes(bytes(frames))


def tagged_mp3(path, title, artist, seconds=1.0):
    # an MP3 of silent frames (MPEG-1 Layer III, 128 kbit/s, 44.1 kHz) with an ID3v2.3 title and artist.
    # (Symphonia 0.6 drops WAV INFO tags, so MP3, the usual radio format, is what is tested.)
    def frame(key, text):
        data = b"\x00" + text.encode("latin-1")
        return key + struct.pack(">I", len(data)) + b"\x00\x00" + data
    body = frame(b"TIT2", title) + frame(b"TPE1", artist)
    size = len(body)
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    header = bytes([0xFF, 0xFB, 0x90, 0x64])  # 128 kbit/s, 44.1 kHz, no padding, joint stereo
    mpeg = (header + bytes(417 - 4)) * int(seconds * 44100 / 1152)
    Path(path).write_bytes(b"ID3\x03\x00\x00" + syncsafe + body + mpeg)


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def when(text):
    return datetime.fromisoformat(text)


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    return ok


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_e2e_"))
    media = work / "media"
    media.mkdir()
    tone(media / "a.wav", 3.0)                        # 44.1 kHz: resampled to 48 kHz
    tone(media / "b.wav", 4.0, rate=48000, freq=550)  # same rate: no resampling
    tone(media / "c.wav", 3.0, channels=1, freq=660)  # mono
    tone(media / "long.wav", 20.0, freq=330)
    tone(media / "ad.wav", 2.0, freq=880)
    tone(media / "soft.wav", 1.0, freq=990)
    padded(media / "padded.wav", 1.5, 2.0, 2.0)
    tone(media / "loud.wav", 3.0, freq=1000, amp=16000)
    tone(media / "quiet.wav", 3.0, freq=1000, amp=4000)  # 12 dB quieter
    peaky(media / "peaky.wav", 4.0)
    music = work / "music"
    (music / "Bongo").mkdir(parents=True)
    tagged_mp3(music / "Bongo" / "track01.mp3", "Kamwambie", "Diamond")
    tone(music / "plain song.wav", 1.5, freq=350)
    (music / "notes.txt").write_text("not audio")
    (work / "data").mkdir()
    (work / "data" / "config.json").write_text(json.dumps({"volume": VOLUME}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", DEVICE, "--data-dir", str(work / "data"), "--listen", f"127.0.0.1:{PORT}", "--debug"],
                              stdout=subprocess.DEVNULL, stderr=open(work / "engine_stderr.txt", "w"))
    results = []
    try:
        for _ in range(50):
            try:
                status = call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        results.append(check("engine answers", status.get("name") == "RadiQ Player", status.get("output")))

        # 1. playlist with a 1 s crossfade
        call("POST", "/crossfade", {"value": 1.0})
        call("POST", "/queue", {"files": [str(media / f) for f in ("a.wav", "b.wav", "c.wav")]})
        call("POST", "/play")
        time.sleep(9.5)
        played = list(reversed(call("GET", "/played?limit=10")))
        titles = [p["title"] for p in played]
        results.append(check("three songs played in order", titles == ["a", "b", "c"], titles))
        if len(played) == 3:
            gap1 = (when(played[1]["start_time"]) - when(played[0]["start_time"])).total_seconds()
            gap2 = (when(played[2]["start_time"]) - when(played[1]["start_time"])).total_seconds()
            results.append(check("b starts 1 s before a ends (3 - 1 = 2.000 s)", abs(gap1 - 2.0) < 0.002, f"{gap1:.4f} s"))
            results.append(check("c starts 1 s before b ends (4 - 1 = 3.000 s)", abs(gap2 - 3.0) < 0.002, f"{gap2:.4f} s"))

        # 2. a hard event interrupts a long song exactly on time
        call("POST", "/queue", {"files": [str(media / "long.wav"), str(media / "c.wav")]})
        time.sleep(1.0)
        at = (datetime.now() + timedelta(seconds=5)).replace(microsecond=0)
        event = call("POST", "/events", {"name": "Ad break", "time": at.strftime("%H:%M:%S"), "files": [str(media / "ad.wav")], "hard": True, "category": "jingle"})
        results.append(check("event saved", "id" in event, event))
        time.sleep((at - datetime.now()).total_seconds() + 3.0)
        ad = next((p for p in call("GET", "/played?limit=10") if p["title"] == "ad"), None)
        if check("the event played", ad is not None):
            off = (when(ad["start_time"]) - at).total_seconds() * 1000
            results.append(check("the event started on time (within 2 ms)", abs(off) < 2.0, f"{off:+.2f} ms"))
            results.append(check("the play is marked with its event", ad.get("event_name") == "Ad break"))
        else:
            results.append(False)
        status = call("GET", "/status")
        results.append(check("after the event the queue goes on (c)", (status.get("now_playing") or {}).get("title") == "c", (status.get("now_playing") or {}).get("title")))
        # an ad is heard to its end (no crossfade, which used to cut its last second): c starts as the 2 s ad ends
        song = next((p for p in call("GET", "/played?limit=10") if p["title"] == "c"), None)
        gap = (when(song["start_time"]) - when(ad["start_time"])).total_seconds() if ad and song else None
        results.append(check("the ad is played whole: the song after starts as it ends (2.000 s, not 1 s under its end)",
                             gap is not None and abs(gap - 2.0) < 0.002, f"{gap:.4f} s" if gap is not None else "didn't play"))

        # 3. a soft event waits for the current song
        call("POST", "/queue", {"files": [str(media / "long.wav")]})
        time.sleep(3.5)
        soft_at = (datetime.now() + timedelta(seconds=2)).replace(microsecond=0)
        call("POST", "/events", {"name": "Soft", "time": soft_at.strftime("%H:%M:%S"), "files": [str(media / "soft.wav")], "hard": False})
        time.sleep(4.0)
        status = call("GET", "/status")
        results.append(check("a soft event doesn't cut the song", (status.get("now_playing") or {}).get("title") == "long"))
        results.append(check("...it is next", (status.get("next") or {}).get("title") == "soft", status.get("next")))

        # 4. a missing file is skipped and reported
        call("POST", "/queue", {"files": [str(media / "missing.wav"), str(media / "c.wav")], "next": True})
        call("POST", "/next")
        time.sleep(1.0)
        status = call("GET", "/status")
        results.append(check("a missing file is skipped", (status.get("now_playing") or {}).get("title") == "c", (status.get("now_playing") or {}).get("title")))
        results.append(check("...and reported", "missing.wav" in (status.get("last_error") or ""), status.get("last_error")))

        # 5. hard events closer together than they are prepared (3 s): each starts on time; two set for the
        # same moment play one after the other
        call("POST", "/queue", {"files": [str(media / "long.wav")]})
        t1 = (datetime.now() + timedelta(seconds=5)).replace(microsecond=0)
        t2, t3 = t1 + timedelta(seconds=2), t1 + timedelta(seconds=5)
        for name, at_, file in (("Near 1", t1, "soft.wav"), ("Near 2", t2, "soft.wav"), ("Pair A", t3, "ad.wav"), ("Pair B", t3, "soft.wav")):
            call("POST", "/events", {"name": name, "time": at_.strftime("%H:%M:%S"), "files": [str(media / file)], "hard": True})
        time.sleep((t3 - datetime.now()).total_seconds() + 3.5)
        plays = {p.get("event_name"): when(p["start_time"]) for p in call("GET", "/played?limit=20")}
        for name, at_ in (("Near 1", t1), ("Near 2", t2), ("Pair A", t3)):
            off = (plays[name] - at_).total_seconds() * 1000 if name in plays else None
            results.append(check(f"{name} starts on time (within 2 ms)", off is not None and abs(off) < 2.0,
                                 f"{off:+.2f} ms" if off is not None else "didn't play"))
        # Pair A is 2 s long: B starts as it ends (events' items are played whole, the 1 s crossfade isn't used)
        gap = (plays["Pair B"] - plays["Pair A"]).total_seconds() if "Pair A" in plays and "Pair B" in plays else None
        results.append(check("Pair B plays right after Pair A ends (2.000 s: no crossfade between ads)", gap is not None and abs(gap - 2.0) < 0.002,
                             f"{gap:.4f} s" if gap is not None else "didn't play"))

        # 6. the sound card is lost for 2 s while a song plays: it goes on where it would be by now, the
        # next song still starts on time, and nothing is logged as played while the card is gone
        call("POST", "/stop")
        call("POST", "/queue/clear")
        time.sleep(0.5)
        call("POST", "/queue", {"files": [str(media / "long.wav"), str(media / "b.wav")]})
        call("POST", "/play")
        rate_from = clocks()
        time.sleep(3.0)
        call("POST", "/debug/output-lost", {"value": 2.0})
        lost_at = datetime.now()
        time.sleep(0.6)
        lost = call("GET", "/status")
        results.append(check("the status shows the card lost", lost.get("output_lost") is True, lost.get("last_error")))
        time.sleep(2.4)
        back = call("GET", "/status")
        position = (back.get("now_playing") or {}).get("position") or 0
        results.append(check("...and back", back.get("output_lost") is False and (back.get("now_playing") or {}).get("title") == "long",
                             f"{(back.get('now_playing') or {}).get('title')} at {position:.1f} s"))
        results.append(check("the song went on as if the card had played (at 6 s, not 4 s)", abs(position - 6.0) < 0.3, f"{position:.2f} s"))
        time.sleep(15.5)
        plays = [p for p in call("GET", "/played?limit=10") if when(p["start_time"]) >= lost_at - timedelta(seconds=4)]
        song = next((p for p in plays if p["title"] == "long"), None)
        following = next((p for p in plays if p["title"] == "b"), None)
        gap = (when(following["start_time"]) - when(song["start_time"])).total_seconds() if song and following else None
        # the song plays at the sound card's (steady) clock: 19 s of it is 19 s on the wall clock only if
        # the system isn't correcting its time (CI's Macs sometimes run the wall clock ~0.05% fast)
        rate_to = clocks()
        wall_rate = (rate_to[1] - rate_from[1]) / (rate_to[0] - rate_from[0])
        expect = 19.0 * wall_rate
        results.append(check(f"the next song starts on time after it (20 - 1 = 19 s; {expect:.4f} s by the wall clock)", gap is not None and abs(gap - expect) < 0.002,
                             f"{gap:.4f} s" if gap is not None else [p["title"] for p in plays]))
        results.append(check("nothing logged while the card was gone",
                             not any(lost_at <= when(p["start_time"]) < lost_at + timedelta(seconds=2) for p in plays)))

        # 7. two hard events while the card is gone: the first (cut by the second) never played, so it
        # isn't logged; the second plays when the card is back
        call("POST", "/queue", {"files": [str(media / "long.wav")]})
        time.sleep(4.5)
        call("POST", "/debug/output-lost", {"value": 3.0})
        lost_at = datetime.now()
        e1 = (lost_at + timedelta(seconds=1.5)).replace(microsecond=0)
        e2 = e1 + timedelta(seconds=1)
        for name, at_, file in (("Lost 1", e1, "soft.wav"), ("Lost 2", e2, "ad.wav")):
            call("POST", "/events", {"name": name, "time": at_.strftime("%H:%M:%S"), "files": [str(media / file)], "hard": True})
        time.sleep((lost_at + timedelta(seconds=3.6) - datetime.now()).total_seconds())
        now_on = (call("GET", "/status").get("now_playing") or {}).get("title")
        plays = {p.get("event_name"): when(p["start_time"]) for p in call("GET", "/played?limit=10")}
        results.append(check("an event cut while the card was gone isn't logged", "Lost 1" not in plays))
        late = (plays["Lost 2"] - lost_at).total_seconds() if "Lost 2" in plays else None
        results.append(check("the last event plays when the card is back", late is not None and 3.0 <= late < 3.4 and now_on == "ad",
                             f"{late:.2f} s after the loss, on air: {now_on}" if late is not None else now_on))

        # 8. silence at the start and end of a file is skipped: 1.5 s + 2 s of sound + 2 s, crossfade 1 s
        call("POST", "/stop")
        call("POST", "/queue/clear")
        time.sleep(0.5)
        call("POST", "/queue", {"files": [str(media / "padded.wav"), str(media / "c.wav")]})
        call("POST", "/play")
        time.sleep(3.5)
        plays = {p["title"]: when(p["start_time"]) for p in call("GET", "/played?limit=3")}
        gap = (plays["c"] - plays["padded"]).total_seconds() if "c" in plays and "padded" in plays else None
        results.append(check("silence trimmed: the next song starts 1.000 s after (2 s of sound - 1 s)", gap is not None and abs(gap - 1.0) < 0.002,
                             f"{gap:.4f} s" if gap is not None else list(plays)))

        # 9. the music library: folders scanned with their subfolders, tags read, search, queue titles
        call("POST", "/library/folders", {"folders": [str(music), str(work / "nowhere")]})
        for _ in range(40):
            library = call("GET", "/library")
            if not library.get("scanning"):
                break
            time.sleep(0.25)
        shown = sorted(t["display"] for t in library.get("tracks", []))
        results.append(check("the library holds the audio files of the folders", shown == ["Diamond - Kamwambie", "plain song"], shown))
        tagged = next((t for t in library["tracks"] if t.get("artist")), {})
        results.append(check("...with tags and length", tagged.get("title") == "Kamwambie" and abs((tagged.get("seconds") or 0) - 1.0) < 0.05, tagged))
        results.append(check("...and a missing folder reported", library.get("last_scan", {}).get("missing_folders") == [str(work / "nowhere")]))
        found = call("GET", "/library?search=diamond%20kam")
        results.append(check("search matches every word", [t["display"] for t in found["tracks"]] == ["Diamond - Kamwambie"], found["total"]))
        call("POST", "/library/scan", {})
        time.sleep(0.5)
        again = call("GET", "/library").get("last_scan", {})
        results.append(check("a rescan reads only changed files", again.get("new") == 0 and again.get("changed") == 0 and again.get("tracks") == 2, again))
        call("POST", "/stop")  # (playing, an empty queue would take the silent MP3 at once)
        call("POST", "/queue", {"files": [tagged.get("path", "")]})
        titles = [q["title"] for q in call("GET", "/queue")]
        results.append(check("the queue shows the tags", "Diamond - Kamwambie" in titles, titles))
        call("POST", "/queue/clear", {})

        # 10. loudness: each file measured (EBU R128) and brought to -16 LUFS
        measured = {}
        for name in ("loud.wav", "quiet.wav"):
            path = urllib.parse.quote(str(media / name))
            for _ in range(40):
                measured[name] = call("GET", f"/loudness?file={path}").get("loudness")
                if measured[name]:
                    break
                time.sleep(0.25)
        loud, quiet = measured.get("loud.wav") or {}, measured.get("quiet.wav") or {}
        apart = (loud.get("lufs") or 0) - (quiet.get("lufs") or 0)
        results.append(check("loudness measured: the files are 12 dB apart", abs(apart - 12.0) < 0.3, measured))
        results.append(check("...and turned to the same level (gains 12 dB apart)", abs((quiet.get("gain_db", 0) - loud.get("gain_db", 0)) - 12.0) < 0.3
                             and abs(loud.get("lufs", 0) + loud.get("gain_db", 0) + 16.0) < 0.2, (loud.get("gain_db"), quiet.get("gain_db"))))
        call("POST", "/queue", {"files": [str(media / "quiet.wav")]})
        call("POST", "/play")
        time.sleep(0.5)
        now = call("GET", "/status").get("now_playing") or {}
        results.append(check("the quiet file plays turned up", abs((now.get("gain_db") or 0) - quiet.get("gain_db", 99)) < 0.05, now.get("gain_db")))
        call("POST", "/queue/clear", {})

        # 10b. the limiter: a quiet file with loud clicks is turned up past its peak, and nothing that
        # plays goes above -1 dBFS (the meter is after the volume)
        call("POST", "/stop")
        path = urllib.parse.quote(str(media / "peaky.wav"))
        peaks = {}
        for _ in range(40):
            peaks = call("GET", f"/loudness?file={path}").get("loudness") or {}
            if peaks:
                break
            time.sleep(0.25)
        peak_db = 20 * math.log10(peaks.get("peak") or 1e-9)
        results.append(check("the limiter lets a quiet file with loud clicks be turned up past its peak",
                             (peaks.get("gain_db") or 0) > -1.0 - peak_db + 3.0, f"gain {peaks.get('gain_db')} dB, peak {peak_db:.1f} dBFS"))
        call("POST", "/queue", {"files": [str(media / "peaky.wav")]})
        call("POST", "/play")
        time.sleep(0.3)
        loudest = -100.0
        for _ in range(50):
            loudest = max(loudest, *call("GET", "/status").get("level_db", [-100.0]))
            time.sleep(0.05)
        ceiling = -1.0 + 20 * math.log10(VOLUME / 100)
        results.append(check(f"...and its clicks are held at -1 dBFS ({ceiling:.1f} dB at volume {VOLUME})",
                             ceiling - 1.5 < loudest <= ceiling + 0.1, f"loudest {loudest:.1f} dB"))
        call("POST", "/stop")
        call("POST", "/queue/clear", {})

        # 10b. pause: the song's position stands still, it goes on from there, and the next song comes as
        # much later (the crossfade the same)
        call("POST", "/crossfade", {"value": 1.0})
        call("POST", "/queue", {"files": [str(media / "a.wav"), str(media / "b.wav")]})
        call("POST", "/play")
        time.sleep(1.2)
        paused_at = time.monotonic()
        call("POST", "/pause")
        time.sleep(0.3)
        first = call("GET", "/status")
        time.sleep(1.5)
        second = call("GET", "/status")
        held = [(x.get("now_playing") or {}).get("position") for x in (first, second)]
        results.append(check("paused: the song on air stands still", second.get("state") == "paused" and None not in held
                             and held[0] == held[1] and 0.9 < held[0] < 1.4, held))
        time.sleep(1.0)
        call("POST", "/play")
        pause_seconds = time.monotonic() - paused_at
        time.sleep(0.5)
        going = (call("GET", "/status").get("now_playing") or {}).get("position") or 0
        results.append(check("...and goes on from there when played", 0.4 < going - held[1] < 0.65, f"{held[1]:.2f} s -> {going:.2f} s"))
        time.sleep(4.5)
        plays = [p for p in call("GET", "/played?limit=2")][::-1]
        gap = (when(plays[1]["start_time"]) - when(plays[0]["start_time"])).total_seconds() if len(plays) == 2 else None
        results.append(check(f"...the next song as much later (2 s + the pause)", gap is not None and [p["title"] for p in plays] == ["a", "b"]
                             and abs(gap - 2.0 - pause_seconds) < 0.06, f"{gap:.3f} s, paused {pause_seconds:.3f} s" if gap else plays))
        call("POST", "/stop")
        call("POST", "/queue/clear", {})

        # 10c. a soft event after a song: the ad waits until the song has faded out (20 s song, 1 s crossfade:
        # the ad at 20.000 s, not 19 s under its fade), is heard whole, and the next song starts as it ends
        call("POST", "/crossfade", {"value": 1.0})
        soft_at = (datetime.now() + timedelta(seconds=3)).replace(microsecond=0)
        call("POST", "/events", {"name": "After the fade", "time": soft_at.strftime("%H:%M:%S"), "files": [str(media / "soft.wav")], "hard": False})
        call("POST", "/queue", {"files": [str(media / "long.wav"), str(media / "b.wav")]})
        call("POST", "/play")
        time.sleep(23.0)
        plays = [p for p in call("GET", "/played?limit=3")][::-1]
        titles = [p["title"] for p in plays]
        starts = [when(p["start_time"]) for p in plays]
        ok = titles == ["long", "soft", "b"]
        gaps = [(starts[1] - starts[0]).total_seconds(), (starts[2] - starts[1]).total_seconds()] if ok else None
        results.append(check("a soft event's ad waits for the song's fade: at its end (20.000 s), the song after it as it ends (1.000 s)",
                             ok and abs(gaps[0] - 20.0) < 0.002 and abs(gaps[1] - 1.0) < 0.002,
                             [f"{g:.4f} s" for g in gaps] if gaps else titles))
        call("POST", "/stop")
        call("POST", "/queue/clear", {})

        # 11. stop, the log on disk, underruns
        call("POST", "/stop")
        time.sleep(0.6)
        log = (work / "data" / "playlog.jsonl").read_text(encoding="utf-8").splitlines()
        results.append(check("plays are written to playlog.jsonl", len(log) >= 5, f"{len(log)} lines"))
        status = call("GET", "/status")
        results.append(check("no underruns", status.get("underruns") == 0, status.get("underruns")))
        results.append(check("stopped", call("GET", "/status").get("state") == "stopped"))
    finally:
        engine.terminate()
        engine.wait(5)
        print((work / "data" / "engine.log").read_text(encoding="utf-8") if "--log" in sys.argv else "")
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
