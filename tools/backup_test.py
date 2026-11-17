"""Backups of the data folder and restoring them (port 9342, --device null, a temp data folder and backup folder):
made by hand (what's in it, what's left out), with media, another folder, the list, a restore staged and put in
place at the next start (the safety backup first), a damaged backup refused; Options › Backup in the window
(offscreen): the list, Back up now, the folder saved, Restore… restarting the engine and the window told.

    python tools/backup_test.py [engine.exe]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check  # noqa: E402

PORT = 9342
ROOT = Path(__file__).resolve().parent.parent
DATA_NAME = "RadiQ Player (development)"
KEEP = []


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api{path}", data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def start(data):
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        try:
            if call("GET", "/status")[0] == 200:
                return engine
        except OSError:
            pass
        time.sleep(0.1)
    return engine


def stop(engine):
    try:
        call("POST", "/quit", {})
    except OSError:
        pass
    try:
        engine.wait(10)
    except subprocess.TimeoutExpired:
        engine.kill()


def event_names():
    return [e["name"] for e in call("GET", "/events")[1]]


def window_checks(appdata, data, results, engine_box):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["APPDATA"] = str(appdata)
    (appdata / DATA_NAME).mkdir(parents=True)
    (appdata / DATA_NAME / "window.json").write_text(json.dumps({"show_splash": False}))
    sys.path.insert(0, str(ROOT / "window"))
    import radiq_player_window as w
    import theme
    theme.use("dark")
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication(sys.argv)
    w.StudioWindow.start_engine = lambda self: None
    w.window_at_logon = lambda name=None: False
    w.set_window_at_logon = lambda on, name=None: None
    w.StudioWindow.set_start_with_windows = lambda self, on: self.start_with_windows.setChecked(False)
    w.StudioWindow.show_start_with_windows = lambda self: self.start_with_windows.setChecked(False)
    told = []
    QMessageBox.warning = lambda parent, title, text, *a, **k: told.append(text)
    QMessageBox.information = lambda parent, title, text, *a, **k: told.append(text)
    QMessageBox.question = lambda *a, **k: QMessageBox.StandardButton.Yes
    window = w.StudioWindow(f"http://127.0.0.1:{PORT}", None, w.options.load_window_settings(appdata / DATA_NAME / "window.json"))
    restarted, reopened = [], []

    def restart(ask=True):   # as the window does: the engine quits, and starts again a few seconds later
        from PyQt6.QtCore import QTimer
        restarted.append(ask)
        stop(engine_box[0])
        QTimer.singleShot(3000, lambda: engine_box.__setitem__(0, start(data)))

    window.restart_engine = restart
    window.reopen = lambda: reopened.append(True)

    def pump(condition, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.03)
        return False

    pump(lambda: getattr(window, "engine_up", False), 8.0)
    dialog = w.options.OptionsDialog(window, "Backup")
    count = len(call("GET", "/backups")[1]["backups"])
    shown = pump(lambda: dialog.backups is not None and dialog.backup_table.rowCount() == count)
    results.append(check("Options › Backup: the backups listed (made, why, files, size), the folder and the daily tick",
                         shown and dialog.page_title.text() == "Backup" and dialog.backup_daily.isChecked()
                         and dialog.backup_table.item(0, 1).text() in ("By hand", "Before a restore", "By hand (with media)"),
                         (count, dialog.backup_table.rowCount())))
    dialog.make_backup()
    more = pump(lambda: dialog.backup_table.rowCount() == count + 1 and "Backed up" in dialog.backup_note.text(), 15.0)
    results.append(check("...Back up now: one more in the list", more, dialog.backup_note.text()))
    dialog.backup_table.selectRow(dialog.backup_table.rowCount() - 1)   # the oldest: before "Window event" was added
    oldest = dialog.backup_table.item(dialog.backup_table.rowCount() - 1, 0).data(0x0100)
    call("POST", "/events", {"name": "Window event", "time": "22:22", "files": ["x.mp3"]})
    dialog.restore_backup()
    back = pump(lambda: restarted and bool(reopened), 40.0)
    names = event_names() if back else []
    results.append(check("...Restore…: staged, the engine restarted, starting from the backup; the window told and offered "
                         "to open again", back and restarted == [False] and "Window event" not in names and not told,
                         (restarted, reopened, names, told, oldest)))
    KEEP.append(dict(locals()))


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_backup_"))
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"resume_on_start": False}), encoding="utf-8")
    (data / "online").mkdir()
    (data / "online" / "plays.json").write_text("[]", encoding="utf-8")
    (data / "voicetracks").mkdir()
    (data / "voicetracks" / "link.wav").write_bytes(b"RIFF....WAVE")
    results = []
    engine = start(data)
    box = [engine]
    try:
        call("POST", "/events", {"name": "Morning news", "time": "07:00", "files": ["news.mp3"]})
        info = call("GET", "/backups")[1]
        results.append(check("at first: none, the data folder's backups folder, daily on, no media",
                             info["backups"] == [] and Path(info["folder"]) == data / "backups" and info["daily"] is True
                             and info["include_media"] is False and info["last_restore"] is None, info))
        code, made = call("POST", "/backups/make", {})
        path = data / "backups" / made.get("name", "-")
        names = sorted(zipfile.ZipFile(path).namelist()) if path.exists() else []
        results.append(check("by hand: a zip with the settings and schedules, the play log's place, RadiQ Online's copy and "
                             "a manifest; no logs, locks or media",
                             code == 200 and made["reason"] == "manual" and "events.json" in names and "config.json" in names
                             and "online/plays.json" in names and "manifest.json" in names
                             and not any(n.endswith((".log", ".lock")) or n.startswith("voicetracks") for n in names), names))
        other = work / "elsewhere"
        code, info = call("POST", "/backups", {"folder": str(other), "daily": True, "include_media": True})
        _, media = call("POST", "/backups/make", {})
        in_other = sorted(zipfile.ZipFile(other / media["name"]).namelist()) if media.get("name") else []
        bad = call("POST", "/backups", {"folder": "relative/folder"})[0]
        results.append(check("another folder, with media: the voice tracks in it; a folder that isn't a full path refused",
                             code == 200 and Path(info["folder"]) == other and "voicetracks/link.wav" in in_other and bad == 400,
                             (code, in_other, bad)))
        call("POST", "/backups", {"folder": None, "daily": True, "include_media": False})
        # a restore: staged, then in place at the next start; a backup of the state then made first
        call("POST", "/events", {"name": "Added later", "time": "08:00", "files": ["later.mp3"]})
        broken = data / "backups" / "radiqplayer_backup_2026-01-01_000000.zip"
        broken.write_bytes(b"not a zip")
        refused = call("POST", "/backups/restore", {"name": broken.name})
        escape = call("POST", "/backups/restore", {"name": "../config.json"})[0]
        code, staged = call("POST", "/backups/restore", {"name": made["name"]})
        before = call("GET", "/backups")[1]["backups"]
        results.append(check("a restore staged (a damaged backup or another file refused), a backup of the state now made "
                             "first", code == 200 and staged.get("restart") is True and refused[0] == 400 and escape == 400
                             and any(b["reason"] == "before restore" for b in before)
                             and (data / "restore_pending.json").exists(), (code, staged, refused, escape)))
        broken.unlink()
        stop(engine)
        engine = box[0] = start(data)
        info = call("GET", "/backups")[1]
        results.append(check("...at the next start the backup's files are back (the event added later gone), the result "
                             "kept", event_names() == ["Morning news"] and info["last_restore"]["ok"] is True
                             and info["last_restore"]["name"] == made["name"] and not (data / "restore_pending.json").exists(),
                             (event_names(), info["last_restore"])))
        window_checks(work / "appdata", data, results, box)
    finally:
        stop(box[0])
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.stdout.flush()
    os._exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
