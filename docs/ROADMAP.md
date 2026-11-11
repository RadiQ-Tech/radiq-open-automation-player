# RadiQ Player - roadmap

## Done (0.1.0, 2026-11-11)

- Engine (Rust): sound output through the system's audio (WASAPI on Windows, CoreAudio, ALSA/PulseAudio),
  or none (`--device null`, a silent clock for tests and servers).
- Plays MP3, WAV, FLAC, OGG/Vorbis, AAC/M4A, ALAC, AIFF; mono and multichannel files are made stereo;
  other sample rates are converted with a sinc resampler.
- Mixer on the sound card's own thread: no locks, waits or memory allocation while audio plays. Time is
  counted in frames played, so starts are exact to the frame.
- Queue with crossfade (0-6 s; 0 = gapless) placed to the frame, playlists (.m3u/.m3u8/.pls).
- Timed events: time, weekdays, date range; hard (exactly on time, fading out what's playing) or soft
  (after the song). Run now. Missed by > 5 s at start-up: waits for its next day.
- Play log with each start to the millisecond (`playlog.jsonl` and `GET /api/played`).
- Local web API (docs/API.md), optional key; queue and events kept across restarts.
- Studio window (Python/Qt): on air, progress, next, next event countdown, play/pause/stop/next,
  crossfade, volume; queue, timed events, played.
- Tests: `cargo test` (schedule, playlists) and `tools/e2e_test.py` (15 checks: crossfade gaps exact,
  hard event 0 ms off, soft event, missing file skipped, play log, no underruns).

Not yet tried on a real sound card: the tests run with `--device null`. Try it on a PC that isn't on
air, or with headphones, before a station uses it.

## Next

1. **Link with RadiQ Desktop** (in radiq_desktop_app_v3): `Players/RadiqPlayer/` implementing
   `Players/base.py` `RadioPlayer`, registered in `Players/registry.py`:
   - `get_status` → `GET /api/status` (`version`)
   - `get_events` → `GET /api/events` → `player_event(...)` rows (RadiQ's events have `source: "radiq"`)
   - `add_event(event)` → `POST /api/events` with name = task_name, time = start_time, days from `day`,
     start/end date, files = [file_path] (RadiQ's break playlist .m3u or a program's recording),
     hard = true, category, source = "radiq"; returns the id
   - `delete_event` → `DELETE /api/events/{id}`, `run_event` → `POST /api/events/{id}/run`
   - `get_last_played` → `GET /api/played` → `[{'filename', 'start_time': datetime}]`
   - optional: `get_playback_info` (current/prev/next), `set_volume`
   - Settings: host/port/key like RadioBOSS; the week schedule's signatures work unchanged.
2. **Real sound card**: check latency and the play log's start times against a recording; device
   change / unplug handling (re-open the output, keep the clock).
3. **Run as a background service** (Windows service / launchd / systemd) and start with the PC;
   package the engine exe + window (PyInstaller) like RadiQ's watchdog package.
4. **Library**: music folders, tags (title/artist) and lengths, search; cue in/out and automatic
   silence trimming at the start and end of songs.
5. **Loudness**: EBU R128 analysis per file, played at the same level.
6. **Music scheduling**: categories and hour clocks so the queue fills itself; no dead air.
7. Jingle buttons (cart wall), mic/line input, voice tracking, streaming (Icecast/Shoutcast),
   silence detection and alerts.
8. Builds for macOS and Linux (CI).
