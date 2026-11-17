"""Checks the RadiQ Desktop adapter (integration/radiq_desktop/RadiqPlayer) against the engine, the way
RadiQ Desktop uses a player: status, adding a break playlist, a program and a mention script, the events
list, running and deleting events, and confirming plays from the play log.

    python tools/radiq_link_test.py [--radiq D:\\path\\to\\radiq_desktop_app_v3] [path to radiq-engine(.exe)]

RadiQ Desktop's Players/base.py is only read (no .pyc is written there). The engine runs with
--device null on port 9398 with a temporary data folder: nothing is played aloud.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from e2e_test import tone  # noqa: E402

args = sys.argv[1:]
RADIQ = Path(r"D:\TheCoverage\radiq_desktop_app\radiq_desktop_app_v3")
if "--radiq" in args:
    i = args.index("--radiq")
    RADIQ = Path(args[i + 1])
    del args[i:i + 2]
EXE = Path(args[0]) if args else ROOT / "engine" / "target" / "release" / (
    "radiq-engine.exe" if sys.platform == "win32" else "radiq-engine")
PORT = 9398
KEY = "test-key"
DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']


def load_adapter():
    if not (RADIQ / "Players" / "base.py").exists():
        sys.exit(f"RadiQ Desktop not found at {RADIQ} (use --radiq)")
    sys.path.insert(0, str(RADIQ))
    path = ROOT / "integration" / "radiq_desktop" / "RadiqPlayer" / "radiq_player.py"
    spec = importlib.util.spec_from_file_location("radiq_player_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    return ok


def radiq_event(name, file_path, at, category):
    # the shape Controllers/week_schedule.py gives a player
    day = at.date().isoformat()
    return {'task_name': name, 'file_path': str(file_path), 'start_time': at.strftime("%H:%M:%S"),
            'start_date': day, 'end_date': (at.date() + timedelta(days=1)).isoformat(),
            'day': DAYS[at.weekday()], 'category': category}


def wait_until(at):
    delay = (at - datetime.now()).total_seconds()
    if delay > 0:
        time.sleep(delay)


def main():
    adapter = load_adapter()
    from Players.base import RadioPlayer, player_event

    work = Path(tempfile.mkdtemp(prefix="radiq_link_"))
    media = work / "media"
    media.mkdir()
    tone(media / "song.wav", 30.0, freq=330)
    tone(media / "ad one.wav", 2.0, freq=880)
    tone(media / "ad two.wav", 2.0, freq=990)
    tone(media / "program.wav", 3.0, freq=550)
    (media / "Mention script.pdf").write_bytes(b"%PDF-1.4\n%test\n")
    data = work / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"password": KEY}), encoding="utf-8")
    engine = subprocess.Popen([str(EXE), "--device", "null", "--data-dir", str(data), "--listen", f"127.0.0.1:{PORT}"],
                              stdout=subprocess.DEVNULL, stderr=open(work / "engine_stderr.txt", "w"))
    player = adapter.RadiqPlayerPlayer(ip="127.0.0.1", port=str(PORT), password=KEY)
    results = []
    try:
        results.append(check("adapter is a complete RadioPlayer", isinstance(player, RadioPlayer)))
        for _ in range(50):
            status = player.get_status()
            if 'response' in status:
                break
            time.sleep(0.1)
        results.append(check("get_status gives the version", bool(status.get('response', {}).get('version')),
                             status.get('response', {}).get('version') or status.get('error')))
        wrong = adapter.RadiqPlayerPlayer(ip="127.0.0.1", port=str(PORT), password="wrong").get_status()
        results.append(check("a wrong key is refused", 'error' in wrong, wrong.get('error')))
        down = adapter.RadiqPlayerPlayer(ip="127.0.0.1", port="9397").get_status()
        results.append(check("a player that isn't running gives an error", 'error' in down, down.get('error')))

        # music on air, as at a station
        player._call('POST', '/queue', {'files': [str(media / "song.wav")]})
        player._call('POST', '/play', {})

        now = datetime.now().replace(microsecond=0)
        mention_at = now + timedelta(seconds=4)
        break_at = now + timedelta(seconds=7)
        playlist = work / f"{DAYS[break_at.weekday()]}_{break_at:%H_%M}.m3u"
        playlist.write_text(f"{media / 'ad one.wav'}\n{media / 'ad two.wav'}\n", encoding="utf-8")
        tomorrow = now + timedelta(days=1)

        mention = player.add_event(radiq_event("Mention", media / "Mention script.pdf", mention_at, 'mention'))
        block = player.add_event(radiq_event(f"{playlist.stem} Ads Block", playlist, break_at, 'jingle'))
        program = player.add_event(radiq_event("Kilimo Leo", media / "program.wav", tomorrow, 'program'))
        ids = [mention.get('response'), block.get('response'), program.get('response')]
        results.append(check("add_event returns the player's ids", all(isinstance(i, str) and i for i in ids),
                             f"{ids} {mention.get('error') or block.get('error') or program.get('error') or ''}"))
        bad = player.add_event(dict(radiq_event("Bad", playlist, break_at, 'jingle'), day='Someday'))
        results.append(check("an unknown day is an error", 'error' in bad, bad.get('error')))

        events = player.get_events().get('response') or []
        by_id = {event['id']: event for event in events}
        results.append(check("get_events lists them", all(i in by_id for i in ids), f"{len(events)} events"))
        results.append(check("events keep player_event's keys", all(set(e) == set(player_event()) for e in events)))
        e = by_id.get(ids[1], {})
        results.append(check("break: group, file, window as RadioBOSS shows it",
                             e.get('group') == "RadiQ Jingle" and e.get('file_path') == str(playlist)
                             and e.get('start') == f"{break_at:%Y-%m-%d %H:%M:%S}"
                             and e.get('end') == f"{(break_at + timedelta(days=1)):%Y-%m-%d} 00:00:00",
                             f"{e.get('group')}, {e.get('start')} -> {e.get('end')}"))
        results.append(check("break: next run and countdown", e.get('next_run') == f"{break_at:%H:%M:%S}"
                             and e.get('time_to_start', '').startswith("00:00:0"),
                             f"{e.get('next_run')} in {e.get('time_to_start')}"))
        p = by_id.get(ids[2], {})
        results.append(check("program tomorrow: its countdown", p.get('group') == "RadiQ Program"
                             and p.get('time_to_start', '').startswith("23:59:"),
                             p.get('time_to_start')))

        # the mention's time: the song goes on, nothing is played
        wait_until(mention_at + timedelta(seconds=1))
        on_air = player._call('GET', '/status')['response']['now_playing'] or {}
        results.append(check("a mention script doesn't interrupt the music", on_air.get('file') == str(media / "song.wav"),
                             on_air.get('title')))

        # the break plays both ads; RadiQ confirms each by file name and start time
        wait_until(break_at + timedelta(seconds=5))
        played = player.get_last_played().get('response') or []
        names = {track['filename']: track['start_time'] for track in played}
        first = names.get(str(media / "ad one.wav"))
        second = names.get(str(media / "ad two.wav"))
        results.append(check("get_last_played has each ad of the break", first is not None and second is not None,
                             f"{len(played)} plays"))
        results.append(check("the break started on time, to the second", first == break_at, f"{first} vs {break_at}"))
        results.append(check("start times are whole seconds, newest first",
                             all(t['start_time'].microsecond == 0 for t in played)
                             and [t['start_time'] for t in played] == sorted((t['start_time'] for t in played), reverse=True)))
        results.append(check("the mention left no play", not any(t['filename'].endswith(".pdf") for t in played)))
        results.append(check("...and isn't opened in RadiQ Player's window too (RadiQ Bridge shows its own)",
                             player._call("GET", "/scripts")["response"] == []))

        # running the program now, as RadiQ's "run" does
        ran = player.run_event(ids[2])
        time.sleep(1.5)
        info = player.get_playback_info().get('response') or {}
        results.append(check("run_event plays it now", 'response' in ran and info.get('current_track') == "program",
                             f"{ran} / {info}"))
        results.append(check("get_playback_info has current, previous, next",
                             set(info) == {'current_track', 'prev_track', 'next_track'} and info.get('prev_track') == "ad two",
                             info))
        before = player._call("GET", "/status")["response"].get("volume")
        results.append(check("set_volume: answered, the program's volume left alone (the mic dips the music itself)",
                             player.set_volume(0).get('response') == 0 and player._call("GET", "/status")["response"].get("volume") == before,
                             before))
        mic = player.set_microphone(True)
        results.append(check("the microphone: without a mic set up RadiQ is told how to set one; read as off",
                             'error' in mic and 'Mic / line input' in mic['error'] and player.get_microphone().get('response') is False,
                             (mic, player.get_microphone())))

        deleted = [player.delete_event(i) for i in ids]
        left = {event['id'] for event in player.get_events().get('response') or []}
        results.append(check("delete_event removes them", all('response' in d for d in deleted) and not (left & set(ids))))
        results.append(check("deleting an unknown event is an error", 'error' in player.delete_event("999999")))
    finally:
        engine.terminate()
        engine.wait(5)
    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed")
    if passed != len(results):
        print("engine log:", (data / "engine.log").read_text(encoding="utf-8", errors="replace")[-3000:]
              if (data / "engine.log").exists() else "(none)")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
