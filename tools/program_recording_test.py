"""Program recordings: whole shows as they air (--device null, port 9332, a temp data folder). Off by default; wrong
settings refused; a show of the station's own list on air now recorded from what the player plays, to its end (the
minute's turn), with what played in it listed and the song's sound in it; the next show recorded from an input (the
built-in "test-tone": the tone's level, not the song's); an input that can't be opened: the player's sound instead,
and why; turned off, the one under way ends; a show saved in parts (one file a minute here) from an input, the next
part beginning where the one before ended; Tools › Program recordings (offscreen): the day's recordings and what played
in each, the settings filled in, a show added and saved. About five minutes.

    python tools/program_recording_test.py [engine exe]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_test import EXE, check, tone  # noqa: E402

PORT = 9332
API = f"http://127.0.0.1:{PORT}/api"
DATA_NAME = "RadiQ Player (development)"
SHOTS = os.environ.get("RADIQ_SHOTS")   # a folder: the window's pages saved there as pictures
KEEP = []


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(condition, seconds):
    end = time.time() + seconds
    while time.time() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.5)
    return None


def until(moment):
    """Sleeps until a wall-clock moment."""
    left = (moment - datetime.now()).total_seconds()
    if left > 0:
        time.sleep(left)


def level(file, start, end):
    """The loudest peak in [start, end) seconds of a recording (the engine's waveform)."""
    code, wave = call("GET", f"/waveform?points=400&file={urllib.parse.quote(file)}")
    peaks = wave.get("peaks", []) if code == 200 else []
    if not peaks:
        return 0.0
    per = len(peaks) / max(wave.get("seconds", 1), 0.1)
    return round(max(peaks[int(start * per):int(end * per)] or [0]), 3)


def taken(name):
    return next((t for t in call("GET", "/program-recordings")[1].get("recordings", []) if t.get("name") == name), None)


def window_checks(appdata, results):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["APPDATA"] = str(appdata)
    (appdata / DATA_NAME).mkdir(parents=True)
    (appdata / DATA_NAME / "window.json").write_text(json.dumps({"show_splash": False}))
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "window"))
    import radiq_player_window as w
    import theme
    theme.use("dark")
    from PyQt6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    w.StudioWindow.start_engine = lambda self: None
    w.window_at_logon = lambda name=None: False
    w.set_window_at_logon = lambda on, name=None: None
    w.StudioWindow.set_start_with_windows = lambda self, on: self.start_with_windows.setChecked(False)
    w.StudioWindow.show_start_with_windows = lambda self: self.start_with_windows.setChecked(False)
    window = w.StudioWindow(f"http://127.0.0.1:{PORT}", None, w.options.load_window_settings(appdata / DATA_NAME / "window.json"))

    def pump(condition, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.03)
        return False

    pump(lambda: getattr(window, "engine_up", False))
    menu = [a.text() for a in window.menuBar().actions() for a in (a.menu().actions() if a.menu() else [])]
    dialog = w.program_recordings.ProgramRecordingsDialog(window)
    dialog.show()
    shown = pump(lambda: dialog.table.rowCount() == 5)
    names = [dialog.table.item(r, 1).text() for r in range(dialog.table.rowCount())]
    played = dialog.table.item(0, 3).text() if dialog.table.rowCount() else ""
    spans = [dialog.table.item(r, 0).text() for r in range(dialog.table.rowCount())]
    results.append(check("Tools › Program recordings…: opens on Recordings (no Save; Listen on each row), today's three listed (from…to, show, length, what played), "
                         "where they're saved, off said",
                         "Program recordings…" in menu and shown and sorted(names) == ["Desk test", "Long show (part 1)", "Long show (part 2)", "Lost input", "Morning test"]
                         and dialog.tabs.currentIndex() == 0 and dialog.save_button.isHidden() and dialog.table_empty.isHidden()
                         and all(dialog.table.cellWidget(r, 4).findChild(w.program_recordings.QPushButton).text() == "Listen" for r in range(5))
                         and dialog.close_button.width() < dialog.width() / 3 and dialog.close_button.x() > dialog.width() / 2 and all(" to " in s for s in spans)
                         and "program recordings" in dialog.list_note.text()
                         and any("song" in (dialog.table.item(r, 3).text()) for r in range(5)) and "Off" in dialog.state.text(),
                         (names, spans, played, dialog.state.text()[:80])))
    today = datetime.now().date().isoformat()
    empty = [dialog.empty_text(a) for a in (
        {"date": today, "settings": {"enabled": False}},
        {"date": today, "settings": {"enabled": True}, "next": {"name": "The Motel", "at": today + "T18:00:00"}},
        {"date": "2020-01-01", "settings": {"enabled": True}})]
    results.append(check("...an empty day says why: off (how to turn it on), the next show and its time, an earlier day",
                         "Record shows as they air" in empty[0] and "The Motel" in empty[1] and "6:00 PM" in empty[1]
                         and "that day" in empty[2], empty))
    if SHOTS:
        dialog.tabs.setCurrentIndex(0)
        app.processEvents()
        dialog.grab().save(str(Path(SHOTS) / "program_recordings_list.png"))
    dialog.tabs.setCurrentIndex(1)
    filled = (dialog.save_button.isVisible() and not dialog.enabled.isChecked() and dialog.shows_table.rowCount() == 1 and dialog.split.currentData() == 0 and dialog.source.itemData(0) == ""
              and dialog.quality.currentData() == 128 and dialog.keep.value() == 14 and dialog.timetable.isHidden()
              and dialog.folder_text.text().endswith("program recordings") and not dialog.default_folder.isEnabled())
    opened = []
    window.show_options = lambda page=None: opened.append(("options", page))
    window.show_join = lambda: opened.append(("join", None))
    links = dialog.timetable_note.text()
    dialog.timetable_note.linkActivated.emit("link")
    dialog.timetable_note.linkActivated.emit("join")
    filled = filled and "href='link'" in links and "href='join'" in links and opened == [("options", "RadiQ Online"), ("join", None)]
    results.append(check("...Shows and settings (Save in the footer beside Close; not linked: Link this player… and Join RadiQ Online… work): the show, what the player plays, 128 kbps, one file a show, 14 days; the timetable only when linked",
                         filled, [dialog.shows_table.item(r, 0).text() for r in range(dialog.shows_table.rowCount())]))
    dialog.shows = [{"name": "The Morning Show", "start": "06:00", "end": "09:00", "days": [1, 2, 3, 4, 5]},
                    {"name": "Night Drive", "start": "22:00", "end": "02:00", "days": []}]
    dialog.draw_shows()
    dialog.enabled.setChecked(True)
    dialog.keep.setValue(30)
    dialog.split.setCurrentIndex(dialog.split.findData(30))
    chosen = appdata / "Recorded shows"
    dialog.folder = str(chosen)
    dialog.show_folder()
    dialog.save()
    saved = pump(lambda: dialog.saved_note.text().startswith("Saved"))
    s = call("GET", "/program-recordings")[1]
    results.append(check("...a show added, a file every 30 minutes and another folder chosen, saved: the engine has them, the next show said (06:00 or 22:00)",
                         saved and [x["name"] for x in s["settings"]["shows"]] == ["The Morning Show", "Night Drive"]
                         and s["settings"]["keep_days"] == 30 and s["settings"]["enabled"] and s["settings"]["split_minutes"] == 30
                         and "6 MP3s of 30 minutes" in dialog.split_note.text()
                         and s["settings"]["folder"] == str(chosen) and chosen.is_dir() and dialog.default_folder.isEnabled()
                         and (s.get("next") or {}).get("name") in ("The Morning Show", "Night Drive")
                         and dialog.shows_table.item(0, 2).text() == "Mon to Fri",
                         (dialog.saved_note.text(), s.get("next"), s.get("now"))))
    if SHOTS:
        pump(lambda: False, 1.0)
        dialog.grab().save(str(Path(SHOTS) / "program_recordings_settings.png"))
    # the main window's light: on between shows, REC with the show's name while one records, hidden when off
    between = pump(lambda: window.rec_button.isVisibleTo(window) and window.rec_button.text() == "○ Recording on")
    window.show_program_recording({"program_recordings_on": True,
                                   "program_recording": {"name": "The Motel (part 3)", "since": "2026-11-28T17:30:00", "until": "2026-11-28T17:45:00"}})
    recording = window.rec_button.text()
    told = window.rec_button.toolTip()
    window.show_program_recording({"program_recordings_on": False})
    results.append(check("the main window's status bar: Recording on between shows, ● REC and the show while one records (until when), hidden when off",
                         between and recording == "● REC  The Motel (part 3)" and "5:45 PM" in told and not window.rec_button.isVisibleTo(window),
                         (window.rec_button.text(), recording, told)))
    call("POST", "/program-recordings/settings", {"enabled": False})
    dialog.close()
    window.close()
    KEEP.append(dict(locals()))


def main():
    work = Path(tempfile.mkdtemp(prefix="radiq_shows_"))
    media, data = work / "media", work / "data"
    media.mkdir()
    data.mkdir()
    tone(media / "song.wav", 240, amp=8000)   # 0.24 of full scale, longer than the test
    (data / "config.json").write_text(json.dumps({"crossfade_seconds": 0, "trim_silence": False, "normalize_loudness": False,
                                                  "limiter": False, "resume_on_start": False}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        wait(lambda: call("GET", "/status")[0] == 200, 10)
        first = call("GET", "/program-recordings")[1]
        s = first.get("settings", {})
        results.append(check("off by default; RadiQ Online's timetable used when linked; 14 days kept at 128 kbps; the test-tone input listed",
                             s.get("enabled") is False and s.get("timetable") is True and s.get("keep_days") == 14 and s.get("kbps") == 128
                             and first.get("recordings") == [] and first.get("now") is None and "test-tone" in first.get("inputs", []), s))
        wrong = [call("POST", "/program-recordings/settings", body)[0] for body in (
            {"shows": [{"name": "X", "start": "25:00", "end": "26:00"}]}, {"shows": [{"name": "X", "start": "06:00", "end": "06:00"}]},
            {"shows": [{"name": "", "start": "06:00", "end": "07:00"}]}, {"shows": [{"name": "X", "start": "06:00", "end": "07:00", "days": [8]}]},
            {"kbps": 100}, {"keep_days": 0})]
        results.append(check("wrong settings refused: a time, a show ending as it starts, no name, a day, the bitrate, the days kept",
                             wrong == [400] * 6, wrong))

        # three one-minute shows in a row, from the start of a minute with time to spare
        if datetime.now().second > 30:
            until(datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=1, seconds=1))
        m = datetime.now().replace(second=0, microsecond=0)
        hm = lambda d: d.strftime("%H:%M")   # noqa: E731
        shows = [{"name": "Morning test", "start": hm(m), "end": hm(m + timedelta(minutes=1))},
                 {"name": "Desk test", "start": hm(m + timedelta(minutes=1)), "end": hm(m + timedelta(minutes=2))},
                 {"name": "Lost input", "start": hm(m + timedelta(minutes=2)), "end": hm(m + timedelta(minutes=3)), "days": []}]
        code, answer = call("POST", "/program-recordings/settings", {"enabled": True, "shows": shows, "source": ""})
        results.append(check("turned on with three shows of the station's own: saved (config.json)",
                             code == 200 and answer["settings"]["enabled"] and len(answer["settings"]["shows"]) == 3
                             and json.loads((data / "config.json").read_text(encoding="utf-8"))["program_recordings"]["enabled"] is True,
                             answer.get("settings")))
        on = wait(lambda: call("GET", "/status")[1].get("program_recording"), 5)
        call("POST", "/queue", {"files": [str(media / "song.wav")]})
        call("POST", "/play")
        listed = wait(lambda: taken("Morning test"), 5)
        results.append(check("a show on air now: recorded at once (the status says so), listed while it records",
                             bool(on) and on.get("name") == "Morning test" and bool(listed) and listed.get("recording") is True,
                             (on, listed and {k: listed.get(k) for k in ("name", "recording")})))
        # the input for the next show
        call("POST", "/program-recordings/settings", {"source": "test-tone"})
        until(m + timedelta(minutes=1, seconds=4))
        a = taken("Morning test") or {}
        took = (datetime.fromisoformat(a.get("started", "2000-01-01T00:00:00")[:19]) - m).total_seconds()
        results.append(check("...it ends with its time (the minute's turn), the length right, the song that started in it listed",
                             a.get("recording") is False and abs(took + a.get("seconds", 0) - 60) < 3
                             and [Path(i.get("file", "")).name for i in a.get("items", [])] == ["song.wav"],
                             {k: a.get(k) for k in ("started", "seconds", "recording")} | {"items": [i.get("title") for i in a.get("items", [])]}))
        if a.get("file"):
            heard = level(a["file"], 10, a.get("seconds", 30) - 5)
            results.append(check("...its sound is what the player played (the song, 0.24)", abs(heard - 0.24) < 0.05, heard))
        results.append(check("...in its own folder: program recordings/<date>/",
                             Path(a.get("file", "")).parent.parent == data / "program recordings", a.get("file")))
        now_b = call("GET", "/program-recordings")[1].get("now") or {}
        results.append(check("the next show starts by itself as the first ends", now_b.get("name") == "Desk test", now_b))
        # the next input can't be opened
        call("POST", "/program-recordings/settings", {"source": "no such input here"})
        until(m + timedelta(minutes=2, seconds=5))
        b = taken("Desk test") or {}
        if b.get("file"):
            heard = level(b["file"], 5, b.get("seconds", 30) - 5)
            results.append(check("...recorded from its input (test-tone, 0.1), not the song (0.24); finished at its end",
                                 abs(heard - 0.1) < 0.03 and b.get("recording") is False, (heard, b.get("seconds"))))
        else:
            results.append(check("...recorded from its input", False, b))
        lost = call("GET", "/program-recordings")[1]
        results.append(check("an input that can't be opened: what the player plays instead, and why",
                             (lost.get("now") or {}).get("name") == "Lost input" and "couldn't be opened" in (lost.get("note") or ""),
                             (lost.get("now"), lost.get("note"))))
        time.sleep(4)
        call("POST", "/program-recordings/settings", {"enabled": False})
        ended = wait(lambda: (taken("Lost input") or {}).get("recording") is False, 10)
        c = taken("Lost input") or {}
        heard = level(c["file"], 1, max(c.get("seconds", 3) - 1, 2)) if c.get("file") else 0
        results.append(check("...its sound the player's (the song); turned off, the one under way ends",
                             bool(ended) and abs(heard - 0.24) < 0.05 and call("GET", "/status")[1].get("program_recording") is None,
                             (heard, c.get("seconds"))))
        # a two-minute show saved a file a minute, from the input
        long = [{"name": "Long show", "start": hm(m + timedelta(minutes=3)), "end": hm(m + timedelta(minutes=5))}]
        code, _ = call("POST", "/program-recordings/settings", {"enabled": True, "shows": long, "source": "test-tone", "split_minutes": 1})
        refused = call("POST", "/program-recordings/settings", {"split_minutes": 300})[0]
        until(m + timedelta(minutes=5, seconds=5))
        one, two = taken("Long show (part 1)") or {}, taken("Long show (part 2)") or {}
        gap = None
        if one.get("started") and two.get("started"):
            gap = (datetime.fromisoformat(two["started"]) - datetime.fromisoformat(one["started"])).total_seconds() - one.get("seconds", 0)
        levels = [level(x["file"], 3, x.get("seconds", 10) - 3) if x.get("file") else 0 for x in (one, two)]
        results.append(check("saved in parts (a file a minute): part 1 and part 2, the second beginning where the first ended, both "
                             "from the input (test-tone, 0.1), both finished; 300 minutes refused",
                             code == 200 and refused == 400 and gap is not None and abs(gap) < 0.3
                             and abs(two.get("seconds", 0) - 60) < 2 and all(abs(x - 0.1) < 0.03 for x in levels)
                             and one.get("recording") is False and two.get("recording") is False,
                             (one.get("started"), one.get("seconds"), two.get("started"), two.get("seconds"), gap, levels)))
        call("POST", "/program-recordings/settings", {"enabled": False, "source": "", "split_minutes": 0})
        # a take the engine stopped in (killed, restarted): its .json says recording but isn't kept up; listed as cut short,
        # its length to the MP3's last write
        day = Path(call("GET", "/program-recordings")[1]["folder"]) / datetime.now().date().isoformat()
        started = datetime.now() - timedelta(minutes=20)
        stale = day / "cut-short-test.json"
        stale.write_text(json.dumps({"name": "Cut short", "started": started.strftime("%Y-%m-%dT%H:%M:%S.000"), "seconds": 60.0,
                                     "items": [], "recording": True}), encoding="utf-8")
        (day / "cut-short-test.mp3").write_bytes(bytes(1000))
        os.utime(stale, (time.time() - 600, time.time() - 600))
        os.utime(day / "cut-short-test.mp3", (time.time() - 300, (started + timedelta(minutes=15)).timestamp()))
        cut = taken("Cut short") or {}
        for gone in ("cut-short-test.json", "cut-short-test.mp3"):
            (day / gone).unlink()
        results.append(check("a take cut short (its .json not kept up): not recording, cut short, its length to the MP3's last write (15 min)",
                             cut.get("recording") is False and cut.get("cut_short") is True and abs(cut.get("seconds", 0) - 900) < 2, cut))
        results.append(check("no underruns", call("GET", "/status")[1].get("underruns") == 0))
        window_checks(work / "appdata", results)
    finally:
        try:
            call("POST", "/quit", {})
        except OSError:
            pass
        try:
            engine.wait(10)
        except subprocess.TimeoutExpired:
            engine.kill()
        shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
