"""Cue and mix points against the engine (--device null, port 9384, a temp data folder): points refused
when they don't fit, cue in and cue out to the millisecond, a mix point set by hand, one too near the
end left for the crossfade, the automatic mix point at a library song's fade-out, and none when it is
off or the file isn't in the library.

    python tools/cue_test.py [--log]
"""
import json
import math
import shutil
import struct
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
from e2e_test import EXE, check, clocks, tone, when  # noqa: E402

PORT = 9384
API = f"http://127.0.0.1:{PORT}/api"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def fading(path, loud=4.0, fade=8.0, rate=48000, silence=0.0):
    # (silence,) a tone at full level, then a fade-out of 60 dB (even in dB)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray(bytes(4) * int(silence * rate))
        for i in range(int((loud + fade) * rate)):
            t = i / rate
            level = 1.0 if t < loud else 10 ** (-60 * (t - loud) / fade / 20)
            frames += struct.pack("<h", int(16000 * level * math.sin(2 * math.pi * 440 * t))) * 2
        w.writeframes(bytes(frames))


def cues(path):
    return call("GET", f"/cues?file={urllib.parse.quote(str(path))}")[1]


def gap(first, second, wait):
    """Plays `first` then `second` from a stopped engine: seconds between their starts in the play log,
    on the sound card's (steady) clock: the wall clock's measured rate is taken out (CI's Macs sometimes
    run the wall clock ~0.05% fast while correcting it)."""
    call("POST", "/stop")
    call("POST", "/queue/clear", {})
    time.sleep(0.3)
    since = datetime.now() - timedelta(seconds=0.2)
    call("POST", "/queue", {"files": [str(first), str(second)]})
    call("POST", "/play")
    rate_from = clocks()
    time.sleep(wait)
    rate_to = clocks()
    wall_rate = (rate_to[1] - rate_from[1]) / (rate_to[0] - rate_from[0])
    plays = [p for p in call("GET", "/played?limit=10")[1] if when(p["start_time"]) >= since]
    a = next((p for p in plays if Path(p["file"]) == Path(first)), None)
    b = next((p for p in plays if Path(p["file"]) == Path(second)), None)
    call("POST", "/stop")
    if not (a and b):
        return None
    return (when(b["start_time"]) - when(a["start_time"])).total_seconds() / wall_rate


def shown(value):
    return f"{value:.4f} s" if value is not None else "didn't play"


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_cues_"))
    music, media = work / "music", work / "media"
    music.mkdir()
    media.mkdir()
    tone(media / "a.wav", 6.0, rate=48000)
    tone(media / "b.wav", 2.0, rate=48000, freq=660)
    tone(media / "c.wav", 10.0, rate=48000, freq=550)
    fading(music / "fade.wav")
    fading(music / "late.wav", silence=1.0)
    shutil.copy(music / "fade.wav", media / "fade_copy.wav")
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"music_folders": [str(music)], "crossfade_seconds": 0, "trim_silence": False,
                                                  "normalize_loudness": False, "resume_on_start": False, "preview_device": "null"}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(100):
            try:
                library = call("GET", "/library")[1]
                if not library.get("scanning") and library.get("count") == 2:
                    break
            except Exception:
                pass
            time.sleep(0.1)

        # 1. points that don't fit are refused
        a = media / "a.wav"
        code, answer = call("POST", "/cues", {"file": str(a), "cue_in": 3.0, "mix": 2.0})
        results.append(check("a mix point before the cue in is refused", code == 400, answer.get("error")))
        code, answer = call("POST", "/cues", {"file": str(a), "cue_out": 9.0})
        results.append(check("a cue out past the end of the file is refused", code == 400 and "past the end" in answer.get("error", ""), answer.get("error")))
        code, answer = call("POST", "/cues", {"file": str(a), "cue_in": "soon"})
        results.append(check("a point that isn't seconds is refused", code == 400, answer.get("error")))

        # 2. cue in and cue out (no crossfade): the next file starts as the cue out is reached
        code, answer = call("POST", "/cues", {"file": str(a), "cue_in": 1.0, "cue_out": 4.0})
        results.append(check("cue points saved, with the file's length", code == 200 and answer.get("cue_in") == 1.0 and answer.get("cue_out") == 4.0
                             and answer.get("length") == 6.0, answer))
        g = gap(a, media / "b.wav", 4.0)
        results.append(check("cue in 1 s, cue out 4 s: the next file starts 3.000 s after", g is not None and abs(g - 3.0) < 0.002, shown(g)))
        call("POST", "/cues", {"file": str(a), "cue_in": 1.0})
        g = gap(a, media / "b.wav", 5.8)
        results.append(check("cue in 1 s only: it plays 5.000 s", g is not None and abs(g - 5.0) < 0.002, shown(g)))

        # 3. a mix point set by hand (crossfade 2 s): the next song starts there; one too near the end
        # is left for the crossfade
        call("POST", "/settings", {"crossfade_seconds": 2.0})
        c = media / "c.wav"
        call("POST", "/cues", {"file": str(c), "mix": 6.0})
        g = gap(c, media / "b.wav", 7.0)
        results.append(check("a mix point at 6 s: the next song starts 6.000 s in", g is not None and abs(g - 6.0) < 0.002, shown(g)))
        status = call("GET", "/status")[1]
        call("POST", "/cues", {"file": str(c), "mix": 9.5})
        g = gap(c, media / "b.wav", 8.8)
        results.append(check("a mix point inside the last crossfade is passed over (10 - 2 = 8.000 s)", g is not None and abs(g - 8.0) < 0.002, shown(g)))

        # 4. the automatic mix point: a library song's fade-out
        fade = music / "fade.wav"
        info = {}
        for _ in range(60):
            info = cues(fade)
            if info.get("fade_at") is not None:
                break
            time.sleep(0.25)
        mix = info.get("plays_with_mix")
        results.append(check("a library song's fade-out is found (15 dB under its loudness, in its 8 s fade)",
                             info.get("auto_mix") is True and mix is not None and 5.5 < mix < 7.5, info))
        g = gap(fade, media / "b.wav", (mix or 7.0) + 1.0)
        results.append(check("...and the next song starts there", g is not None and mix is not None and abs(g - mix) < 0.002,
                             f"{shown(g)} (mix point {mix} s)"))
        copy = media / "fade_copy.wav"
        for _ in range(60):
            if cues(copy).get("fade_at") is not None:
                break
            time.sleep(0.25)
        info = cues(copy)
        g = gap(copy, media / "b.wav", 10.8)
        results.append(check("a file outside the library gets no automatic mix point (12 - 2 = 10.000 s)",
                             info.get("plays_with_mix") is None and g is not None and abs(g - 10.0) < 0.002, shown(g)))
        late = music / "late.wav"
        for _ in range(60):
            info = cues(late)
            if info.get("fade_at") is not None:
                break
            time.sleep(0.25)
        mix = info.get("plays_with_mix")
        call("POST", "/settings", {"trim_silence": True})
        g = gap(late, media / "b.wav", (mix or 8.0) + 0.5)
        results.append(check("with 1 s of silence trimmed from the start, the next song starts 1 s before the mix point",
                             g is not None and mix is not None and abs(g - (mix - 1.0)) < 0.002, f"{shown(g)} (mix point {mix} s)"))
        call("POST", "/settings", {"trim_silence": False})
        call("POST", "/settings", {"auto_mix": False})
        info = cues(fade)
        g = gap(fade, media / "b.wav", 10.8)
        results.append(check("turned off: the song plays to its end (12 - 2 = 10.000 s)",
                             info.get("plays_with_mix") is None and g is not None and abs(g - 10.0) < 0.002, shown(g)))

        # 5. kept, and cleared
        saved = json.loads((data / "cues.json").read_text(encoding="utf-8"))
        results.append(check("cue points are kept in cues.json", sorted(Path(s["file"]).name for s in saved) == ["a.wav", "c.wav"], saved))
        code, answer = call("POST", "/cues", {"file": str(c)})
        saved = json.loads((data / "cues.json").read_text(encoding="utf-8"))
        results.append(check("...and cleared", code == 200 and answer.get("mix") is None and [Path(s["file"]).name for s in saved] == ["a.wav"], saved))

        # 6. a part cut out of the middle, and a level drawn by hand (a.wav: 6 s, cue in 1 s)
        call("POST", "/settings", {"crossfade_seconds": 0})
        code, answer = call("POST", "/cues", {"file": str(a), "cue_in": 1.0, "cuts": [[3.0, 3.5], [2.0, 3.2]]})
        results.append(check("cuts are saved in order, those that touch made one", code == 200 and answer.get("cuts") == [[2.0, 3.5]], answer.get("cuts")))
        g = gap(a, media / "b.wav", 4.5)
        results.append(check("1.5 s cut out of the middle: it plays 3.500 s (5 - 1.5)", g is not None and abs(g - 3.5) < 0.002, shown(g)))
        code, answer = call("POST", "/cues", {"file": str(a), "cue_in": 1.0, "mix": 2.5})
        code2, answer2 = call("POST", "/cues", {"file": str(a), "cue_in": 1.0, "cuts": [[0.5, 5.98]]})
        results.append(check("a mix point in a cut, or cuts leaving nothing, are refused", code == 400 and code2 == 400, (answer.get("error"), answer2.get("error"))))
        code, answer = call("POST", "/cues", {"file": str(a), "cue_in": 1.0, "gain_db": 3})
        results.append(check("points set without cuts keep them", code == 200 and answer.get("cuts") == [[2.0, 3.5]], answer.get("cuts")))

        def level_of(path, wait=1.5):
            call("POST", "/stop")
            call("POST", "/queue/clear", {})
            time.sleep(3.0)  # the level meter falls 20 dB a second
            call("POST", "/queue", {"files": [str(path)]})
            call("POST", "/play")
            time.sleep(wait)
            value = max(call("GET", "/status")[1]["level_db"])
            call("POST", "/stop")
            return value
        call("POST", "/cues", {"file": str(c)})
        plain = level_of(c)
        code, answer = call("POST", "/cues", {"file": str(c), "envelope": [[0.0, -12.0], [10.0, -12.0]]})
        lower = level_of(c)
        results.append(check("a drawn level 12 dB down is heard 12 dB down", code == 200 and abs(plain - lower - 12) < 0.5, f"{plain} -> {lower} dBFS"))
        call("POST", "/cues", {"file": str(c), "envelope": [[0.0, -60.0], [0.8, -60.0], [1.8, 0.0]]})
        early, late = level_of(c, 0.6), level_of(c, 2.4)
        results.append(check("a fade-in drawn by hand: silent at first, then at full level", early < -50 and abs(late - plain) < 0.5, f"{early} then {late} dBFS"))
        code, answer = call("POST", "/cues", {"file": str(c), "envelope": [[0.0, 30.0]]})
        code2, answer2 = call("POST", "/cues", {"file": str(c), "envelope": None})
        results.append(check("a level past +12 dB is refused; null clears it", code == 400 and code2 == 200 and answer2.get("envelope") == [], (answer.get("error"), answer2.get("envelope"))))
        call("POST", "/cues", {"file": str(c)})
        # the waveform for the cue points window: 1 s of silence, 4 s at -6.3 dBFS, then a 60 dB fade
        # (at 9 s it is 4 s into the fade: 30 dB down, 0.015)
        late = music / "late.wav"
        code, wave_info = call("GET", f"/waveform?points=130&file={urllib.parse.quote(str(late))}")
        peaks = wave_info.get("peaks", []) if code == 200 else []
        ok = (len(peaks) == 130 and abs(wave_info.get("seconds", 0) - 13.0) < 0.01 and max(peaks[:10]) == 0
              and all(abs(p - 0.488) < 0.01 for p in peaks[11:49]) and 0.012 < peaks[90] < 0.019 and peaks[-1] < 0.002)
        results.append(check("the waveform: its length, the silence, the level and the fade", ok,
                             f"{wave_info.get('seconds')} s, {len(peaks)} points: {peaks[:2]} ... {peaks[20:22]} ... {peaks[90:91]} ... {peaks[-1:]}"))
        rms = wave_info.get("rms", []) if code == 200 else []
        results.append(check("...and the average level (RMS) inside it: a sine's is its peak / √2 (0.345), none in the silence",
                             len(rms) == 130 and max(rms[:10]) == 0 and all(abs(r - 0.345) < 0.01 for r in rms[11:49])
                             and all(r <= p for r, p in zip(rms, peaks)), f"{rms[:2]} ... {rms[20:22]} ... {rms[-1:]}"))
        code, answer = call("GET", f"/waveform?file={urllib.parse.quote(str(media / 'nowhere.wav'))}")
        results.append(check("...a file that isn't there is a 404", code == 404, answer.get("error")))

        # listening around the points on the headphones ("null": timed, no sound): c.wav, cue in at 4 s
        c = str(media / "c.wav")
        call("POST", "/cues", {"file": c, "cue_in": 4.0})
        code, answer = call("POST", "/preview", {"file": c, "from": 1.0, "seconds": 2})
        results.append(check("as on air, it starts at the cue in at the earliest", code == 200 and answer.get("from") == 4.0, answer))
        code, answer = call("POST", "/preview", {"file": c, "from": 1.0, "seconds": 2, "raw": True})
        time.sleep(1.0)
        heard = (call("GET", "/status")[1].get("preview") or {}).get("before")
        results.append(check("raw: from before the cue in (what is cut is heard)", code == 200 and answer.get("from") == 1.0 and heard is not None and 0.8 < heard < 1.2,
                             (answer.get("from"), heard)))
        time.sleep(1.5)
        results.append(check("...for the seconds asked (2 s), then it stops", (call("GET", "/status")[1].get("preview") or {}).get("before") is None))
        code, answer = call("POST", "/preview", {"file": c, "seconds": 0})
        results.append(check("0 seconds is refused", code == 400, answer.get("error")))
        call("POST", "/cues", {"file": c})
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
