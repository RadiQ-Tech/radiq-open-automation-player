"""The queue, the Files tab and the Log tab, against the engine (--device null, port 9358, a temp data
folder). Engine: a folder added as its songs in order, a queued song played now (from a stop and over
another), the log read and read on from where it ended, a line from the window. Window (hidden): files
dropped where they belong in the queue, ▶ and ■ in a row, the Files tab listing a folder and searching
its subfolders, songs dragged out as files, the Log tab showing the window opening and songs on air, closing the window closing the engine (when set).

    python tools/queue_test.py [--log]
"""
import json
from datetime import datetime, timedelta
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
KEEP = []   # Qt objects kept alive until os._exit (see window_checks)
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
    repeat_checks(media, results)
    mute_checks(media, results)
    date_checks(media, results)
    block_checks(media, results)


def date_checks(media, results):
    """Timed events with a first and last day: an expired one stays listed but is never next; an end before the
    start is refused."""
    from datetime import date, timedelta
    soon = (datetime.now() + timedelta(minutes=2)).strftime("%H:%M:%S")
    yesterday, today = (date.today() - timedelta(days=1)).isoformat(), date.today().isoformat()
    code, expired = call("POST", "/events", {"name": "Old promo", "time": soon, "files": [str(media / "x.wav")], "end_date": yesterday})
    code2, current = call("POST", "/events", {"name": "This week", "time": soon, "files": [str(media / "x.wav")],
                                              "start_date": today, "end_date": (date.today() + timedelta(days=6)).isoformat()})
    status = call("GET", "/status")[1]
    results.append(check("an expired event (its last day yesterday) is kept but never next; one within its dates is",
                         code == 200 and code2 == 200 and (status.get("next_event") or {}).get("name") == "This week",
                         status.get("next_event")))
    code, answer = call("POST", "/events", {"name": "Backwards", "time": soon, "files": [], "start_date": today, "end_date": yesterday})
    results.append(check("...an end date before the start date is refused", code == 400, answer.get("error")))
    for event in (expired, current):
        if "id" in event:
            call("DELETE", f"/events/{event['id']}")


def block_checks(media, results):
    """Events at the same time play one after another in the list's order (hard and soft); an event can
    run at several times, each on its own days; one turned off doesn't run."""
    for name in ("b1", "b2", "b3"):
        tone(media / f"{name}.wav", 1.0, rate=48000)
    tone(media / "filler.wav", 4.0, rate=48000)
    at = (datetime.now() + timedelta(seconds=7)).strftime("%H:%M:%S")
    made = [call("POST", "/events", {"name": f"Hard {n}", "time": at, "files": [str(media / f"b{n}.wav")]})[1]["id"] for n in (1, 2, 3)]
    others = [e["id"] for e in call("GET", "/events")[1] if e["id"] not in made]
    code, answer = call("POST", "/events/order", {"ids": [made[2], made[0], made[1]] + others})
    order = [e["id"] for e in call("GET", "/events")[1]]
    results.append(check("events reordered: the list keeps the new order", code == 200 and order[:3] == [made[2], made[0], made[1]], answer))
    before = len(call("GET", "/played?limit=200")[1])
    time.sleep(7 + 4.5)
    plays = titles_since(before)
    results.append(check("three hard events at the same time play one after another in the list's order", plays == ["b3", "b1", "b2"], plays))
    for i in made:
        call("DELETE", f"/events/{i}")
    # soft: queued after the song, in the list's order too
    call("POST", "/queue", {"files": [str(media / "filler.wav")]})
    call("POST", "/play")
    at = (datetime.now() + timedelta(seconds=2)).strftime("%H:%M:%S")
    made = [call("POST", "/events", {"name": f"Soft {n}", "time": at, "hard": False, "files": [str(media / f"b{n}.wav")]})[1]["id"]
            for n in (1, 2, 3)]
    call("POST", "/events/order", {"ids": [made[1], made[2], made[0]]})
    before = len(call("GET", "/played?limit=200")[1])
    time.sleep(4.0 + 4.5)
    plays = titles_since(before)
    results.append(check("...soft ones too, after the song", plays[-3:] == ["b2", "b3", "b1"], plays))
    for i in made:
        call("DELETE", f"/events/{i}")
    call("POST", "/stop")
    call("POST", "/queue/clear", {})
    # several times, each with its days; off: no next start
    now = datetime.now()
    weekday = now.isoweekday()
    later = (now + timedelta(hours=3)).strftime("%H:%M:%S")
    sooner = (now + timedelta(minutes=30)).strftime("%H:%M:%S")
    tomorrow = weekday % 7 + 1
    code, made = call("POST", "/events", {"name": "Twice", "time": later, "days": [tomorrow], "files": [str(media / "b1.wav")],
                                          "more_times": [{"time": sooner, "days": [weekday]}, {"time": "25:00", "days": []}]})
    results.append(check("several times: a wrong one is refused", code == 400, made))
    code, made = call("POST", "/events", {"name": "Twice", "time": later, "days": [tomorrow], "files": [str(media / "b1.wav")],
                                          "more_times": [{"time": sooner, "days": [weekday]}]})
    event = next(e for e in call("GET", "/events")[1] if e["id"] == made["id"])
    results.append(check("...its next start is the soonest of its times on its days", sooner in (event.get("next_at") or "")
                         and event.get("more_times") == [{"time": sooner, "days": [weekday]}], event.get("next_at")))
    body = {k: event[k] for k in ("name", "time", "days", "more_times", "files")}
    call("PUT", f"/events/{made['id']}", dict(body, enabled=False))
    event = next(e for e in call("GET", "/events")[1] if e["id"] == made["id"])
    results.append(check("...turned off: kept, with no next start", event.get("enabled") is False and event.get("next_at") is None, event))
    call("DELETE", f"/events/{made['id']}")


def titles_since(count):
    """What started after the first `count` plays, oldest first."""
    played = call("GET", "/played?limit=200")[1]
    return [p["title"] for p in reversed(played)][count:]


def repeat_checks(media, results):
    for name in ("r1", "r2"):
        tone(media / f"{name}.wav", 1.5, rate=48000)
    code, answer = call("POST", "/repeat", {"value": "sometimes"})
    results.append(check("repeat: a wrong mode is refused", code == 400, answer.get("error")))
    # repeat track: the song on air again and again; Next goes on to the next song
    call("POST", "/repeat", {"value": "track"})
    before = len(call("GET", "/played?limit=200")[1])
    call("POST", "/queue", {"files": [str(media / "r1.wav"), str(media / "r2.wav")]})
    call("POST", "/play")
    time.sleep(4.0)
    status = call("GET", "/status")[1]
    plays = titles_since(before)
    results.append(check("repeat track: the song plays again and again (r2 waits)", status.get("repeat") == "track"
                         and len(plays) >= 3 and set(plays) == {"r1"} and "r2.wav" in names(call("GET", "/queue")[1]), plays))
    call("POST", "/next")
    time.sleep(0.6)
    status = call("GET", "/status")[1]
    results.append(check("...Next goes on to the next song", (status.get("now_playing") or {}).get("title") == "r2"
                         and "r1.wav" not in names(call("GET", "/queue")[1]), (status.get("now_playing") or {}).get("title")))
    call("POST", "/repeat", {"value": "off"})
    time.sleep(2.0)
    status = call("GET", "/status")[1]
    plays = titles_since(before)
    results.append(check("...turned off: it isn't played again", plays[-1] == "r2" and plays.count("r2") == 1
                         and not status.get("now_playing") and not call("GET", "/queue")[1], plays[-3:]))
    call("POST", "/stop")
    call("POST", "/queue/clear", {})
    # repeat playlist: each item played goes back to the end of the queue
    call("POST", "/repeat", {"value": "playlist"})
    before = len(call("GET", "/played?limit=200")[1])
    call("POST", "/queue", {"files": [str(media / "r1.wav"), str(media / "r2.wav")]})
    call("POST", "/play")
    time.sleep(6.6)
    plays = titles_since(before)
    results.append(check("repeat playlist: r1, r2, r1, r2... (each goes back to the end)", plays[:4] == ["r1", "r2", "r1", "r2"], plays))
    call("POST", "/repeat", {"value": "off"})
    call("POST", "/stop")
    call("POST", "/queue/clear", {})
    results.append(check("...the mode is kept in the settings", call("GET", "/status")[1].get("repeat") == "off"))


def mute_checks(media, results):
    call("POST", "/volume", {"value": 80})
    call("POST", "/queue", {"files": [str(media / "x.wav")]})
    call("POST", "/play")
    time.sleep(0.8)
    loud = max(call("GET", "/status")[1].get("level_db") or [-100])
    call("POST", "/mute", {"value": True})
    time.sleep(3.5)   # the meter falls 20 dB a second
    status = call("GET", "/status")[1]
    quiet = max(status.get("level_db") or [0])
    results.append(check("mute: this PC's output silent, the volume kept", status.get("muted") is True and status.get("volume") == 80
                         and loud > -40 and quiet <= -60 and status.get("state") == "playing", f"{loud} dB -> {quiet} dB"))
    call("POST", "/volume", {"value": 70})
    time.sleep(1.0)
    still = max(call("GET", "/status")[1].get("level_db") or [0])
    call("POST", "/mute", {"value": False})
    time.sleep(0.6)
    status = call("GET", "/status")[1]
    back = max(status.get("level_db") or [-100])
    results.append(check("...a volume change while muted stays muted; unmuted, it plays at the volume", still <= -60 and back > -40
                         and status.get("muted") is False and status.get("volume") == 70, f"{still} dB, then {back} dB"))
    call("POST", "/stop")
    call("POST", "/queue/clear", {})


# the window run from the source code keeps its data in the development folder (window_watchdog.DEVELOPMENT)
DATA_NAME = "RadiQ Player (development)"


def window_checks(media, appdata, engine, results):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["APPDATA"] = str(appdata)
    (appdata / DATA_NAME).mkdir(parents=True)
    (appdata / DATA_NAME / "window.json").write_text(json.dumps({"show_splash": False}))
    sys.path.insert(0, str(ROOT / "window"))
    import radiq_player_window as w
    import theme
    theme.use("dark")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.stylesheet())
    w.StudioWindow.start_engine = lambda self: None  # never start a real engine (it would take port 9310)
    # this PC's real start-at-logon entries are never touched: Options' Save applies Start with Windows
    w.window_at_logon = lambda name=None: False
    w.set_window_at_logon = lambda on, name=None: None
    w.StudioWindow.set_start_with_windows = lambda self, on: self.start_with_windows.setChecked(False)
    w.StudioWindow.show_start_with_windows = lambda self: self.start_with_windows.setChecked(False)
    window = w.StudioWindow(f"http://127.0.0.1:{PORT}", None, w.options.load_window_settings(appdata / DATA_NAME / "window.json"))
    results.append(check("the window's title has the version", window.windowTitle() == f"RadiQ Player {w.APP_VERSION}",
                         window.windowTitle()))
    # a dialog's own buttons (Add folder…) don't take Enter once clicked: Enter is OK, which keeps its colour
    app.installEventFilter(theme.DarkTitleBars(app))
    from PyQt6.QtTest import QTest
    folders = w.FoldersDialog(["a"])
    folders.show()
    app.processEvents()
    add = next(b for b in folders.findChildren(w.QPushButton) if b.text().strip().startswith("Add"))
    add.setFocus()
    app.processEvents()
    entered = []
    folders.accepted.connect(lambda: entered.append(True))
    QTest.keyClick(folders, Qt.Key.Key_Return)
    app.processEvents()
    ok_default = [b.text() for b in folders.findChildren(w.QPushButton) if b.isDefault()]
    folders.close()
    results.append(check("Music folders: after Add folder… is clicked, OK stays the default and Enter is OK",
                         entered == [True] and ok_default == ["OK"], (entered, ok_default)))
    # a music category: no folders yet says what to do; Remove only with a folder selected; Add folder… opens in
    # the music folders; OK without a name says so (it doesn't close)
    told = []
    real_info = w.QMessageBox.information
    w.QMessageBox.information = lambda *a, **k: told.append(a[2] if len(a) > 2 else "")
    category = w.CategoryDialog(music_folders=["D:/Music"])
    category.show()
    app.processEvents()
    first = (category.list.count() == 0 and category.list.hint.startswith("No folders yet"), category.remove_button.isEnabled(),
             category.start_folder())
    category.list.addItem("D:/Music/Bongo")
    category.list.setCurrentRow(0)
    selected_remove = category.remove_button.isEnabled()
    category.accept()
    still_open = category.isVisible() and bool(told) and "name" in told[0]
    w.QMessageBox.information = real_info
    category.close()
    results.append(check("Music category: no folders said, Remove only when one is selected, Add folder… in the music folders, a name asked",
                         first == (True, False, "D:/Music") and selected_remove and still_open, (first, selected_remove, told)))
    # Song rules: the song's name on one line (not a big title), and the editable Mood box's text lined up with
    # the other boxes (its typing part without the text boxes' padding)
    rules = w.SongRulesDialog([str(Path("D:/x") / ("a long song name " * 6 + ".mp3"))], {}, None, ["Love"])
    rules.show()
    app.processEvents()
    typing = rules.mood.lineEdit()
    title = rules.findChild(w.studio.ElidedLabel)
    rules.close()
    # Import cue points on a PC without RadioBOSS: nothing filled in, Import off until a file is chosen, and
    # closing it works (its own "done" was QDialog's: Close crashed the window)
    real_finder = w.cue_import.radioboss_database
    w.cue_import.radioboss_database = lambda: None
    importer = w.ImportCuesDialog(window)
    w.cue_import.radioboss_database = real_finder
    importer.show()
    app.processEvents()
    empty = importer.database.text() == "" and not importer.go.isEnabled()
    importer.database.setText(str(Path("C:/old pc/tracks.db")))
    chosen = importer.go.isEnabled()
    importer.reject()   # as Close does
    app.processEvents()
    results.append(check("Import cue points without RadioBOSS here: empty, Import off until a file is chosen; Close works",
                         empty and chosen and not importer.isVisible(), (empty, chosen)))
    results.append(check("Song rules: the name on one line (\"…\" when long), Mood's text lined up with the others",
                         title is not None and title.objectName() == "section" and typing.property("in_combo") is True
                         and "padding: 0" in typing.styleSheet(), (title and title.objectName(), typing.styleSheet())))
    # About and Ctrl+Q say what closing the window does, as set (the engine closes with it by default)
    kept = dict(window.window_settings)
    says = []
    for tray, closes in ((False, True), (False, False), (True, True)):
        window.window_settings.update(close_to_tray=tray, engine_with_window=closes)
        says.append(window.closing_says())
    window.window_settings.clear()
    window.window_settings.update(kept)
    results.append(check("About / shortcuts: closing the window says what it does (engine closes, plays on, tray)",
                         says == ["(the engine closes too: the music stops)", "(the engine plays on)",
                                  "(it goes to the tray; the music plays on)"], says))
    # Ads today: inactive until RadiQ Online is linked; a click on it then says why (and offers to link it)
    bar = window.side_tabs.tabBar()
    ads = window.ads_tab_index
    off_at_first = not bar.isTabEnabled(ads)
    shown_boxes = []
    real_exec = w.QMessageBox.exec
    w.QMessageBox.exec = lambda box: shown_boxes.append((box.windowTitle(), box.text(), box.informativeText(),
                                                         [b.text() for b in box.buttons()])) or 0
    window.show()
    app.processEvents()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(ads).center())
    for _ in range(5):
        app.processEvents()
    w.QMessageBox.exec = real_exec
    stayed = window.side_tabs.currentIndex() != ads
    window.show_online({"state": {"enabled": True, "connected": True}}, None)
    linked_on = bar.isTabEnabled(ads)
    window.side_tabs.setCurrentIndex(ads)
    window.show_online({"state": {"enabled": False}}, None)
    unlinked_left = not bar.isTabEnabled(ads) and window.side_tabs.currentIndex() == 0
    told_ads = shown_boxes[0] if shown_boxes else None
    results.append(check("Ads today: inactive until RadiQ Online is linked, a click says what it is and offers Link RadiQ "
                         "Online…; linked it opens; unlinked again it closes (Files shown); its own icon",
                         off_at_first and stayed and linked_on and unlinked_left and told_ads is not None
                         and "RadiQ Online" in told_ads[2] and "Link RadiQ Online…" in told_ads[3]
                         and not bar.tabIcon(ads).isNull(),
                         (off_at_first, stayed, linked_on, unlinked_left, told_ads)))
    # the links one step away: Settings › RadiQ Online… / RadiQ Bridge… (shortcuts), the bottom bar's light shown unlinked
    opened = []
    real_options = window.show_options
    window.show_options = lambda page=None: opened.append(page)
    settings_menu = next(m.menu() for m in window.menuBar().actions() if m.text() == "&Settings")
    items = {a.text(): a for a in settings_menu.actions()}
    items["RadiQ Online…"].trigger()
    items["RadiQ Bridge…"].trigger()
    keys = (items["RadiQ Online…"].shortcut().toString(), items["RadiQ Bridge…"].shortcut().toString())
    light = (window.online_button.isVisibleTo(window), window.online_button.text())
    window.online_button.click()
    window.show_options = real_options
    settings_names = [x.text() for x in settings_menu.actions() if x.text()]
    tools_menu = next(m.menu() for m in window.menuBar().actions() if m.text() == "&Tools")
    shortcuts = [x.shortcut().toString() for x in window.findChildren(w.QAction) if not x.shortcut().isEmpty()]
    twice = sorted({s for s in shortcuts if shortcuts.count(s) > 1})
    results.append(check("Settings › RadiQ Online… and RadiQ Bridge… open their Options pages (Ctrl+Shift+L, Ctrl+Shift+B), OnAir "
                         "Phone… after RadiQ Bridge… (not in Tools); no shortcut twice; unlinked, the bottom bar says RadiQ Online: "
                         "not linked and a click opens its page",
                         opened == ["RadiQ Online", "RadiQ Bridge", "RadiQ Online"] and keys == ("Ctrl+Shift+L", "Ctrl+Shift+B")
                         and settings_names.index("OnAir Phone…") == settings_names.index("RadiQ Bridge…") + 1
                         and "OnAir Phone…" not in [x.text() for x in tools_menu.actions()] and not twice
                         and light == (True, "○ RadiQ Online: not linked"), (opened, keys, settings_names, twice, light)))
    # Voice tracks with none recorded: the list says how to make one, Edit… and Put after are off; the boxes
    # show their whole text ("10 s", then "before its end" beside it; "2.00 s")
    voice = w.VoiceTrackDialog(window)
    voice.show()
    for _ in range(200):   # the engine's answer (wait() comes later)
        app.processEvents()
        if voice.files.count():
            break
        time.sleep(0.02)
    app.processEvents()
    hint = voice.files.item(0).text() if voice.files.count() else ""
    fits = all(box.width() >= box.fontMetrics().horizontalAdvance(box.text()) + 30 for box in (voice.lead, voice.before, voice.after))
    shown = (hint, voice.edit_button.isEnabled() or voice.delete_button.isEnabled(), voice.insert_button.isEnabled(),
             voice.recording(), voice.lead.suffix(), fits)
    # recording with no sound at all from the input (a mic muted in Windows): said after 2 s, gone with sound
    real_status = window.status
    window.status = {**(real_status or {}), "mic": {"level_db": -100.0, "recording": True}}
    voice.started = w.datetime.now()
    voice.watch_input()
    early = voice.silent.isVisible()
    voice.quiet_since = w.datetime.now() - w.timedelta(seconds=3)
    voice.watch_input()
    warned = voice.silent.isVisible()
    window.status = {**(real_status or {}), "mic": {"level_db": -24.0, "recording": True}}
    voice.watch_input()
    cleared = not voice.silent.isVisible()
    voice.started = None
    # Listen: off with none; a recording chosen, played on the headphones (none here: said, with a link to choose);
    # while it plays "■  Stop  0:12", back to Listen at its end
    listen_off = voice.listen_button.isEnabled()
    item = w.QListWidgetItem("Voice track · test")
    item.setData(w.Qt.ItemDataRole.UserRole, str(media / "x.wav"))
    voice.files.clear()
    voice.files.addItem(item)
    voice.files.setCurrentRow(0)
    voice.refresh()
    listen_on = voice.listen_button.isEnabled()
    voice.listen_button.click()
    for _ in range(250):
        app.processEvents()
        if voice.listen_note.isVisible():
            break
        time.sleep(0.02)
    no_phones = "No headphones output" in voice.listen_note.text() and "Choose headphones" in voice.listen_note.text()
    voice.listening = (str(media / "x.wav"), time.monotonic())
    window.status = {**(real_status or {}), "preview": {"listening": "voice", "after": 12.4}}
    voice.refresh()
    playing = voice.listen_button.text().strip()
    window.status = {**(real_status or {}), "preview": {"listening": "before", "before": 3.0}}
    voice.refresh()
    playing = (playing, voice.listen_button.text().strip())
    voice.listening = (str(media / "x.wav"), time.monotonic() - 3)
    window.status = {**(real_status or {}), "preview": {"listening": None}}
    voice.refresh()
    ended = voice.listen_button.text().strip()
    window.status = real_status
    voice.close()
    results.append(check("Voice tracks › Listen: off with none; without headphones said (Choose headphones…); \"■  Stop  0:12\" "
                         "while it plays (\"· song before\" with the songs), Listen again at its end",
                         not listen_off and listen_on and no_phones and playing == ("■  Stop  0:12", "■  Stop · song before") and ended == "▶  Listen",
                         (listen_off, listen_on, voice.listen_note.text()[:60], playing, ended)))
    results.append(check("...recording and no sound from the mic (muted in Windows): a warning after 2 s, gone when sound comes",
                         not early and warned and cleared, (early, warned, cleared)))
    # Music scheduling: empty lists say what to do; the category to add is chosen once there are some; the week's
    # hours as 12 AM … 11 PM, each a box of its own; "timed events", not RadiQ's only
    window.show_music({"categories": [], "clocks": [], "grid": []}, None)
    empty_hints = all(isinstance(lst, w.HintList) and lst.count() == 0 and lst.hint
                      for lst in (window.category_list, window.clock_list, window.slot_list))
    # with no clock (nor category): Moods says to make one first, and what can't act yet is greyed out
    no_clock = (window.clock_moods.isEnabled(), "Make an hour clock first" in window.clock_moods.text_of() + w.QPushButton.text(window.clock_moods),
                window.slot_list.hint.startswith("Make an hour clock first"),
                any(b.isEnabled() for b in window.clock_buttons + window.slot_buttons + window.category_buttons + [window.add_slot_button]))
    window.show_music({"categories": [], "clocks": [{"name": "Morning", "slots": []}], "grid": []}, None)
    no_category = (window.slot_list.hint.startswith("Add a category first"), window.add_slot_button.isEnabled(),
                   all(b.isEnabled() for b in window.clock_buttons), window.clock_moods.isEnabled())
    window.show_music({"categories": [{"name": "Bongo", "folders": []}, {"name": "Gospel", "folders": []}],
                       "clocks": [{"name": "Morning", "slots": ["Bongo"]}],
                       "grid": [{"days": [1], "hours": [6], "clock": "Morning"}]}, None)
    window.slot_list.setCurrentRow(0)
    slot_buttons = [b.isEnabled() for b in window.slot_buttons]   # Remove, ↑ (first: off), ↓
    # the same category twice in a row: greyed in the box (no alert growing the window), the box on one that can go;
    # with another between it is allowed; with one category only, the box says another is needed
    clock = window.current_clock()
    model = window.slot_category.model()
    def greyed():
        return [window.slot_category.itemText(i) for i in range(window.slot_category.count()) if not model.item(i).isEnabled()]
    first = (greyed(), window.slot_category.currentText(), window.add_slot_button.isEnabled())   # [Bongo], Gospel, on
    window.add_slot()                      # Bongo, Gospel
    second = (greyed(), window.slot_category.currentText())   # after Gospel: Gospel greyed, the box on Bongo
    window.add_slot()                      # Bongo, Gospel, Bongo: more Bongo, not in a row
    window.slot_list.setCurrentRow(0)      # between the first Bongo and Gospel: both greyed
    between = (greyed(), window.add_slot_button.isEnabled(), "another category" in window.slot_category.placeholderText(),
               window.slot_category.currentIndex())
    window.add_slot()
    refused = list(clock["slots"])
    window.show_music({"categories": [{"name": "Bongo", "folders": []}], "clocks": [{"name": "Morning", "slots": ["Bongo"]}],
                       "grid": []}, None)
    only_one = (window.add_slot_button.isEnabled(), window.slot_category.currentIndex(), bool(window.slot_category.toolTip()))
    results.append(check("Hour clock: a category can't go twice in a row (greyed in the box, which moves to one that can; "
                         "with another between, it can); one category only: another needed",
                         first == (["Bongo"], "Gospel", True) and second == (["Gospel"], "Bongo")
                         and between == (["Bongo", "Gospel"], False, True, -1)
                         and refused == ["Bongo", "Gospel", "Bongo"] and only_one == (False, -1, True),
                         (first, second, between, refused, only_one)))
    # Start and stop the music on its own (off at first): Other hours then "Nothing", greyed; what it was is kept
    window.show_music({"categories": [{"name": "Bongo", "folders": []}], "clocks": [{"name": "Morning", "slots": ["Bongo"]}],
                       "grid": [{"days": [1], "hours": [6], "clock": "Morning"}], "default_clock": "Morning"}, None)
    off_first = (window.start_stop.isChecked(), window.default_clock.currentText(), window.music_body()["start_stop"])
    window.start_stop.setChecked(True)
    turned_on = (window.default_clock.isEnabled(), window.default_clock.currentIndex(), window.default_clock.placeholderText(),
                 window.music_body()["start_stop"], window.music_body()["default_clock"], window.music_changed(),
                 "stops" in window.music_info.text())
    window.start_stop.setChecked(False)
    turned_off = (window.default_clock.isEnabled(), window.default_clock.currentText())
    window.show_music({"categories": [{"name": "Bongo", "folders": []}], "clocks": [{"name": "Morning", "slots": ["Bongo"]}],
                       "grid": [{"days": [1], "hours": [6], "clock": "Morning"}], "default_clock": "Morning", "start_stop": True}, None)
    loaded_on = (window.start_stop.isChecked(), window.default_clock.isEnabled(), window.default_clock.currentIndex(), window.music_changed())
    results.append(check("Start and stop the music on its own: off at first; on, Other hours is \"Nothing\" (greyed, the chosen clock kept), "
                         "saved with the setup; off again gives it back; loaded on",
                         off_first == (False, "Morning", False)
                         and turned_on == (False, -1, "Nothing (the music stops)", True, "Morning", True, True)
                         and turned_off == (True, "Morning") and loaded_on == (True, False, -1, False),
                         (off_first, turned_on, turned_off, loaded_on)))
    # Streaming: the engine's blank server (no address) isn't listed as one; the empty list says how to add one;
    # Edit…/Remove only with one selected; removing the last sends the blank back turned off
    blank_only = w.StreamServersDialog([{"host": "", "port": 8000, "mount": "/live", "enabled": False, "name": "Radio Test"}])
    empty = (blank_only.list.count(), "No streaming servers yet" in blank_only.list.hint, blank_only.edit_button.isEnabled(),
             blank_only.remove_button.isEnabled(), blank_only.add_button.isEnabled(), blank_only.body()["servers"])
    one = w.StreamServersDialog([{"host": "stream.example.com", "port": 8000, "mount": "/live", "enabled": True, "kind": "icecast"}])
    listed = (one.list.count(), "stream.example.com" in one.list.item(0).text(), one.edit_button.isEnabled(), one.remove_button.isEnabled())
    one.remove()
    removed = (one.list.count(), one.edit_button.isEnabled(), one.body()["servers"])
    blank_only.close()
    one.close()
    # whether a server is connected: a new one "not started yet" (not "connecting…"), then what the engine says,
    # checked every 2 s while the window is open: connected (green, since, MB sent), or not connected (red, why)
    class FakeApi:
        def __init__(self):
            self.state = {"connected": True, "since": "2026-11-16T16:31:05", "bytes": 3_400_000, "error": None}
        def call(self, method, path, body=None, done=None):
            done({"servers": [{"kind": "icecast", "host": "stream.example.com", "port": 8000, "mount": "/live",
                               "enabled": True, "state": dict(self.state)}]}, None)
    fake = FakeApi()
    live = w.StreamServersDialog([], api=fake)
    live.servers.append({"kind": "icecast", "host": "stream.example.com", "port": 8000, "mount": "/live", "enabled": True, "unsaved": True})
    live.redraw(0)
    live.refresh()
    not_started = live.list.item(0).text()
    live.servers[0].pop("unsaved")
    live.refresh()
    connected = (live.list.item(0).text(), live.list.item(0).foreground().color().name() == w.QColor(w.theme.GREEN).name())
    fake.state = {"connected": False, "error": "the server refused: HTTP/1.0 401 Authentication Required", "bytes": 0}
    live.refresh()
    down = (live.list.item(0).text(), live.list.item(0).foreground().color().name() == w.QColor(w.theme.RED).name(),
            live.list.item(0).toolTip(), live.detail.isHidden(), live.detail.text(),
            live.list.horizontalScrollBarPolicy() == w.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    live.servers[0]["password_set"] = True   # a password saved, and still refused
    live.redraw(0)
    refused = (live.list.item(0).text(), live.detail.text())
    watching = live.watch.isActive() and live.watch.interval() == 2000 and "unsaved" not in str(live.body())
    live.close()
    # Stop / Start: the selected server stopped at once (saved to the engine then, not at OK), kept in the list
    class StreamApi:
        def __init__(self):
            self.posted = []
        def call(self, method, path, body=None, done=None):
            if method == "POST":
                self.posted.append(body)
            on = bool(self.posted) and self.posted[-1]["servers"][0].get("enabled")
            done({"servers": [{"kind": "icecast", "host": "stream.example.com", "port": 8000, "mount": "/live", "enabled": on,
                               "state": {"connected": on, "since": "2026-11-16T18:44:00", "bytes": 0}}]}, None)
    stream_api = StreamApi()
    toggled = w.StreamServersDialog([{"kind": "icecast", "host": "stream.example.com", "port": 8000, "mount": "/live", "enabled": True,
                                      "password_set": True, "state": {"connected": True, "since": "2026-11-16T18:44:00"}}], api=stream_api)
    before = (toggled.toggle_button.text().strip(), toggled.toggle_button.isEnabled())
    toggled.toggle_button.click()
    stopped = (len(stream_api.posted), stream_api.posted[-1]["servers"][0]["enabled"], toggled.list.count(),
               "stopped" in toggled.list.item(0).text(), toggled.toggle_button.text().strip(), toggled.body() == toggled.applied,
               "password" not in stream_api.posted[-1]["servers"][0])
    toggled.toggle_button.click()
    started = (stream_api.posted[-1]["servers"][0]["enabled"], "● connected" in toggled.list.item(0).text(),
               toggled.toggle_button.text().strip())
    heard = w.server_text({"kind": "icecast", "host": "h", "port": 8000, "mount": "/s", "enabled": True,
                           "state": {"connected": True, "listeners": 3, "peak_listeners": 7}})
    one_heard = w.listeners_text({"listeners": 1})
    toggled.close()
    # Mic / line inputs: Windows' default named (the one it is now), the dip said in words, mic 1's Remove off
    # with why, the engine's test signal not offered as an input
    inputs = w.InputsDialog({"devices": ["Internal Microphone (AMD Audio Device)", "test-tone"], "inputs": [
        {"device": "", "gain_db": 0, "duck_db": -12, "state": {"input": "Internal Microphone (AMD Audio Device)"}},
        {"name": "Guest", "device": "USB Mic", "gain_db": 3, "duck_db": 0}]})
    lines = [inputs.list.item(i).text() for i in range(inputs.list.count())]
    inputs.list.setCurrentRow(0)
    first_remove = (inputs.remove_button.isEnabled(), "voice tracks" in inputs.remove_button.toolTip())
    inputs.list.setCurrentRow(1)
    second_remove = inputs.remove_button.isEnabled()
    device_box = w.InputDialog({"devices": ["Internal Microphone (AMD Audio Device)", "test-tone"], "device": ""}, inputs, 1)
    offered = [device_box.device.itemText(i) for i in range(device_box.device.count())]
    device_box.close()
    inputs.close()
    # Silence alarm: off greys what only counts while watching (and says so); Use my stream fills in the stream's
    # listening address (Icecast http://host:port/mount; Shoutcast 2's stream ID); "Webhook (web address)"
    class StreamsApi:
        def call(self, method, path, body=None, done=None):
            done({"servers": [{"kind": "icecast", "host": "", "enabled": False},
                              {"kind": "icecast", "host": "88.150.230.110", "port": 18470, "mount": "/stream", "enabled": True}]}, None)
    alarm = w.SilenceDialog({"enabled": False}, api=StreamsApi())
    off = (alarm.seconds.isEnabled(), alarm.listen_url.isEnabled(), alarm.use_stream.isEnabled(), alarm.off_note.isHidden(),
           alarm.enabled.isEnabled())
    alarm.enabled.setChecked(True)
    on = (alarm.seconds.isEnabled(), alarm.webhook.isEnabled(), alarm.use_stream.isEnabled(), alarm.off_note.isHidden())
    alarm.use_stream.click()
    filled = alarm.listen_url.text()
    labels = [alarm.findChildren(w.QLabel)[i].text() for i in range(len(alarm.findChildren(w.QLabel)))]
    # who is told, live: none (Send a test alert off), then e-mail once complete; a provider fills in the server
    nobody = (alarm.test.isEnabled(), alarm.test_result.text().startswith("No one is told yet"), alarm.provider.currentIndex())
    alarm.provider.setCurrentIndex(0)
    alarm.provider.activated.emit(0)   # Gmail
    gmail = (alarm.smtp_server.text(), alarm.smtp_port.value(), alarm.smtp_security.currentData())
    alarm.provider.setCurrentIndex(3)
    alarm.provider.activated.emit(3)   # Yahoo: SSL on 465
    yahoo = (alarm.smtp_server.text(), alarm.smtp_port.value(), alarm.smtp_security.currentData())
    alarm.smtp_user.setText("station@yahoo.com")
    alarm.smtp_to.setText("a@x.tz, b@x.tz")
    no_password = alarm.test.isEnabled()
    alarm.smtp_password.setText("app-password")
    alarm.sms_user.setText("radiq")
    alarm.sms_key.setText("key")
    alarm.sms_to.setText("+255712345678")
    told = (alarm.test.isEnabled(), alarm.test_result.text())
    alarm.sms_to.setText("+255712345678, 0712345678")
    alarm.smtp_to.setText("a@x.tz, station")
    warned = (alarm.sms_warning.isHidden(), alarm.sms_warning.text(), alarm.email_warning.text())
    alarm.enabled.setChecked(False)
    off_said = "the alarm is off" in alarm.test_result.text()
    # the SMS services: each its own fields (named as it names them); the body sent says which
    form = alarm.sms_form
    alarm.sms_provider.setCurrentIndex(alarm.sms_provider.findData("twilio"))
    twilio = (form.labelForField(alarm.sms_user).text(), form.labelForField(alarm.sms_key).text(), form.isRowVisible(alarm.sms_address),
              form.labelForField(alarm.sms_sender).text())
    alarm.sms_key.setText("token")
    alarm.sms_sender.setText("+15005550006")
    twilio_body = alarm.alert()["sms"]
    alarm.sms_provider.setCurrentIndex(alarm.sms_provider.findData("other"))
    other = (form.isRowVisible(alarm.sms_user), form.isRowVisible(alarm.sms_key), form.isRowVisible(alarm.sms_address),
             "SMS" in alarm.test_result.text())
    alarm.sms_address.setText("https://sms.example/send?to={to}&text={message}")
    other_body = alarm.alert()["sms"]
    other_told = "SMS to 2 phones" in alarm.test_result.text()
    alarm.close()
    results.append(check("Silence alarm › SMS: Service picks the fields (Twilio: Account SID, Auth token, From; Other: only the "
                         "address); the body says which; who is told follows",
                         twilio == ("Account SID", "Auth token", False, "From")
                         and twilio_body["provider"] == "twilio" and twilio_body["sender_id"] == "+15005550006"
                         and twilio_body["api_key"] == "token" and twilio_body["url"] is None
                         and other == (False, False, True, False) and other_body["provider"] == "other"
                         and other_body["username"] == "" and "api_key" not in other_body and other_body["url"].endswith("{message}") and other_told,
                         (twilio, twilio_body, other, other_body, other_told)))
    # the studio phone (OnAir Phone) as the SMS service: listed only once a phone is paired; no account fields
    unpaired = w.SilenceDialog({"enabled": True}, api=StreamsApi()).sms_provider.findData("onair")

    class PairedApi:
        def call(self, method, path, body=None, done=None):
            done({"devices": [{"device_id": "p1", "online": True}]} if path == "/online/phone/status" else {}, None)
    alarm = w.SilenceDialog({"enabled": True}, api=PairedApi())
    alarm.sms_provider.setCurrentIndex(alarm.sms_provider.findData("onair"))
    alarm.sms_to.setText("+255711000001")
    hidden = [alarm.sms_form.isRowVisible(f) for f in (alarm.sms_user, alarm.sms_key, alarm.sms_address, alarm.sms_sender)]
    onair_body = alarm.alert()["sms"]
    onair_told = alarm.test_result.text()
    alarm.close()
    results.append(check("Silence alarm › SMS: the OnAir Phone listed once a studio phone is paired (not before); only Send to "
                         "asked; who is told says it",
                         unpaired == -1 and hidden == [False] * 4 and onair_body["provider"] == "onair"
                         and onair_body["to"] == ["+255711000001"] and "SMS to 1 phone by the OnAir Phone" in onair_told,
                         (unpaired, hidden, onair_body, onair_told)))
    results.append(check("Silence alarm: who is told shown live (no one: Send a test alert off; e-mail once it has a password); "
                         "Provider fills in the server (Gmail 587 STARTTLS, Yahoo 465 SSL); a number without its country code and "
                         "what isn't an address warned; the alarm off said",
                         nobody == (False, True, -1) and gmail == ("smtp.gmail.com", 587, "starttls")
                         and yahoo == ("smtp.mail.yahoo.com", 465, "ssl") and not no_password
                         and told == (True, "Alerts go to: e-mail to 2 addresses, SMS to 1 phone.")
                         and warned == (False, "⚠ 0712345678: it needs the country code, e.g. +255712345678 (not 0712345678)",
                                        "⚠ station: not an e-mail address") and off_said,
                         (nobody, gmail, yahoo, no_password, told, warned, off_said)))
    shout = w.listen_address({"kind": "shoutcast", "host": "h", "port": 8000, "stream_id": 2})
    results.append(check("Silence alarm: off greys the dead-air settings (said so), on brings them back; Use my stream fills in "
                         "http://88.150.230.110:18470/stream; \"Webhook (web address)\"",
                         off == (False, False, False, False, True) and on == (True, True, True, True)
                         and filled == "http://88.150.230.110:18470/stream" and "Webhook (web address)" in labels
                         and "Tell this address" not in labels and shout == "http://h:8000/stream/2/",
                         (off, on, filled, shout)))
    results.append(check("Mic / line inputs: Windows' default input named, \"dips the music 12 dB\", mic 1's Remove off with why, "
                         "the test signal not offered",
                         lines == ["Mic 1   ·  Windows' default (Internal Microphone (AMD Audio Device)), gain +0 dB, dips the music 12 dB",
                                   "Guest   ·  USB Mic, gain +3 dB, music not dipped"]
                         and first_remove == (False, True) and second_remove
                         and offered == ["No input", "Windows' default input", "Internal Microphone (AMD Audio Device)"],
                         (lines, first_remove, second_remove, offered)))
    results.append(check("Streaming: Stop stops the selected server at once (kept in the list, \"stopped\", its password kept), "
                         "Start sends it again; OK needn't send it again; its listeners shown",
                         before == ("Stop", True) and stopped == (1, False, 1, True, "Start", True, True)
                         and started == (True, True, "Stop") and heard.endswith("● connected, 3 listeners (peak 7)")
                         and one_heard == "1 listener", (before, stopped, started, heard, one_heard)))
    results.append(check("Streaming: no server shows an empty list with how to add one (not \"(no address)\"), Edit…/Remove only "
                         "with one selected, the last removed sends a blank turned off",
                         empty == (0, True, False, False, True, [{"enabled": False, "host": "", "name": "Radio Test"}])
                         and listed == (1, True, True, True) and removed == (0, False, [{"enabled": False, "host": ""}]),
                         (empty, listed, removed)))
    results.append(check("Streaming: connected or not shown live (every 2 s): a new server \"not started yet\", then connected in green "
                         "(since 4:31 PM, MB sent), not connected in red with a short why, the whole of it under the list (no password saved, "
                         "or a wrong one); no sideways scrolling",
                         "not started yet" in not_started and "connecting" not in not_started
                         and connected == ("stream.example.com:8000/live   ·  Icecast, MP3 128 kbps   ·  ● connected since 4:31 PM, 3.4 MB sent", True)
                         and down[0].endswith("⚠ not connected: no password saved")
                         and down[1] and "401 Authentication Required" in down[2] and not down[3]
                         and down[4].startswith("⚠ No password is saved for this server: Edit… it and type the server's password.")
                         and down[5] and refused[0].endswith("login refused") and "refused the user name or password" in refused[1]
                         and watching,
                         (not_started, connected, down, refused, watching)))
    window.show_music({"categories": [{"name": "Bongo", "folders": []}, {"name": "Gospel", "folders": []}],
                       "clocks": [{"name": "Morning", "slots": ["Bongo"]}],
                       "grid": [{"days": [1], "hours": [6], "clock": "Morning"}]}, None)
    window.slot_list.setCurrentRow(0)
    music_shown = (empty_hints and no_clock == (False, True, True, False) and no_category == (True, False, True, True)
                   and slot_buttons == [True, False, False], window.slot_category.currentText(),
                   [window.week.verticalHeaderItem(h).text() for h in (0, 6, 13)],
                   isinstance(window.week.itemDelegate(), w.WeekCell) and not window.week.showGrid(),
                   window.week.item(6, 0).toolTip(), window.time_events.text())
    # an hour clock's moods: picked from the common ones and the songs' own, Other mood… typed, at most 8, Any mood
    picker = window.clock_moods
    picker.used = ["Taarab", "love"]
    window.clock_list.setCurrentRow(0)
    app.processEvents()
    picker.fill()
    offered = list(picker.buttons)
    ticks = picker.buttons   # a grid of toggle buttons
    for mood in ("Love", "Worship"):
        ticks[mood].click()
    real_ask = w.QInputDialog.getText
    w.QInputDialog.getText = staticmethod(lambda *a, **k: ("Taarab nights", True))
    picker.ask_other()
    w.QInputDialog.getText = real_ask
    stored = list(window.current_clock().get("moods", []))
    for mood in ("Happy", "Party", "Dance", "Energetic", "Calm", "Chill"):
        ticks[mood].click()
    limited = (len(picker.moods), ticks["Sad"].isEnabled(), ticks["Love"].isEnabled())
    any_mood = next(a for a in picker.menu.actions() if a.text().startswith("Any mood"))
    any_mood.trigger()
    cleared = (picker.text(), "moods" not in window.current_clock())
    rules = w.SongRulesDialog(["D:/x/a.mp3"], {"mood": "Taarab"}, None, ["Taarab"])
    choices = [rules.mood.itemText(i) for i in range(rules.mood.count())]
    whole_list = rules.mood.maxVisibleItems() >= rules.mood.count()
    rules.mood.setCurrentIndex(choices.index(w.OTHER_MOOD))
    rules.mood_chosen(choices.index(w.OTHER_MOOD))
    other_typed = rules.mood.currentText() == "" and rules.body().get("mood") is None
    rules.close()
    mood_shown = (offered[:2], offered[-1], stored, limited, cleared, "Worship" in choices and "Taarab" in choices
                  and choices[-1] == w.OTHER_MOOD and whole_list, other_typed)
    results.append(check("Moods: an hour clock's picked from a list (common, then the songs' own), Other mood… typed, at most 8, "
                         "Any mood; Song rules offers them and Other mood…",
                         mood_shown == (["Love", "Romantic"], "Taarab", ["Love", "Worship", "Taarab nights"], (8, False, True),
                                        ("", True), True, True), mood_shown))
    # Save's line: what comes next (a clock without categories), "Unsaved changes" once edited, Close asks
    # (Discard closes), and ticking Fill the queue… keeps what is being edited
    window.show_music({"categories": [{"name": "Bongo", "folders": ["D:/m"], "tracks": 25}],
                       "clocks": [{"name": "Morning", "slots": ["Bongo"]}, {"name": "Midday", "slots": []}],
                       "grid": [{"days": [1], "hours": [6], "clock": "Morning"}], "enabled": False}, None)
    next_step = window.music_status.text()
    clean = not window.music_changed()
    window.song_gap.setValue(window.song_gap.value() + 5)
    window.tell_music()
    edited = window.music_changed() and "Unsaved changes" in window.music_status.text()
    asked_close = []
    real_question = w.QMessageBox.question
    w.QMessageBox.question = lambda *a, **k: asked_close.append(a[2]) or w.QMessageBox.StandardButton.Cancel
    kept_open = window.music_may_close() is False
    w.QMessageBox.question = lambda *a, **k: w.QMessageBox.StandardButton.Discard
    discarded = window.music_may_close() is True and not window.music_changed()
    w.QMessageBox.question = real_question
    window.song_gap.setValue(window.song_gap.value() + 5)
    gap_before = window.song_gap.value()
    window.music_on.setChecked(True)
    window.set_music_on(True)
    for _ in range(100):
        app.processEvents()
        time.sleep(0.02)
    kept_edit = window.song_gap.value() == gap_before and window.music_changed()
    window.set_music_on(False)
    window.music_on.setChecked(False)
    for _ in range(50):
        app.processEvents()
        time.sleep(0.02)
    save_line = ("Midday" in next_step and "Add" in next_step, clean, edited, kept_open and bool(asked_close), discarded, kept_edit)
    window.music_window.may_close = lambda: True   # the checks after edit it and close it without asking
    results.append(check("Music scheduling's Save line: the next step (a clock without categories), unsaved changes told, Close asks "
                         "(Cancel stays, Discard closes), Fill the queue… keeps the edits",
                         save_line == (True, True, True, True, True, True), (next_step, save_line)))
    # a category whose folder isn't in the music folders: said in the list, and OK offers to add it (the library
    # then reads it); one inside them asks nothing
    inside_and_out = w.outside_music([r"D:\Music\Bongo", r"d:\music", r"D:\Musical", r"E:\Reggae"], [r"D:\Music"])
    window.music_folder_list = [r"D:\Music"]
    window.show_music({"categories": [{"name": "Reggae", "folders": [r"E:\Reggae"], "tracks": 0},
                                      {"name": "Bongo", "folders": [r"D:\Music\Bongo"], "tracks": 0}], "clocks": [], "grid": []}, None)
    marks = [window.category_list.item(i).text() for i in range(2)]
    asked = []
    real_question = w.QMessageBox.question
    w.QMessageBox.question = lambda *a, **k: asked.append(a[2]) or w.QMessageBox.StandardButton.Yes
    outside_dialog = w.CategoryDialog("Reggae", [r"E:\Reggae"], music_folders=[r"D:\Music"])
    outside_dialog.accept()
    inside_dialog = w.CategoryDialog("Bongo", [r"D:\Music\Bongo"], music_folders=[r"D:\Music"])
    inside_dialog.accept()
    w.QMessageBox.question = real_question
    offered = (outside_dialog.add_to_music, len(asked), "music folders" in (asked or [""])[0], inside_dialog.add_to_music)
    outside_dialog.close()
    inside_dialog.close()
    real_folders = call("GET", "/library/folders")[1]
    extra = media / "reggae"
    extra.mkdir(exist_ok=True)
    kept = media / "bongo"   # a folder the engine has and the window's copy doesn't: it must be kept
    kept.mkdir(exist_ok=True)
    call("POST", "/library/folders", {"folders": [str(kept)]})
    window.music_folder_list = []
    folder_warnings = []
    real_warning = w.QMessageBox.warning
    w.QMessageBox.warning = lambda *a, **k: folder_warnings.append(a[2])
    window.add_music_folders([str(extra)])
    for _ in range(200):   # the engine's answer (wait() comes later)
        app.processEvents()
        if str(extra) in call("GET", "/library/folders")[1]:
            break
        time.sleep(0.02)
    added = (call("GET", "/library/folders")[1] == [str(kept), str(extra)] and not folder_warnings
             and str(extra) in window.music_folder_list)
    w.QMessageBox.warning = real_warning
    # a new category's songs counted at once (not "?" until it is saved): "counting songs…", then the number
    album_folder = str(media / "album")
    call("POST", "/library/folders", {"folders": [str(kept), album_folder]})
    window.music_folder_list = [str(kept), album_folder]
    for _ in range(250):
        if not call("POST", "/music/count", {"folders": [album_folder]})[1].get("scanning"):
            break
        time.sleep(0.02)
    fresh = {"name": "Fresh", "folders": [album_folder]}
    window.music["categories"].append(fresh)
    window.count_category(fresh)
    def fresh_row():
        return next((window.category_list.item(i).text() for i in range(window.category_list.count())
                     if window.category_list.item(i).text().startswith("Fresh")), "")
    counting_text = fresh_row()
    for _ in range(250):
        app.processEvents()
        if fresh.get("tracks") is not None and "Fresh" not in window.counting:
            break
        time.sleep(0.02)
    counted = (counting_text, fresh.get("tracks"), fresh_row(), "tracks" in json.dumps(window.music_body()["categories"]))
    window.music["categories"].remove(fresh)
    window.redraw_music()
    results.append(check("A new category's songs are counted at once (not \"?\" until saved): counting songs…, then 3 songs",
                         counted[0].endswith("counting songs…") and counted[1] == 3 and "3 songs" in counted[2]
                         and not counted[3], counted))
    call("POST", "/library/folders", {"folders": real_folders})   # as it was, for the checks after
    window.music_folder_list = list(real_folders)
    results.append(check("Category outside the music folders: \"not in the music folders\" in the list, OK offers to add it (added to the "
                         "engine's folders, the others kept even when the window's copy is out of date), "
                         "one inside asks nothing",
                         inside_and_out == [r"D:\Musical", r"E:\Reggae"] and "not in the music folders" in marks[0]
                         and "⚠ empty" in marks[1] and offered == ([r"E:\Reggae"], 1, True, []) and added,
                         (inside_and_out, marks, offered, added)))
    # a new hour clock: a common name picked fills its hours and days, the hours ticked in a grid; OK puts it on the
    # week; a name already used is refused; Edit… changes its hours (the week follows)
    clock_dialog = w.ClockDialog(taken=["Morning"])
    clock_dialog.name.setCurrentText("Drive time")
    clock_dialog.name_picked("Drive time")
    picked = (clock_dialog.hours.values, clock_dialog.days.values, clock_dialog.hours.text().strip(), clock_dialog.days.text().strip())
    clock_dialog.show()
    closes = []
    lone_moods = w.MoodPicker()
    lone_moods.show()
    for picker in (clock_dialog.hours, clock_dialog.days, lone_moods):
        picker.menu.popup(picker.mapToGlobal(picker.rect().bottomLeft()))
        app.processEvents()
        done_button = next((b for b in picker.menu.findChildren(w.QPushButton) if b.text() == "Done"), None)
        if done_button is not None:
            done_button.click()
        app.processEvents()
        closes.append(done_button is not None and not picker.menu.isVisible())
    picker = clock_dialog.hours
    picker.menu.popup(picker.mapToGlobal(picker.rect().bottomLeft()))
    app.processEvents()
    QTest.keyClick(picker.menu, Qt.Key.Key_Return)
    app.processEvents()
    closes.append(not picker.menu.isVisible())
    results.append(check("Hours, days and moods lists: Done at the foot closes them (they stay open while ticking), Enter too",
                         closes == [True, True, True, True], closes))
    clock_dialog.hours.fill()
    clock_dialog.hours.buttons[19].click()   # 7 PM too
    grid_ticked = clock_dialog.hours.values == [16, 17, 18, 19] and clock_dialog.touched
    told = []
    real_info = w.QMessageBox.information
    w.QMessageBox.information = lambda *a, **k: told.append(a[2] if len(a) > 2 else "")
    clock_dialog.name.setCurrentText("morning")
    clock_dialog.accept()
    w.QMessageBox.information = real_info
    refused = bool(told) and "already" in told[0] and clock_dialog.result() == 0
    clock_dialog.close()
    real_exec = w.ClockDialog.exec

    def made(self):
        self.name.setCurrentText("Evening")
        self.name_picked("Evening")
        return True
    w.ClockDialog.exec = made
    window.new_clock()
    on_week = sorted(h for (d, h), name in window.cells.items() if name == "Evening" and d == 3)

    def changed(self):
        self.hours.set_values([20, 21])
        self.days.set_values([6, 7])
        return True
    window.clock_list.setCurrentRow(window.clock_list.count() - 1)
    w.ClockDialog.exec = changed
    window.rename_clock()
    w.ClockDialog.exec = real_exec
    moved = sorted(window_cell for window_cell, name in window.cells.items() if name == "Evening")
    clock_shown = (picked, grid_ticked, refused, on_week, moved)
    results.append(check("Hour clock: a common name fills its hours (a grid of hours) and days, a used name refused, OK puts it "
                         "on the week, Edit… moves it",
                         clock_shown == (([16, 17, 18], [1, 2, 3, 4, 5], "4 PM – 7 PM", "Weekdays"), True, True, [19, 20, 21],
                                         [(6, 20), (6, 21), (7, 20), (7, 21)]), clock_shown))
    window.music_window.close()
    results.append(check("Music scheduling: empty lists say what to do (Moods: make a clock first; what can't act greyed), a category chosen to add, 12-hour week of boxes, timed events",
                         music_shown == (True, "Gospel", ["12 AM", "6 AM", "1 PM"], True, "Mon 6:00 AM: Morning",
                                         "Time the music to timed events"), music_shown))
    # Voice tracking ahead: the day and "for 3 hours" shown whole, hours as 12 AM … 11 PM, a plan's times too;
    # with no recordings, "Or a recording" says so and Put after is off
    planner = w.PlanDialog(window)
    planner.show()
    for _ in range(200):
        app.processEvents()
        if planner.summary.text():
            break
        time.sleep(0.02)
    planner.hours.setValue(3)
    planner.show_plan({"items": [{"file": "D:/m/a.mp3", "title": "A", "length": 200, "starts_at": "2026-11-16T14:05:09"}],
                       "ends_at": "2026-11-16T15:00:12", "over_by": 12, "made": "2026-11-16T09:27:41"})
    app.processEvents()
    wide = all(box.width() >= box.fontMetrics().horizontalAdvance(box.text()) + 30 for box in (planner.day, planner.hours))
    plan_shown = (planner.hours.text(), [planner.hour.itemText(i) for i in (0, 12, 22)], planner.table.item(0, 0).text(),
                  "ends 3:00:12 PM" in planner.summary.text() and "Made 16 Nov, 9:27 AM" in planner.summary.text(),
                  planner.recordings.count() == 0 and planner.recordings.placeholderText().startswith("No recordings")
                  and not planner.put.isEnabled(), wide)
    planner.close()
    results.append(check("Voice tracking ahead: \"for 3 hours\", 12-hour times (hours, starts, ends, made), no recordings said, boxes not cut",
                         plan_shown == ("for 3 hours", ["12:00 AM", "12:00 PM", "10:00 PM"], "2:05:09 PM", True, True, True), plan_shown))
    voice_names = (w.voice_track_text({"name": "2026-11-15 202641", "seconds": 4.2}),
             w.voice_track_text({"name": "2026-11-15 090502 Link into the news", "seconds": 31}))
    results.append(check("...a recording's name as words: \"Voice track · 15 Nov 2026, 8:26 PM · 0:04\" (the file has 202641)",
                         voice_names == ("Voice track  ·  15 Nov 2026, 8:26 PM  ·  0:04", "Link into the news  ·  15 Nov 2026, 9:05 AM  ·  0:31"), voice_names))
    results.append(check("Voice tracks, none yet: the list says how to make one; Delete…, Edit… and Put after off; the boxes' text not cut",
                         hint.startswith("No voice tracks yet") and shown[1:] == (False, False, None, " s", True), shown))
    # Help › Check for updates automatically: the same setting as Options' (the check itself faked: nothing online)
    asked = []
    real_check = window.updates.check
    window.updates.check = lambda address, done: asked.append(address)
    saved_updates = dict(window.window_settings)
    window.save_window_settings({**window.window_settings, "check_updates": False, "last_update_check": ""})
    help_menu = next(m.menu() for m in window.menuBar().actions() if m.text().replace("&", "") == "Help")
    auto = next(x for x in help_menu.actions() if x.text() == "Check for updates automatically")
    auto.setChecked(True)
    turned_on = window.window_settings.get("check_updates") is True and len(asked) == 1
    auto.setChecked(False)
    turned_off = window.window_settings.get("check_updates") is False
    window.save_window_settings({**window.window_settings, "check_updates": True})   # as Options' Save does
    follows = auto.isChecked()
    window.updates.check = real_check
    window.save_window_settings(saved_updates)
    results.append(check("Help › Check for updates automatically: on checks now and saves it, off saves it, follows Options",
                         auto.isCheckable() and turned_on and turned_off and follows
                         and window.update_timer.isActive(), (turned_on, turned_off, follows, asked)))

    def wait(condition, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        return False

    # the cue points window: Listen without a headphones output says so on a line of its own (the file's
    # details stay) with a link to choose them; a marker near the end has its name on the left of its line
    cue = w.CueDialog(window, str(media / "x.wav"))
    cue.resize(780, 600)
    cue.show()
    wait(lambda: bool(cue.wave.peaks) and "Length" in cue.about.text(), 10.0)
    details = cue.about.text()
    use, box, _ = cue.fields["mix"]
    use.setChecked(True)
    box.setValue(29.8)
    cue.listen_mix()
    told = wait(lambda: "No headphones output" in cue.listen_note.text() and cue.listen_note.isVisible(), 5.0)
    opened = []
    real_options = window.show_options
    window.show_options = lambda page=None: opened.append(page)
    cue.listen_note.linkActivated.emit("options")
    window.show_options = real_options
    from PyQt6.QtGui import QPainter, QImage
    image = QImage(cue.wave.size(), QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    width = painter.fontMetrics().horizontalAdvance("mix")
    edge = cue.wave.width() - 4
    at = cue.wave.label(painter, edge, 12, "mix")   # right at the edge: on the left of the line
    middle = cue.wave.label(painter, 100, 12, "mix")
    painter.end()
    cue.close()
    wait(lambda: not window.api.pending, 5.0)   # its requests answered before it goes (a reply to a gone dialog crashed)
    results.append(check("cue points: Listen without headphones says so under Listen, the file's details kept; "
                         "the link opens Options › Output; a label at the edge is drawn on the left",
                         told and cue.about.text() == details and opened == ["Output"] and cue.listen_note.isHidden()
                         and at + width < edge and middle > 100, (cue.listen_note.text()[:60], opened, at, middle)))

    # the window opened before its engine answers (as when it starts the engine): the saved jingles still
    # show once the engine is up
    late_port = PORT + 1
    late_data = appdata.parent / "late_data"
    late_data.mkdir()
    (late_data / "config.json").write_text(json.dumps({"resume_on_start": False}), encoding="utf-8")
    (late_data / "carts.json").write_text(json.dumps({"duck_db": -8, "groups": [{"name": "Radio jingles", "carts": [
        {"button": 1, "name": "Saved ID", "file": str(media / "x.wav")}]}]}), encoding="utf-8")
    early = w.StudioWindow(f"http://127.0.0.1:{late_port}", None, w.options.load_window_settings(appdata / DATA_NAME / "window.json"))
    wait(lambda: "offline" in early.engine_label.text(), 3.0)
    late = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(late_data), "--listen", f"127.0.0.1:{late_port}"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        shown = wait(lambda: "Saved ID" in early.cart_buttons[1].text(), 10.0)
        results.append(check("the window opened before the engine: the saved jingles show once it answers", shown,
                             early.cart_buttons[1].text().replace(chr(10), " | ")))
    finally:
        early.timer.stop()
        early.lists_timer.stop()
        early.window_settings["engine_with_window"] = False
        early.close()
        late.kill()
        late.wait()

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
                         heads == ["Started", "Title", "Scheduled as"] and titles and titles == [p["title"] for p in played][:len(titles)],
                         (heads, titles[:3])))
    window.log_search.setText("zzz-nothing")
    results.append(check("Log: 'Played' is searched too", window.log_table.rowCount() == 0, window.log_table.rowCount()))
    window.log_search.setText("")
    window.log_filter.setCurrentIndex(window.log_filter.findData("all"))
    results.append(check("Log: back to everything", window.log_table.columnCount() == 2
                         and window.log_table.horizontalHeaderItem(1).text() == "What happened", window.log_table.columnCount()))

    # the transport: Play lit while playing, Pause lit while paused; repeat and mute as the engine has them
    call("POST", "/queue", {"files": [str(media / "x.wav"), str(media / "y.wav")]})
    call("POST", "/play")
    window.refresh_status()
    wait(lambda: window.transport_buttons["play"].property("lit") is True, 4.0)
    play_lit = window.transport_buttons["play"].property("lit") is True and window.transport_buttons["pause"].property("lit") is False
    window.pause()
    wait(lambda: window.transport_buttons["pause"].property("lit") is True, 4.0)
    results.append(check("Play lit while playing; paused, Pause is lit and Play isn't", play_lit
                         and window.transport_buttons["pause"].property("lit") is True and window.transport_buttons["play"].property("lit") is False))
    window.play()
    window.repeat_buttons["track"].click()
    window.mute.click()
    wait(lambda: call("GET", "/status")[1].get("muted") is True and call("GET", "/status")[1].get("repeat") == "track", 4.0)
    status = call("GET", "/status")[1]
    window.refresh_status()
    wait(lambda: window.mute.property("muted") is True, 4.0)
    results.append(check("the repeat track button and the speaker (mute) reach the engine and show it",
                         status.get("repeat") == "track" and status.get("muted") is True and window.repeat_buttons["track"].isChecked()
                         and not window.repeat_buttons["playlist"].isChecked() and window.mute.isChecked(), (status.get("repeat"), status.get("muted"))))
    window.repeat_buttons["playlist"].click()
    wait(lambda: call("GET", "/status")[1].get("repeat") == "playlist", 4.0)
    results.append(check("...repeat playlist instead (one at a time)", call("GET", "/status")[1].get("repeat") == "playlist"
                         and not window.repeat_buttons["track"].isChecked()))
    window.repeat_buttons["playlist"].click()
    window.mute.click()
    wait(lambda: call("GET", "/status")[1].get("repeat") == "off" and call("GET", "/status")[1].get("muted") is False, 4.0)
    status = call("GET", "/status")[1]
    results.append(check("...clicked again: repeat off, unmuted", status.get("repeat") == "off" and status.get("muted") is False,
                         (status.get("repeat"), status.get("muted"))))
    window.refresh_lists()
    wait(lambda: any(r.get("title") == "y" and "id" in r and "on_air" not in r for r in getattr(window, "queue_rows", [])), 4.0)
    row = next(i for i, r in enumerate(window.queue_rows) if r.get("title") == "y" and "on_air" not in r)
    window.queue_list.cellDoubleClicked.emit(row, 3)
    wait(lambda: (call("GET", "/status")[1].get("now_playing") or {}).get("title") == "y", 4.0)
    results.append(check("double-click a song in the queue: it plays now",
                         (call("GET", "/status")[1].get("now_playing") or {}).get("title") == "y"))
    call("POST", "/stop")
    call("POST", "/queue/clear", {})

    # jingle groups: the window shows them and plays a button of the group chosen
    call("POST", "/carts", {"duck_db": -8, "volume_db": 0, "groups": [
        {"name": "Radio jingles", "carts": [{"button": 1, "name": "ID", "file": str(media / "y.wav")}]},
        {"name": "Program 1", "carts": [{"button": 1, "name": "Intro", "file": str(media / "z.wav"), "loop": True, "volume_db": -6}]}]})
    window.load_carts()
    wait(lambda: window.cart_group_box.count() == 2, 4.0)
    window.cart_group_box.setCurrentIndex(1)
    shown = window.cart_buttons[1].text()
    window.press_cart(1)
    wait(lambda: call("GET", "/status")[1].get("carts_playing") == [[2, 1]], 4.0)
    results.append(check("Jingles: the groups are listed; a button of the group chosen plays (its marks shown)",
                         call("GET", "/status")[1].get("carts_playing") == [[2, 1]] and "Intro" in shown and "↻" in shown,
                         shown.replace(chr(10), " | ")))
    window.cart_volume.stepUp()   # an arrow click (group 2 shown): saved without Enter, for this group only
    group_volumes = lambda: [g.get("volume_db") for g in call("GET", "/carts")[1].get("groups", [])]
    wait(lambda: group_volumes() == [0, 1], 4.0)
    results.append(check("Jingles: the volume arrow saves at once (no Enter), for the group shown only", group_volumes() == [0, 1],
                         group_volumes()))
    window.cart_group_box.setCurrentIndex(0)
    wait(lambda: window.cart_volume.value() == 0, 2.0)
    results.append(check("...the other group shows its own volume", window.cart_volume.value() == 0, window.cart_volume.value()))
    window.cart_group_box.setCurrentIndex(1)
    window.stop_carts()
    wait(lambda: call("GET", "/status")[1].get("carts_playing") == [], 4.0)
    window.cart_group_box.setCurrentIndex(0)

    # New event: the dialog opens and takes events (it crashed the window when it replaced Qt's event())
    dialog = w.EventDialog(window)
    dialog.show()
    for _ in range(20):
        app.processEvents()
    data = dialog.event_data()
    dialog.close()
    results.append(check("New event: the dialog opens (no crash) with nothing ticked", data.get("name") == "Event" and not data.get("days")
                         and data.get("time") is None, data))

    # Edit…: the dialog shows the event's own values, and saving changes that event (same id), not a new one
    code, made = call("POST", "/events", {"name": "Morning news", "time": "07:30:15", "days": [1, 3], "files": [str(media / "x.wav")],
                                          "end_date": "2030-01-31", "hard": False, "category": "program", "source": "radiq"})
    window.refresh_lists()
    wait(lambda: any(e.get("id") == made.get("id") for e in getattr(window, "events", None) or []), 4.0)
    event = next(e for e in window.events if e["id"] == made["id"])
    dialog = w.EventDialog(window, event)
    shown = (dialog.windowTitle(), dialog.event_data()["time"], [d in dialog.days_at("07:30:15") for d in (1, 2, 3)], dialog.until_on.isChecked(),
             dialog.from_on.isChecked(), dialog.hard.isChecked(), dialog.event_data()["end_date"], len(dialog.files))
    results.append(check("Edit: the dialog shows the event's time, days, dates, start and files",
                         shown == ("Edit a schedule item", "07:30:15", [True, False, True], True, False, False, "2030-01-31", 1), shown))
    dialog.close()
    real_exec = w.EventDialog.exec
    w.EventDialog.exec = lambda self: (self.set_days("07:30:15", []), self.set_days("19:30:15", [1, 3]), self.name.setText("Evening news"),
                                       w.QDialog.DialogCode.Accepted)[3]
    row = next(r for r in range(window.events_table.rowCount())
               if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) == made["id"])
    window.events_table.selectRow(row)
    count = len(call("GET", "/events")[1])
    window.edit_event()
    w.EventDialog.exec = real_exec
    wait(lambda: any(e["name"] == "Evening news" for e in call("GET", "/events")[1]), 4.0)
    after = call("GET", "/events")[1]
    changed = next((e for e in after if e["id"] == made["id"]), {})
    results.append(check("...saved: the same event changed (7:30 PM, its name), none added, RadiQ's category kept",
                         len(after) == count and changed.get("name") == "Evening news" and changed.get("time") == "19:30:15"
                         and changed.get("category") == "program" and changed.get("source") == "radiq", changed))
    code, answer = call("PUT", "/events/987654", {"name": "x", "time": "10:00", "files": []})
    results.append(check("...an event that isn't there: 404", code == 404, (code, answer)))
    call("DELETE", f"/events/{made['id']}")

    # the dialog's grid: every 30 minutes of the day (and the event's own times), a column per day; files, then name
    window.window_settings["event_grid_minutes"] = 30
    dialog = w.EventDialog(window, {"name": "Twice", "time": "09:00:30", "days": [6, 7], "files": ["a.wav"],
                                    "more_times": [{"time": "07:00:00", "days": [1, 2, 3, 4, 5]}]})
    form = dialog.layout()
    labels = [form.itemAt(r, w.QFormLayout.ItemRole.LabelRole).widget().text() for r in range(form.rowCount())
              if form.itemAt(r, w.QFormLayout.ItemRole.LabelRole) and form.itemAt(r, w.QFormLayout.ItemRole.LabelRole).widget()]
    rows = [dialog.row_time(r) for r in range(dialog.grid.rowCount())]
    ticked = {dialog.row_time(r): [c + 1 for c in range(7) if dialog.grid.item(r, c).data(w.Qt.ItemDataRole.UserRole)]
              for r in range(dialog.grid.rowCount())}
    ticked = {t: d for t, d in ticked.items() if d}
    results.append(check("Grid: Plays first, then Name; 48 half-hours plus the event's own time, its boxes ticked",
                         labels[:4] == ["Plays", "Name", "Times", "Days"] and len(rows) == 49 and rows[0] == "00:00:00"
                         and "09:00:30" in rows and ticked == {"07:00:00": [1, 2, 3, 4, 5], "09:00:30": [6, 7]}, (labels, len(rows), ticked)))
    row = rows.index("12:00:00")
    dialog.toggle_cell(row, 0)          # noon Monday
    dialog.toggle_row(rows.index("07:00:00"))   # 7:00: not every day, so every day
    dialog.toggle_day(2)                # Wednesday: not at every ticked time, so at all of them
    dialog.every.setCurrentIndex(dialog.STEPS.index(15))   # every 15 minutes: the ticks stay
    rows15 = dialog.grid.rowCount()
    dialog.set_time(18, 5, 0)
    dialog.add_slot()                   # 6:05 PM: a row of its own, nothing ticked
    added = "18:05:00" in [dialog.row_time(r) for r in range(dialog.grid.rowCount())] and not dialog.days_at("18:05:00")
    data = dialog.event_data()
    summary = dialog.summary.text()
    results.append(check("...each cell drawn as a box of its own (no table grid lines), a ticked time in the accent; the summary's times as the grid's",
                         not dialog.grid.showGrid() and isinstance(dialog.grid.itemDelegate(), w.TickCell)
                         and isinstance(dialog.grid.verticalHeader(), w.TimesHeader)
                         and dialog.grid.verticalHeaderItem(dialog.times().index("07:00:00")).foreground().color().name() == w.QColor(w.theme.CYAN).name()
                         and "7:00 AM" in summary and "7:00:00" not in summary and "9:00:30 AM" in summary, summary))
    dialog.close()
    results.append(check("...a box, a time and a day clicked; every 15 minutes (kept for next time); a time of one's own added",
                         data["time"] == "07:00:00" and data["days"] == [1, 2, 3, 4, 5, 6, 7]
                         and data["more_times"] == [{"time": "09:00:30", "days": [3, 6, 7]}, {"time": "12:00:00", "days": [1, 3]}]
                         and rows15 == 96 + 1 and added and window.window_settings.get("event_grid_minutes") == 15,
                         (data["more_times"], rows15, added, window.window_settings.get("event_grid_minutes"))))
    window.window_settings["event_grid_minutes"] = 30
    # a block: three events at the same time listed "1 of 3"...; the menu moves one first; disable greys it
    ids = [call("POST", "/events", {"name": f"Block {n}", "time": "23:59:00", "files": [str(media / "x.wav")]})[1]["id"] for n in (1, 2, 3)]
    window.refresh_lists()
    wait(lambda: sum(1 for r in range(window.events_table.rowCount()) if "of 3" in window.events_table.item(r, 1).text()) == 3, 4.0)
    rows = [r for r in range(window.events_table.rowCount()) if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) in ids]
    marks = [window.events_table.item(r, 1).text() for r in rows]
    results.append(check("...events at the same time show as a block: 1 of 3, 2 of 3, 3 of 3", marks == ["1 of 3", "2 of 3", "3 of 3"], marks))
    window.events_table.selectRow(rows[2])
    window.move_event("first")
    wait(lambda: [e["id"] for e in call("GET", "/events")[1] if e["id"] in ids] == [ids[2], ids[0], ids[1]], 4.0)
    order = [e["id"] for e in call("GET", "/events")[1] if e["id"] in ids]
    results.append(check("...Move › First puts it first among them", order == [ids[2], ids[0], ids[1]], order))
    window.refresh_lists()
    wait(lambda: [e["id"] for e in window.events if e["id"] in ids] == [ids[2], ids[0], ids[1]], 3.0)
    window.events_table.selectRow(next(r for r in range(window.events_table.rowCount())
                                       if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) == ids[2]))
    window.move_event("down")
    wait(lambda: [e["id"] for e in call("GET", "/events")[1] if e["id"] in ids] == [ids[0], ids[2], ids[1]], 4.0)
    order = [e["id"] for e in call("GET", "/events")[1] if e["id"] in ids]
    results.append(check("...Move › Down one place", order == [ids[0], ids[2], ids[1]], order))
    # then another row chosen: the list's refreshes leave it chosen (the moved one was selected at every refresh)
    wait(lambda: [e["id"] for e in window.events if e["id"] in ids] == [ids[0], ids[2], ids[1]], 3.0)
    # an engine that can't move it (an older one): the list doesn't keep jumping back to it
    real_call = window.api.call
    window.api.call = lambda method, path, body=None, done=None, **kw: (done(None, "404 no such route") if path == "/events/order"
                                                                          else real_call(method, path, body, done, **kw))
    window.events_table.selectRow(next(r for r in range(window.events_table.rowCount())
                                       if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) == ids[0]))
    window.move_event("last")
    window.api.call = real_call
    other = next(r for r in range(window.events_table.rowCount()) if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) == ids[2])
    window.events_table.selectRow(other)
    for _ in range(3):
        window.refresh_lists()
        wait(lambda: False, 0.4)
    chosen = [window.events_table.item(i.row(), 0).data(w.Qt.ItemDataRole.UserRole) for i in window.events_table.selectionModel().selectedRows()]
    results.append(check("...after a move (even one the engine refused), the row chosen stays chosen through refreshes", chosen == [ids[2]], chosen))
    # the list's order: what runs next first (soonest at the top), then finished ones, then those turned off
    from datetime import date as _date, timedelta as _td
    later = (datetime.now() + _td(minutes=30)).strftime("%H:%M:%S")
    sooner = (datetime.now() + _td(minutes=10)).strftime("%H:%M:%S")
    past = (datetime.now() - _td(minutes=30)).strftime("%H:%M:%S") if datetime.now().hour > 0 else "00:00:00"
    today, tomorrow = _date.today().isoformat(), (_date.today() + _td(days=1)).isoformat()
    sample = [
        {"id": 9001, "name": "Off one", "time": "00:01:00", "files": [], "enabled": False},
        {"id": 9002, "name": "Done today", "time": past, "files": [], "start_date": today, "end_date": today},
        {"id": 9003, "name": "Tomorrow early", "time": "00:05:00", "files": [], "start_date": tomorrow, "end_date": tomorrow},
        {"id": 9004, "name": "Later today", "time": later, "files": []},
        {"id": 9005, "name": "Soon", "time": sooner, "files": []},
    ]
    window.show_events(sample, None)
    listed = [window.events_table.item(r, 3).text().split("  (")[0] for r in range(window.events_table.rowCount())]
    results.append(check("Events: what runs next first, the soonest at the top (tomorrow's after today's), then finished, then off",
                         listed == ["Soon", "Later today", "Tomorrow early", "Done today", "Off one"], listed))
    kinds = [{"id": 9101, "name": "News", "time": later, "files": ["C:/news.mp3"]},
             {"id": 9102, "name": "Ad break", "time": later, "files": ["C:/a.mp3"], "source": "radiq-online", "category": "jingle"},
             {"id": 9103, "name": "Show", "time": later, "files": ["C:/s.mp3"], "source": "radiq-online", "category": "program"},
             {"id": 9104, "name": "Mention", "time": later, "files": [], "source": "radiq-online", "category": "mention"},
             {"id": 9105, "name": "Bridge break", "time": later, "files": ["C:/b.m3u"], "source": "radiq", "category": "jingle"}]
    window.show_events(kinds, None)
    typed = {window.events_table.item(r, 3).text(): window.events_table.item(r, 4).text() for r in range(window.events_table.rowCount())}
    results.append(check("Schedule's Type: Local for the station's own; Break, Program, Mention from RadiQ Online (and RadiQ Bridge's)",
                         typed == {"News": "Local", "Ad break": "Break", "Show": "Program", "Mention": "Mention", "Bridge break": "Break"}
                         and window.events_table.horizontalHeaderItem(4).text() == "Type"
                         and window.side_tabs.tabText(3) == "Schedule", typed))
    window.events_table.clearSelection()
    greyed = not any(b.isEnabled() for b in window.schedule_chosen_buttons)
    window.events_table.selectRow(0)
    chosen_on = all(b.isEnabled() for b in window.schedule_chosen_buttons)
    filled_quiet = window.schedule_empty.isHidden()
    window.show_events([], None)
    empty_told = not window.schedule_empty.isHidden() and "Nothing on the schedule yet" in window.schedule_empty.text()
    results.append(check("Schedule: Edit, Run now and Delete greyed until an item is chosen; an empty list says what to do",
                         greyed and chosen_on and filled_quiet and empty_told, (greyed, chosen_on, filled_quiet, empty_told)))
    window.show_online({"state": {"enabled": False}}, None)
    hint_shown = not window.schedule_hint.isHidden() and "Ads come from RadiQ Online" in window.schedule_hint_text.text()
    window.show_online({"state": {"enabled": True}}, None)
    results.append(check("not linked: the Schedule says ads come from RadiQ Online (Link, Join); linked: not",
                         hint_shown and window.schedule_hint.isHidden()))
    window.show_online({"state": {"enabled": False}}, None)
    # OnAir Phone, not linked: what it needs and the next step (Link this player…, Join); no pairing tried
    phone = w.onair_phone.OnAirPhoneDialog(window)
    told = wait(lambda: phone.linked is False and not phone.link_banner.isHidden(), 4.0)
    opened = []
    real_options = window.show_options
    window.show_options = lambda page=None: opened.append(page)
    phone.pair()
    phone.link_button.click()
    window.show_options = real_options
    results.append(check("OnAir Phone, not linked: says RadiQ Online is needed first with Link this player… (Options › RadiQ "
                         "Online) and Join; Pair a phone, the terms and Client SMS off; no code asked for",
                         told and "Link this player to RadiQ Online first" in phone.link_text.text()
                         and not phone.pair_button.isEnabled() and not phone.terms_link.isEnabled()
                         and not phone.tabs.isTabEnabled(1) and opened == ["RadiQ Online"] and phone.pairing.isHidden(),
                         (told, opened, phone.status.text())))
    phone.close()
    window.refresh_lists()
    wait(lambda: window.events_table.rowCount() > 0 and window.events_table.item(0, 3).text() != "Soon", 4.0)
    # the check before a break: a red line across the window, what can't play and why; ✕ hides it until it changes
    sample = [{"event_id": 1, "name": "Ad break 12:00", "at": "2026-11-20T12:00:00", "in_seconds": 480, "online": True,
               "problems": [{"title": "Vodacom", "file": None, "reason": "it isn't downloaded yet (left out of the break)"},
                            {"title": "Soda", "file": "C:/ads/soda.mp3", "reason": "the file is missing"}]}]
    window.show_break_checks(sample)
    shown, text, sync = window.break_banner.isVisibleTo(window), window.break_text.text(), window.break_sync.isVisibleTo(window)
    window.hide_break_banner()
    window.show_break_checks(sample)
    hidden = not window.break_banner.isVisibleTo(window)
    window.show_break_checks([{**sample[0], "problems": sample[0]["problems"][:1]}])
    changed = window.break_banner.isVisibleTo(window)
    window.show_break_checks([])
    results.append(check("the check before a break: a line across the window (the break, in how long, what can't play and why, "
                         "Sync now for RadiQ Online); ✕ hides it until it changes; gone when nothing is wrong",
                         shown and "Ad break 12:00" in text and "in 8 min" in text and "2 items" in text and "Vodacom" in text
                         and "the file is missing" in text and sync and hidden and changed and not window.break_banner.isVisibleTo(window),
                         (shown, text, sync, hidden, changed)))
    # events at several times (more rows than events): a row low in the list stays chosen through refreshes (the
    # list shrank to one row per event at each refresh, dropping it, so Move did nothing), and the menu's Move works
    more = [{"time": "23:40:00", "days": [1, 2, 3, 4, 5, 6, 7]}, {"time": "23:50:00", "days": [1, 2, 3, 4, 5, 6, 7]}]
    multi = [call("POST", "/events", {"name": f"Multi {n}", "time": "23:30:00", "more_times": more,
                                      "files": [str(media / "x.wav")]})[1]["id"] for n in (1, 2, 3)]
    window.refresh_lists()
    def multi_row(event_id, at):
        return next((r for r in range(window.events_table.rowCount())
                     if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) == event_id
                     and window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole + 1) == at), None)
    wait(lambda: multi_row(multi[2], "23:50:00") is not None, 4.0)
    low = multi_row(multi[0], "23:50:00")
    window.events_table.selectRow(low)
    for _ in range(3):
        window.refresh_lists()
        wait(lambda: False, 0.4)
    chosen = [window.events_table.item(i.row(), 0).data(w.Qt.ItemDataRole.UserRole) for i in window.events_table.selectionModel().selectedRows()]
    window.move_event("down", multi[0], "23:50:00")   # as the right-click menu calls it
    wait(lambda: [e["id"] for e in call("GET", "/events")[1] if e["id"] in multi] == [multi[1], multi[0], multi[2]], 4.0)
    order = [e["id"] for e in call("GET", "/events")[1] if e["id"] in multi]
    results.append(check("...events at several times: a row low in the list stays chosen, and Move › Down moves it",
                         low is not None and low >= len(window.events) and chosen == [multi[0]]
                         and order == [multi[1], multi[0], multi[2]], (low, len(window.events), chosen, order)))
    for i in multi:
        call("DELETE", f"/events/{i}")
    window.refresh_lists()
    window.enable_event(ids[1], False)
    wait(lambda: any(e["id"] == ids[1] and e.get("enabled") is False for e in call("GET", "/events")[1]), 4.0)
    window.refresh_lists()
    wait(lambda: any("(off)" in window.events_table.item(r, 3).text() for r in range(window.events_table.rowCount())), 4.0)
    off = [window.events_table.item(r, 3).text() for r in range(window.events_table.rowCount()) if "(off)" in window.events_table.item(r, 3).text()]
    event = next(e for e in call("GET", "/events")[1] if e["id"] == ids[1])
    results.append(check("...Disable: kept, listed \"(off)\", its files and time unchanged", off == ["Block 2  (off)"]
                         and event["time"] == "23:59:00" and len(event["files"]) == 1, off))
    window.enable_event(ids[1], True)
    wait(lambda: any(e["id"] == ids[1] and e.get("enabled") is True for e in call("GET", "/events")[1]), 4.0)
    results.append(check("...Enable: on again", next(e for e in call("GET", "/events")[1] if e["id"] == ids[1]).get("enabled") is True))
    # the right-click menu opens (shown and closed at once)
    real_exec = w.QMenu.exec
    menus = []
    w.QMenu.exec = lambda self, *a: menus.append([x.text() for x in self.actions() if x.text()])
    row = next(r for r in range(window.events_table.rowCount()) if window.events_table.item(r, 0).data(w.Qt.ItemDataRole.UserRole) == ids[0])
    window.events_menu(window.events_table.visualRect(window.events_table.model().index(row, 0)).center())
    w.QMenu.exec = real_exec
    results.append(check("...the right-click menu: Edit, Enable, Disable, Move, Run now, Delete",
                         menus and all(any(t.startswith(x) for t in menus[0]) for x in ("Edit", "Enable", "Disable", "Move", "Run now", "Delete")),
                         menus))
    # the Events menu in the menu bar: everything about events, for the one chosen in the list; greyed without one
    bar_menu = next(m.menu() for m in window.menuBar().actions() if m.text().replace("&", "") == "Schedule")
    window.events_table.selectRow(row)   # Block 1, enabled, first of its block
    window.update_events_menu()
    texts = [x.text() for x in bar_menu.actions() if x.text()]
    acts = window.event_menu_actions
    chosen_ok = (acts["edit"].isEnabled() and "Block 1" in acts["edit"].text() and acts["disable"].isEnabled()
                 and not acts["enable"].isEnabled() and not acts["up"].isEnabled() and acts["down"].isEnabled())
    window.events_table.clearSelection()
    window.update_events_menu()
    none_ok = not any(acts[k].isEnabled() for k in ("edit", "enable", "disable", "run", "delete")) and not window.event_move_menu.isEnabled()
    playback = next(m.menu() for m in window.menuBar().actions() if m.text().replace("&", "") == "Playback")
    settings_menu = next(m.menu() for m in window.menuBar().actions() if m.text().replace("&", "") == "Settings")
    icons = [x.icon().cacheKey() for x in settings_menu.actions() if x.text().replace("&", "") in ("Options…", "Theme")]
    results.append(check("the Schedule menu: add, show the list, edit/enable/disable/move/run/delete the chosen one (greyed "
                         "without one), the reminder; not in Playback; Theme's icon not Options'",
                         all(any(t.startswith(x) for t in texts) for x in ("Add to the schedule", "Show the schedule", "Edit", "Enable",
                                                                            "Disable", "Move", "Run now", "Delete", "Reminder"))
                         and chosen_ok and none_ok and not any("schedule" in x.text().lower() for x in playback.actions())
                         and len(icons) == 2 and icons[0] != icons[1], (texts, chosen_ok, none_ok, icons)))
    # a cell's own text colour is drawn (Windows 11's style drew every cell alike: an event turned off wasn't grey)
    table = w.QTableWidget(1, 1)
    table.setItemDelegate(w.theme.TextColours(table))
    cell = w.QTableWidgetItem("XXXXXXXXXXXX")
    cell.setForeground(w.QColor("#ff0000"))
    table.setItem(0, 0, cell)
    table.resize(300, 120)
    table.show()
    app.processEvents()
    image = table.grab().toImage()
    red = any(image.pixelColor(x, y).red() > 150 and image.pixelColor(x, y).green() < 80 for x in range(0, 200) for y in range(0, 80))
    table.close()
    results.append(check("...a cell's own colour (greyed, amber) is drawn (Windows 11's style ignored it)", red))
    for i in ids:
        call("DELETE", f"/events/{i}")

    # the reminder before a timed event: a calm line across the window and the countdown in the accent colour, N seconds before
    window.window_settings["event_alert_seconds"] = 10
    soon = (datetime.now() + timedelta(seconds=7)).strftime("%H:%M:%S")
    code, alert_event = call("POST", "/events", {"name": "Alert me", "time": soon, "files": []})   # a screen event: nothing plays
    def alerting():
        window.refresh_status()
        return window.event_alert.isVisible() and "Alert me" in window.event_alert.text()
    shown = wait(alerting, 6.0)
    text = window.event_alert.text()
    calm = "Coming up" in text and " at " in text   # what, when (12-hour time) and how
    results.append(check("event reminder: 10 s before, a calm line says what comes up and when (no ⚠, no flashing red)",
                         shown and calm and "⚠" not in text and window.next_event.property("alert") == "soon", text))
    wait(lambda: (window.refresh_status(), False)[1], 9.0)
    results.append(check("...gone once it has started", not window.event_alert.isVisible() and window.next_event.property("alert") == "",
                         window.event_alert.text()))
    window.window_settings["event_alert_seconds"] = 0
    window.show_event_alert({"name": "Off", "in_seconds": 3, "hard": True}, "playing")
    off = window.event_alert.isVisible()
    window.window_settings["event_alert_seconds"] = 10
    window.show_event_alert({"name": "Far", "in_seconds": 45, "hard": True}, "playing")
    far = window.event_alert.isVisible()
    results.append(check("...turned off (0) or the event further away than the setting: no alert", not off and not far, (off, far)))
    call("DELETE", f"/events/{alert_event['id']}")
    dialog = w.options.OptionsDialog(window, "Schedule")   # as Schedule › Reminder before scheduled items… opens it
    on_page = dialog.page_title.text() == "Schedule"
    wait(lambda: dialog.event_alert.value() == 10, 3.0)
    loaded = dialog.event_alert.value()
    dialog.event_alert.setValue(15)
    dialog.apply(False)
    dialog.close()
    results.append(check("...set in Options › Events (10 s by default), saved",
                         on_page and loaded == 10 and window.window_settings.get("event_alert_seconds") == 15, (loaded, window.window_settings.get("event_alert_seconds"))))
    window.window_settings["event_alert_seconds"] = 10
    # Options › Output: a new output or delay saved asks to restart the engine (it takes effect only then); No leaves it
    # for the next start (the page says so); saving without changing them, or putting them back, asks nothing
    restart_asked, restarted = [], []
    real_options_question, real_restart = w.options.QMessageBox.question, window.restart_engine
    w.options.QMessageBox.question = lambda *a, **k: (restart_asked.append(a[1]), w.options.QMessageBox.StandardButton.No)[1]
    window.restart_engine = lambda ask=True: restarted.append(ask)
    dialog = w.options.OptionsDialog(window, "Output")
    wait(lambda: dialog.device_box.count() > 0 and dialog.delay.isEnabled(), 3.0)
    dialog.apply(False)
    wait(lambda: dialog.note.text() == "Saved", 3.0)
    unchanged_asked = list(restart_asked)
    dialog.note.setText("")
    dialog.delay.setValue(dialog.delay.value() + 7)
    dialog.apply(False)
    wait(lambda: dialog.note.text() == "Saved" and restart_asked, 3.0)
    changed_asked, note = list(restart_asked), dialog.restart_note.text()
    w.options.QMessageBox.question = lambda *a, **k: (restart_asked.append(a[1]), w.options.QMessageBox.StandardButton.Yes)[1]
    dialog.note.setText("")
    dialog.delay.setValue(dialog.delay.value() + 1)
    dialog.apply(False)
    wait(lambda: dialog.note.text() == "Saved" and restarted, 3.0)
    yes_restarts = restarted == [False]
    restart_asked.clear()
    dialog.note.setText("")
    dialog.delay.setValue(dialog.delay.value() - 8)   # back as the engine started: no restart needed
    dialog.apply(False)
    wait(lambda: dialog.note.text() == "Saved", 3.0)
    time.sleep(0.3)
    back_asked = list(restart_asked)
    # saved before the list of sound cards is read (the boxes still empty): the station's card is kept, nothing asked
    card_before = call("GET", "/settings")[1].get("device")
    dialog.device_box.clear()
    dialog.headphones_box.clear()
    dialog.note.setText("")
    dialog.apply(False)
    wait(lambda: dialog.note.text() == "Saved", 3.0)
    time.sleep(0.3)
    card_kept = call("GET", "/settings")[1].get("device") == card_before and card_before is not None and not restart_asked
    results.append(check("...saved before the sound cards are listed (Options applied at once): the station's output kept, "
                         "not changed to Windows' default", card_kept, (card_before, call("GET", "/settings")[1].get("device"), restart_asked)))
    dialog.close()
    w.options.QMessageBox.question, window.restart_engine = real_options_question, real_restart
    results.append(check("Options › Output: a new output or delay saved asks to restart the engine (Yes restarts it, No "
                         "leaves the note); unchanged or put back, nothing asked",
                         not unchanged_asked and changed_asked == ["Restart to use the new output"] and "restart" in note
                         and yes_restarts and not back_asked,
                         (unchanged_asked, changed_asked, note, restarted, back_asked)))
    # Break recordings: Options › Events (on, 30 days, saved), Tools › Break recordings… lists a day's with the ads in them
    dialog = w.options.OptionsDialog(window, "Schedule")
    wait(lambda: dialog.record_breaks.isEnabled(), 3.0)
    loaded = (dialog.record_breaks.isChecked(), dialog.record_days.value())
    dialog.record_days.setValue(45)
    dialog.apply(False)
    wait(lambda: call("GET", "/recordings")[1].get("settings", {}).get("keep_days") == 45, 3.0)
    dialog.close()
    folder = Path(call("GET", "/recordings")[1]["folder"]) / datetime.now().strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "120000 Ad break 12-00.mp3").write_bytes(bytes([0xff, 0xfb]) + bytes(400))
    (folder / "120000 Ad break 12-00.json").write_text(json.dumps({"name": "Ad break 12:00", "started": datetime.now().strftime("%Y-%m-%dT12:00:00.000"),
        "seconds": 70.0, "items": [{"title": "Vodacom", "file": "v.mp3", "start_time": "", "at_seconds": 5.0},
                                    {"title": "Soda", "file": "s.mp3", "start_time": "", "at_seconds": 35.0}]}), encoding="utf-8")
    recordings = w.RecordingsDialog(window)
    # its own row (an earlier check's break may be recorded too, really)
    mine = lambda: next((r for r in range(recordings.table.rowCount()) if recordings.table.item(r, 1).text() == "Ad break 12:00"), None)
    wait(lambda: mine() is not None, 3.0)
    r = mine()
    row = [recordings.table.item(r, c).text() for c in range(4)] if r is not None else []
    tip = recordings.table.item(r, 3).toolTip() if r is not None else ""
    recordings.close()
    results.append(check("break recordings: Options › Events (on, 30 days by default, saved); Tools › Break recordings… lists "
                         "the day's, with the ads in each and where they start",
                         loaded == (True, 30) and call("GET", "/recordings")[1]["settings"]["keep_days"] == 45
                         and row[:2] == ["12:00:00", "Ad break 12:00"] and row[3] == "2: Vodacom, Soda"
                         and "0:05   Vodacom" in tip and "0:35   Soda" in tip, (loaded, row, tip)))

    # Start with Windows (Windows): one option, the player's Run entry; the engine's own Run entry (from before) is
    # taken away. Faked here, so this PC's real entries aren't touched.
    if sys.platform == "win32":
        runs = {"window": False, "engine": True}   # as set up by an older version: the engine's own entry
        real = (window.window_logon, window.set_window_logon, window.set_start_with_windows)
        window.window_logon = lambda: runs["window"]
        window.set_window_logon = lambda on: runs.__setitem__("window", on)
        def engine_entry(on):
            runs["engine"] = on
            window.start_with_windows.setChecked(on)
        window.set_start_with_windows = engine_entry
        window.start_with_windows.setChecked(True)
        dialog = w.options.OptionsDialog(window, "General")
        shown_on = dialog.start_with_windows.isChecked()
        labels = [b.text() for b in dialog.findChildren(w.QCheckBox)]
        dialog.apply(False)
        moved = dict(runs)
        dialog.start_with_windows.setChecked(False)
        dialog.apply(False)
        off = dict(runs)
        dialog.close()
        window.window_logon, window.set_window_logon, window.set_start_with_windows = real
        results.append(check("Options › General: Start with Windows opens the player (its Run entry; the engine's own "
                             "taken away; off removes it); new names, no separate \"open the window at logon\"",
                             shown_on and moved == {"window": True, "engine": False} and off == {"window": False, "engine": False}
                             and all(x in labels for x in ("Start with Windows", "Restart the player if it crashes or hangs",
                                                           "Resume playback", "Minimise to the system tray on close"))
                             and not any("log in" in x for x in labels), (shown_on, moved, off, labels)))

    # close to the tray (Options › General › Closing): the window hides, the engine plays on; Show brings it back
    real_tray = w.QSystemTrayIcon.isSystemTrayAvailable
    w.QSystemTrayIcon.isSystemTrayAvailable = staticmethod(lambda: True)   # the offscreen screen has no tray
    window.show()
    window.save_window_settings({**window.window_settings, "close_to_tray": True})
    window.close()
    app.processEvents()
    hidden = not window.isVisible() and window.tray is not None and window.tray.isVisible()
    engine_on = call("GET", "/status")[0] == 200
    window.bring_to_front()
    app.processEvents()
    results.append(check("close to the tray: the window hides (the engine plays on), Show brings it back",
                         hidden and engine_on and window.isVisible(), (hidden, engine_on)))
    window.save_window_settings({**window.window_settings, "close_to_tray": False})
    results.append(check("...turned off: no tray icon", not window.tray.isVisible()))
    w.QSystemTrayIcon.isSystemTrayAvailable = real_tray
    window.hide()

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
    call("POST", "/queue", {"files": [str(media / "x.wav")]})
    call("POST", "/play")   # playing when the window closes: the next start still waits for Play
    time.sleep(1.2)
    window.show()  # closed already: shown again so it can be closed again
    window.close()
    try:
        code = engine.wait(10)
    except subprocess.TimeoutExpired:
        code = None
    results.append(check("setting on: closing the window closes the engine", code == 0, f"exit code {code}"))
    # the window's Qt objects are kept until the test ends with os._exit, as the window itself does: freeing
    # them here crashed now and then (an access violation in Qt's teardown, after every check had passed)
    KEEP.append(dict(locals()))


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
        state = json.loads((data / "state.json").read_text(encoding="utf-8"))
        results.append(check("closed with the window while playing: the next start waits for Play", state.get("playing") is False, state))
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
