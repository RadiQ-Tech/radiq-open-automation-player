"""Installing a new version in place (Windows, the installed player): the window downloads the release's zip,
checks its SHA-512 against update_metadata.json's, unpacks it, then starts the NEW copy's RadiQ Player.exe with
--apply-update (so nothing in the install folder is in use), closes the engine and itself. That copy (`main`) waits
until the old program files are free, moves them aside (the install folder's `.previous`, kept for one update),
copies the new ones in and opens the player again; if anything fails, the old files go back. The result is left in
the updates folder (result.json), and the reopened window tells it.

Only the program is replaced: RadiQ Player.exe, radiq-engine.exe, _internal and README.txt. The settings, the
schedule and the music are in the data folder (%APPDATA%) and are never touched. No Qt here.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

WINDOW_EXE = "RadiQ Player.exe"
ENGINE_EXE = "radiq-engine.exe"
PROGRAM = (WINDOW_EXE, ENGINE_EXE, "_internal", "README.txt")   # what an update replaces
PREVIOUS = ".previous"


def updates_dir():
    """Where downloads and unpacked versions go: %LOCALAPPDATA%\\RadiQ Player\\updates (not the data folder: backups
    would carry 50 MB zips)."""
    import window_watchdog
    name = "RadiQ Player (development)" if window_watchdog.DEVELOPMENT else "RadiQ Player"
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / name / "updates"


def install_dir():
    """The installed player's folder (where this window's exe is), or None when not installed (from the source)."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent


def can_install(info=None):
    """In place only for the installed Windows player, with a checksum to check the download against, and a folder
    it may write to (else the download opens in the browser, as before)."""
    folder = install_dir()
    if sys.platform != "win32" or folder is None or not (folder / ENGINE_EXE).exists():
        return False
    if info is not None and not info.get("checksum"):
        return False
    try:
        probe = folder / ".radiq-write-test"
        probe.write_text("x")
        probe.unlink()
        return True
    except OSError:
        return False


def sha512(path):
    digest = hashlib.sha512()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url, dest, progress=None, stop=None, user_agent="RadiQ-Player"):
    """Fetches url into dest (through dest.part; tried 3 times). progress(done, total) as it goes; stop() True ends
    it (ValueError("stopped")). OSError when it can't."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": user_agent})
            with urllib.request.urlopen(request, timeout=60) as reply, open(part, "wb") as out:
                total = int(reply.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    if stop is not None and stop():
                        raise ValueError("stopped")
                    block = reply.read(1 << 16)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    if progress is not None:
                        progress(done, total)
            if total and part.stat().st_size != total:
                raise OSError(f"the download stopped at {part.stat().st_size} of {total} bytes")
            os.replace(part, dest)
            return dest
        except ValueError:
            part.unlink(missing_ok=True)
            raise
        except OSError as error:
            last = error
            time.sleep(2 * (attempt + 1))
    part.unlink(missing_ok=True)
    raise OSError(f"the download failed: {last}")


def unpack(archive, folder):
    """The zip unpacked into folder (emptied first): the folder that holds RadiQ Player.exe and radiq-engine.exe.
    ValueError when it isn't a RadiQ Player package (or a name would land outside the folder)."""
    folder = Path(folder)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    root = folder.resolve()
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            target = (folder / name).resolve()
            if root != target and root not in target.parents:
                raise ValueError(f"the package has a file outside its folder: {name}")
        z.extractall(folder)
    for candidate in [folder] + sorted(p for p in folder.iterdir() if p.is_dir()):
        if (candidate / WINDOW_EXE).is_file() and (candidate / ENGINE_EXE).is_file():
            return candidate
    raise ValueError("this isn't a RadiQ Player package (no RadiQ Player.exe and radiq-engine.exe in it)")


def busy(target):
    """The program files still in use (a running exe or its libraries can't be opened for writing on Windows)."""
    target = Path(target)
    checks = [target / WINDOW_EXE, target / ENGINE_EXE]
    internal = target / "_internal"
    if internal.is_dir():
        checks += sorted(internal.glob("python3*.dll"))[:2]
    used = []
    for path in checks:
        if path.exists():
            try:
                with open(path, "r+b"):
                    pass
            except OSError:
                used.append(path.name)
    return used


def apply(source, target, wait_seconds=120, log=print):
    """Replaces the program in target by source's (PROGRAM's names), once nothing is in use; the old files are kept
    in target/.previous. (True, None), or (False, why) with the old files back in place."""
    source, target = Path(source), Path(target)
    if not (source / WINDOW_EXE).is_file() or not (source / ENGINE_EXE).is_file():
        return False, "the new version's files are missing"
    end = time.time() + wait_seconds
    while True:
        used = busy(target)
        if not used:
            break
        if time.time() > end:
            return False, f"still in use after {wait_seconds} s: {', '.join(used)} (close RadiQ Player and try again)"
        time.sleep(1)
    previous = target / PREVIOUS
    if previous.exists():
        shutil.rmtree(previous, ignore_errors=True)
    previous.mkdir()
    moved = []
    try:
        for name in PROGRAM:
            if (target / name).exists():
                os.replace(target / name, previous / name)
                moved.append(name)
        for name in PROGRAM:
            item = source / name
            if item.is_dir():
                shutil.copytree(item, target / name)
            elif item.is_file():
                shutil.copy2(item, target / name)
        log(f"installed: {', '.join(n for n in PROGRAM if (source / n).exists())}")
        return True, None
    except OSError as error:
        log(f"the update failed ({error}): putting the old version back")
        for name in PROGRAM:
            if (target / name).exists() and name in moved:
                if (target / name).is_dir():
                    shutil.rmtree(target / name, ignore_errors=True)
                else:
                    (target / name).unlink(missing_ok=True)
        for name in moved:
            try:
                os.replace(previous / name, target / name)
            except OSError as again:
                log(f"couldn't put {name} back: {again}")
        return False, str(error)


# tools/installer.iss's AppId: the installed player's entry in Windows' Apps & features (Inno Setup adds "_is1")
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{700AE83C-D76A-4CA2-8433-DBF551433B22}_is1"


def same_folder(a, b):
    """(a short 8.3 name, as in %TEMP%, and the long one alike)"""
    return os.path.normcase(os.path.realpath(str(a).rstrip("\\/"))) == os.path.normcase(os.path.realpath(str(b).rstrip("\\/")))


def installed_location(key=UNINSTALL_KEY):
    """The folder the setup installed the player in (Apps & features), or None."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "InstallLocation")[0] or None
    except OSError:
        return None


def is_installed_copy():
    """Whether this window is the copy the setup installed (not an unzipped one, not from the source)."""
    here, location = install_dir(), installed_location()
    return here is not None and location is not None and same_folder(here, location)


def note_installed_version(target, version, key=UNINSTALL_KEY):
    """After an update in place, Apps & features shows the new version too (when the setup installed this folder).
    True when it was changed."""
    if sys.platform != "win32" or not version:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            if not same_folder(winreg.QueryValueEx(k, "InstallLocation")[0], target):
                return False
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, version)
            return True
    except OSError:
        return False


def start_window(target):
    """Opens the installed player again (it starts the engine, which plays on if it was playing)."""
    exe = Path(target) / WINDOW_EXE
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
        try:
            subprocess.Popen([str(exe)], cwd=str(target), creationflags=flags, close_fds=True)
        except OSError:
            subprocess.Popen([str(exe)], cwd=str(target), creationflags=flags & ~subprocess.CREATE_BREAKAWAY_FROM_JOB, close_fds=True)
    else:
        subprocess.Popen([str(exe)], cwd=str(target), start_new_session=True, close_fds=True)


def clear_old(folder, current):
    """The downloaded copies of this version and older ones, removed (a newer one waiting to be installed stays)."""
    import updates
    folder = Path(folder)
    if not folder.is_dir():
        return
    for item in folder.iterdir():
        if item.is_dir() and updates.version_key(item.name) and not updates.newer(item.name, current):
            shutil.rmtree(item, ignore_errors=True)


def write_result(path, **result):
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({**result, "at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")


def read_result(path):
    """The last update's result once (then removed): {version, ok, error, at}, or None."""
    path = Path(path)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    path.unlink(missing_ok=True)
    return result


def main(argv):
    """RadiQ Player.exe --apply-update --source DIR --target DIR --version V [--result FILE] [--no-restart]: run by
    the window from the new version's unpacked copy."""
    def arg(name):
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None

    source, target, version, result = arg("--source"), arg("--target"), arg("--version"), arg("--result")
    log_path = Path(result).with_name("update.log") if result else None
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(text):
        if log_path:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")

    if not source or not target:
        log("--apply-update needs --source and --target")
        return 2
    log(f"updating {target} to {version} from {source}")
    ok, error = apply(source, target, log=log)
    if ok and note_installed_version(target, version):
        log(f"Apps & features now says {version}")
    write_result(result, version=version, ok=ok, error=error)
    log("done" if ok else f"not updated: {error}")
    if "--no-restart" not in argv:
        start_window(target)
    return 0 if ok else 1
