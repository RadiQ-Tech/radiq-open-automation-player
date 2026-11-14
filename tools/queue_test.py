"""The queue, the Files tab and the Log tab, against the engine (--device null, port 9358, a temp data
folder). Engine: a folder added as its songs in order, a queued song played now (from a stop and over
another), the log read and read on from where it ended, a line from the window. Window (hidden): files
dropped where they belong in the queue, ▶ and ■ in a row, the Files tab listing a folder and searching
its subfolders, songs dragged out as files, the Log tab showing the window opening and songs on air, closing the window closing the engine (when set).

    python tools/queue_test.py [--log]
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9358
API = f"http://127.0.0.1:{PORT}/api"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def names(queue):
    return [Path(q["file"]).name for q in queue]


def engine_checks(media, results):
    album = media / "album"
    (album / "cd2").mkdir(parents=True)
    tone(album / "02 b.wav", 2.0, rate=48000)
    tone(album / "01 a.wav", 2.0, rate=48000)
    tone(album / "cd2" / "03 c.wav", 2.0, rate=48000)
    (album / "cover.jpg").write_bytes(b"not audio")
    (media / "empty").mkdir()
    for name in ("x", "y", "z"):
        tone(media / f"{name}.wav", 30.0, rate=48000)

    code, answer = call("POST", "/queue", {"files": [str(album)]})
    queue = call("GET", "/queue")[1]
    results.append(check("a folder is added as its songs, subfolders too, in name order (not the picture)",
                         code == 200 and names(queue) == ["01 a.wav", "02 b.wav", "03 c.wav"], names(queue)))
    code, answer = call("POST", "/queue", {"files": [str(media / "empty")]})
    results.append(check("a folder with no songs is refused", code == 400, answer.get("error")))
    call("POST", "/queue/clear", {})

    call("POST", "/queue", {"files": [str(media / n) for n in ("x.wav", "y.wav", "z.wav")]})
    queue = call("GET", "/queue")[1]
    z = queue[2]["id"]
    code, answer = call("POST", f"/queue/{z}/play", {})
    time.sleep(0.6)
    status = call("GET", "/status")[1]
    results.append(check("a queued song played now from a stop: it is on air, the others wait in order",
                         code == 200 and (status.get("now_playing") or {}).get("id") == z and status.get("state") == "playing"
                         and names(call("GET", "/queue")[1]) == ["x.wav", "y.wav"], (status.get("now_playing") or {}).get("title")))
    y = call("GET", "/queue")[1][1]["id"]
    call("POST", f"/queue/{y}/play", {})
    time.sleep(0.8)
    status = call("GET", "/status")[1]
    results.append(check("...and another over it: it fades out, the new one is on air",
                         (status.get("now_playing") or {}).get("id") == y and names(call("GET", "/queue")[1]) == ["x.wav"],
                         (status.get("now_playing") or {}).get("title")))
    code, answer = call("POST", "/queue/999999/play", {})
    results.append(check("a song not in the queue: 404", code == 404, answer.get("error")))

    code, log = call("GET", "/log?limit=50")
    texts = [line["text"] for line in log.get("lines", [])]
    results.append(check("the log: its lines with their times (the engine starting, songs on air, played by hand)",
                         code == 200 and any("on air: z" in t for t in texts) and any("played now by hand" in t for t in texts)
                         and all(line.get("time") for line in log["lines"]), texts[-3:]))
    end = log.get("end")
    call("POST", "/log", {"message": "test line"})
    code, more = call("GET", f"/log?after={end}")
    results.append(check("read on from where it ended: only the new line", [line["text"] for line in more["lines"]] == ["window: test line"],
                         more["lines"]))
    code, answer = call("POST", "/log", {})
    results.append(check("a window line without a message is refused", code == 400, answer.get("error")))
    call("POST", "/stop")
    call("POST", "/queue/clear", {})


def window_checks(media, appdata, engine, results):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["APPDATA"] = str(appdata)
    (appdata / "RadiQ Player").mkdir(parents=True)
    (appdata / "RadiQ Player" / "window.json").write_text(json.dumps({"show_splash": False}))
    sys.path.insert(0, str(ROOT / "window"))
    import radiq_player_window as w
    import theme
    theme.use("dark")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.stylesheet())
    w.StudioWindow.start_engine = lambda self: None  # never start a real engine (it would take port 9310)
    window = w.StudioWindow(f"http://127.0.0.1:{PORT}", None, w.options.load_window_settings(appdata / "RadiQ Player" / "window.json"))

    def wait(condition, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        return False

    results.append(check("the Queue and Files tabs open first; Log beside Queue, Files before Library",
                         window.tabs.tabText(window.tabs.currentIndex()) == "Queue" and window.tabs.tabText(1) == "Log"
                         and window.side_tabs.tabText(window.side_tabs.currentIndex()) == "Files" and window.side_tabs.tabText(1) == "Library"))

    # drops: at the end, before the first, between two
    call("POST", "/queue", {"files": [str(media / "x.wav"), str(media / "y.wav")]})
    window.refresh_lists()
    wait(lambda: len(getattr(window, "queue_rows", [])) == 2)
    window.queue_dropped([str(media / "z.wav")], 2)
    wait(lambda: len(call("GET", "/queue")[1]) == 3)
    window.refresh_lists()
    wait(lambda: len(window.queue_rows) == 3)
    window.queue_dropped([str(media / "album" / "01 a.wav")], 0)
    wait(lambda: len(call("GET", "/queue")[1]) == 4)
    window.refresh_lists()
    wait(lambda: len(window.queue_rows) == 4)
    window.queue_dropped([str(media / "album")], 2)
    wait(lambda: len(call("GET", "/queue")[1]) == 7)
    order = names(call("GET", "/queue")[1])
    results.append(check("dropped at the end, at the top, and a folder between the 2nd and 3rd",
                         order == ["01 a.wav", "x.wav", "01 a.wav", "02 b.wav", "03 c.wav", "y.wav", "z.wav"], order))

    # ▶ in the second row plays it now; then the song on air is the first row, with ■
    window.refresh_lists()
    wait(lambda: len(window.queue_rows) == 7)
    second = window.queue_rows[1]["id"]
    window.queue_cell_clicked(1, 1)
    wait(lambda: (call("GET", "/status")[1].get("now_playing") or {}).get("id") == second)
    window.refresh_status()
    wait(lambda: (window.status.get("now_playing") or {}).get("id") == second)
    window.refresh_lists()
    wait(lambda: window.queue_rows and "on_air" in window.queue_rows[0])
    top = window.queue_list.item(0, 2)
    results.append(check("▶ plays that song now; it shows first, ON AIR, with ■",
                         "on_air" in window.queue_rows[0] and top is not None and top.text() == "ON AIR"
                         and window.queue_rows[0]["on_air"].get("id") == second))
    call("POST", "/stop")

    # the Files tab: a folder's songs; a search through its subfolders; songs drag out as files
    files = window.file_browser
    files.go_to(str(media / "album"))
    wait(lambda: files.files.rowCount() == 2)
    listed = [files.files.item(r, 0).text() for r in range(files.files.rowCount())]
    results.append(check("Files: a folder's songs (not its picture, not its subfolder's)", listed == ["01 a.wav", "02 b.wav"], listed))
    files.search.setText("03")
    files.run_search()
    wait(lambda: files.files.rowCount() == 1 and "found" in files.where.text())
    found = [files.files.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(files.files.rowCount())]
    results.append(check("Files: a search finds a song in a subfolder", [Path(f).resolve() for f in found] == [(media / "album" / "cd2" / "03 c.wav").resolve()], files.where.text()))
    files.files.selectAll()
    mime = files.files.mimeData(files.files.selectedItems())
    dragged = [Path(u.toLocalFile()) for u in mime.urls()]
    results.append(check("songs drag out of Files as files", [d.resolve() for d in dragged] == [(media / "album" / "cd2" / "03 c.wav").resolve()], dragged))
    results.append(check("the Library's table drags out as files too (the same kind of table)",
                         isinstance(window.library_table, w.browser.PathTable) and window.library_table.dragEnabled()))

    # the Log tab: the window opening, songs on air (newest first)
    window.refresh_lists()
    wait(lambda: any("window: opened" in x for _, x in window.log_lines) and window.log_table.rowCount() > 0, 6.0)
    first_rows = [window.log_table.item(r, 1).text() for r in range(min(5, window.log_table.rowCount()))]
    texts = [x for _, x in window.log_lines]
    results.append(check("Log: the window opening and the songs on air are there, newest first",
                         any("window: opened" in t for t in texts) and any(t.startswith("on air:") for t in texts)
                         and window.log_table.item(0, 1).text() == texts[-1], first_rows))
    window.log_filter.setCurrentIndex(window.log_filter.findData("air"))
    shown = [window.log_table.item(r, 1).text() for r in range(window.log_table.rowCount())]
    results.append(check("Log: 'On air' shows only what played", shown and all(window.log_kind(t) == "air" for t in shown), shown[:3]))
    tabs = [window.side_tabs.tabText(i) for i in range(window.side_tabs.count())]
    results.append(check("no Played tab on the right (it is in the Log)", "Played" not in tabs, tabs))
    window.log_filter.setCurrentIndex(window.log_filter.findData("played"))
    wait(lambda: window.log_table.rowCount() > 0, 6.0)
    titles = [window.log_table.item(r, 1).text() for r in range(window.log_table.rowCount())]
    heads = [window.log_table.horizontalHeaderItem(c).text() for c in range(window.log_table.columnCount())]
    played = call("GET", "/played?limit=200")[1]
    results.append(check("Log: 'Played' shows the play log, newest first, with the event column",
                         heads == ["Started", "Title", "Event"] and titles and titles == [p["title"] for p in played][:len(titles)],
                         (heads, titles[:3])))
    window.log_search.setText("zzz-nothing")
    results.append(check("Log: 'Played' is searched too", window.log_table.rowCount() == 0, window.log_table.rowCount()))
    window.log_search.setText("")
    window.log_filter.setCurrentIndex(window.log_filter.findData("all"))
    results.append(check("Log: back to everything", window.log_table.columnCount() == 2
                         and window.log_table.horizontalHeaderItem(1).text() == "What happened", window.log_table.columnCount()))

    # Options › General › Ask first: off by default (Clear at once); on, it asks (No keeps the queue)
    asked = []
    real_question = w.QMessageBox.question
    w.QMessageBox.question = lambda *args, **kw: (asked.append(args[1]), w.QMessageBox.StandardButton.No)[1]
    results.append(check("Ask first: Stop, Clear and Delete event are off by default",
                         [window.window_settings.get(k) for k in ("confirm_stop", "confirm_clear_queue", "confirm_delete_event")] == [False] * 3))
    call("POST", "/queue", {"files": [str(media / "y.wav")]})
    window.clear_queue()
    wait(lambda: not call("GET", "/queue")[1], 4.0)
    results.append(check("...Clear the queue: done without asking", not call("GET", "/queue")[1] and not asked, asked))
    call("POST", "/queue", {"files": [str(media / "y.wav")]})
    window.window_settings["confirm_clear_queue"] = True
    window.clear_queue()
    time.sleep(0.5)
    results.append(check("...turned on: it asks, and No keeps the queue", asked == ["Clear the queue"] and len(call("GET", "/queue")[1]) == 1, asked))
    w.QMessageBox.question = real_question
    call("POST", "/queue/clear", {})

    # closing the window: with the setting off the engine plays on; on (the default), it closes too
    results.append(check("closing the engine with the window is on by default", window.window_settings.get("engine_with_window") is True))
    window.timer.stop()
    window.lists_timer.stop()
    window.window_settings["engine_with_window"] = False
    window.close()
    time.sleep(1.0)
    alive = True
    try:
        call("GET", "/status")
    except Exception:
        alive = False
    results.append(check("setting off: closing the window leaves the engine running", alive))
    window.window_settings["engine_with_window"] = True
    window.show()  # closed already: shown again so it can be closed again
    window.close()
    try:
        code = engine.wait(10)
    except subprocess.TimeoutExpired:
        code = None
    results.append(check("setting on: closing the window closes the engine", code == 0, f"exit code {code}"))


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_queue_"))
    media = work / "media"
    media.mkdir()
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"crossfade_seconds": 0, "resume_on_start": False, "normalize_loudness": False}),
                                      encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        for _ in range(100):
            try:
                call("GET", "/status")
                break
            except Exception:
                time.sleep(0.1)
        engine_checks(media, results)
        window_checks(media, work / "appdata", engine, results)
    finally:
        engine.kill()
        engine.wait()
        if "--log" in sys.argv:
            print((data / "engine.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    sys.stdout.flush()
    os._exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
