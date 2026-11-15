"""The window's watchdog (window/window_watchdog.py), with the real window run hidden (offscreen) on port 9356
and a temp data folder: started under it, a second start only brings it forward, killed / crashed / frozen it
is opened again (when so set; off, a crash ends it), a new theme reopens it, closed on purpose the watchdog ends; and the start-at-logon entry.

    python tools/window_watchdog_test.py

RADIQ_ENGINE_EXE runs the engine of another build (the window starts nothing: an engine is running).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from e2e_test import EXE, check  # noqa: E402

PORT = 9356
SCRIPT = ROOT / "window" / "radiq_player_window.py"


def main():
    from PyQt6.QtCore import QCoreApplication
    from PyQt6.QtNetwork import QLocalSocket
    app = QCoreApplication([])  # noqa: F841 (the local socket needs one)

    appdata = Path(tempfile.mkdtemp(prefix="radiq_wwd_"))
    data = appdata / "RadiQ Player (development)"  # the window run from the source code: its own folder
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"listen": f"127.0.0.1:{PORT}", "resume_on_start": False}), encoding="utf-8")
    (data / "window.json").write_text(json.dumps({"show_splash": False, "check_updates": False, "restart_window": True}), encoding="utf-8")
    name = "radiq-player-window-" + hashlib.md5(str(data).lower().encode()).hexdigest()[:12]
    env = dict(os.environ, APPDATA=str(appdata), QT_QPA_PLATFORM="offscreen", RADIQ_WINDOW_TEST_HOOKS="1",
               RADIQ_WINDOW_HUNG_SECONDS="6", RADIQ_WINDOW_START_GRACE="5")
    env.pop("RADIQ_WINDOW_CHILD", None)
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []

    def lock():
        try:
            return json.loads((data / "window_watchdog.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def send(command, reply=False):
        socket = QLocalSocket()
        socket.connectToServer(name)
        if not socket.waitForConnected(1000):
            return None
        socket.write((command + "\n").encode())
        socket.flush()
        socket.waitForBytesWritten(1000)
        answer = b""
        if reply and socket.waitForReadyRead(3000):
            answer = bytes(socket.readAll())
        socket.disconnectFromServer()
        return json.loads(answer) if reply and answer else True

    def wait(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            time.sleep(0.2)
        return False

    def log():
        try:
            return (data / "window.log").read_text(encoding="utf-8")
        except OSError:
            return ""

    def answering():
        state = send("state", reply=True)
        return isinstance(state, dict) and state.get("visible")

    def new_child(old):
        return wait(lambda: lock().get("child") not in (None, old) and answering(), 25)

    watchdog = None
    try:
        watchdog = subprocess.Popen([sys.executable, str(SCRIPT), "--no-splash"], env=env)
        up = wait(lambda: lock().get("child") and answering(), 30)
        first = lock()
        beat = data / "window.alive"
        fresh = wait(lambda: beat.exists() and time.time() - beat.stat().st_mtime < 4, 6)
        results.append(check("the window starts under its watchdog (two processes) and beats its heartbeat",
                             up and first.get("watchdog") == watchdog.pid and first.get("child") != watchdog.pid and fresh, first))

        second = subprocess.run([sys.executable, str(SCRIPT), "--no-splash"], env=env, timeout=30)
        results.append(check("a second start doesn't open another: it brings this one forward and ends",
                             second.returncode == 0 and lock() == first and answering(), (second.returncode, lock())))

        subprocess.run(["taskkill", "/F", "/PID", str(first["child"])], capture_output=True) if sys.platform == "win32" \
            else os.kill(first["child"], 9)
        back = new_child(first["child"])
        results.append(check("killed: the watchdog opens it again", back and lock().get("watchdog") == watchdog.pid, lock()))

        before = lock().get("child")
        send("crash")
        back = new_child(before)
        results.append(check("a crash (an error in the window): opened again", back and "a crash" in log(), log().splitlines()[-2:]))

        before = lock().get("child")
        time.sleep(6)   # past the start grace
        send("hang")
        started = time.time()
        back = new_child(before)
        took = time.time() - started
        results.append(check("frozen: closed and opened again after the hang time (6 s here, 45 s normally)",
                             back and "hung" in log() and 5 <= took <= 25, f"{took:.1f} s"))

        before = lock().get("child")
        send("reopen")
        back = new_child(before)
        results.append(check("a new theme (reopen): the watchdog opens it again at once", back and "reopening" in log(), log().splitlines()[-2:]))

        send("quit")
        try:
            code = watchdog.wait(15)
        except subprocess.TimeoutExpired:
            code = None
        results.append(check("closed on purpose: the window and its watchdog end", code == 0 and not (data / "window_watchdog.json").exists()
                             and "window closed" in log(), code))

        # reopening turned off (the default): a crash isn't followed by a new window, the watchdog ends
        (data / "window.json").write_text(json.dumps({"show_splash": False, "check_updates": False}), encoding="utf-8")
        watchdog = subprocess.Popen([sys.executable, str(SCRIPT), "--no-splash"], env=env)
        up = wait(lambda: lock().get("child") and answering(), 30)
        send("crash")
        try:
            code = watchdog.wait(15)
        except subprocess.TimeoutExpired:
            code = None
        results.append(check("reopening off (the default): after a crash the window stays closed and the watchdog ends",
                             up and code == 0 and "not opened again" in log() and not answering(), (up, code, log().splitlines()[-1:])))

        # Windows opens the window at logon: its Run entry (a test name, removed again)
        if sys.platform == "win32":
            sys.path.insert(0, str(ROOT / "window"))
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            import radiq_player_window as w
            test_name = "RadiQ Player Window TEST"
            error = w.set_window_at_logon(True, test_name)
            on = w.window_at_logon(test_name)
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, w.RUN_KEY) as key:
                command = winreg.QueryValueEx(key, test_name)[0]
            w.set_window_at_logon(False, test_name)
            off = not w.window_at_logon(test_name)
            results.append(check("open at logon: the Run entry starts this window (pythonw and the script here), and is removed",
                                 error is None and on and off and "radiq_player_window.py" in command and "pythonw" in command.lower(),
                                 command))
            results.append(check("...closing to the tray and reopening after a crash are off by default",
                                 w.options.WINDOW_DEFAULTS.get("close_to_tray") is False and w.options.WINDOW_DEFAULTS.get("restart_window") is False))
    finally:
        if watchdog and watchdog.poll() is None:
            watchdog.kill()
        child = lock().get("child")
        if child:
            subprocess.run(["taskkill", "/F", "/PID", str(child)], capture_output=True)
        engine.kill()
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
