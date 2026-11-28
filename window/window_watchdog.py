"""The window's watchdog: the player window runs as its child and is opened again if it crashes or hangs.

Starting the window (the shortcut, the exe, Windows at logon) starts this first; it runs the window as a
child process (the same program with RADIQ_WINDOW_CHILD=1) and watches it:

Opening it again after a crash or a freeze is a setting (Options › General, `restart_window`, off by default):
off, a crash ends the watchdog and a frozen window is left alone.

- the window exits with 0 (closed on purpose: File › Close the window, the tray's Quit): the watchdog ends;
- with REOPEN (a new theme): opened again at once;
- with anything else (a crash): opened again after a moment (longer after quick repeated crashes);
- its heartbeat file isn't touched for HUNG_SECONDS (a frozen window): it is killed and opened again.

A second start while one runs doesn't start another watchdog: it goes on as a plain window, which finds the
first window (a local socket) and brings it to the front. This module imports no Qt: the watchdog stays small.
`--no-watchdog` runs the window alone.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REOPEN = 75                 # the window's exit code for "open me again now" (a new theme)
HEARTBEAT_SECONDS = 2       # the window touches its heartbeat this often
CHECK_SECONDS = 1.0
START_GRACE = float(os.environ.get("RADIQ_WINDOW_START_GRACE", "30"))   # a new window gets this long before its heartbeat is looked at
HUNG_SECONDS = float(os.environ.get("RADIQ_WINDOW_HUNG_SECONDS", "45"))
RAN_WELL = 60.0             # a window that ran this long was fine: the next reopen waits only a second
MAX_WAIT = 30.0
CHILD_ENV = "RADIQ_WINDOW_CHILD"
HEARTBEAT_ENV = "RADIQ_WINDOW_HEARTBEAT"


# Run from the source code (not the package), the window is a development copy: it keeps its own data folder,
# so what is tried while developing never shows in the player installed on the same PC. The engine does the
# same when it runs from cargo's target folder (engine/src/config.rs default_data_dir).
DEVELOPMENT = not getattr(sys, "frozen", False)


def data_dir():
    # the engine's data folder (radiq_player_window.engine_data_dir is this)
    name = "RadiQ Player (development)" if DEVELOPMENT else "RadiQ Player"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / name
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / name
    return Path.home() / ".local" / "share" / ("radiq-player-dev" if DEVELOPMENT else "radiq-player")


def lock_path():
    return data_dir() / "window_watchdog.json"


def heartbeat_path():
    return data_dir() / "window.alive"


def log(message):
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} window watchdog: {message}\n"
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
        with open(data_dir() / "window.log", "a", encoding="utf-8") as file:
            file.write(line)
    except OSError:
        pass


def alive(pid):
    """Whether a process with this id runs."""
    if not pid:
        return False
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259   # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def running():
    """The watchdog that runs now, {"watchdog": pid, "child": pid}, or None."""
    try:
        info = json.loads(lock_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if alive(info.get("watchdog")) and info.get("watchdog") != os.getpid() else None


def write_lock(child):
    try:
        lock_path().write_text(json.dumps({"watchdog": os.getpid(), "child": child}), encoding="utf-8")
    except OSError:
        pass


def child_command(args):
    """The window as a child: the exe again (packaged), else Python (pythonw on Windows: no console) and the script."""
    if getattr(sys, "frozen", False):
        return [sys.executable] + args
    python = Path(sys.executable)
    quiet = python.with_name("pythonw.exe")
    if sys.platform == "win32" and quiet.exists():
        python = quiet
    return [str(python), str(Path(sys.argv[0]).resolve())] + args


def start_child(args):
    env = dict(os.environ, **{CHILD_ENV: "1", HEARTBEAT_ENV: str(heartbeat_path())})
    try:
        heartbeat_path().unlink()
    except OSError:
        pass
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if not getattr(sys, "frozen", False) else 0
    return subprocess.Popen(child_command(args), env=env, creationflags=flags)


def restart_on():
    """Options › General: "Open the window again if it crashes or freezes" (window.json, off by default); read
    each time it is needed, so a change counts at once."""
    try:
        return bool(json.loads((data_dir() / "window.json").read_text(encoding="utf-8")).get("restart_window", False))
    except (OSError, ValueError, AttributeError):
        return False


def heartbeat_age():
    try:
        return time.time() - heartbeat_path().stat().st_mtime
    except OSError:
        return None


def supervise(args):
    """Runs the window until it is closed on purpose. Returns the exit code for this process."""
    args = [a for a in args if a != "--restarted"]
    wait = 1.0
    restarted = False
    while True:
        child = start_child(args + (["--no-splash", "--restarted"] if restarted else []))
        write_lock(child.pid)
        log(f"window started (pid {child.pid})")
        started = last = time.time()
        reason = None
        told_hung = False
        while True:
            try:
                code = child.wait(timeout=CHECK_SECONDS)
                break
            except subprocess.TimeoutExpired:
                pass
            now = time.time()
            if now - last > 10:   # the PC slept: the window's heartbeat stood still too
                started = now
            last = now
            age = heartbeat_age()
            if age is not None:   # the file may be the window before's: never older than this window
                age = min(age, now - started)
            if now - started > START_GRACE and (age is None or age > HUNG_SECONDS):
                if not restart_on():   # off: left as it is (it may come back by itself)
                    if not told_hung:
                        told_hung = True
                        log(f"window not answering for {HUNG_SECONDS:.0f} s; left as it is (reopening is off)")
                    continue
                reason = "hung" if age is not None else "never answered"
                log(f"window {reason} (no heartbeat for {HUNG_SECONDS:.0f} s): closing it")
                child.kill()
                code = child.wait()
                break
        ran = time.time() - started
        if reason is None and code == 0:
            log("window closed")
            break
        if reason is None and code == REOPEN:
            log("window reopening (asked)")
            restarted = False
            args = [a for a in args if a != "--no-splash"] + ["--no-splash"]
            wait = 1.0
            continue
        if reason is None and not restart_on():
            log(f"window ended with code {code} (a crash); not opened again (reopening is off)")
            break
        if reason is None:
            log(f"window ended with code {code} (a crash): opening it again")
        wait = 1.0 if ran > RAN_WELL else min(wait * 2, MAX_WAIT)
        time.sleep(wait)
        restarted = True
    try:
        lock_path().unlink()
    except OSError:
        pass
    return 0


def run_if_needed():
    """At the start of the window program: becomes the watchdog (and exits when it ends) unless this is the
    window itself (a child), `--no-watchdog` was given, or a watchdog already runs (then this start goes on
    as a plain window that brings the running one to the front)."""
    if os.environ.get(CHILD_ENV) == "1" or "--no-watchdog" in sys.argv:
        return
    if running():
        return
    sys.exit(supervise(sys.argv[1:]))
