"""The Windows installer (tools/installer.iss, tools/make_installer.py), installed for real on this PC into a temp
folder and removed again (ports 9330 and 9329, --device null, temp data folders):

    python tools/installer_test.py [--setup SETUP.exe | --package FOLDER]

    --setup    an installer already made (else one is made from --package, default dist/RadiQ Player)

Installed without admin rights: the program's files, the Start menu shortcut, Apps & features (version, folder), no
Run entry written (Windows Defender took a setup doing that for malware); installing again over a running player
closes it (a development engine from cargo's target folder is left alone); updater.note_installed_version after an
update in place; the window's follow_logon_entry (on a test key, not Windows' Run key: the installed copy takes
Start with Windows over, an unzipped copy only a dead entry); removed: the folder (with what updates added), the
shortcut, Apps & features, another copy's Run entry kept. The Run entries the test changes are put back as they were;
it never writes one naming a program in a temp folder.

It refuses to run when RadiQ Player is installed on this PC (it would replace that install), and when a player is open.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "window"))
from e2e_test import EXE, check  # noqa: E402
import make_installer  # noqa: E402
import updater  # noqa: E402

import winreg  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PORT, DEV_PORT = 9330, 9329
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
ENTRIES = ("RadiQ Player Window", "RadiQ Player Engine")
SHORTCUT = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "RadiQ Player.lnk"


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def run_value(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def set_run_value(name, value):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def installed_entry():
    """Apps & features' entry for RadiQ Player: {name: value}, or None."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, updater.UNINSTALL_KEY) as key:
            values, i = {}, 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, i)
                except OSError:
                    return values
                values[name] = value
                i += 1
    except OSError:
        return None


def players_running():
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout.lower()
    return [n for n in ('"radiq player.exe"', '"radiq-engine.exe"') if n in out]


def engine_up(port, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def setup_run(setup, *args, log=None):
    command = [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", *args] + ([f"/LOG={log}"] if log else [])
    return subprocess.run(command, timeout=300).returncode


def wait_until(test, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        if test():
            return True
        time.sleep(0.5)
    return test()


def following(app):
    """radiq_player_window.follow_logon_entry as the installed copy and as an unzipped one, on a test key."""
    import radiq_player_window as w
    test_key = r"Software\RadiQ Player installer test\Run"
    saved = (w.RUN_KEY, getattr(sys, "frozen", None), sys.executable)
    winreg.CreateKey(winreg.HKEY_CURRENT_USER, test_key).Close()

    def value():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_key) as key:
            return winreg.QueryValueEx(key, "RadiQ Player Window")[0]

    def write(text):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_key, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "RadiQ Player Window", 0, winreg.REG_SZ, text)

    there = Path(tempfile.mkdtemp(prefix="radiq_other_copy_"))
    (there / "RadiQ Player.exe").write_bytes(b"x")
    other = f'"{there / "RadiQ Player.exe"}"'
    try:
        w.RUN_KEY = test_key
        sys.frozen = True
        sys.executable = str(app / "RadiQ Player.exe")
        write(other)
        installed = w.follow_logon_entry("RadiQ Player Window") and value() == f'"{app / "RadiQ Player.exe"}"'
        again = not w.follow_logon_entry("RadiQ Player Window")
        sys.executable = str(there.parent / "unzipped" / "RadiQ Player.exe")   # not the installed copy
        write(other)
        kept = not w.follow_logon_entry("RadiQ Player Window") and value() == other
        write(r'"C:\Gone RadiQ copy\RadiQ Player.exe"')
        dead = w.follow_logon_entry("RadiQ Player Window") and value() == f'"{sys.executable}"'
        return check("Start with Windows: the installed copy takes it over, an unzipped copy only a dead one",
                     installed and again and kept and dead, f"{installed} {again} {kept} {dead}")
    finally:
        w.RUN_KEY, frozen, sys.executable = saved[0], saved[1], saved[2]
        if frozen is None:
            del sys.frozen
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_key)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\RadiQ Player installer test")
        shutil.rmtree(there, ignore_errors=True)


def main():
    if installed_entry() is not None:
        sys.exit("RadiQ Player is installed on this PC (Apps & features): this test would replace it. Remove it first.")
    if players_running():
        sys.exit(f"RadiQ Player is running ({', '.join(players_running())}): close it first (the test closes players).")
    work = Path(tempfile.mkdtemp(prefix="radiq_installer_"))
    app = work / "RadiQ Player"
    saved = {name: run_value(name) for name in ENTRIES}
    results, procs = [], []
    try:
        setup = Path(arg("--setup")) if arg("--setup") else None
        if setup is None:
            package = Path(arg("--package") or ROOT / "dist" / "RadiQ Player")
            print(f"Making the installer from {package}...", flush=True)
            setup = make_installer.build(package, work / "setup")
        results.append(check("the installer is made", setup.is_file() and setup.name.endswith("-windows-setup.exe"),
                             f"{setup.name}, {setup.stat().st_size / 1e6:.0f} MB"))
        ver = setup.name.split("RadiQ-Player-")[1].split("-windows")[0]

        # an older unzipped copy started at logon: the installer leaves it (the window moves it when it opens)
        set_run_value("RadiQ Player Window", r'"C:\Old RadiQ copy\RadiQ Player.exe"')
        set_run_value("RadiQ Player Engine", None)
        code = setup_run(setup, f"/DIR={app}", "/MERGETASKS=!desktopicon", log=work / "install.log")
        results.append(check("installed without admin rights", code == 0, f"exit {code}"))
        files = [n for n in make_installer.PROGRAM if (app / n).exists()]
        results.append(check("the program's files", len(files) == len(make_installer.PROGRAM)
                             and (app / "_internal").is_dir() and any((app / "_internal").iterdir()), ", ".join(files)))
        results.append(check("an uninstaller", any(app.glob("unins*.exe"))))
        results.append(check("the Start menu shortcut", SHORTCUT.exists(), str(SHORTCUT)))
        entry = installed_entry() or {}
        results.append(check("Apps & features: RadiQ Player, its version and folder",
                             entry.get("DisplayName") == "RadiQ Player" and entry.get("DisplayVersion") == ver
                             and Path(entry.get("InstallLocation", "").rstrip("\\")) == app,
                             f"{entry.get('DisplayName')} {entry.get('DisplayVersion')} in {entry.get('InstallLocation')}"))
        window_entry = run_value("RadiQ Player Window")
        results.append(check("the installer writes no Run entries",
                             window_entry == r'"C:\Old RadiQ copy\RadiQ Player.exe"' and run_value("RadiQ Player Engine") is None,
                             window_entry))
        results.append(following(app))

        # installing again over a running player closes it; the development engine stays
        data, dev_data = work / "data", work / "dev-data"
        flags = subprocess.CREATE_NO_WINDOW
        installed_engine = subprocess.Popen([str(app / "radiq-engine.exe"), "--device", "null", "--data-dir", str(data),
                                             "--listen", f"127.0.0.1:{PORT}"], creationflags=flags)
        dev_engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(dev_data),
                                       "--listen", f"127.0.0.1:{DEV_PORT}"], creationflags=flags)
        procs += [installed_engine, dev_engine]
        up = engine_up(PORT) and engine_up(DEV_PORT)
        results.append(check("the installed engine and a development engine run", up))
        code = setup_run(setup, f"/DIR={app}", "/MERGETASKS=!desktopicon", log=work / "again.log")
        closed = wait_until(lambda: installed_engine.poll() is not None, 10)
        results.append(check("installed again over it: the running player closed", code == 0 and closed,
                             f"exit {code}, engine {'ended' if closed else 'still running'}"))
        results.append(check("the development engine left alone", dev_engine.poll() is None and engine_up(DEV_PORT, 3)))
        results.append(check("the files are there after the second install", (app / "radiq-engine.exe").is_file()
                             and (app / "_internal").is_dir()))
        results.append(check("the station's data folder kept", data.is_dir() and any(data.iterdir())))

        # an update in place: Apps & features follows it
        changed = updater.note_installed_version(app, "9.9.9")
        other = updater.note_installed_version(work / "elsewhere", "1.0.0")
        results.append(check("after an update in place Apps & features says its version",
                             changed and not other and (installed_entry() or {}).get("DisplayVersion") == "9.9.9"))

        # removed: what updates added goes too; another copy's Run entry stays
        (app / ".previous").mkdir(exist_ok=True)
        (app / ".previous" / "radiq-engine.exe").write_bytes(b"old")
        (app / "_internal" / "added-by-an-update.dll").write_bytes(b"x")
        set_run_value("RadiQ Player Engine", r'"C:\Another copy\radiq-engine.exe" --supervise')
        uninstaller = sorted(app.glob("unins*.exe"))[-1]
        code = subprocess.run([str(uninstaller), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=120).returncode
        gone = wait_until(lambda: not app.exists() and installed_entry() is None)
        results.append(check("removed: the folder with what updates added, Apps & features", code == 0 and gone,
                             f"exit {code}; folder {'gone' if not app.exists() else [p.name for p in app.iterdir()]}"))
        results.append(check("removed: the Start menu shortcut", wait_until(lambda: not SHORTCUT.exists(), 10)))
        results.append(check("removed: another copy's Start with Windows kept",
                             run_value("RadiQ Player Engine") == r'"C:\Another copy\radiq-engine.exe" --supervise'))
        results.append(check("the development engine still plays on", dev_engine.poll() is None))
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait()
        for name, value in saved.items():
            set_run_value(name, value)
        uninstaller = sorted(app.glob("unins*.exe")) if app.exists() else []
        if uninstaller and installed_entry() is not None:
            subprocess.run([str(uninstaller[-1]), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=120)
            wait_until(lambda: installed_entry() is None, 60)
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
