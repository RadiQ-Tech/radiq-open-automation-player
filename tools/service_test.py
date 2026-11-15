"""Checks the engine's watchdog (radiq-engine --supervise) and the start-at-logon entry:

- one engine and one watchdog per data folder; a watchdog stops when another engine has its folder or
  its address (so Quit leaves nothing running);
- a killed engine is started again and plays on (resume_on_start), with the next song;
- a crash (panic) and a hang (no answer for 30 s) are restarted too;
- POST /api/quit ends the engine and the watchdog;
- `service install/status/uninstall` (the Run entry on Windows; left as it was found).

    python tools/service_test.py [--quick]     (--quick skips the 45 s hang check)

Runs with --device null on port 9396 and a temporary data folder: nothing is played aloud.
"""
import json
import math
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "engine" / "target" / "release" / ("radiq-engine.exe" if sys.platform == "win32" else "radiq-engine")
PORT = 9396
API = f"http://127.0.0.1:{PORT}/api"


def tone(path, seconds, freq):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * freq * i / 48000))) * 2
                               for i in range(int(seconds * 48000))))


def call(method, path, body=None, timeout=3):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def status():
    try:
        return call("GET", "/status", timeout=2)
    except Exception:
        return None


def wait_for(test, seconds):
    end = time.time() + seconds
    while time.time() < end:
        value = test()
        if value:
            return value
        time.sleep(0.25)
    return None


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    return bool(ok)


def kill(pid):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    else:
        subprocess.run(["kill", "-9", str(pid)])


def main():
    quick = "--quick" in sys.argv
    work = Path(tempfile.mkdtemp(prefix="radiq_service_"))
    media = work / "media"
    media.mkdir()
    for n in range(1, 5):
        tone(media / f"song{n}.wav", 40.0, 300 + 50 * n)
    data = work / "data"
    args = ["--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}", "--debug"]
    watchdog = subprocess.Popen([str(EXE), "--supervise", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        first = wait_for(status, 10)
        results.append(check("the watchdog starts the engine", first is not None))
        if first is None:
            return 1
        call("POST", "/queue", {"files": [str(media / f"song{n}.wav") for n in range(1, 5)]})
        call("POST", "/play", {})
        time.sleep(1.0)

        # one engine and one watchdog per data folder
        second = subprocess.run([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", "127.0.0.1:9395"],
                                capture_output=True, timeout=10)
        results.append(check("a second engine on the same data folder refuses", second.returncode == 5, f"exit code {second.returncode}"))
        again = subprocess.run([str(EXE), "--supervise", *args], capture_output=True, timeout=10)
        results.append(check("a second watchdog quits", again.returncode == 0, f"exit code {again.returncode}"))

        # a watchdog on another data folder but the same address: it never takes the port over
        other = work / "other"
        stray = subprocess.run([str(EXE), "--supervise", "--device", "null", "--data-dir", str(other), "--listen", f"127.0.0.1:{PORT}"],
                               capture_output=True, timeout=20)
        other_log = (other / "engine.log").read_text(encoding="utf-8", errors="replace") if (other / "engine.log").exists() else ""
        results.append(check("a watchdog whose address another engine answers stops (no retrying for the port)",
                             stray.returncode == 0 and "another engine answers" in other_log, f"exit code {stray.returncode}"))

        # an engine started by hand, then a watchdog for its folder: the watchdog stops; Quit leaves nothing
        hand_data = work / "hand"
        hand_api = "http://127.0.0.1:9395/api"
        hand = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(hand_data), "--listen", "127.0.0.1:9395"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def hand_up():
            try:
                with urllib.request.urlopen(hand_api + "/status", timeout=2) as r:
                    return json.loads(r.read())
            except Exception:
                return None
        wait_for(hand_up, 10)
        late = subprocess.run([str(EXE), "--supervise", "--device", "null", "--data-dir", str(hand_data), "--listen", "127.0.0.1:9395"],
                              capture_output=True, timeout=20)
        results.append(check("a watchdog for a folder an engine already uses stops", late.returncode == 0, f"exit code {late.returncode}"))
        urllib.request.urlopen(urllib.request.Request(hand_api + "/quit", data=b"{}", method="POST"), timeout=3).read()
        hand.wait(10)
        time.sleep(3)
        results.append(check("...so when that engine quits, nothing starts it again", hand_up() is None))

        # killed: started again, plays on with the next song
        old = status()
        kill(old["pid"])
        back = wait_for(lambda: (s := status()) and s["pid"] != old["pid"] and s, 10)
        results.append(check("a killed engine is started again", back is not None, f"pid {old['pid']} -> {back and back['pid']}"))
        playing = wait_for(lambda: (s := status()) and s.get("state") == "playing" and s.get("now_playing") and s, 5)
        on_air = (playing or {}).get("now_playing") or {}
        results.append(check("...and plays on with the next song", on_air.get("title") == "song2", on_air.get("title")))

        # crash (panic)
        old = status()
        try:
            call("POST", "/debug/panic", {})
        except Exception:
            pass
        back = wait_for(lambda: (s := status()) and s["pid"] != old["pid"] and s.get("now_playing") and s, 10)
        restarted_at = time.time()
        results.append(check("a crash is restarted and plays on", back is not None and back.get("state") == "playing"
                             and (back.get("now_playing") or {}).get("title") == "song3",
                             back and f"{back.get('state')}, {(back.get('now_playing') or {}).get('title')}"))
        log = (data / "engine.log").read_text(encoding="utf-8", errors="replace")
        results.append(check("...and the error is in engine.log", "the engine stopped on an error" in log))

        # hang
        if not quick:
            # a new engine gets 15 s to start before it is checked
            time.sleep(max(0.0, 16 - (time.time() - restarted_at)))
            old = status()
            try:
                call("POST", "/debug/hang", {}, timeout=1)
            except Exception:
                pass
            started = time.time()
            back = wait_for(lambda: (s := status()) and s["pid"] != old["pid"] and s, 60)
            took = time.time() - started
            results.append(check("a hung engine is restarted (no answer for 30 s)", back is not None and 29 < took < 45, f"after {took:.0f} s"))

        # quit ends both
        call("POST", "/quit", {})
        try:
            code = watchdog.wait(10)
        except subprocess.TimeoutExpired:
            code = None
        results.append(check("POST /api/quit ends the engine and the watchdog", code == 0 and status() is None, f"watchdog exit {code}"))
        state = json.loads((data / "state.json").read_text())
        results.append(check("...keeping 'playing' for the next start", state.get("playing") is True, state))
    finally:
        if watchdog.poll() is None:
            watchdog.kill()
        s = status()
        if s:
            kill(s["pid"])

    # start at logon: install, check, uninstall, leaving it as it was found
    before = subprocess.run([str(EXE), "service", "status"], capture_output=True, text=True).stdout.strip()
    if before == "not installed":
        install = subprocess.run([str(EXE), "service", "install"], capture_output=True, text=True)
        installed = subprocess.run([str(EXE), "service", "status"], capture_output=True, text=True).stdout.strip()
        entry = ""
        if sys.platform == "win32":
            entry = subprocess.run(["reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", "/v", "RadiQ Player Engine (development)"],
                                   capture_output=True, text=True).stdout
        subprocess.run([str(EXE), "service", "uninstall"], capture_output=True)
        after = subprocess.run([str(EXE), "service", "status"], capture_output=True, text=True).stdout.strip()
        results.append(check("service install adds the start-at-logon entry", install.returncode == 0 and installed == "installed"
                             and (sys.platform != "win32" or f'"{EXE}" --supervise' in entry), entry.strip().splitlines()[-1:] or install.stderr))
        results.append(check("service uninstall removes it", after == "not installed", after))
    else:
        print(f"skip  service install (already {before}: left alone)")

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
