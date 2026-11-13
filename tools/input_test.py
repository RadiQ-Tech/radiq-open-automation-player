"""Mic/line input against the engine (--device null, port 9387, a temp data folder), with the built-in
"test-tone" input (1 kHz at -20 dBFS): closed at start, opening it dips the music (talk-over) and
plays it, closing it, the mic counts against dead air, the gain, and the PC's own default input.

    python tools/input_test.py [--log]
"""
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9387
API = f"http://127.0.0.1:{PORT}/api"
MUSIC_DB = -12.3


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def level():
    return max(call("GET", "/status")[1]["level_db"])


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_input_"))
    tone(work / "music.wav", 60.0, rate=48000, freq=440)
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"trim_silence": False, "normalize_loudness": False, "crossfade_seconds": 0, "resume_on_start": False,
                                                  "silence_alert": {"seconds": 3}, "input": {"device": "test-tone", "gain_db": -40}}), encoding="utf-8")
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
        code, info = call("GET", "/input")
        results.append(check("the input runs at start, closed", info["state"]["input"] == "test-tone" and info["state"]["open"] is False
                             and "test-tone" in info["devices"], info["state"]))
        results.append(check("...and lists this PC's inputs", len(info["devices"]) >= 1, info["devices"]))
        results.append(check("its level is measured before the gain (-20 dBFS)", abs(info["state"]["level_db"] + 20) < 0.5, info["state"]["level_db"]))

        call("POST", "/queue", {"files": [str(work / "music.wav")]})
        call("POST", "/play")
        time.sleep(1.0)
        before = level()
        results.append(check("closed: only the music is heard", abs(before - MUSIC_DB) < 0.5, f"{before} dBFS"))
        call("POST", "/input/open", {"value": True})
        time.sleep(1.2)
        talk = level()
        results.append(check("open: the music dips 12 dB (the mic at -40 dB gain is under it)", abs(talk - (MUSIC_DB - 12)) < 0.7, f"{talk} dBFS"))
        results.append(check("the status shows the mic open", call("GET", "/status")[1]["mic"]["open"] is True))
        call("POST", "/input/open", {"value": False})
        time.sleep(0.8)
        after = level()
        results.append(check("closed again: the music comes back", abs(after - MUSIC_DB) < 0.5, f"{after} dBFS"))

        # the mic alone, at 0 dB gain: heard at its own level, and it isn't dead air
        call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12})
        call("POST", "/stop")
        call("POST", "/queue/clear", {})
        call("POST", "/play")
        call("POST", "/input/open", {"value": True})
        time.sleep(4.0)
        status = call("GET", "/status")[1]
        results.append(check("the mic is heard at its level (-20 dBFS)", abs(max(status["level_db"]) + 20) < 0.5, max(status["level_db"])))
        results.append(check("talking on the mic isn't dead air", status["silence"]["alarm"] is False, status["silence"]))

        # mic processing: the compressor (strong: -26 dBFS, 5:1, +10.4 dB make-up) and the noise gate
        code, answer = call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12, "compressor": "huge"})
        results.append(check("a compressor that doesn't exist is refused", code == 400, answer.get("error")))
        code, answer = call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12, "gate_db": -5})
        results.append(check("a gate threshold out of range is refused", code == 400, answer.get("error")))
        call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12, "compressor": "strong"})
        time.sleep(1.5)
        status = call("GET", "/status")[1]
        expected = -20 - 6 * (1 - 1 / 5) + 26 * (1 - 1 / 5) / 2  # 6 dB over: 4.8 dB off, 10.4 dB made up = -14.4
        results.append(check("the compressor turns the voice down over its threshold and makes it up (-14.4 dBFS)",
                             abs(max(status["level_db"]) - expected) < 0.7 and abs(status["mic"]["compressor_db"] + 4.8) < 0.5,
                             f"{max(status['level_db'])} dBFS, compressor {status['mic']['compressor_db']} dB"))
        call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12, "gate_db": -15})
        time.sleep(2.5)
        status = call("GET", "/status")[1]
        results.append(check("the gate turns a voice under its threshold down 30 dB", max(status["level_db"]) < -45 and status["mic"]["gate_open"] is False,
                             f"{max(status['level_db'])} dBFS, gate open {status['mic']['gate_open']}"))
        call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12, "gate_db": -30})
        time.sleep(1.0)
        status = call("GET", "/status")[1]
        results.append(check("...and lets one over it through untouched", abs(max(status["level_db"]) + 20) < 0.5 and status["mic"]["gate_open"] is True,
                             f"{max(status['level_db'])} dBFS"))
        info = call("GET", "/input")[1]
        results.append(check("the processing is saved", info.get("gate_db") == -30 and info.get("compressor") == "off", {k: info.get(k) for k in ("gate_db", "compressor")}))

        # the equalizer: a bass cut and a presence lift (around 3 kHz); the test tone is at 1 kHz
        base = {"device": "test-tone", "gain_db": 0, "duck_db": -12}
        code, answer = call("POST", "/input", {**base, "low_cut_hz": 500})
        code2, answer2 = call("POST", "/input", {**base, "presence_db": 12})
        results.append(check("a bass cut past 300 Hz and a lift past 9 dB are refused", code == 400 and code2 == 400, (answer.get("error"), answer2.get("error"))))
        call("POST", "/input", {**base, "low_cut_hz": 200})
        time.sleep(1.0)
        cut = max(call("GET", "/status")[1]["level_db"])
        results.append(check("a bass cut at 200 Hz leaves the voice (1 kHz) as it is", abs(cut + 20) < 0.3, f"{cut} dBFS"))
        call("POST", "/input", {**base, "low_cut_hz": 200, "presence_db": 6})
        time.sleep(1.0)
        lifted = max(call("GET", "/status")[1]["level_db"])
        results.append(check("a 6 dB presence lift (3 kHz) lifts 1 kHz by 0.8 dB", abs(lifted - (-20 + 0.76)) < 0.3, f"{lifted} dBFS"))
        info = call("GET", "/input")[1]
        results.append(check("the equalizer is saved", info.get("low_cut_hz") == 200 and info.get("presence_db") == 6, {k: info.get(k) for k in ("low_cut_hz", "presence_db")}))
        # the de-esser turns down only loud sound above 5 kHz: the 1 kHz voice goes through as it is
        code, answer = call("POST", "/input", {**base, "de_esser": "huge"})
        results.append(check("a de-esser that doesn't exist is refused", code == 400 and "de_esser" in answer.get("error", ""), answer.get("error")))
        call("POST", "/input", {**base, "de_esser": "strong"})
        time.sleep(1.0)
        status = call("GET", "/status")[1]
        results.append(check("the strong de-esser leaves the voice (1 kHz) as it is", abs(max(status["level_db"]) + 20) < 0.3
                             and status["mic"].get("de_esser_db") == 0 and call("GET", "/input")[1].get("de_esser") == "strong",
                             f"{max(status['level_db'])} dBFS, de-esser {status['mic'].get('de_esser_db')} dB"))
        call("POST", "/input", {"device": "test-tone", "gain_db": 0, "duck_db": -12})
        call("POST", "/input/open", {"value": False})
        time.sleep(4.0)
        status = call("GET", "/status")[1]
        results.append(check("...closing it with nothing playing is", status["silence"]["alarm"] is True, status["silence"]))

        # several mics: a guest's mic (mic 2) opened on its own, the music dipping by the most of the open ones
        mic1 = {"device": "test-tone", "gain_db": -20, "duck_db": -12}
        guest = {"name": "Guest", "device": "test-tone", "gain_db": -20, "duck_db": -20}
        # the peak of the dipped music and the mic's tone (-40 dBFS) together
        dipped = lambda db: 20 * math.log10(10 ** ((MUSIC_DB + db) / 20) + 0.01)
        code, answer = call("POST", "/inputs", {"inputs": [mic1, guest] * 3})
        code2, answer2 = call("POST", "/inputs", {"inputs": [mic1, {**guest, "gain_db": 99}]})
        results.append(check("more than 4 mics, or a wrong one, are refused (saying which)", code == 400 and code2 == 400 and "mic 2" in answer2.get("error", ""),
                             (answer.get("error"), answer2.get("error"))))
        code, answer = call("POST", "/inputs", {"inputs": [mic1, guest]})
        time.sleep(0.8)
        mics = call("GET", "/status")[1].get("mics", [])
        results.append(check("two mics are set up and running, closed", code == 200 and [m.get("name") for m in mics] == ["Mic 1", "Guest"]
                             and all(m["input"] == "test-tone" and m["open"] is False for m in mics), mics))
        call("POST", "/queue", {"files": [str(work / "music.wav")]})
        call("POST", "/play")
        time.sleep(1.0)
        call("POST", "/input/open", {"value": True, "mic": 2})
        time.sleep(1.5)
        status = call("GET", "/status")[1]
        results.append(check("the guest's mic open: the music dips by its 20 dB, mic 1 stays closed", abs(max(status["level_db"]) - dipped(-20)) < 0.7
                             and status["mics"][1]["open"] is True and status["mic"]["open"] is False, f"{max(status['level_db'])} dBFS"))
        call("POST", "/input/open", {"value": True})
        call("POST", "/input/open", {"value": False, "mic": 2})
        time.sleep(1.5)
        status = call("GET", "/status")[1]
        results.append(check("mic 1 open and the guest's closed: the music dips by mic 1's 12 dB", abs(max(status["level_db"]) - dipped(-12)) < 0.7
                             and status["mics"][1]["open"] is False and status["mic"]["open"] is True, f"{max(status['level_db'])} dBFS"))
        code, answer = call("POST", "/input/open", {"value": True, "mic": 3})
        results.append(check("a mic that isn't set up can't open", code == 404, answer.get("error")))
        call("POST", "/input/open", {"value": True, "mic": 2})
        code, answer = call("POST", "/inputs", {"inputs": [mic1]})
        time.sleep(0.5)
        status = call("GET", "/status")[1]
        saved = json.loads((data / "config.json").read_text(encoding="utf-8"))
        results.append(check("a mic taken away is closed and stopped; the setup is saved", len(status["mics"]) == 1 and len(answer["inputs"]) == 1
                             and "more_inputs" not in saved, status["mics"]))
        call("POST", "/inputs", {"inputs": [mic1, guest]})
        saved = json.loads((data / "config.json").read_text(encoding="utf-8"))
        results.append(check("...and put back, it starts closed", saved.get("more_inputs", [{}])[0].get("name") == "Guest"
                             and call("GET", "/status")[1]["mics"][1]["open"] is False))
        call("POST", "/input/open", {"value": False})
        call("POST", "/stop")

        code, answer = call("POST", "/input", {"device": None})
        code, answer = call("POST", "/input/open", {"value": True})
        results.append(check("no input set: the mic can't open", code == 409, answer.get("error")))
        code, answer = call("POST", "/input", {"device": "no such input"})
        results.append(check("an input that isn't there is reported", "no such input" in (answer["state"].get("error") or ""), answer["state"].get("error")))

        code, answer = call("POST", "/input", {"device": ""})
        time.sleep(1.0)
        state = call("GET", "/input")[1]["state"]
        results.append(check("this PC's default input opens (not played: the mic stays closed)", state.get("input") is not None and state["open"] is False,
                             state.get("input") or state.get("error")))
        call("POST", "/stop")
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
