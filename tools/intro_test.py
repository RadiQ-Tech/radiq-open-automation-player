"""Mix points that depend on the next song's intro, against the engine (--device null, port 9361, a temp
data folder): a library song whose intro starts quietly (a fade-in) starts sooner, so it has risen as
the song before fades; one that starts loud doesn't; the setting's limit and off; files outside the
library; after a mix point set by hand; and the queue's expected starts against the play log.

    python tools/intro_test.py [--log]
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
import wave
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cue_test  # noqa: E402
from e2e_test import EXE, check, tone, when  # noqa: E402

PORT = 9361
cue_test.API = f"http://127.0.0.1:{PORT}/api"
call, gap, shown = cue_test.call, cue_test.gap, cue_test.shown


def fade_in(path, rise=4.0, loud=6.0, rate=48000):
    """A fade-in from 50 dB under (even in dB) over `rise` seconds, then the tone at full level."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int((rise + loud) * rate)):
            t = i / rate
            level = 10 ** (-50 * (1 - t / rise) / 20) if t < rise else 1.0
            frames += struct.pack("<h", int(16000 * level * math.sin(2 * math.pi * 440 * t))) * 2
        w.writeframes(bytes(frames))


def measured(path):
    for _ in range(80):
        info = cue_test.cues(path)
        if info.get("rise_at") is not None:
            return info
        time.sleep(0.25)
    return cue_test.cues(path)


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_intro_"))
    music, media = work / "music", work / "media"
    music.mkdir()
    media.mkdir()
    fade_in(music / "intro.wav")
    tone(music / "punch.wav", 8.0, rate=48000, freq=550, amp=16000)
    shutil.copy(music / "intro.wav", media / "intro_copy.wav")
    tone(media / "a.wav", 6.0, rate=48000)
    tone(media / "c.wav", 10.0, rate=48000, freq=660)
    tone(media / "long.wav", 16.0, rate=48000, freq=330)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"music_folders": [str(music)], "crossfade_seconds": 2.0, "normalize_loudness": False,
                                                  "resume_on_start": False}), encoding="utf-8")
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
        intro, punch, a = music / "intro.wav", music / "punch.wav", media / "a.wav"

        # 1. measured: the fade-in rises to 15 dB under the song ~2.8 s in; trimming starts it ~0.9 s in
        info = measured(intro)
        lead = info.get("intro_overlap") or 0.0
        results.append(check("a fade-in is found: it starts ~1.9 s sooner (risen at ~2.8 s, audible from ~0.9 s)",
                             1.4 < lead < 2.4 and 2.3 < (info.get("rise_at") or 0) < 3.3, info))
        info = measured(punch)
        results.append(check("a song that starts loud starts no sooner", info.get("intro_overlap") == 0.0, info))
        code, answer = call("GET", "/settings")
        results.append(check("the setting is there (4 s by default)", answer.get("intro_overlap") == 4.0, answer.get("intro_overlap")))

        # 2. after a file without a mix point (6 s, crossfade 2 s): the next would start at 4 s
        g = gap(a, intro, 5.0)
        results.append(check(f"a song with a quiet intro starts {lead:.2f} s sooner (4 - {lead:.2f} s)",
                             g is not None and abs(g - (4.0 - lead)) < 0.002, shown(g)))
        g = gap(a, punch, 5.0)
        results.append(check("a song that starts loud starts at 4.000 s", g is not None and abs(g - 4.0) < 0.002, shown(g)))
        g = gap(a, media / "intro_copy.wav", 5.0)
        results.append(check("the same file outside the library starts at 4.000 s", g is not None and abs(g - 4.0) < 0.002, shown(g)))

        # 3. after a mix point set by hand (6 s into a 10 s file)
        call("POST", "/cues", {"file": str(media / "c.wav"), "mix": 6.0})
        g = gap(media / "c.wav", intro, 7.0)
        results.append(check(f"after a mix point at 6 s it starts at 6 - {lead:.2f} s", g is not None and abs(g - (6.0 - lead)) < 0.002, shown(g)))
        call("POST", "/cues", {"file": str(media / "c.wav")})

        # 4. the queue's expected starts (long, intro, punch, a) against the play log (read while the
        # first plays: the next is taken from the queue some seconds before it starts)
        call("POST", "/stop")
        call("POST", "/queue/clear", {})
        time.sleep(0.3)
        since = datetime.now() - timedelta(seconds=0.2)
        call("POST", "/queue", {"files": [str(media / "long.wav"), str(intro), str(punch), str(a)]})
        call("POST", "/play")
        time.sleep(0.5)
        expected = {Path(q["file"]).name + str(i): when(q["starts_at"]) for i, q in enumerate(call("GET", "/queue")[1]) if q.get("starts_at")}
        time.sleep(14.0 + 8.0 + 6.0)
        plays = sorted((p for p in call("GET", "/played?limit=20")[1] if when(p["start_time"]) >= since), key=lambda p: p["start_time"])
        call("POST", "/stop")
        played = {Path(p["file"]).name + str(i - 1): when(p["start_time"]) for i, p in enumerate(plays)}
        errors = {k: round((played[k] - v).total_seconds() * 1000, 1) for k, v in expected.items() if k in played}
        results.append(check("the queue's expected starts match the play log (within 20 ms)",
                             len(errors) == 3 and all(abs(e) <= 20 for e in errors.values()), f"ms off: {errors}"))

        # 5. the limit, off, refused
        call("POST", "/settings", {"intro_overlap": 1.0})
        info = cue_test.cues(intro)
        g = gap(a, intro, 5.0)
        results.append(check("limited to 1 s: it starts 1.000 s sooner", info.get("intro_overlap") == 1.0 and g is not None and abs(g - 3.0) < 0.002, shown(g)))
        call("POST", "/settings", {"intro_overlap": 0})
        g = gap(a, intro, 5.0)
        results.append(check("off (0 s): it starts at 4.000 s", g is not None and abs(g - 4.0) < 0.002, shown(g)))
        call("POST", "/settings", {"intro_overlap": 4.0, "auto_mix": False})
        g = gap(a, intro, 5.0)
        results.append(check("with automatic mix points off: at 4.000 s", g is not None and abs(g - 4.0) < 0.002, shown(g)))
        code, answer = call("POST", "/settings", {"intro_overlap": 9})
        results.append(check("9 s is refused", code == 400, answer.get("error")))
    finally:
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
