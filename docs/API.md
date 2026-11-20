# RadiQ Player engine API

The engine listens on `http://127.0.0.1:9310` (this PC only; set `listen` in `config.json` to change it).
Everything is JSON. Errors come back with a 4xx status and `{"error": "..."}`. When `password` is set in
`config.json`, send it in the `X-RadiQ-Key` header.

| Call | Body | Answer |
|---|---|---|
| `GET /api/status` | | engine state, `version`, `pid`, what's on air (`now_playing`: title, file, started, position, duration, remaining, event, gain_db), `next`, `next_event`, `queue_length`, `volume`, `crossfade_seconds`, `output`, `output_lost`, `output_delay_ms`, `sample_rate`, `underruns`, `limiting_db` (the program limiter, dB), `limiter` (it is on), `processor` (`preset`, `reduction_db`: how far the low, mid and high bands turn down lately, dB), `preview` (the headphones: `device`, `error`, `before`, `after` seconds played, `talk_in`), `last_error`, `music` (`enabled`, `clock`), `silence` (`alarm`, `silent_seconds`, `stream`), `mic` (`open`, `level_db`, `input`, `error`, `recording`), `stream` (`enabled`, `connected`, `since`, `bytes`, `error`), `carts_playing` (`[group, button]` pairs, group 1 = the first), `level_db` (output peak, left and right, dBFS; -100 = silence) |
| `POST /api/play` / `pause` / `stop` / `next` | `{}` | the new state |
| `POST /api/quit` | `{}` or `{"stop": true}` | ends the engine (its watchdog too); if it was playing it plays on at its next start, unless `stop` (the window closing): then the next start waits for Play |
| `GET /api/queue` | | `[{id, file, title, event_id?, event_name?, category?, auto?, starts_at?}]` (`category`: the music category; `auto: true`: picked by music scheduling; `starts_at`: while playing, when it is expected on air, local time to the ms, from the timeline below) |
| `POST /api/queue` | `{"files": ["D:\\a.mp3", "D:\\break.m3u"], "next": false}` | `{"added": n}`; playlists are opened; `next: true` puts them first; `"after": id` after that queued or playing item (404 if it isn't there); `"voice_track": {"overlap_before": 2, "overlap_after": 0}` adds them as voice tracks |
| `DELETE /api/queue/{id}` | | `{"removed": id}` |
| `POST /api/queue/clear` | `{}` | |
| `GET /api/events` | | `[event]`, each with `next_at` (`YYYY-MM-DDTHH:MM:SS`, null if it won't run again), `in_seconds` and `plays` (false for a screen event) |
| `POST /api/events` | event (below) | `{"id": n}` |
| `PUT /api/events/{id}` | event (as POST) | `{"id": id}`; it keeps its id, and its `source`/`category` when left out; 404 if none |
| `POST /api/events/order` | `{"ids": [3, 1, 2]}` | puts the events in this order (any left out keep theirs, after them): events due at the same moment play one after another in this order; `{"ids": [...]}` |
| `DELETE /api/events/{id}` | | `{"deleted": id}` |
| `POST /api/events/{id}/run` | `{}` | runs it now, as a hard start |
| `GET /api/played?limit=50` | | newest first: `[{file, title, start_time, event_id?, event_name?, category?}]` |
| `POST /api/volume` | `{"value": 0-100}` | |
| `POST /api/mute` | `{"value": true/false}` | This PC's output only (the stream goes on); not kept after a restart. Status: `muted`. |
| `POST /api/repeat` | `{"value": "off"/"track"/"playlist"}` | Kept in config.json. Status: `repeat`. |
| `POST /api/crossfade` | `{"value": seconds}` (0-6, 0 = gapless) | |
| `GET /api/settings` | | `{device, output_delay_ms, resume_on_start, resume_after_break, trim_silence, silence_db, normalize_loudness, limiter, auto_mix, auto_mix_db, loudness_target, crossfade_seconds, restart_needed}`; `restart_needed`: the output or its delay was changed and is used from the next start |
| `GET /api/connection` | | `{listen, port, allow_network, password_set, listening_on, restart_needed, radiq}`: how RadiQ Desktop reaches the API (never the password itself); `radiq` is its last request (`{at, seconds_ago, from, refused}`, null until one): RadiQ Desktop's adapter sends `X-RadiQ-Client: RadiQ Desktop`, `refused` = a wrong or missing password |
| `POST /api/connection` | any of `{"port": 9310, "allow_network": false, "password": "..."}` | saves them in config.json; the password applies at once (`""` removes it), the port and `allow_network` (`listen` 0.0.0.0) at the next start (`restart_needed`); 400 for a port outside 1024-65535 or a password with spaces around it |
| `POST /api/settings` | any of those fields, e.g. `{"device": null, "output_delay_ms": 31, "loudness_target": -16}` | saves them in config.json (the others stay; 400 if one is out of range: delay 0-1000 ms, silence_db -90 to -20, loudness_target -30 to -6, crossfade 0-6, auto_mix_db 6-30); `device` null or "" = the default output, "null" = none |
| `GET /api/library?search=&offset=0&limit=200` | | `{total, count, tracks: [{path, title, artist, album, seconds, display, loudness}], scanning, scanned, last_scan, folders, loudness_pending}`; `search` matches every word in artist, title, album or path |
| `POST /api/library/scan` | `{}` | rescans the music folders in the background (unchanged files aren't read again) |
| `GET` / `POST /api/library/folders` | `{"folders": ["D:\\Music"]}` | the music folders (with subfolders); setting them saves `music_folders` in config.json and rescans |
| `GET /api/input` | | the mic/line setup (below), `state` (`open`, `level_db`, `input`, `error`, `compressor_db`, `de_esser_db`, `gate_open`) and `devices` (this PC's inputs, and "test-tone") |
| `POST /api/input` | `{"device": "Microphone", "gain_db": 0, "duck_db": -12, "gate_db": -45, "compressor": "medium", "low_cut_hz": 80, "presence_db": 3}` | the equalizer: `low_cut_hz` 40-300 (null = off), `presence_db` 0-9 (around 3 kHz); `de_esser` off, light, medium or strong. Saves it in config.json (`input`) and (re)starts the input; `device` null = no input, "" = the default input |
| `POST /api/input/open` | `{"value": true, "mic": 2}` | opens or closes a mic (`mic` 1-4, default 1; 404 when it isn't set up, 409 when it has no input) |
| `GET /api/inputs` | | `{"inputs": [...], "devices": [...]}`: every mic set up (as `GET /api/input`, each with `mic`: its number, and `state`) |
| `POST /api/inputs` | `{"inputs": [{"device": "Microphone"}, {"name": "Guest", "device": "USB", "duck_db": -15}]}` | saves 1 to 4 mics (the first is mic 1, config.json's `input`; the others `more_inputs`), starts those whose input changed and uses the rest's settings at once; a mic taken away is closed; 400 says which mic is wrong |
| `GET /api/voicetracks` | | `{recording: file or null, files: [{file, name, seconds}]}` (newest first) |
| `POST /api/voicetracks/record` | `{"name": "Into the news"}` | starts recording the input to `voicetracks\<date time> <name>.wav` in the data folder (409 if there is no input or it records already) |
| `POST /api/voicetracks/record` | `{"name": "Into the news", "before": "D:\\a.mp3", "after": "D:\\b.mp3", "lead": 10, "overlap_before": 2}` | with `before`: hearing the songs on the headphones (`preview_device`). The last `lead` seconds of `before` play there and recording starts `overlap_before` before it ends: `{waiting: true, talk_in}` (the status' `mic.recording` turns true then); 409 when no headphones output is set |
| `POST /api/voicetracks/next` | `{}` | the song `after` starts on the headphones, under the voice; 409 when not recording or no `after` was given |
| `POST /api/voicetracks/listen` | `{"file": "...wav", "before": "D:\Music\a.mp3", "after": "D:\Music\b.mp3", "lead": 10, "overlap_before": 2, "overlap_after": 0}` | hears a voice track on the headphones as it will go on air: the last `lead` s of `before`, the voice from `overlap_before` before it ends, then `after` from `overlap_after` before the voice ends (for `lead` s). Without `before` the voice at once. The status' `preview.listening`: "before", "voice", "after" (null when done); POST /api/preview/stop ends it. 400: no file, lead not 1-30, overlaps not 0-30; 404: no such file; 409: no headphones output |
| `POST /api/voicetracks/delete` | `{"file": "...\\voicetracks\\2026-11-15 202641.wav"}` | deletes a recording (only a WAV in the data folder's `voicetracks`) and its cue points: `{deleted}`; 409 while it is recorded, on air, in the queue or in a plan; 400 for any other file, 404 if it isn't there |
| `POST /api/voicetracks/stop` | `{}` | `{file, seconds, overlap_after}` (`overlap_after`: how long the song after played under the voice, null if it wasn't started); `{cancelled: true}` when still waiting to start |
| `POST /api/preview` | `{"file": "D:\\a.mp3", "from": -10, "seconds": 6, "raw": false}` | plays a file on the headphones (`from` seconds in; negative: before its end), as on air (from its cue in at the earliest, to its cue out) or `raw` (whatever its cue points, nothing trimmed: to hear what is cut); `seconds`: only that long (0-600). Answers where it starts |
| `POST /api/preview/stop` | `{}` | stops the headphones |
| `GET /api/plans` | | the hours planned ahead: `[{hour, made, items, voice_tracks, taken, on_air}]` |
| `GET /api/plan?hour=2026-11-13T18:00` | | `{hour, made, taken, on_air, ends_at, over_by, items: [{index, file, title, artist, category, voice, starts_at, length, taken}]}` (`starts_at` allows for voice-track overlaps and RadiQ's events; `over_by`: seconds past the end of the hour, negative = short); 404 when there is none |
| `POST /api/plan` | `{"hour": "2026-11-13T18:00", "make": true, "replace": false}` | makes the hour's plan: the songs the music scheduler picks for it (its clock, the rules, timing); 409 if there is one (unless `replace`) or it is on air; 400 for an hour that has begun |
| `POST /api/plan` | `{"hour": "2026-11-13T18:00", "items": [{"file": "D:\\a.mp3"}, {"file": "D:\\link.wav", "voice": {"overlap_before": 2, "overlap_after": 0}}, ...]}` | saves the hour's plan as edited (voice tracks put in, songs taken out or moved); 409 when it is on air |
| `POST /api/plan` | `{"hour": "2026-11-13T18:00", "make": true, "hours": 3}` | plans 3 hours (1-24) from that one, each from the one before: `{hours: [{hour, made, items, why}]}` (an hour with a plan keeps it unless `replace`) |
| `POST /api/plan` | `{"hour": "2026-11-13T18:00", "repick": 5}` | another song in place of item 5 (same category, by the rules, with the rest of the plan counted); 400 for a voice track, 409 on air or nothing else to pick |
| `DELETE /api/plan?hour=2026-11-13T18:00` | | deletes it (the hour's music is then picked as it plays) |
| `GET /api/stream` | | the streaming setup (below; the password left out, `password_set` instead) and `state` |
| `GET /api/streams` | | `{"servers": [...]}`: every streaming server's setup (as `GET /api/stream`, no passwords) with its `state` (`connected`, `since`, `bytes`, `error`, and `listeners` / `peak_listeners` from the server's status page, read every 30 s while connected: null when it doesn't tell) |
| `POST /api/streams` | `{"servers": [{"enabled": true, "kind": "icecast", "host": "...", ...}, {"enabled": true, "kind": "shoutcast", ...}]}` | saves 1 to 4 servers (the first is config.json's `stream`, the others `more_streams`) and reconnects them; a server without `password` keeps the one saved for the same server (kind, host, port, mount), else for its place in the list; 400 says which server is wrong |
| `POST /api/stream` | `{"enabled": true, "kind": "icecast", "host": "stream.example.com", "port": 8000, "mount": "/live", "user": "source", "password": "...", "bitrate": 128, "name": "RadiQ FM", "genre": "", "description": "", "url": "", "public": false, "format": "mp3", "stream_id": 1}` | saves it in config.json (`stream`) and reconnects; without `password` the saved one is kept; 400 on a bad setup |
| `GET /api/silence` | | the silence alarm setup (below; without the e-mail password and the SMS key: `email.has_password`, `sms.has_api_key`) and `state` (`alarm`, `silent_seconds`, `stream`: `{listening, connected, level_db, error, alarm, silent_seconds}`, or `{listening: false}`) |
| `POST /api/online/import-ads` | `{"ads": [{"id": 1, "url": "https://…/ads/1739869473_soda.mp3", "file": "C:\radiq_app\…\files\ads\1739869473_soda.mp3"}]}` | an earlier RadiQ's ad files (RadiQ's ad id, its file_url, the file on this PC) copied into online/ads as `{id}-{name}`, the name a download gets, each checked like a download; the next sync uses them instead of downloading. `{"copied", "had", "problems": ["name: why"]}`. The window's Options › RadiQ Online › Import from an earlier RadiQ… (`radiq_import.py` reads the folder and its link) |
| `POST /api/silence` | `{"enabled": true, "seconds": 10, "threshold_db": -50, "skip": true, "when_clocks_stop": true, "fallback": "D:\\Fallback", "webhook": null, "listen_url": "http://stream.example.com:8000/live", "email": {"server": "smtp.gmail.com", "port": 587, "security": "starttls", "user": "station@gmail.com", "password": "app password", "from": "", "to": ["studio@example.com"]}, "sms": {"provider": "africastalking", "username": "radiq", "api_key": "...", "to": ["+255712345678"], "sender_id": null}}` | saves it in config.json (`silence_alert`); a password or key left out (or empty) stays as it was. 400: a bad e-mail address, a number not like +255712345678, security not starttls/ssl/none, more than 10 recipients, `listen_url` not http(s) |
| `POST /api/silence/test` | | sends a test alert everywhere it is set up and waits (up to ~30 s): `{"webhook": "sent", "email": "sent", "sms": "...what went wrong"}` (null: not set up) |
| `GET /api/carts` | | `{duck_db, volume_db, groups: [{name, program?, carts: [{button, name, file, color?, volume_db?, duck_db?, loop?, playing, position?, remaining?}]}], carts}` (`carts`: the first group's) |
| `POST /api/carts` | `{"duck_db": -8, "volume_db": 0, "groups": [{"name": "Radio jingles", "volume_db": -3, "duck_db": -10, "carts": [{"button": 1, "name": "Station ID", "file": "D:\\Jingles\\id.mp3", "color": "#2563eb", "volume_db": -3, "duck_db": -15, "loop": false}]}]}` | saves the groups (up to 20) and their buttons (1-48 each) in carts.json; `volume_db` -30 to +10 (a group's own, else the top-level one; a button's own on top), `duck_db` -40 to 0 (how far the music dips: a group's own, else the top-level one; a button's own replaces it). `GET` gives each group's `volume_db` and `duck_db` as they apply. The old form `{"duck_db", "carts": [...]}` sets the first group |
| `POST /api/carts/{group}/{button}/play` (`/api/carts/{button}/play`: group 1) | `{}` | plays it now over the music (again from the top if it is playing); a `loop` button plays again and again without a gap until stopped; 404 for an empty button, 422 if the file can't be played |
| `POST /api/carts/{group}/{button}/stop` (`/api/carts/{button}/stop`: group 1) / `POST /api/carts/stop` | `{}` | stops it / all of them in every group (0.1 s fade) |
| `GET /api/music` | | the music setup (below), each category with `tracks` (songs in it), and `clock_now` |
| `POST /api/music` | the music setup | saves it in music.json (400 if a clock names an unknown category, etc.) |
| `POST /api/music/count` | `{"folders": ["D:\\Music\\Bongo"]}` | `{"tracks": 25, "scanning": false}`: the library's songs in those folders (a category before it is saved); `scanning` while the library is still reading |
| `POST /api/music/enabled` | `{"value": true}` | turns the automatic queue on or off |
| `GET /api/cues?file=D:\a.mp3` | | `{file, cue_in, mix, cue_out, gain_db, plays_with_mix, auto_mix, fade_at, in_library, length}` (seconds in the file; null = not set): the points set by hand, the mix point it plays with (`auto_mix`: the automatic one), where its fade-out begins, and its length |
| `GET /api/songs?file=D:\a.mp3` | | `{file, rotation, tempo, mood}`: its rules for music scheduling (`rotation`: rested, light, normal, heavy or power; `tempo`: slow, medium, fast or null; `mood`: a word or null) |
| `POST /api/songs` | `{"files": ["D:\\a.mp3"], "rotation": "heavy", "tempo": "slow", "mood": "Love"}` | `{"updated": n}`; sets what is given (`tempo: null` or `mood: null`/"" clears it), keeps the rest; 400 for a wrong value, a mood over 30 letters or nothing to change. `GET /api/library` shows each track's `rotation`, `tempo` and `mood` |
| `GET /api/moods` | | `{"moods": [...]}`: the moods given to songs and those the clocks prefer, each once, in alphabetical order |
| `GET /api/waveform?file=D:\a.mp3&points=1000` | | `{file, seconds, peaks, rms}`: the file's length, the peak (0-1) of each of `points` (10-20000) equal parts, and their average level (RMS, 0-1), for drawing it; 404 when it can't be read |
| `POST /api/cues` | `{"file": "D:\\a.mp3", "cue_in": 1.5, "mix": 182.0, "cue_out": null, "gain_db": 6, "cuts": [[12.0, 14.5]], "envelope": [[1.5, -60], [2.5, 0]]}` | `cuts`: parts left out ([from, to] seconds in the file; up to 50, put in order and joined when they touch; a 5 ms ramp each side; not over the mix point, not leaving nothing). `envelope`: the level drawn by hand ([seconds, dB -60 to +12], up to 200 points; straight lines in dB between them, flat before the first and after the last). Both are applied as the file plays (in the decoder), so starts and lengths stay exact; a mix point after a cut comes that much sooner. Left out they stay as they were; null or [] clears them. It also sets the file's points and its level (`gain_db`, -20 to 20 dB on top of the loudness correction; null or 0 = none) (one left out or null is cleared; only `file` clears them all); 400 unless cue in < mix <= cue out, within the file |
| `POST /api/cues/import` | `{"cues": [{"file": "E:\\Music\\a.mp3", "cue_in": 1.5, "mix": 182.0, "cue_out": null}], "replace": false, "from": "RadioBOSS"}` | points from another player (the window reads RadioBOSS's tracks.db): `{imported, by_name, kept, missing, refused, problems}`. A file not at its path (a database from another PC) is found by its file name in the music library when one song there has it (`by_name`); points set here are kept unless `replace` |
| `GET /api/loudness?file=D:\a.mp3` | | `{file, loudness: {lufs, peak, gain_db} or null, pending}`; a file not measured yet is measured next |
| `GET /api/devices` | | sound outputs on this PC |
| `GET /api/probe?file=...` | | `{sample_rate, channels, seconds}` of a file |
| `POST /api/debug/output-lost` | `{"value": seconds}` | only with `--debug`: the output stops for that long, as if the sound card was unplugged (tests) |
| `POST /api/debug/hang`, `/api/debug/panic` | `{}` | only with `--debug`: the engine stops answering / crashes (watchdog tests) |

## Event

```json
{
  "name": "Mon_09_30 Ads Block",
  "time": "09:30:00",
  "days": [1],
  "start_date": "2026-11-16",
  "end_date": "2026-11-17",
  "files": ["C:\\RadiQ\\files\\playlists\\Mon_09_30.m3u"],
  "hard": true,
  "enabled": true,
  "category": "jingle",
  "source": "radiq"
}
```

- `time`: local time, `HH:MM` or `HH:MM:SS`.
- `days`: 1 = Monday ... 7 = Sunday; empty = every day. `start_date` / `end_date` (optional) limit it.
- `more_times` (optional): more times it runs, each on its own days: `[{"time": "09:00", "days": [6, 7]}]`; the dates hold
  for all of them. `enabled: false` keeps it listed but it doesn't run (set with `PUT`).
- `hard: true` starts exactly on time, fading out what is playing so it is silent at that moment.
  `hard: false` plays after the current song.
- `category` and `source` are free labels; RadiQ uses `source: "radiq"` for the events it adds.
- `files` that aren't sound (a presenter's PDF script) or no files make a **screen event**: it is listed
  with its countdown but plays nothing and leaves what is playing alone.

## Library and silence

- The library (`library.json`) holds the audio files in `music_folders` with their tags (title,
  artist, album; MP3 ID3, FLAC, OGG, M4A) and length. It is scanned at start and when asked. The queue
  and the play log show a library file as "Artist - Title". (WAV tags aren't read: Symphonia 0.6 drops
  them.)
- `trim_silence` (config.json, default true): the silence at the start and the end of every file is
  skipped (quieter than `silence_db`, default -45 dBFS), so songs, ads and breaks follow tightly. A
  play's `start_time` is its first audible sample; the next song starts from the last audible one.

## Loudness

- `normalize_loudness` (config.json, default true): every file plays at the same loudness,
  `loudness_target` (default -16 LUFS). Each file is measured once (EBU R128, integrated loudness and
  peak) in the background and kept in `loudness.json`; it is measured again only when it changes.
- The files of RadiQ's events and the queue are measured first (when added, and at start), the
  library after (153 songs take about a minute on this PC). A file not measured yet plays as it is.
- A file is turned up at most 10 dB, and never so far that its peak goes above -1 dBFS (with the
  limiter: 6 dB above it); it is turned down at most 24 dB. The correction is in the status
  (`now_playing.gain_db`).
- `limiter` (config.json, default true): a look-ahead limiter on every file (in its decoder, after the
  loudness gain) keeps every sample under -1 dBFS. It looks 5 ms ahead and turns the gain down
  smoothly before a peak, back up over ~150 ms after it. It holds no audio back overall: a file's
  length and every start stay exact to the frame. It works with loudness off too (loud MP3s that
  decode above full scale are limited, not clipped). Jingle buttons and voice tracks are files like
  the others.
- The same setting turns on a second limiter on the whole program: the sum of a crossfade, jingle
  buttons, voice tracks and the mic, before the volume, the stream and the sound card, so the output
  never goes above -1 dBFS. It delays the program 5 ms, which the engine counts in the output's latency
  (start times in the play log and events stay exact). Off, the sum is clipped at full scale. The status
  has `limiting_db`: how far it is turning the program down (0 when not; the lowest lately, back up
  20 dB a second).
- `processor` (config.json and `POST /api/settings`, default "off"; "gentle", "standard" or "loud"): the
  on-air processor, before the program limiter. The whole program is split into three bands
  (Linkwitz-Riley crossovers at 200 Hz and 3 kHz; they add up flat) and each has its own compressor
  and make-up gain: gentle 2:1 and +2 dB, standard 3:1 and +4 dB, loud 4:1 and +7 dB (thresholds
  -20 to -30 dBFS). Quiet songs come up and loud ones go down, and a bass-heavy song doesn't push the
  voice down. It adds no delay. Other values are refused (400). The status has `processor.reduction_db`
  (three values, 0 or below; the lowest lately, back up 20 dB a second).
- Corrupt MP3 frames that decode to impossible values (above +12 dBFS) are played as silence, not as
  a full-scale click.

## Cue and mix points

- Per file, set by hand (`cues.json`; `/api/cues`; the window's *Cue points…*): **cue in** (it starts
  there), **mix** (the next item starts there and this one fades out over the crossfade, at least
  0.3 s) and **cue out** (it ends there). In seconds in the file. Cue in and out are cut in the decoder
  with a 5 ms fade; lengths and starts stay exact to the frame. Silence after the cue in is still trimmed.
- **Automatic mix point** (`auto_mix`, default true): a song in the music folders without a mix point of
  its own mixes where its fade-out begins: the last moment its momentary loudness (400 ms) was within
  `auto_mix_db` (default 15 dB; 9, 12, 15, 18 or 24) of its integrated loudness. Measured with its
  loudness (`loudness.json`); files outside the music folders (RadiQ's ads and programmes) never get one.
- A mix point inside the last crossfade (or after a cue out) changes nothing: the crossfade is used. A
  voice track before or after a song uses its own overlap, not the mix point. Hard events cut in as
  before. Jingle buttons use cue in and out.

## Mic / line input

- Up to 4 inputs at once (`/api/inputs`): mic 1 and, say, a guest's mic or a phone line. Each has its
  own `name` (up to 30 letters; empty: "Mic 2"...), input, gain, dip and processing, and is opened on
  its own; the music dips by the most of those open. Voice tracks are recorded from mic 1. The status
  has `mic` (mic 1) and `mics` (each set up: `mic`, `name` and its state).

- `input.device` (part of its name) is captured all the time but heard only while the mic is open;
  it is closed at every start. Opening fades it in over 50 ms and dips the music by `duck_db`
  (default -12 dB; with a jingle playing too, the deeper dip wins). `gain_db` (-20 to +40) sets its
  level; `mic.level_db` is the input before the gain.
- The input is converted to the engine's rate in its own callback; the mixer keeps at most about
  20 ms of it waiting (the input's clock drifts from the card's), so the voice is heard within the
  input's buffer + 20 ms + the output's latency.
- An input that fails (unplugged) is tried again every 2 s. "test-tone" is a built-in input: a
  1 kHz tone at -20 dBFS.
- Talking on an open mic isn't dead air.
- Processing, in the input's own thread, after the gain: a **noise gate** (`gate_db`, -80 to -10
  dBFS, null = off): quieter than its threshold for 0.2 s, the input is turned down 30 dB (closing over
  0.15 s, opening in 2 ms); then a **compressor** (`compressor`: "off", "light" 2:1 from -18 dBFS,
  "medium" 3:1 from -22, "strong" 5:1 from -26; 5 ms attack, 0.2 s release) with a make-up gain of half
  what it takes off a full-scale voice. The status shows `mic.compressor_db` (how far it turns down)
  and `mic.gate_open`. Voice-track recordings are processed the same way.
- Before the gate, after the equalizer, a **de-esser** (`de_esser`): a crossover at 5 kHz
  (Linkwitz-Riley, so the two bands add up to the voice), and the band above it turned down while it
  is louder than a threshold: "light" from -30 dBFS 3:1 up to 6 dB, "medium" from -34 4:1 up to 9 dB,
  "strong" from -38 6:1 up to 12 dB (1 ms attack, 60 ms release). `mic.de_esser_db` shows it working.

## Voice tracks

- Recorded from the input (`input.device`), whether the mic is open on air or not, as 16-bit WAV at
  the engine's rate.
- A voice track in the queue starts `overlap_before` seconds (default 2) before the song before it
  ends; that song isn't faded but plays on under it, dipped like under a jingle (`duck_db` of the
  jingle buttons). The song after it starts `overlap_after` seconds (default 0) before it ends. The
  play log shows it with `category` "Voice track". It pauses with the music.

## Streaming

- The program (music, jingles, mic, voice tracks) as MP3 or Ogg Vorbis to up to 4 Icecast or Shoutcast servers
  at once (e.g. a main server and a backup, or a low-quality stream), each with its own copy of the
  program, encoder, quality and connection: one server lost doesn't touch the others. At the engine's
  rate, before the master volume: turning the PC down doesn't change the stream. `/api/stream` is the
  first server; the status has `stream` (the first) and `streams` (each, with `server`: host:port/mount).
  At 64 kbps and below LAME may send at a lower sample rate (MPEG-2).
- `kind` "icecast": `SOURCE` on `mount` with `user`/`password`. "shoutcast": the password on
  `port` + 1 (v1 / v2 in v1 mode; `mount` and `user` are not used). `stream_id` (1-999, default 1):
  which stream of a Shoutcast 2 server (the password is sent as `password:#2` and the titles with
  `sid=2`); 1 works with Shoutcast 1 too.
- `format`: "mp3" (default) or "ogg" (Ogg Vorbis, Icecast only: `Content-Type: audio/ogg`, an average
  bitrate). An Ogg stream carries the title itself: each new title ends the Ogg stream and starts a new
  one with it (a chained stream; players show it), so nothing is sent to `/admin/metadata`. AAC is not
  offered (no encoder that may be shipped freely). The status's `streams` items have `format`.
- `bitrate`: 64, 96, 112, 128, 160, 192, 256 or 320 kbps.
- When the connection fails or drops it is tried again every 5 s (`stream.error` says why). While
  paused the stream carries silence, so listeners stay connected.
- Each song's title is sent to the server when it goes on air (not the jingle buttons).

## Silence alarm (dead air)

- While playing (not paused or stopped, and with the sound card there), the output quieter than
  `threshold_db` (default -50 dBFS, before the volume) for `seconds` (default 10) raises the alarm:
  it is logged, shown in the status (`silence.alarm`, `last_error`) and in the window (DEAD AIR).
- Then: the silent song is skipped (`skip`), and when nothing is left to play, `fallback` plays: a
  file, a playlist, or a song of a folder (not one of the last 20 played). Every `seconds` it is
  still silent, this is done again.
- `webhook` is called when the silence starts (`event` "silence") and when the sound is back
  ("sound_back"): a POST of `{event, message, seconds, time, pc}`, or, when the address has
  `{message}` in it, a GET with the message put there (e.g. a Telegram bot:
  `https://api.telegram.org/bot<token>/sendMessage?chat_id=<id>&text={message}`). It uses curl
  (part of Windows 10 and 11).
- The same message goes by e-mail (`email`: an SMTP server; `security` "starttls" on port 587, "ssl"
  on 465, or "none"; sent by curl, the subject is the message) and by SMS (`sms`, `provider`:
  "africastalking" (the default: `username` and `api_key` of the app, "sandbox" for its sandbox; `url` for another
  gateway taking the same request), "beem" (`username` the API key, `api_key` the secret key), "nextsms" (username,
  password), "twilio" (Account SID, auth token; `sender_id` the From number, needed; one request per number),
  "infobip" (`api_key`; `url` the account's base URL, e.g. xxxxx.api.infobip.com) or "other" (`url` with `{to}` and
  `{message}`, a GET per number) or "onair" (the studio phone paired in OnAir Phone sends it from its SIM: only `to`;
  the engine POSTs RadiQ Online's `phone/alert-sms` {numbers, text}, which queues it for the phone); `to` in the +255... form; `sender_id` when the account has one). Each is
  sent in its own thread; a failure is logged.
- `listen_url`: the station's public stream, listened to like a listener does (curl into the
  decoder: MP3, AAC, Ogg; reconnecting after 1 s, then every 5 s). While playing, the stream quieter
  than `threshold_db`, or not heard at all (down, refused), for `seconds` raises a second alarm
  (`silence.stream.alarm`; the window shows STREAM SILENT): only alerts are sent ("stream_silence",
  then "stream_back"), nothing is skipped. The stream lags the output by its buffers (a few seconds),
  so that much later.

## Jingle buttons

- A jingle button plays its file at once (0.1 s after the press), over whatever plays: it doesn't
  touch the queue, the events or the music's timing. Up to 6 play together.
- While one plays the music dips by `duck_db` (default -8 dB; 0 = no dip), over 0.25 s each way.
- Jingles play while the music is paused. They are trimmed and loudness-normalized like any file,
  and written to the play log with `category` "Jingle button N".

## Music scheduling

When `enabled`, the engine keeps `keep_queued` songs waiting in the queue while it plays, so there is
no dead air. RadiQ's events still cut in as before; the music goes on after them.

```json
{
  "enabled": true,
  "categories": [{"name": "Bongo", "folders": ["D:\\Music\\Bongo"]}, {"name": "Jingles", "folders": ["D:\\Music\\Jingles"], "song_separation_minutes": 20}],
  "clocks": [{"name": "Day", "slots": ["Jingles", "Bongo", "Bongo"]}, {"name": "Morning", "slots": ["Jingles", "Bongo"]}],
  "grid": [{"days": [1, 2, 3, 4, 5], "hours": [6, 7, 8, 9], "clock": "Morning"}],
  "default_clock": "Day",
  "song_separation_minutes": 180,
  "artist_separation_minutes": 30,
  "keep_queued": 2,
  "max_same_tempo": 2,
  "smooth_tempo": true,
  "max_same_mood": 1,
  "start_stop": false,
  "timing": {"to_events": true, "to_hour": false, "filler": "Jingles", "max_overrun_seconds": 10}
}
```

- A **category**'s songs are the library tracks in its folders (the folders must be inside the music
  folders).
- An **hour clock** plays its categories in turn, round again until the hour ends; each hour starts at
  its first slot. A category with no songs is passed.
- The **grid**: the first rule whose `days` (1 = Monday ... 7 = Sunday, empty = every day) and
  `hours` (0-23, empty = every hour) match picks the clock; otherwise `default_clock`; with no clock,
  any song of the library. The hour is the one the song is expected to start in.
- `start_stop` (default false): the music starts and stops on its own by the clocks. When an hour the
  grid gives a clock begins and the player is stopped, it plays (Stop pressed in those hours is kept
  until the next clock's hours begin). Other hours have no clock (`default_clock` isn't used):
  nothing is picked for them, the songs the scheduler left in the queue are taken out, and once what
  is queued has played the player stops. The last songs are timed to end where the hours end (as a
  timing target). Timed events still play (and the player stops again after them).
- A song isn't played again within `song_separation_minutes`, nor its artist (tag) within
  `artist_separation_minutes`. When every song breaks a rule, the artist rule gives way first, then
  the one played longest ago is taken. Among those that pass, one of the quarter rested longest is
  chosen at random. A category can have its own `song_separation_minutes` and
  `artist_separation_minutes` (e.g. 20 minutes for a few jingles); left out, the station's count.
- **Per song** (`songs.json`; `/api/songs`; the window's *Song rules…* in the Library): a `rotation`
  and a `tempo`. How long a song has rested is the minutes since it last played times its rotation's
  weight (light 0.5, normal 1, heavy 2, power 4), so a heavy song comes round about twice as often as
  the others of its category and a light one half as often, always within the separation rules. A
  rested song is never picked (it can still be queued by hand).
- `max_same_tempo` (0-10, default 0 = no rule): at most this many songs of one tempo in a row (what
  played and is queued counts; RadiQ's events and jingle buttons don't, a song without a tempo ends a
  run). `smooth_tempo` (default false): no slow song straight after a fast one or fast after slow (a
  medium one, or one without a tempo, comes between); it counts as the tempo rule.
- **Moods**: a song can have a `mood`, a word of the station's own (Worship, Love, Party; 30 letters at
  most; "love" and "Love" are one mood). `max_same_mood` (0-10, default 0 = no rule): at most this many
  songs of one mood in a row (counted like the tempo; a song without a mood ends a run). A clock's
  `moods` (up to 8, e.g. `{"name": "Night", "slots": [...], "moods": ["Love"]}`) are preferred in its
  hours: songs of other moods, or none, only when none of those is left. The rules give way in this
  order: the mood run first, then tempo, the hour's moods, artist, and song last.
- **Timing** (`timing`): the engine keeps a timeline of what is queued (each item until the next starts:
  its mix point, or its end less the crossfade) and of RadiQ's events with the length of their files.
  Near a target (`to_events`, default true: RadiQ's next event, hard or soft; `to_hour`, default false:
  the top of every hour), once two more songs could reach it, it picks the song of the clock's slot
  (keeping the separation rules) that, with one song of the next slot or up to three items of the
  `filler` category, ends nearest the target. The music may run past it by `max_overrun_seconds` (0-60,
  default 10): a hard event fades it out on time, a soft one waits; ending early counts three times as
  much (what follows would start and be cut, or the event would wait). Fillers don't move the clock on.
- When the queue is changed by hand (added to, or a song removed) and a target is within 30 minutes, the
  songs the scheduler picked at the end of the queue are taken back and picked again to reach it. A
  song removed by hand counts as just played, so it doesn't come straight back.
- A soft event due less than 1 s after the next item would start plays instead of it (RadiQ takes a
  play up to 120 s early), so a song doesn't start a moment before it and keep it waiting.

## Backups

- `GET /api/backups`: `{folder, custom_folder, daily, include_media, backups: [{name, made_at, reason (daily, manual,
  before restore), version, files, size, include_media}] (newest first), last_restore: {ok, name, files | error, at}}`.
- `POST /api/backups {folder (a full path; empty: the data folder's backups), daily, include_media}`.
- `POST /api/backups/make`: a backup now (its listing entry).
- `POST /api/backups/restore {name}`: checked (every file's CRC), a backup of the state now made, then staged: it is
  put in place when the engine next starts, before anything is read (restart it: `/api/quit`, as the window does).

A backup is a zip (`radiqplayer_backup_YYYY-MM-DD_HHMMSS.zip`) with `manifest.json`: the data folder's .json and
.jsonl files and `online/*.json`; with `include_media` also `voicetracks/`, `online/ads/`, `online/recordings/`. Logs
and locks are left out. Daily: 10 minutes after the start, then when the newest is a day old. Kept: the newest of each
of the last 7 days, of each of the 4 weeks before, and 5 others. RadiQ Online's status report carries `last_backup`.

## Scripts (read on air)

An event whose files aren't sound (a .pdf, .txt...) is a screen event: at its time the engine adds a script and
what is playing goes on. `GET /api/scripts`: the last 20, `[{id, event_id, name, files, titles, at, category,
source}]`, newest last; the status' `script` is the newest's `{id, at}`. The window shows each when its `at` comes
(Options › Events › Scripts: off unless turned on; optionally mic 1 opened while shown). While it is shown the music
can be lower: `POST /api/scripts/dip` `{db}` (-60 to 0; -60 silent, 0 back up; 400 otherwise) dips the music (not the jingles or
the mic) until lifted, or by itself after 15 minutes; the status' `script_dip_db` (null: none). `POST
/api/scripts/{id}/read` (the window's Done reading): the script read (`read: true`); a RadiQ Online mention is
reported aired then, at the time it was shown, once (`reported`); 404 for one not kept. Not read: not reported (missed). The window does it
at the script's opening and lifts it at Done reading (window.json `script_dip`, off unless turned on; `script_dip_db` 20).

## RadiQ Online (linked directly)

A station on RadiQ Player needs no RadiQ Desktop: the engine talks to RadiQ Online itself (`online.rs`, a thread),
with the endpoints RadiQ Desktop uses (`{api_url}/{station}/...`, the key in `x-api-key`).

- `GET /api/online`: `{enabled, api_url, station, has_key, sync_minutes, hard_breaks, delete_unused, state}` (the key is never
  given back). `state`: `connected`, `syncing`, `error`, `message`, `last_sync`, `last_sent`, `version`,
  `breaks_today`, `breaks_tomorrow`, `clients`, `ads`, `ads_ready`, `missing` (titles whose file isn't ready),
  `plays_waiting`, `desktop_events_off`, `step` (what the sync is doing),
  `step` order: `profile`, `clients`, `ads`, `week`, `programs`, `downloads`
  (RadiQ Bridge's: clients, ads, events); `downloads` (`[done, of]` while the ads' audio downloads), `next_break` (`{at, name, ads, hard}`: the next of
  today's and tomorrow's ad breaks), `station` (the profile's name), `program_now` (`{id, name, start, end, presenters}`: a jingle group's `program` is this id; the window shows that group while it is on air). Another account (address or
  station) forgets the old station's profile until its own sync.
- `delete_unused` (on unless turned off): after a sync, a file in `online/ads` that no listed ad and nothing the engine
  may play (events, queue, on air, jingles, scripts) names is noted in `online/unused.json` and deleted once unused a
  day (`RADIQ_UNUSED_GRACE_SECONDS` for tests); none with no ads on this PC; the sync's message counts them.
- `POST /api/online` the same fields (`api_key` empty keeps the saved one); linked, it syncs at once. Unlinked, its
  events are removed and RadiQ Desktop's come back on. 400 for a bad address, or no station/key when enabled.
- `POST /api/online/test` (settings, or `{}` for the saved ones): `{connected, message}`
  (`GET desktop/connection/`).
- `POST /api/online/sync`: sync now (409 when not linked).
- `GET /api/online/ads`: every ad RadiQ Online lists, as kept here: `{ads: [{id, title, category, client, file, state
  (ready, problem, waiting: booked and to download, not_booked: not downloaded until booked, missing: a program's
  recording not found), problem, size, downloaded, seconds (from its bookings), booked_week, next}], folder, last_sync}`.
  GET /api/online's state also has `ads_booked`, `ads_booked_ready`, and `new_events`/`new_at` (what the last sync
  brought that is new; its message ends ", 1 new: Ad break 15:35").
- `GET /api/online/today`: today's ads, newest first: `{date, plays: [{at, title, category, status (played, aired,
  missed), break_time, program, sent, error}], counts: {played, aired, missed, waiting, refused}}`. Missed: a break 5
  minutes past its time without that ad on air. Kept in `online/today.json` (today only). A missed one also has
  `key` (its break), `ad_id`, `detail`; `queued` (status and count) when it waits to air late. Right after a start the
  breaks come from the copy on this PC (`online/state.json`), before the first sync: the missed ones are known at once.
- `POST /api/online/missed/play` `{plays: [{key, ad_id, detail}], now}`: missed ads aired late, as items of their own
  break's event ("... (late)"; played whole, reported played when they start: the break's time, the real time).
  `now`: at once (what plays fades, as a hard event); else next. A mention's script is shown again (reported at Done
  reading). `{queued, shown, passed, now}`; 409 when none is left to play (already played, queued or shown).
- `GET /api/online/profile`: the station as RadiQ Online has it (`radiostation/desktop_api`, each sync):
  `{name, slogan, address, email, phone_number, logo, logo_file}` (the logo downloaded to `online/`), or null.
- `GET /api/online/programs`: the programs timetable as synced (`GET program/desktop_api`):
  `{programs: [{id, name, code, days ["monday", ...], start, end, presenters [names]}], now: id}`. The one on air
  follows RadiQ Online's rule (an end not after the start runs overnight; when two overlap the shorter wins); each
  play's `program` is the one on air when it started. Only the presenters' names are kept on the PC.

RadiQ OnAir (the studio phone) through the engine, so the key stays in it: `/api/online/phone/...` passes these
to RadiQ Online and gives back its answer (other paths 404, not linked 409): `GET`/`POST phone/station-terms` (the
PC's name added as `computer`), `POST phone/pairing` (with `link`, the QR code's `radiqphone://pair?api=&station=&code=`),
`GET phone/status`, `GET phone/feed?since=&limit=`, `DELETE phone/devices/{id}`, `GET`/`PUT phone/sms-settings`,
`GET phone/sms-jobs?date=`. `GET /api/online/phone/recordings/{call}` saves a call's recording in
`online/recordings/` and answers `{path}`. The engine itself posts `phone/sms-jobs/correct {block, date, air_in}` for
each break of the next 20 minutes (hard: its time; soft: where the queue's timeline has it), again only when it moves
by more than 30 s.

Each sync: `GET ads/desktop_api?recordings=1`, `GET event/desktop_api/blocks?scope=week&recordings=1&version=V`
("unchanged" keeps the week held), the files downloaded into `online/ads/` and checked (decodes, or a PDF), then
today's and tomorrow's breaks made events with `source: "radiq-online"` and `key` (date, break): one hard event
per break (its jingles in order), a program at its `start_time` from its `studio_path`, and the mentions of
one `start_time` as one screen event (their PDFs, `titles` the ads'), reported `status: "aired"` at their time. They can't be changed or deleted through `/api/events` (409). While linked, events with `source: "radiq"`
(RadiQ Desktop's adapter) are turned off and new ones refused (409): every ad would air twice. The week is kept in
`online/state.json`; after midnight the next day's breaks come from it, offline too.

Proof of play: each ad of those events that goes on air is sent to `POST played/ads` (`uuid`, `ad_id`, `title`,
`category`, `program`, `played_at` the real start with its offset, `status: "played"`, `device`, `transaction_detail_id`,
`break_time`, `player: "radiqplayer"`), kept in `online/plays.json` until RadiQ Online accepts or rejects it.
`POST desktop/status` every minute (the device, the version, plays waiting, the programs' recordings found).

## Running unattended

- `radiq-engine --supervise` runs the engine under a watchdog: started again if it exits with an
  error or doesn't answer for 30 s (it waits longer after each quick failure, up to 30 s). Exit code 0
  (`/api/quit`) ends both. Only one engine and one watchdog run per data folder (an engine started
  while another has the folder exits with code 5).
- `radiq-engine service install` starts the watchdog when the user logs in: the Run registry entry
  "RadiQ Player Engine" on Windows (no admin rights), a LaunchAgent on macOS, a systemd user unit on
  Linux (those two not tested yet). `uninstall`, `status`.
- `break_check_minutes` (config.json, default 10; 0 off) and `break_check_alert` (default true): each enabled event that
  plays something is checked that long before it, every 15 s (a thread): each file there, not empty and decoding to its
  end (`deck::check`), and a RadiQ Online break's booked ads all downloaded. The status' `break_checks`: `[{event_id,
  name, at, in_seconds, online, problems: [{title, file, reason}]}]`; each new problem logged and sent once to the silence
  alarm's webhook/e-mail/SMS (event `break_problem`); an ad not downloaded asks RadiQ Online again.
- `GET /api/recordings?date=YYYY-MM-DD` (today by default): the break recordings of that day `{date, folder, days,
  recordings: [{file, name, started, seconds, items: [{title, file, start_time, at_seconds}]}], settings}`;
  `POST /api/recordings/settings` `{enabled, keep_days (1-730), folder (null: the data folder's recordings), kbps (32-128)}`.
  Each break (a timed event's items, not a program's) is recorded from 5 s before to 5 s after, MP3 + a .json beside it,
  in `<folder>/<date>/`; days older than keep_days (default 30) deleted at start and hourly.
- `resume_after_break` (config.json, default false; Options › Events): a song a hard event cuts comes back right
  after the event's items, from 2 s before the cut (a 1.5 s fade-in), unless less than 30 s of it was left. The queue
  item's `resume` (seconds into the file; its `seconds` the rest), the play's and `now_playing`'s `resumed`.
- `resume_on_start` (config.json, default true): after a restart it plays on if it was playing
  (`state.json`); the song that was on air is not repeated, the queue goes on.

## Timing

- `start_time` in the play log is when the first sample reached the sound card's output, to the
  millisecond (the engine counts frames played and the card's reported latency, plus
  `output_delay_ms` from `config.json`: the card's delay that Windows doesn't report, 31 ms on this
  development PC's Realtek; `tools/latency_test.py` measures it).
- **Sound card lost** (unplugged, driver restarted, default output changed): `output_lost` is true and
  nothing plays or is logged as played. The engine looks for the card every second; when it is back,
  what was playing goes on from where it would be by now, so songs and events stay on time. An event cut
  by a later one while the card was gone is not played. If the engine starts without its card, it
  waits for it the same way. A card that comes back at another sample rate needs an engine restart.
- An event whose time passed less than 5 s ago (e.g. the engine was starting) still runs; older ones wait
  for their next day.
