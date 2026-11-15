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


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN.append(self.headers.get("User-Agent"))
        import radiq_player_window as w
        answers = {"/github": GITHUB, "/same": {"version": w.APP_VERSION, "url": "https://example.com/radiq"},
                   "/manifest": {"version": "9.2", "url": "https://example.com/radiq.zip", "notes": "Faster."}}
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
    win.close()
    server.shutdown()
    passed = sum(bool(r) for r in results)
    print(f"\n{passed}/{len(results)} passed")
    shutil.rmtree(TEMP, ignore_errors=True)
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
