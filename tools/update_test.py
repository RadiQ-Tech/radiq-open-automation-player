"""Checking for updates (the window only; no engine): versions compared, GitHub's release and our own
JSON file read, the check against a local web server (port 9364: newer, the same, 404 as a private
repository gives, not JSON, nothing listening), and the window's daily check (shown at the bottom, once
a day, a skipped version not shown). The window's settings go to a temp folder.

    python tools/update_test.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "window"))
sys.path.insert(0, str(ROOT / "tools"))
TEMP = Path(tempfile.mkdtemp(prefix="radiq_update_"))
os.environ["APPDATA"] = str(TEMP)  # the window's settings (window.json) go here (Windows)
os.environ["LOCALAPPDATA"] = str(TEMP / "local")  # ...and the downloaded updates (updater.updates_dir)
os.environ["HOME"] = str(TEMP)  # ...and here on macOS and Linux (Path.home())
if hasattr(sys.stdout, "reconfigure"):  # "⬆" on a console that isn't UTF-8 (GitHub's Windows runner)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
from e2e_test import check  # noqa: E402

PORT = 9364
BASE = f"http://127.0.0.1:{PORT}"
GITHUB = {"tag_name": "v9.1.0", "html_url": "https://github.com/x/y/releases/tag/v9.1.0", "body": "- **New**: things",
          "assets": [{"name": "RadiQ-Player-macos.zip", "browser_download_url": "https://dl/mac.zip"},
                     {"name": "RadiQ-Player-windows.zip", "browser_download_url": "https://dl/windows.zip"},
                     {"name": "RadiQ-Player-linux.zip", "browser_download_url": "https://dl/linux.zip"}]}
SEEN = []
FILES = {}   # path -> bytes: the packages served


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN.append(self.headers.get("User-Agent"))
        import radiq_player_window as w
        answers = {"/github": GITHUB, "/same": {"version": w.APP_VERSION, "url": "https://example.com/radiq"},
                   "/manifest": {"version": "9.2", "url": "https://example.com/radiq.zip", "notes": "Faster."}}
        if self.path in FILES:
            data = FILES[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/bad":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<html>not json</html>")
            return
        if self.path not in answers:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"message": "Not Found"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(answers[self.path]).encode())

    def log_message(self, *args):
        pass


def fake_package(folder, version):
    """A RadiQ Player package as the release zip holds it: RadiQ Player/{RadiQ Player.exe, radiq-engine.exe,
    _internal/..., README.txt}."""
    root = Path(folder) / "RadiQ Player"
    (root / "_internal").mkdir(parents=True)
    (root / "RadiQ Player.exe").write_text(f"window {version}")
    (root / "radiq-engine.exe").write_text(f"engine {version}")
    (root / "_internal" / "python312.dll").write_text(f"python {version}")
    (root / "_internal" / f"only-in-{version}.txt").write_text(version)
    (root / "README.txt").write_text(f"RadiQ Player {version}")
    return root


def zip_of(folder):
    import zipfile
    out = Path(str(folder) + ".zip")
    with zipfile.ZipFile(out, "w") as z:
        for path in Path(folder).rglob("*"):
            z.write(path, Path("RadiQ Player") / path.relative_to(folder))
    return out


def installing_checks(results):
    """Installing in place (updater.py): download and check, unpack, put in place once nothing is in use (a running
    program waited for), the old version back when it fails, the window's --apply-update."""
    import subprocess
    import zipfile
    import updater
    work = TEMP / "install"
    new = fake_package(work / "new", "9.9.0")
    archive = zip_of(new)
    FILES["/pkg.zip"] = archive.read_bytes()
    FILES["/notzip.zip"] = b"not a zip" * 100
    evil = work / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../outside.txt", "x")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        seen = []
        got = updater.download(f"{BASE}/pkg.zip", work / "dl" / "package.zip", progress=lambda d, t: seen.append((d, t)))
        same = updater.sha512(got) == updater.sha512(archive)
        package = updater.unpack(got, work / "dl" / "files")
        refused = []
        for bad in (evil, ):
            try:
                updater.unpack(bad, work / "bad")
            except ValueError as e:
                refused.append(str(e))
        plain = work / "plain.zip"
        with zipfile.ZipFile(plain, "w") as z:
            z.writestr("song.mp3", "x")
        try:
            updater.unpack(plain, work / "plain-out")
        except ValueError as e:
            refused.append(str(e))
        try:
            updater.download(f"{BASE}/missing.zip", work / "dl" / "missing.zip")
        except OSError as e:
            refused.append(str(e))
        results.append(check("installing in place: the package downloaded (progress told), the same bytes; unpacked to the "
                             "folder with the two programs; a name outside the folder, a zip that isn't a package and a "
                             "missing file refused",
                             same and seen and seen[-1][0] == seen[-1][1] == archive.stat().st_size
                             and package.name == "RadiQ Player" and (package / "radiq-engine.exe").read_text() == "engine 9.9.0"
                             and len(refused) == 3 and "outside" in refused[0] and "isn't a RadiQ Player package" in refused[1]
                             and not (work / "outside.txt").exists(), (seen[-1:], refused)))

        # the installed player: its program and something else of the station's in the folder (never touched)
        target = fake_package(work / "installed", "9.8.0")
        (target / "my notes.txt").write_text("the station's")
        # a running program in it: a copy of Python as its RadiQ Player.exe, waiting
        (target / "RadiQ Player.exe").unlink()
        shutil.copy2(sys.executable, target / "RadiQ Player.exe")
        running = subprocess.Popen([str(target / "RadiQ Player.exe"), "-c", "import time; time.sleep(60)"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)
        # only Windows keeps a running program's file from being replaced (and only Windows updates in place)
        ok_busy, why_busy, untouched = None, None, True
        if sys.platform == "win32":
            ok_busy, why_busy = updater.apply(package, target, wait_seconds=2, log=lambda t: None)
            untouched = (target / "radiq-engine.exe").read_text() == "engine 9.8.0"
        running.kill()
        running.wait()
        ok, why = updater.apply(package, target, wait_seconds=10, log=lambda t: None)
        results.append(check("...put in place: waits while the old program runs (refused after its time, nothing changed), "
                             "then the new files in, files only in the old version gone, the old ones kept in .previous, "
                             "the station's own file left",
                             (ok_busy is False and "in use" in str(why_busy) and untouched or sys.platform != "win32")
                             and ok and why is None
                             and (target / "radiq-engine.exe").read_text() == "engine 9.9.0"
                             and (target / "_internal" / "only-in-9.9.0.txt").exists()
                             and not (target / "_internal" / "only-in-9.8.0.txt").exists()
                             and (target / ".previous" / "radiq-engine.exe").read_text() == "engine 9.8.0"
                             and (target / "my notes.txt").read_text() == "the station's", (why_busy, why)))

        # a copy that fails half way: the version before stays
        before = {p.name: p.read_text() for p in (target / "radiq-engine.exe", target / "README.txt")}
        newer = fake_package(work / "newer", "9.9.1")
        real_copytree = shutil.copytree

        def broken(*a, **k):
            raise OSError("the disk is full")
        updater.shutil.copytree = broken
        try:
            ok_fail, why_fail = updater.apply(newer, target, wait_seconds=5, log=lambda t: None)
        finally:
            updater.shutil.copytree = real_copytree
        after = {p.name: p.read_text() for p in (target / "radiq-engine.exe", target / "README.txt")}
        results.append(check("...a copy that fails half way: refused with why, the version before back in place, whole",
                             ok_fail is False and "disk is full" in str(why_fail) and after == before
                             and (target / "_internal" / "only-in-9.9.0.txt").exists(), (why_fail, after)))

        # the window's --apply-update (as the new version's copy runs it), its result read once
        target2 = fake_package(work / "installed2", "9.8.0")
        result = work / "updates" / "result.json"
        run = subprocess.run([sys.executable, str(ROOT / "window" / "radiq_player_window.py"), "--apply-update", "--source",
                              str(newer), "--target", str(target2), "--version", "9.9.1", "--result", str(result),
                              "--no-restart"], capture_output=True, timeout=60)
        told = updater.read_result(result)
        results.append(check("...the window's --apply-update: no window opened, the new version in place, the result left "
                             "for the reopened window (read once), a log",
                             run.returncode == 0 and (target2 / "radiq-engine.exe").read_text() == "engine 9.9.1"
                             and told and told.get("ok") is True and told.get("version") == "9.9.1"
                             and updater.read_result(result) is None and (work / "updates" / "update.log").exists(),
                             (run.returncode, run.stderr[-300:], told)))
        old_dl = updater.updates_dir() / "9.8.0"
        new_dl = updater.updates_dir() / "99.0.0"
        old_dl.mkdir(parents=True)
        new_dl.mkdir(parents=True)
        updater.clear_old(updater.updates_dir(), "9.9.0")
        results.append(check("...the downloads of this version and older cleared, a newer one waiting kept",
                             not old_dl.exists() and new_dl.exists(), (old_dl.exists(), new_dl.exists())))
        shutil.rmtree(new_dl, ignore_errors=True)
    finally:
        server.shutdown()
        server.server_close()
        SEEN.clear()   # the checks after count the update checks' requests only


def main():
    import updates
    from PyQt6.QtWidgets import QApplication
    results = []
    k, n = updates.version_key, updates.newer
    results.append(check("versions: 0.16.10 after 0.16.9, v1.0 after 0.99, 0.16 the same as 0.16.0, not a version refused",
                         n("0.16.10", "0.16.9") and n("v1.0", "0.99.0") and not n("0.16", "0.16.0") and not n("0.16.0", "0.16.1")
                         and k("abc") is None and not n("abc", "0.1"), (k("0.16.10"), k("v1.0"), k("0.16"))))
    info = updates.read_answer(GITHUB)
    want = {"win32": "https://dl/windows.zip", "darwin": "https://dl/mac.zip"}.get(sys.platform, "https://dl/linux.zip")
    results.append(check("GitHub's release: the version without v, this system's zip, the notes", info["version"] == "9.1.0"
                         and info["download"] == want and info["url"].endswith("v9.1.0") and "New" in info["notes"], info))
    no_assets = updates.read_answer({**GITHUB, "assets": []})
    own = updates.read_answer({"version": "9.2", "url": "https://example.com/radiq.zip"})
    results.append(check("no zips: the release page; our own file: its address", no_assets["download"] == GITHUB["html_url"]
                         and own["download"] == own["url"] == "https://example.com/radiq.zip", (no_assets, own)))
    s3 = {"version": "9.3.0", "release_date": "2026-12-01", "release_notes": ["One", "Two"],
          "download_url": "https://radiqdownloads.s3.amazonaws.com/radiqplayer/RadiQ-Player-9.3.0-windows.zip",
          "downloads": {"linux": "https://radiqdownloads.s3.amazonaws.com/radiqplayer/RadiQ-Player-9.3.0-linux.zip"},
          "checksum": "ab" * 64}
    radiq = updates.read_answer(s3)
    mine = s3["downloads"]["linux"] if sys.platform.startswith("linux") else s3["download_url"]
    results.append(check("RadiQ's update_metadata.json (S3, the default): the version, this system's zip, the notes as a list",
                         radiq["version"] == "9.3.0" and radiq["download"] == mine and radiq["notes"] == "- One\n- Two"
                         and updates.DEFAULT_ADDRESS.startswith("https://radiqdownloads.s3.amazonaws.com/radiqplayer/"), radiq))
    bad = []
    for payload in ({"version": "soon", "url": "https://x"}, {"version": "1.0"}, {"version": "1.0", "url": "file:///C:/x"}, [1]):
        try:
            updates.read_answer(payload)
            bad.append(None)
        except ValueError as e:
            bad.append(str(e))
    results.append(check("refused: no version, no address, not a web address, not an object", all(bad), bad))
    per_system = updates.read_answer({**s3, "checksums": {"windows": "CD" * 64, "linux": "ef" * 64, "macos": "01" * 64}})
    expected = {"win32": "cd" * 64, "darwin": "01" * 64}.get(sys.platform, "ef" * 64)
    results.append(check("the checksum to check the download against: this system's (checksums), else the zip's (checksum); "
                         "none from GitHub or our own file",
                         per_system["checksum"] == expected and (radiq["checksum"] == "ab" * 64 or sys.platform != "win32")
                         and info["checksum"] is None and own["checksum"] is None, (per_system["checksum"], radiq["checksum"])))
    base = "https://radiqdownloads.s3.amazonaws.com/radiqplayer/RadiQ-Player-9.3.0"
    setups = {"windows": f"{base}-windows-setup.exe", "macos": f"{base}-macos.dmg", "linux": f"{base}-linux.deb"}
    with_setups = updates.read_answer({**s3, "installers": setups})
    only_windows = updates.read_answer({**s3, "installers": {"windows": setups["windows"]}})
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    results.append(check("this system's installer read too (a Mac or Linux PC's Download opens it): none when it has none, "
                         "nor from an older metadata, GitHub or our own file",
                         with_setups["installer"] == setups[system] and with_setups["download"] == radiq["download"]
                         and (only_windows["installer"] is None) == (system != "windows")
                         and radiq["installer"] is None and info["installer"] is None and own["installer"] is None,
                         (with_setups["installer"], only_windows["installer"])))
    installing_checks(results)

    server = ThreadingHTTPServer(("127.0.0.1", PORT), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = QApplication(sys.argv)
    import theme
    theme.use("dark")
    app.setStyleSheet(theme.stylesheet())
    import radiq_player_window as w
    checker = updates.UpdateCheck(w.APP_VERSION)

    def fetch(address):
        out = []
        checker.check(address, lambda i, e: out.append((i, e)))
        end = time.time() + 20
        while not out and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        return out[0] if out else (None, "no answer")

    got = {path: fetch(BASE + path) for path in ("/github", "/same", "/manifest", "/missing", "/bad")}
    results.append(check("fetched: GitHub's newer release, our own file; the same version isn't newer",
                         got["/github"][0] and got["/github"][0]["version"] == "9.1.0" and got["/manifest"][0]["version"] == "9.2"
                         and got["/same"][0] and not n(got["/same"][0]["version"], w.APP_VERSION), {p: g[0] and g[0]["version"] for p, g in got.items()}))
    results.append(check("it says who asks (GitHub needs a User-Agent)", SEEN and SEEN[0] == f"RadiQ-Player/{w.APP_VERSION}", SEEN[:1]))
    results.append(check("404 (nothing published, or not public): said so; not JSON: said so",
                         "isn't public" in (got["/missing"][1] or "") and "isn't release information" in (got["/bad"][1] or ""),
                         (got["/missing"][1], got["/bad"][1])))
    info, error = fetch(f"http://127.0.0.1:{PORT - 1}/nothing")
    results.append(check("nothing listening: an error, no crash", info is None and bool(error), error))

    # the window: once a day, quietly
    for kind in ("warning", "information", "question"):
        setattr(w.QMessageBox, kind, staticmethod(lambda *a, k=kind: print("MESSAGE", k, a[1:]) or w.QMessageBox.StandardButton.Yes))
    w.StudioWindow.start_engine = lambda self: None  # never start a real engine (it would take port 9310)
    win = w.StudioWindow("http://127.0.0.1:9", )  # no engine there
    win.save_window_settings({**win.window_settings, "update_address": BASE + "/github", "last_update_check": ""})

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
    win.daily_update_check()
    pump(1.5)
    saved = json.loads((w.engine_data_dir() / "window.json").read_text(encoding="utf-8"))
    today = datetime.now().strftime("%Y-%m-%d")
    results.append(check("the daily check: shown at the bottom (9.1.0 is out), the day saved", not win.update_button.isHidden()
                         and "9.1.0" in win.update_button.text() and saved.get("last_update_check") == today,
                         (win.update_button.text(), saved.get("last_update_check"))))
    count = len(SEEN)
    win.daily_update_check()
    pump(1.0)
    results.append(check("not again the same day", len(SEEN) == count, len(SEEN) - count))
    win.update_button.hide()
    win.save_window_settings({**win.window_settings, "last_update_check": "", "skipped_version": "9.1.0"})
    win.daily_update_check()
    pump(1.5)
    results.append(check("a skipped version isn't shown", win.update_button.isHidden() and len(SEEN) == count + 1, win.update_button.text()))
    win.save_window_settings({**win.window_settings, "last_update_check": "", "skipped_version": "", "check_updates": False})
    win.daily_update_check()
    pump(1.0)
    results.append(check("turned off: not checked", len(SEEN) == count + 1, len(SEEN)))
    # a new version shown at the top right too; installing in place: downloaded, checked, ready to install
    import updater
    import hashlib
    win.save_window_settings({**win.window_settings, "check_updates": True})
    updater.can_install = lambda info=None: True   # as the installed Windows player
    good = {"version": "9.9.0", "download": BASE + "/pkg.zip", "url": BASE + "/pkg.zip", "notes": "- New",
            "checksum": hashlib.sha512(FILES["/pkg.zip"]).hexdigest()}
    win.found_update(good)
    win.resize(1200, 700)
    win.show()
    app.processEvents()
    box = win.menuBar().cornerWidget(w.Qt.Corner.TopRightCorner)
    corner = (win.update_corner.isVisibleTo(win), win.update_corner.text(),
              box is not None and box.width() > 80 and win.update_corner.width() > 80   # really drawn, not 0 wide
              and box.geometry().right() > win.menuBar().width() - 60)                  # at the right end
    dialog = w.UpdateDialog(win, good)
    first = dialog.go.text()
    dialog.go.click()
    end = time.time() + 20
    while time.time() < end and dialog.package is None and not dialog.go.text().startswith("Try"):
        app.processEvents()
        time.sleep(0.05)
    ready = (dialog.go.text(), dialog.bar.format(), dialog.later.text(), dialog.package is not None and (dialog.package / "radiq-engine.exe").exists())
    again = w.UpdateDialog(win, good)   # opened again later: ready at once (Install later)
    kept = again.go.text()
    wrong = dict(good, version="9.9.5", checksum="00" * 64)
    bad = w.UpdateDialog(win, wrong)
    bad.go.click()
    end = time.time() + 20
    while time.time() < end and not bad.go.text().startswith("Try"):
        app.processEvents()
        time.sleep(0.05)
    results.append(check("a new version: Update to 9.9.0 at the menu bar's top right; Download and install: downloaded, "
                         "checked, ready (Install now, Install later), ready at once when opened again; a download that "
                         "isn't the published file refused (Try again)",
                         corner == (True, "Update to 9.9.0", True) and first == "Download and install"
                         and ready == ("Install now", "Downloaded and checked", "Install later", True) and kept == "Install now"
                         and "checksum differs" in bad.hint.text() and bad.package is None,
                         (corner, first, ready, kept, bad.hint.text())))
    win.close()
    server.shutdown()
    passed = sum(bool(r) for r in results)
    print(f"\n{passed}/{len(results)} passed")
    shutil.rmtree(TEMP, ignore_errors=True)
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
