"""Checks the play log against the sound card: the engine plays beeps as hard events on a real output
while the loopback recorder (engine/examples/loopback.rs) records that output, and each play's
start_time is compared with when its beep was really played out.

    python tools/latency_test.py [--device Speaker] [--volume 30] [--beeps 5] [--mic NAME --threshold 0.08]
                                [--delay MS]

--delay sets the engine's output_delay_ms; the result says which value makes the play log match the card.

With --mic the beeps are recorded through that microphone (the sound in the room) instead of the
output's loopback.

Plays sound aloud. Builds the recorder with cargo if needed (PATH as in CLAUDE.md).
"""
import json
import math
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "engine" / "target" / "release" / ("radiq-engine.exe" if sys.platform == "win32" else "radiq-engine")
RECORDER = ROOT / "engine" / "target" / "release" / "examples" / ("loopback.exe" if sys.platform == "win32" else "loopback")
PORT = 9397
TOLERANCE_MS = 5.0


def option(flag, default):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv[:-1] else default


DEVICE = option("--device", "Speaker")
VOLUME = int(option("--volume", "30"))
BEEPS = int(option("--beeps", "5"))
MIC = option("--mic", None)
DELAY = float(option("--delay", "0"))
THRESHOLD = option("--threshold", "0.08" if MIC else "0.005")


def beep(path, seconds=0.3, rate=48000, freq=1000.0):
    # starts at full level on its first sample, so its onset is sharp
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            v = int(20000 * math.cos(2 * math.pi * freq * i / rate))
            frames += struct.pack("<h", v) * 2
        w.writeframes(bytes(frames))


def call(method, path, body=None):
    import urllib.request
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def main():
    if not RECORDER.exists():
        subprocess.run(["cargo", "build", "--release", "--example", "loopback"], cwd=ROOT / "engine", check=True)
    work = Path(tempfile.mkdtemp(prefix="radiq_latency_"))
    beep(work / "beep.wav")
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"volume": VOLUME, "output_delay_ms": DELAY}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", DEVICE, "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    duration = 4 + 2 * BEEPS + 3
    recorder = subprocess.Popen([str(RECORDER), str(duration), MIC or DEVICE, THRESHOLD] + (["mic"] if MIC else []), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    onsets = []

    def read():
        for line in recorder.stdout:
            line = line.strip()
            if line.startswith("{"):
                item = json.loads(line)
                onsets.append((datetime.fromisoformat(item["onset"]), item["level"]))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        for _ in range(50):
            try:
                status = call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        print(f"output: {status['output']}, {status['sample_rate']} Hz")
        start = (datetime.now() + timedelta(seconds=4)).replace(microsecond=0)
        times = [start + timedelta(seconds=2 * n) for n in range(BEEPS)]
        for n, at in enumerate(times):
            call("POST", "/events", {"name": f"Beep {n + 1}", "time": at.strftime("%H:%M:%S"),
                                     "files": [str(work / "beep.wav")], "hard": True})
        recorder.wait(duration + 10)
        reader.join(5)
        played = sorted(call("GET", "/played?limit=50"), key=lambda p: p["start_time"])
        underruns = call("GET", "/status")["underruns"]
    finally:
        engine.terminate()
        engine.wait(5)
    errors = recorder.stderr.read().strip()
    if errors:
        print(errors)

    ok = True
    offsets = []
    print(f"\n{'event':<8} {'planned':<13} {'play log':<13} {'card':<13} {'log - card':>10}")
    by_event = {play.get("event_name"): play for play in played}
    for n, at in enumerate(times):
        name = f"Beep {n + 1}"
        play = by_event.get(name)
        if play is None:
            print(f"{name:<8} {at:%H:%M:%S}.000  didn't play")
            ok = False
            continue
        logged = datetime.fromisoformat(play["start_time"])
        heard = min(onsets, key=lambda o: abs((o[0] - logged).total_seconds()), default=None)
        if heard is None or abs((heard[0] - logged).total_seconds()) > 0.5:
            print(f"{name:<8} {at:%H:%M:%S}.000  {logged:%H:%M:%S.%f}"[:-3] + "  not heard")
            ok = False
            continue
        off = (logged - heard[0]).total_seconds() * 1000
        offsets.append(off)
        print(f"{name:<8} {at:%H:%M:%S}.000  {logged:%H:%M:%S.%f}"[:-3] + f"  {heard[0]:%H:%M:%S.%f}"[:-3] + f"  {off:+8.1f} ms")
    if len(played) != len(times):
        print(f"{len(played)} plays for {len(times)} events")
        ok = False
    if offsets:
        print(f"\nplay log vs card: mean {sum(offsets) / len(offsets):+.1f} ms, worst {max(offsets, key=abs):+.1f} ms "
              f"(tolerance {TOLERANCE_MS} ms); underruns {underruns}")
        print(f"output_delay_ms that matches this card: {DELAY - sum(offsets) / len(offsets):.0f} (tested with {DELAY:g})")
        ok = ok and all(abs(o) <= TOLERANCE_MS for o in offsets) and underruns == 0
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
