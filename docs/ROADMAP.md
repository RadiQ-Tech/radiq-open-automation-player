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

## Ready for RadiQ Desktop (2026-11-11)

- The adapter `integration/radiq_desktop/RadiqPlayer/` (RadiQ's `RadioPlayer`: status, events, add,
  delete, run, last played, playback info, volume) and how to install it (`integration/radiq_desktop/README.md`).
  RadiQ Desktop itself is not changed until the player is finished.
- Engine: events list their next start and countdown; screen events (a mention's script) play nothing.
- `tools/radiq_link_test.py`: 21 checks of the adapter against the engine.

## Real sound card (2026-11-11)

- Tested on the development PC's Realtek speaker: all end-to-end checks pass on it.
- `tools/latency_test.py` records the card's output (WASAPI loopback, `engine/examples/loopback.rs`) and
  compares it with the play log. The Realtek plays 31 ms later than Windows reports: `output_delay_ms`
  in `config.json` adds that, and then each beep came out within 1 ms of its time. (The laptop's
  microphone can't time sound: Windows' noise suppression removes steady tones and adds delay.)
- Fixed: hard events closer together than 3 s (they are prepared 3 s early) pushed the earlier one back
  until the last one; now each starts on time, and two set for the same moment play one after the other.
- Sound card lost and back: the engine waits for it and keeps the schedule on time (docs/API.md, Timing).
  Tested with a simulated loss (`--debug`), also on the real card; not yet by unplugging a USB card.

## Unattended running and package (0.2.0, 2026-11-11)

- Watchdog (`radiq-engine --supervise`): restarts the engine after a crash, a kill or a 30 s hang;
  the engine plays on if it was playing. One engine and one watchdog per data folder. A panic anywhere
  ends the engine (logged) instead of leaving it half alive.
- Start at logon: `radiq-engine service install` / the window's "Start with Windows" (Run entry, no
  admin), like RadiQ's own. Chosen over a Windows service: a service runs in another session, away from
  the user's sound settings, and stations log in automatically anyway.
- The engine has no console window; the window starts it detached, under the watchdog.
- `tools/make_package.py`: portable folder + zip (104 MB / 40 MB), tested: the packaged window starts
  the engine, which goes on after the window closes.
- `tools/service_test.py`: 12 checks.

## Library and silence trimming (0.3.0, 2026-11-11)

- Music folders scanned in the background (subfolders too) into `library.json`: tags and lengths,
  unchanged files skipped on a rescan (250 files of D:\music and the ads folder in 2.6 s, rescan 0 s).
- Search by every word; the window's Library tab (search, add to queue, play next, music folders,
  rescan). Queue and play log titles from the tags.
- Silence at the start and end of every file is trimmed while it is decoded (no analysis beforehand),
  for music and RadiQ's ads alike.
- Not done then: manual cue in/out points per song, and a mix point earlier than the end (done in 0.12.0).

## Loudness (0.4.0, 2026-11-11)

- Every file measured once in the background (EBU R128, the `ebur128` crate) and cached in
  `loudness.json`; events and the queue first, then the library. Played at -16 LUFS by default.
- Boost limited to +10 dB and by the peak (-1 dBFS); loud masters (D:\music: median -10 LUFS) are
  turned down about 6 dB.
- Not done then: a limiter (done in 0.11.0), and settings in the window (done: Options › Files).

## Music scheduling (0.5.0, 2026-11-11)

- Categories (folders), hour clocks (categories in turn), a week grid of clocks, song and artist
  separation; the queue tops itself up while playing, so there is no dead air. RadiQ's events cut in
  as before and the music goes on after them.
- The window's Music tab: categories, clocks and their slots, the week (select hours, set a clock),
  rules, on/off.
- Window fix: a network reply's callback could be freed by Python's garbage collector before Qt
  called it (a crash); the window now holds them until they are done.
- Not done then: timing the hour (done in 0.13.0), per-song rules and tempo rules (done in 0.16.0), mood rules.

## Jingle buttons (0.6.0, 2026-11-11)

- 24 buttons in the window (48 in the API), F1-F12 for the first 12; each plays at once over the
  music, which dips (`duck_db`, -8 dB by default) while it plays; click again to stop. Colors, names.
- The mixer sums music and jingles apart and dips the music itself (no lock, no command per song).
- An output level meter (`level_db` in the status; in the window beside the volume), also used by
  the jingle test to measure the dip.

## Silence alarm (0.7.0, 2026-11-11)

- Dead air while playing (10 s under -50 dBFS by default): logged, DEAD AIR in the window, the silent
  song skipped, a fallback file/playlist/folder when nothing is left, and a webhook (POST JSON, or GET
  with {message}, e.g. Telegram) when it starts and ends.
- The mixer marks the last frame that wasn't silent (before the volume); the control thread decides.
- Not done: SMS/e-mail directly (a webhook service can do it), watching a second output (the stream).

## Mic / line input (0.8.0, 2026-11-11)

- One input (a mic or a desk's line out), closed at start; the Mic button (Ctrl+M) opens it and the
  music dips under it (talk-over). Gain, dip, an input meter; the input chosen in Mic/line….
- Captured on its own thread, resampled in the callback, a short ring to the mixer; tried again when
  it fails. A built-in test tone for tests.
- Not done then: several inputs, processing (compressor, noise gate: done after 0.16.0), measured mic latency.

## Voice tracking (0.9.0, 2026-11-11)

- Record links from the input (Queue tab → Voice track…), put one after a queued song or the one on
  air: it starts over the song's end (the song dips under it) and the next song starts as it ends,
  to the frame.
- Not done then: editing a recording (trim, level) and voice tracking hours ahead from a planned log
  (both done after 0.16.0), hearing the songs around it while recording (done after 0.16.0).

## Streaming (0.10.0, 2026-11-11)

- MP3 to an Icecast or Shoutcast server (bottom bar → Streaming…), song titles sent, reconnects by
  itself; the bottom bar shows ● Streaming or ● Stream down.
- Not done then: more than one server at once (done after 0.16.0), AAC/Ogg, Shoutcast v2 stream IDs.

## A more professional window (2026-11-11)

- RadiQ's look: a splash at start (the studio photo, the Q logo, what it is doing), the Q in the
  title bar and the taskbar, dark title bars, a menu bar (File, Playback, Library, Settings, Help),
  an icon bar, icons on every button and tab, an on-air card, stereo level meters, and a status bar
  (stream, mic, output, engine, version). The queue is a table.

## Menus like RadiQ's, Options and Help (2026-11-12)

- Menus: File, Playback, Library, **Tools** (voice tracks, music scheduling, jingles, streaming, mic/line,
  silence alarm, data folder, engine log), **Settings** (Options…, Theme) and **Help** (User Guide, keyboard
  shortcuts, About, Contact Support, Report a problem…, Release notes), as in RadiQ Desktop.
- **Settings › Options** (Ctrl+,), laid out like RadiQ's: General (start with Windows, play on after a
  restart, splash, ask before closing), Appearance (dark, light, or the same as Windows), Output (sound
  card, extra delay, crossfade), Files (silence trimming, loudness). The engine's part goes through the new
  `GET/POST /api/settings`; a new output or delay is used after *File › Restart the engine*.
- A light theme beside the dark one; the window opens again in the new theme (the music doesn't stop).
- Help: a User Guide with contents and search (Ctrl+F1; F1-F12 stay the jingle buttons), Contact
  Support (RadiQ's contacts), Report a problem (the engine log; saves a zip for support with passwords
  and webhooks left out), Release notes.
- Not done: Check for updates (there is no update server for the player yet), a Kiswahili guide (done
  after 0.16.0).

## Builds on all three systems pass (2026-11-13)

- GitHub Actions builds, packages and tests the player on Windows, Linux and macOS; all pass, and each
  run keeps the three zips (the macOS one with `RadiQ Player.app`).
- macOS package: PyInstaller needs Pillow there to make the Mac icon from radiq.ico.
- Streaming: the streamer read at most 80 ms of the program each time it woke; when the system stretched
  its sleeps (macOS does, to save power) the stream fell behind real time and would have dropped audio.
  It now takes all that is waiting, up to 1 s.
- Events on time while the system corrects its clock: the wall clock can run a little fast or slow
  against the steady clock the sound card is timed by (CI's Macs: ~0.06%), and a hard event aimed 3 s
  ahead started 2 ms late. The engine now measures the wall clock's rate over the last ~10 s and allows
  for it; a jump (the time set by hand) starts the measure again. The end-to-end test compares song
  gaps with the wall clock's measured rate (a song plays at the card's clock).

## Limiter (0.11.0, 2026-11-13)

- A look-ahead peak limiter on every file, in its decoder after the loudness gain (the mixer is
  untouched): nothing above -1 dBFS. 5 ms look-ahead, the gain glides down before a peak and back up
  over ~150 ms; no delay overall, so lengths and starts stay exact to the frame.
- Quiet files may now be turned up 6 dB past their peak (still at most +10 dB); loud MP3s that decode
  above full scale are limited instead of clipped. On by default; Options › Files, `/api/settings`.
- Tests: `cargo test` (frames out = frames in, in step; peaks under the ceiling, a smooth glide; a file
  that starts or ends on a peak) and two e2e checks (a quiet file with loud clicks turned up 5.8 dB
  past its peak; its clicks held at -1 dBFS on the level meter). 38 e2e checks.
- Not done then: a limiter on the whole program (done in 0.15.0), multiband processing.

## Cue and mix points (0.12.0, 2026-11-13)

- Per file, set by hand: cue in, mix (the next song starts there, this one fades out over the
  crossfade) and cue out, in `cues.json`; `/api/cues`; *Cue points…* in the Queue and Library tabs.
  Cut in the decoder with a 5 ms fade; lengths and starts stay exact to the frame.
- Automatic mix point for songs in the music folders: where the fade-out begins (15 dB under the song's
  loudness by default; Options › Files › Mix points), measured with the loudness. On the development
  PC's 34 Rhumba songs the next song starts a median 5.8 s earlier; a few with long quiet tails (more than
  24 dB under the song) 15-60 s earlier. Files outside the music folders (RadiQ's ads) never get one.
- Options pages scroll when they don't fit.
- Tests: `cargo test` (the points' checks) and `tools/cue_test.py` (16 checks: refused points, cue in
  and out to the millisecond, a mix point by hand, one inside the crossfade passed over, the automatic
  one found and used, trimmed silence allowed for, none outside the library or when off).
- Not done then: a waveform to set the points by eye (done after 0.16.0), listening around them, mix
  points that depend on the next song (its intro), cue points from other players' files (RadioBOSS,
  mAirList tags).

## Timing the hour (0.13.0, 2026-11-13)

- Near RadiQ's next event (hard or soft) and, if asked, the top of the hour, the music scheduler picks
  the songs so the music gets there on time: the song (or two) of the clock's slots that end nearest,
  then up to three fillers (a category, e.g. jingles) for the last seconds. A small overrun (10 s by
  default) is allowed: a hard event fades it out on time. Music tab: *Time the music to RadiQ's events*,
  *and to the top of every hour*, *Fillers*, *Run past it at most*.
- The queue's timeline now counts each item until the next starts (mix point, cue out, crossfade) and
  RadiQ's events with their length (hard ones cut, soft ones follow).
- A soft event due within 1 s of the next item's start plays instead of it.
- Tests: `cargo test` (the fitting, the timeline through events) and `tools/timing_test.py` (8 checks:
  the music before a hard event ended 0.2-0.33 s past it with a filler, the event on the millisecond; a
  soft event started at +0.00 s instead of after a whole song).
- Not done then: re-fitting when the queue is changed by hand, the expected start of each queued item
  in the window (both done in 0.14.0), stretching or squeezing a song (time-stretch).

## Start times in the queue (0.14.0, 2026-11-13)

- The queue tab has a *Starts* column: while playing, when each item is expected on air, allowing for
  mix points, cue points, crossfades, voice-track overlaps and RadiQ's events (`starts_at` in
  `GET /api/queue`). In the test they matched the play log to the millisecond.
- Changing the queue by hand near an event (or the top of the hour, if timed) takes back the songs the
  scheduler picked after it and picks them again, so the music still reaches the event on time. A
  song removed by hand isn't picked again straight away.
- Tests: `tools/timing_test.py` (12 checks).

## Program limiter (0.15.0, 2026-11-13)

- A second look-ahead limiter on the whole program in the mixer (the sum of a crossfade, jingles, voice
  tracks and the mic), before the volume, the stream and the card: the output never goes above -1
  dBFS. It is the same limiter as the files' (5 ms look-ahead), run a frame at a time with nothing
  allocated on the audio thread; its 5 ms delay is counted in the output's latency, so start times stay
  exact. Turned on and off with the limiter setting (Options › Files). The status has `limiting_db`.
- Tests: `cargo test` (the program limiter is a fixed delay; limited when on, full scale when off) and
  `tools/program_limiter_test.py` (7 checks: music at -2 dBFS left alone; with a jingle over it at
  -2 dBFS the output held at -1.0 dBFS, turned down 5 dB; with the limiter off it clips at 0 dBFS).
- Not done then: multiband processing (an "on-air sound" processor), a limiter meter in the window
  (done after 0.16.0).

## Music rules per song (0.16.0, 2026-11-13)

- Library › *Song rules…* (one song or many): a rotation (Rested: never picked; Light, Normal, Heavy,
  Power: about half, once, twice, four times as often as the others of its category) and a tempo
  (Slow, Medium, Fast). The library shows both. Kept in `songs.json`; `GET/POST /api/songs`.
- A category can have its own no-repeat times (e.g. 20 minutes for a few jingles) in its Edit… dialog.
- Music tab: *Same tempo in a row at most* (no rule by default).
- Tests: `cargo test` (rotation, rested, tempo runs, a category's own separation, songs.json) and
  `tools/song_rules_test.py` (10 checks: over 45 plays the rested song never played, the power song 11
  times against 4 for each other slow song, slow and fast always took turns).
- Not done then: mood or energy rules (moods done after 0.16.0; tempo is the energy), a rule against slow going straight to fast (done after 0.16.0),
  importing rotation and tempo from other players.

## Streaming to several servers (0.17.0)

- Settings › Streaming… is a list of up to 4 servers (Add…, Edit…, Remove), each turned on or off and at
  its own quality. The mixer copies the program to one ring per server (`Cmd::Taps`); each has its own
  encoder and connection, so one going down doesn't touch the others. The status bar shows
  "Streaming (2)" or "Stream down (1 of 2)", with each server in its tooltip. `GET/POST /api/streams`;
  `/api/stream` is still the first server.
- A server's password is kept when it isn't typed again, even if the server moved in the list.
- Tests: `tools/stream_test.py` (19 checks; new: more than 4 refused, the wrong server named, both
  connected, 128 and 64 kbps both in real time, the title sent to a server added later, one lost and
  the other going on).
- Not done: AAC/Ogg, Shoutcast v2 stream IDs, a separate program per server (Ogg and stream IDs done
  after 0.16.0).

## Mic processing (0.17.0)

- Settings › Mic / line input… has a *Noise gate* (a threshold, or off) and a *Compressor* (Off,
  Light, Medium, Strong). They run in the input's own thread after the gain (`micfx.rs`), so the mixer
  is untouched; voice-track recordings get them too. The status bar's mic tooltip shows the
  compressor working and the gate closed.
- Tests: `cargo test` (the gate turns room noise down 30 dB and lets a voice through at once; each
  compressor's level under and over its threshold) and `tools/input_test.py` (20 checks; new: wrong
  values refused, "strong" took the -20 dBFS test tone to -14.0 dBFS turning down 4.4 dB, the gate
  took it to -50 dBFS under its threshold and let it through over it).
- Not done then: an equalizer (bass cut for the mic: done after 0.16.0), a de-esser, several inputs.

## A waveform for cue points (0.17.0)

- The Cue points… window draws the file's waveform (`GET /api/waveform`, read once, ~0.1 s for 20 s of
  WAV) with its cue in (green), mix (amber), cue out (red) and the automatic mix point (dashed); what
  isn't played is shaded. Clicking or dragging sets the point chosen under it; the mouse wheel zooms in
  around the pointer (down to 2 s across), and the time under the pointer is shown.
- Tests: `tools/cue_test.py` (18 checks; new: a file's waveform - length, leading silence, level, the
  fade - and a missing file).
- Not done then: listening around the points (done after 0.16.0, on the headphones output), mix
  points that depend on the next song's intro.

## Voice-track editing (0.17.0)

- Voice track… → **Edit…** opens the selected recording in *Cue points and level*: trim its start and
  end on the waveform and turn it up or down (-20 to +20 dB). The level is kept per file with the cue
  points (`gain_db` in `cues.json`), so it works for any file, not only voice tracks.
- Tests: `tools/voicetrack_test.py` (17 checks; new: a level past 20 dB refused, trim and level saved,
  it plays 6 dB louder, it plays trimmed to the millisecond).
- Not done: cutting out a part in the middle, fades drawn by hand.

## Voice tracking ahead (0.17.0)

- Tools → **Voice tracking ahead…**: choose a coming hour and *Make plan*: the engine picks its songs
  now, as the music scheduler would (the hour's clock, the song/artist/tempo rules, timed to the hour
  and RadiQ's events), with each one's expected start. Select a song and record a link (or put a
  recording) after it; the next song is then selected, ready for the next link. Songs can be taken
  out or moved, a link trimmed and its level set (Edit…). Plans are kept in `plans.json`.
- When the hour comes (music scheduling on), the queue is filled from its plan instead of picking;
  if the music reaches the hour late (the engine was off), what was planned to be over is passed. A
  plan on air can't be changed. The scheduler keeps planned songs apart from the music it picks
  around them (a song planned for later counts as near too).
- Tests: `tools/plan_test.py` (18 checks).
- Not done then: hearing the songs around a link while recording, re-picking one song of a plan, plans
  for several hours at once (all done after 0.16.0).

## Hearing the songs while recording (0.17.0)

- A second output for headphones (Options › Sound › Output › Headphones, config `preview_device`):
  nothing played there goes on air. In both voice-track windows, *Hear the songs on the headphones*:
  Record plays the last seconds of the song before (10 s by default) and starts recording as the
  voice track will start on air (its "Starts before the song ends"), with a countdown. *Song after ▶*
  starts the next song under your voice; where you press it becomes "Next song starts before it ends".
- The headphones player (`preview.rs`) is a small mixer of its own (two decks, lock-free), on any
  output at that output's rate; it jumps into a file near the point instead of decoding up to it.
- Tests: `tools/voicetrack_test.py` (29 checks; new: no headphones set, a song heard and not on air,
  a long song started near its end at once, the recording starting on the talk point, the song after
  and its overlap, calling it off).
- Not done: hearing your own voice through the headphones (use the mixing desk), the song before
  carrying on under the voice in the headphones at the dipped level.

## A limiter meter in the window (0.17.0)

- Next to the output meter, **LIM**: how much the program limiter turns the station down right now
  (amber, red past 6 dB, with the dB shown from 0.5 dB; its peak falls 20 dB a second), "LIM off"
  when it is off. The status has `limiter` (on or off) next to `limiting_db`.
- Tests: `tools/program_limiter_test.py` (8 checks; new: the status says whether it is on).

## A mic equalizer (0.17.0)

- Mic / line input… → **Bass cut** (off, below 60-200 Hz: a 12 dB/octave high-pass against rumble,
  hum and pops) and **Presence** (0-9 dB around 3 kHz, for clarity). They run first, before the
  gate and the compressor, in the input's thread (`micfx.rs`, two biquads); voice tracks get them too.
- Tests: a unit test (40 Hz cut ~23 dB, -3 dB at the cut, 1 kHz untouched, +6 dB at 3 kHz) and
  `tools/input_test.py` (24 checks; new: refused values, the voice untouched by the cut, the lift, saved).
- Not done: a de-esser, a full parametric equalizer.

## Smooth tempo changes (0.17.0)

- Music tab → **Tempo changes: No slow song straight to a fast one** (`smooth_tempo`): slow to fast
  or back only through a medium song. Songs without a tempo don't count. It is part of the tempo rule
  (given way to first when nothing else fits), and works with "Same tempo in a row at most".
- Tests: a unit test and `tools/song_rules_test.py` (12 checks; new: saved, ~45 songs played with no
  slow-fast jump).

## Listening around cue points (0.17.0)

- Cue points and level… → **Listen (headphones)**: *Around cue in* (3 s each side), *Around mix* (the
  set or automatic one, 4 s each side), *Around cue out* (5 s before, 2 s past), *Stop*; a right-click
  on the waveform plays 8 s from there. It plays raw (whatever the cue points: what is cut is heard),
  with a playhead on the waveform. `POST /api/preview` got `raw` and `seconds`.
- Tests: `tools/cue_test.py` (22 checks; new: as on air from the cue in, raw from before it, the
  length asked, 0 s refused).

## Plans: another song, several hours (0.17.0)

- Voice tracking ahead: **Another song** picks a new song in place of the selected one (its
  category, by the rules, the rest of the plan counted); **for N hour(s)** next to Make plan plans up
  to 24 hours at once, each following on from the one before (an hour with a plan keeps it).
- Tests: `tools/plan_test.py` (24 checks; new: a voice track not re-picked, a song re-picked apart
  from its neighbours, two hours at once and kept the second time, no song again across the hour).

## The User Guide in Kiswahili (0.17.0)

- Help › User Guide has a language box (English, Kiswahili), remembered in `window.json`
  (`guide_language`); it opens at the same page in the other language, and the search works in it. The
  pages are in `window/guide_sw.py`; the menus and buttons keep their English names, as in the window.
- The English guide is brought up to date (start times, the limiter meter, cue points with the waveform
  and listening, song rules, tempo and timing rules, mic processing, voice-track editing and hearing the
  songs, a new page for voice tracking ahead, several streams, headphones).
- Tests: `tools/guide_test.py` (10 checks, no engine: same pages, links, well-formed HTML, menu paths,
  switching, searching, remembered).
- To do: a Kiswahili speaker at a station should read it through; the window itself is in English.

## Streaming: Ogg Vorbis, Shoutcast 2 stream IDs (0.17.0)

- Each server can be MP3 or **Ogg Vorbis** (Icecast only; libvorbis through `vorbis_rs`, built from
  source like LAME). Ogg titles go in the stream: a new title ends the Ogg stream and starts a chained
  one with it.
- **Stream ID** for Shoutcast 2 servers that carry several streams (`password:#N`, `sid=N` for titles).
- Tools › Streaming… › Edit: *Format* and *Stream ID*; the list shows MP3/Ogg and #N.
- Tests: `tools/stream_test.py` (27 checks; new: Ogg to Shoutcast refused, Ogg's content type, 48 kHz
  at 96 kbps in real time, the title in the stream and none to /admin, the stream decodes at the
  program's level, a new title chains a new Ogg stream, stream ID 2's login and titles, ID 0 refused).
- Not done: AAC (the free encoders may not be shipped in a program like this one: the patents and
  licences of FDK AAC; a station needing AAC can relay the stream through its server), a separate
  program per server (it needs a second player: a web stream with other ads, for example).

## Mood rules (0.17.0)

- Each song can have a **mood**, a word of the station's own (Library › Song rules…: pick one already used
  or type a new one; the Library shows a Mood column).
- Music tab: **Same mood in a row at most** (like the tempo rule), and each hour clock's **Moods** it
  prefers (e.g. a Night clock with Love): in its hours songs of those moods come first, others only when
  none is left. The tempo and mood rules have their own row.
- The rules give way in this order: the mood run, tempo, the hour's moods, artist, song. Tempo serves as
  the energy level (slow, medium, fast), so there is no separate energy rule.
- API: `mood` in `/api/songs` and the library, `GET /api/moods`, `max_same_mood`, a clock's `moods`.
- Tests: `cargo test` (mood runs, an hour's moods with the song rule above them), `tools/song_rules_test.py`
  (18 checks; new: a long mood refused, saved trimmed and shown, a clock's moods saved and listed, only
  love songs in a love hour, love and party taking turns at 1 in a row, max_same_mood 11 refused).

## Mic: a de-esser (0.17.0)

- Mic / line input has a **De-esser** (Off, Light, Medium, Strong): sharp "s" and "sh" sounds above
  5 kHz are turned down while they are loud, the voice itself left alone (`micfx.rs`, after the
  equalizer). The status bar's mic tooltip shows it working.
- Tests: `cargo test` (a loud 7 kHz "s" turned down more with each setting, a 1 kHz voice and a quiet
  "s" untouched), `tools/input_test.py` (26 checks; new: a wrong name refused, the 1 kHz test tone
  untouched with the strong one, saved).

## Several mics (0.17.0)

- Up to 4 mic/line inputs at once (Tools › Mic / line input… is now a list: Add, Edit, Remove). Each has
  a name, its input, gain, dip and processing; mics 2-4 get their own button next to Mic (it turns red
  when open), and the status bar says which are open. The music dips by the most of those open. Voice
  tracks are recorded from mic 1.
- Engine: the mixer holds `MAX_INPUTS` live inputs (`Cmd::Live(index, ...)`), each with its fade; the
  engine has `input` (mic 1) and `more_inputs`; config `more_inputs`; `GET/POST /api/inputs`,
  `mic` in `/api/input/open`, `mics` in the status.
- Tests: `tools/input_test.py` (33 checks; new: 5 mics or a wrong one refused, two mics running closed,
  the guest's mic opened alone with its own dip, mic 1's dip when the guest closes, mic 3 refused, a mic
  taken away closed and saved, put back closed).

## Voice tracks: cuts and fades drawn by hand (0.17.0)

- Cue points… (also *Edit…* for a voice track): *Clicking the waveform sets* can be **A part to cut
  out** (drag over it; a stumble in the middle of a link) or **The level** (click points: higher is
  louder); **Fade in**, **Fade out**, **Clear cuts**, **Clear level**; Ctrl+click takes a cut or a point
  away. The waveform shows the cuts and the drawn level.
- Engine: `cues.json` keeps `cuts` and `envelope`; the decoder (`Pusher::emit`) leaves the cut parts
  out with a 5 ms ramp each side and applies the drawn level, so the play log, crossfades and the
  queue's times stay exact (the length hint and a later mix point allow for the cuts). Any file can
  have them, not only voice tracks.
- Tests: `cargo test` (cuts put in order and joined, refused when backwards, past the end, over the mix
  point or leaving nothing; the level's range), `tools/cue_test.py` (29 checks; new: cuts saved in
  order, 1.5 s cut out plays 3.500 s, refused cuts, kept when not sent, a level 12 dB down heard 12 dB
  down, a drawn fade-in silent then full, a level past +12 dB refused and null clearing it).

## On-air processor (0.17.0)

- Options › Sound › Files › **On-air processor**: Off, Gentle, Standard, Loud. Three bands (bass, voice,
  treble), each with its own compressor and make-up, before the program limiter; the LIM meter's
  tooltip shows how far each band turns down.
- Engine: `processor.rs` (LR4 crossovers at 200 Hz and 3 kHz, the low band through the same all-pass
  so the bands add up flat; the level followed in dB with attack and release), run by the mixer
  before the program limiter (`Cmd::Process`); config and settings `processor`, status `processor`.
- Tests: `cargo test` (the bands add up flat from 50 Hz to 12 kHz; each preset evens out each band
  and only that band), `tools/program_limiter_test.py` (12 checks; new: a wrong preset refused, a
  -30 dBFS song up 4 dB and a -2 dBFS one down 7 dB with Standard, only the mid band turning down,
  off again as it was).

## Alerts: e-mail, SMS, listening to the stream (0.17.0)

- Tools › Silence alarm… has three tabs: **Dead air** (new: *Listen to the stream*: the station's
  public stream address), **E-mail** (SMTP: Gmail with an app password, or the station's server) and
  **SMS** (Africa's Talking: username, API key, numbers, sender name); **Send a test alert** saves
  and sends a test everywhere, showing what worked.
- The engine listens to the public stream like a listener (curl into Symphonia): silence there or
  the stream down while playing raises STREAM SILENT and alerts (webhook, e-mail, SMS), and again
  when the sound is back. The e-mail password and the SMS key stay in config.json; the API never
  gives them back.
- Needs (for the user): an e-mail account that allows SMTP (Gmail: an app password), and an Africa's
  Talking account with credit for SMS.
- Tests: `cargo test` (the e-mail and SMS checks), `tools/alerts_test.py` (19 checks, a fake SMTP
  server, a fake SMS gateway and a relay the engine streams through and listens back to).

## Check for updates (0.17.0)

- Help › **Check for updates…**, and once a day by itself (quietly: "⬆ 0.17.0 is out" at the bottom
  right, no pop-up on an on-air PC). The window shows the notes; **Download** opens the release in
  the browser, **Skip this version**, **Later**. Nothing is downloaded or installed by itself.
- Options › General › Updates: on/off and the address. The default is RadiQ's downloads on S3
  (`https://radiqdownloads.s3.amazonaws.com/radiqplayer/update_metadata.json`, see Releases below); also
  read: GitHub's latest release and a JSON file of our own (`{"version", "url", "notes"}`). A window that
  saved the old GitHub address is moved to the S3 one.
- `window/updates.py`; test `tools/update_test.py` (12 checks: versions, both formats, a local server
  with 404, not JSON and nothing listening; the daily check, once a day, a skipped version).

## Releases on S3, saved with their documents (0.17.0)

- Releases go to AWS S3 like RadiQ Desktop's and RadiQ OnAir's, not GitHub: `python tools/deploy.py` builds
  the package and saves it in `..\deployment\RadiQ_Player_<version>\` (the package folder, the zip,
  `update_metadata.json`, and three PDFs: the Technical Description, the User Guide and the Deployment
  Guide); `--upload` puts it in `radiqdownloads/radiqplayer/` (public read, the zip first and the metadata
  last), downloads both back to check the version and the SHA-512, and marks the guide published.
- `update_metadata.json` is RadiQ's format (version, release_date, release_notes, download_url, checksum)
  with `downloads` per system; the window's update check reads it.
- macOS and Linux: `--from-ci` adds the zips GitHub Actions built from the release's commit; the metadata
  has each system's link and SHA-512 (`downloads`, `checksums`), and the deployment guide how to install them.
- Clean packages: a release with station data in a zip (settings, events, queue, play log, logs, audio,
  playlists) is refused. Development copies (the engine from cargo's target folder, the window from the source
  code) keep their data in `RadiQ Player (development)`, so the player installed on the same PC starts clean.
- `tools/deploy_test.py` (22 checks, a fake S3 server and a fake gh).

## Next

1. **Install the link in RadiQ Desktop** once the player is finished (see integration/radiq_desktop/README.md).
2. Try the macOS and Linux builds (from GitHub Actions) on a real Mac and Linux PC (sound card, mic,
   start at login).

## A studio layout (2026-11-13)

- A top bar (the logo, the state, the next timed event, time to the top of the hour, the clock); the deck
  on air with its waveform (bright up to where it is), a big countdown (amber at 15 s, red at 5 s), its
  category and what's next with its length.
- Left: the log (a colour bar per category, events orange, voice tracks violet; type and length; the next
  timed event as a line where it comes) and music scheduling. Right, beside it: library, jingles (4 across),
  events and played. The transport, mics, crossfade, volume and wider output meters in a bottom bar.
- The engine's `/api/queue` gives each item's length (`seconds`). Pieces in `window/studio.py`.

## Quiet intros start sooner (0.17.0)

- A library song whose intro starts quietly (a fade-in, a soft start) starts sooner, so its full sound
  comes as the song before fades: by the time from where it starts on air (cue in, leading silence
  trimmed) until it has risen to the mix point's level (15 dB under its loudness), at most 4 s
  (Options › Files › Mix points, *Quiet intros sooner by*; 0 turns it off; needs automatic mix points).
  Songs that start loud start as before. Not around voice tracks; at most half of a short item before it.
- The loudness measure now also keeps where each file's intro has risen and its first audible sample
  (the library is measured again once in the background). The queue's expected starts use both: they
  had not allowed for leading silence trimmed (a song after one with 0.9 s of silence showed 0.9 s late).
- `cargo test`; `tools/intro_test.py` (12 checks: a fade-in found, ~1.9 s sooner to the millisecond, a
  loud start and a file outside the library not, after a mix point set by hand, the queue's expected
  starts within 2 ms of the play log, the limit, off, automatic mix points off, refused values).

## Cue points from other players (0.17.0)

- **mAirList**: a song's .mmd file beside it (`song.mp3.mmd`) is read by itself: CueIn, StartNext (else
  FadeOut, as mAirList does) and CueOut, in seconds (older files' CueData in 1/10,000,000 s); read again
  when it changes. Points set in RadiQ Player come first; cleared here, mAirList's aren't used either.
  The cue points window says when they are mAirList's.
- **RadioBOSS**: *Library › Import cue points…* reads its database (`%APPDATA%\djsoft.net\tracks.db`,
  milliseconds, -1 for none; a copy with its write-ahead log, so a running RadioBOSS isn't disturbed)
  and sends the points to `POST /api/cues/import`. Songs with points set here keep them unless *Replace*.
- `cargo test` (the .mmd forms); `tools/import_test.py` (13 checks).
- Not done: other players (ZaraRadio, Jazler, PlayIt Live keep theirs in their own formats), intro
  (talk-up) times shown for the presenter.

## Queue, Log and Files tabs (0.17.0)

- Left: **Queue** (open first) and **Log**. The queue shows the song on air first (■ stops) and ▶ on each
  waiting song plays it now (`POST /api/queue/{id}/play`: what is on air fades out quickly). Songs and
  folders dropped on it (from Files, the Library or Windows Explorer) go where they are dropped
  (`after`/`next`); a folder is added as its songs, subfolders too, in name order (the engine opens it).
- The **Log** is what happened, newest first, from the engine log (`GET /api/log`, read on from where it
  ended; `POST /api/log` for the window's own lines, e.g. it opened): show everything, on air, problems,
  or start and stop; find a line.
- Right: **Files** (open first) before the Library: the PC's folders, a folder's songs, a search through it
  and its subfolders (in a thread, the first 1000), dragged out as files; it opens at the folder used
  last. The Library drags out as files too. `window/browser.py`.
- Music scheduling has its own window (Tools › Music scheduling, the button beside the tabs).
- Pause holds the song where it is: its position and countdown stand still, and it goes on from there;
  the next song and its crossfade come as much later (before, only the sound stopped: the song went on
  counting and the next one came in at its old time). `tools/e2e_test.py` checks it.
- New event: the time as hour, minute, second and AM/PM; optional From/Until dates (`start_date`, `end_date`, which the
  engine already honoured; an end before the start is now refused). The Events list shows 12-hour times, the dates,
  and an expired event greyed "(expired)".
- **Jingle groups** (like RadioBOSS's cart sets): groups of 24 buttons ("Radio jingles", "Program 1 jingles"...),
  chosen at the top of the Jingles tab, added/renamed/moved/deleted from the pencil; F1-F12 play the group shown.
  A volume for all jingles and **Music dips** (how far the playlist dips under them); per button (right-click): its
  own volume, its own music dip, **loop** (the next round scheduled where the last ends: no gap) and move to
  another group. The tab's layout tidied (equal columns, the name and its marks fitted to the button).
  `carts.json` keeps `groups` (an old file's buttons become the first group); the mixer dips the music by the
  most of the jingles playing (`Voice::duck`). Volume and Music dips are each group's own (`CartGroup::volume_db`,
  `duck_db`; unset: the top-level ones) and change a jingle playing at once. `tools/cart_test.py` (26 checks).
- Closing the window (or File › Shut down the engine) quits with `{"stop": true}`: the next start waits for
  Play; a crash or power cut still plays on. The queue's coloured rows are filled edge to edge (`browser.RowFill`).
- The transport: Play lit while playing, Pause lit (amber) while paused. **Repeat playlist** (each item started
  goes back to the end of the queue) and **Repeat track** (the song on air is put first in the queue again once
  it starts; Next takes that copy out and goes on), config `repeat`, `POST /api/repeat`; RadiQ's events and
  voice tracks don't repeat. The speaker mutes this PC's output (`POST /api/mute`, not kept after a restart;
  the stream and the volume setting go on). Double-click a queued song plays it now.
- Options › General › **Ask first**: a Yes/No question before Stop, clearing the queue, deleting a timed event
  (each its own; off by default: the button does it at once).
- The Played tab on the right is gone: the play log is the Log tab's *Show › Played* (started, title,
  event; the search finds in it too).
- `tools/queue_test.py` (17 checks, the engine and the window hidden).

## Ads played whole (2026-11-18)

- Ads (and anything else a timed event plays: RadiQ's breaks and programs, the station's own events) are heard to
  their last sound: no crossfade, no mix point and no quiet intro starting early over their end; the next ad or
  song starts exactly as one ends. They had been mixed like songs: with a 2 s crossfade each ad in a break lost
  its last 2 s under the next one (RadiQ Online's 25.8 s ad aired 23.4 s). Songs keep their crossfades.
- An ad after a song (a soft break) waits until the song has faded out instead of starting under its fade. A hard
  break already faded the song to end as the break starts. The queue's times count both.
- `tools/e2e_test.py` (43 checks; new: the song after an ad starts as the ad ends; two ads in a row 2.000 s apart;
  a soft break's ad 20.000 s after a 20 s song with a 1 s crossfade, not 19 s).

## The first link to RadiQ Online (2026-11-19)

- Like RadiQ Bridge's first connection window: the first time RadiQ Player is linked to a RadiQ Online account, a
  "Connected to RadiQ Online" window shows the station's name and logo, follows the first sync line by line (profile,
  the ads' audio downloading, the breaks and the next one, the programs timetable, RadiQ Bridge's events turned off),
  says whether the player is playing (a Play button) and how breaks start, and leads to Ads today, Events, the
  Programs timetable and the OnAir Phone. Once per account; a link older than the window isn't welcomed.
- Options › RadiQ Online: a successful Test with Link not ticked says to tick it and press Apply; another account
  forgets the old station's name and logo, and the Station box follows the new one.
