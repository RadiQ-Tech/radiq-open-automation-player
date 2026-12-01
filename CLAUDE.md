# RadiQ Player - notes for Claude

An automation player for radio stations (see README.md, docs/API.md, docs/ROADMAP.md). Started
2026-11-11 from a RadiQ Desktop session. Its first job is to be a seventh player RadiQ Desktop can drive,
like RadioBOSS, mAirList, ZaraRadio, Jazler and PlayIt Live.

## Related projects

- RadiQ Desktop (PyQt6): `D:\TheCoverage\radiq_desktop_app\radiq_desktop_app_v3`. Players live in
  `Players/` (`base.py` RadioPlayer: get_status, get_events, add_event, delete_event, run_event,
  get_last_played; optional playback info, mic, volume), registered in `Players/registry.py`. RadiQ adds
  each ad break as one event whose file is a .m3u playlist, and each pre-recorded program as an event with
  its recording; it confirms plays from `get_last_played` (matching by file name and start time).
- The adapter for RadiQ Desktop is kept in `integration/radiq_desktop/RadiqPlayer/` (README there) and, since
  2026-11-17 (the user's go-ahead), installed in RadiQ Desktop: `Players/RadiqPlayer/`, `Players/registry.py`,
  Settings › Radio player › RadiQ Player (`radiqplayer_config_tab_widget.py`), its guide page and
  `tests/test_radiqplayer_player.py` (pytest there: 334). The same commit renamed what RadiQ Desktop's users see to
  RadiQ Bridge. Change the adapter here, run radiq_link_test, copy it there; commit there locally too.
- Name (the user, 2026-11-17): in everything a user reads (the window, guide in both languages, engine messages, PDFs,
  README) RadiQ Desktop is called **RadiQ Bridge** (the link for stations on other players); the Options page is
  "RadiQ Bridge" (was "RadiQ connection"). Code, comments, paths, the `X-RadiQ-Client: RadiQ Desktop` header value and
  past release notes keep the old name; the app itself is not renamed here.
- RadiQ Online backend (Laravel): `D:\TheCoverage\radiq_backend\radiq_backend_version_2`.

## Build

- Rust 1.99, **GNU toolchain** (`stable-x86_64-pc-windows-gnu`, rustup in `%USERPROFILE%\.cargo`). The MSVC
  build tools are not installed.
- MinGW-w64 at `D:\dev\mingw64` (first on the user PATH). It must be a path without spaces: the user
  folder is `C:\Users\ABBASI MUSSA` and gcc's linker breaks on the space (the winget copy under
  AppData doesn't work).
- In the Bash tool, set the PATH first:
  `export PATH="$HOME/.cargo/bin:/d/dev/mingw64/bin:$PATH"`
- `cargo build --release` takes ~9 minutes from clean on this PC (low memory); incremental ~1 minute.
- Window: system Python 3.12 with PyQt6 (already installed for RadiQ Desktop). `window/theme.py` has the
  RadiQ colours, the stylesheet, the line icons (SVG, `theme.icon`), the Q logo and the level meters;
  `window/splash.py` the start-up splash (like RadiQ's; `--no-splash` skips it); `window/resources/`
  the logo, the splash photo and radiq.ico (copied from RadiQ's watchdog). `window/options.py` is Settings > Options
  (the window's own settings in `window.json` in the data folder; the engine's via /api/settings),
  `window/help_windows.py` the Help menu's windows, `window/studio.py` the main window's waveform and queue colours (cells' own text colours need `theme.TextColours`,
  put on every table and tree by `theme.DarkTitleBars`: Qt 6.7's Windows 11 style ignores them), `window/browser.py` the Files tab and
  the drag-and-drop tables (Library and Files drag out file URLs, the queue takes them). Themes: `theme.PALETTES` (dark, light), made current
  by `theme.use()` before the window is built; use the theme's names, not fixed colours, in new code. `APP_VERSION` in the window
  must equal the engine's version (make_package checks it).
- CI: `.github/workflows/build.yml` builds, packages and runs the no-sound-card tests on Windows,
  Linux and macOS (zips as run artifacts). macOS gets `RadiQ Player.app` with the engine inside (signed again ad hoc
  after the engine is put in, or macOS calls it damaged). GitHub's build also runs `tools/make_unix_installer.py` (the
  user asked 2026-12-01): from the zip, `RadiQ-Player-<version>-macos.dmg` (hdiutil: the app and a link to Applications)
  or `RadiQ-Player-<version>-linux.deb` (dpkg-deb, xz: /opt/radiq-player, /usr/bin/radiq-player, the menu entry and icon,
  Depends on ALSA, Qt's xcb libraries and curl), kept in the run's artifacts beside the zip, then
  `tools/unix_installer_test.py` installs and removes it there. Neither can be built on this PC; the .dmg is unsigned
  (no Apple Developer ID: Privacy & Security › Open Anyway). On a Mac or Linux PC the window's Download opens its
  installer (`updates.read_answer`'s `installer`, from the metadata's `installers`).
- Package: `python tools/make_package.py` (cargo + PyInstaller 6.10) -> `dist/RadiQ Player/` and the zip.
- Installer (the user asked 2026-11-29): `tools/installer.iss` (Inno Setup 6, installed on this PC in Program Files (x86)),
  built by `tools/make_installer.py` from a package folder -> `RadiQ-Player-<version>-windows-setup.exe`. Per user, no admin
  (`PrivilegesRequired=lowest`, `%LOCALAPPDATA%\Programs\RadiQ Player`): the updater must write its own folder. AppId
  {700AE83C-D76A-4CA2-8433-DBF551433B22} never changes (`updater.UNINSTALL_KEY`; `note_installed_version` sets Apps &
  features' version after an update in place). It closes a running player (any copy but cargo's target folder) and
  **writes no Run entries**: on 2026-11-29 an unsigned setup from %TEMP% pointing "RadiQ Player Window" at a temp exe made
  Windows Defender flag RadiQ Player.exe (`Behavior:Win32/Persistence.A!ml`, by hash: the 0.21.0 release folder's copy
  too). The window moves its own entry instead (`follow_logon_entry`: the installed copy, or an entry naming a missing exe).
  Tests must never write a Run entry naming an exe in a temp folder. The uninstaller removes only the player's own
  names and the Run entries naming its folder; never %APPDATA%.
- Release: `python tools/deploy.py` (the user asked 2026-11-15: every release saved, and published to AWS S3
  like RadiQ Desktop and RadiQ OnAir, not GitHub). It builds the package and saves
  `D:\TheCoverage\radiq_automation_player\deployment\RadiQ_Player_<version>\`: the package folder, the zip,
  `update_metadata.json` (RadiQ's format: version, release_notes, download_url, downloads per system, SHA-512
  `checksum`; `installers`/`installer_checksums` for the setup, which updates don't use), the installer (`--no-installer`
  without Inno; `--installer` adds one to a saved or published release, checked file by file against its zip) and three PDFs made by `tools/deploy_docs.py` (ReportLab): Technical Description, User Guide (from
  `help_windows.GUIDE`) and Deployment Guide. `--upload` puts the zip then the metadata in
  `s3://radiqdownloads/radiqplayer/` (public read; `https://radiqdownloads.s3.amazonaws.com/radiqplayer/`),
  downloads both back to check them, writes `published.json` and the deployment guide again. Keys: like RadiQ
  Desktop's `deployments\release_tools\upload_release.py`, boto3 reads `D:\TheCoverage\abbas_accessKeys.csv`
  (`--keys`; the user gave this access for CLI uploads, 2026-11-15; never print the keys), unless boto3 has its
  own. Weak connection: 15 retries, 8 MB parts, a zip already there (its `sha256` metadata) not sent again.
  Notes come from `help_windows.RELEASES`; a published version is never made again.
  macOS and Linux: push the release commit, wait for GitHub Actions (~10 min), then
  `python tools/deploy.py --from-ci --upload` adds its `RadiQ-Player-linux`/`-macos` artifacts from that
  commit's successful run (gh) to the folder and the metadata (`downloads`, `checksums` per system) and
  uploads them. They are untested on a real Mac/Linux PC (the guide says so).
  The window's update check reads that `update_metadata.json` (`updates.DEFAULT_ADDRESS`; the old GitHub
  address saved in window.json is moved to it).
  Installing in place (Windows, the installed player; `window/updater.py`, no Qt): the window's `UpdateDialog` downloads
  the zip to %LOCALAPPDATA%\RadiQ Player\updates\<version>, checks the metadata's SHA-512 (`checksums` per system, else
  `checksum`), unpacks it; `install_update` starts the NEW copy's `RadiQ Player.exe --apply-update` (handled at the top of
  radiq_player_window.py, before the watchdog and Qt), POSTs /quit (not stop: it plays on) and closes; `updater.apply`
  waits until the exes and python3*.dll can be opened for writing, moves RadiQ Player.exe, radiq-engine.exe, _internal,
  README.txt to `.previous`, copies the new ones (rolls back on error), writes result.json, reopens the window, which
  tells it (`tell_update_result`) and clears old downloads. The menu bar's corner button (`update_corner`) is set again
  when shown (Qt sized the corner while it was hidden).
- The engine is a Windows GUI-subsystem exe (no console); it attaches to the terminal that starts it.
- Development copies keep their own data folder (the user asked 2026-11-15: no test data in what is deployed):
  the engine run from cargo's target folder (`config::development_build`) and the window run from source
  (`window_watchdog.DEVELOPMENT`) use `%APPDATA%\RadiQ Player (development)` (macOS the same name, Linux
  `radiq-player-dev`) and logon entries named "... (development)"; the installed/packaged player uses
  `RadiQ Player`. This PC's development data is in the development folder (config has output_delay_ms 31 for
  the Realtek); `%APPDATA%\RadiQ Player` is the installed player's own. Tests that write the window's data
  folder by name use the development name. `deploy.py` refuses a zip with station data in it (`must_be_clean`).

## Test

- `cd engine && cargo test` - schedule rules and playlists.
- `python tools/e2e_test.py [--log]` - runs the release engine with `--device null` on port 9399 and a
  temp data folder: crossfade gaps exact, hard event within 2 ms (it is 0 ms), soft event, missing file,
  play log, no underruns, events close together, sound card lost and back (`--debug`), silence
  trimming, the library (a generated ID3-tagged MP3), loudness, the limiter, pause (the position held, the
  next song as much later), an ad played whole (no crossfade under its end), a soft event's ad after the song's fade. 43 checks.
  `--device Speaker` runs it on the real card (audible).
- `python tools/music_test.py` - music scheduling (port 9394): clock order, an empty category passed,
  song and artist separation, no gaps, an event cutting in, turned off, started and stopped by the clocks
  (`start_stop`: on in a clock's hours, Stop kept, outside only what was queued by hand, then stopped, the dead-air
  alarm still on then, `SilenceAlert::when_clocks_stop`), Repeat playlist not repeating the scheduler's picks: 17 checks.
- `python tools/cart_test.py` - jingle buttons (port 9391): the music's dip read on the level meter,
  the play log, stop, while paused, errors, groups, the jingles' volume and a button's own, a button's own
  dip, looping without a gap, the volume and dip changed while one plays, a group's own volume, a script's music dip
  (`POST /api/scripts/dip`: -20 dB, -60 silent, lifted): 27 checks.
- `python tools/silence_test.py` - the dead-air alarm (port 9390, a local webhook on 9389): skip,
  fallback folder, webhook POST and GET, not while paused, the PC kept awake (Windows' execution state; config `keep_awake`): 13 checks.
- `python tools/alerts_test.py` - alerts (port 9369; a fake SMTP server on 9368, a fake Africa's
  Talking gateway and webhook on 9367, also fake Beem/NextSMS/Twilio/Infobip/web-address gateways, a stream relay
  on 9366): the test alert by e-mail/SMS/webhook, secrets kept, errors told, each SMS service's request, listening
  to the engine's own stream through the relay (silent, back, down): 21 checks.
- `python tools/input_test.py` - mic/line input (port 9387) with the built-in "test-tone" input:
  talk-over dip, gain, dead air, errors, the compressor and noise gate, the equalizer, the
  de-esser, several mics (each its own dip), this PC's default input opened (not played): 33 checks.
- `python tools/voicetrack_test.py` - voice tracks (port 9386): recording from "test-tone", the WAV,
  put after the song on air, overlaps to the millisecond, trimmed and turned up, hearing the songs on
  the headphones ("null" preview output) with the talk point and the song after, deleting a recording (not
  one queued, nor another file), hearing a recording in its place (song before, voice, song after, each where it
  starts on air: `Engine::listen_voice`, `Rehearsal`, moved on by `watch_rehearsal` each tick): 34 checks.
- `python tools/stream_test.py` - streaming (port 9383) to fake Icecast/Shoutcast servers on 9380-9382:
  login, MP3 bitrate and real time, level before the volume, titles, reconnect, wrong password, two
  servers at once (each at its bitrate, one lost and the other going on), Ogg Vorbis (titles in
  the stream), a Shoutcast 2 stream ID, listeners read from the status pages (Icecast's HTML status.xsl, Shoutcast
  1's /7.html): 29 checks.
- `python tools/cue_test.py` - cue and mix points (port 9384): refused points, cue in/out to the ms,
  a mix point by hand, the automatic one at a library song's fade-out, the waveform (peaks and RMS), listening on
  the headphones ("null"), parts cut out and a level drawn by hand: 30 checks.
- `python tools/timing_test.py` - timing the music to events (port 9379): the music before a hard
  event ends on time (fillers), the event on the ms, a soft event on time, the queue's expected
  starts vs the play log, re-fitting after a song is added by hand: 12 checks.
- `python tools/program_limiter_test.py` - the program limiter (port 9378): loud music and a loud
  jingle together held at -1 dBFS, the music alone untouched, clipping with it off, the on-air
  processor (a wrong preset, quiet up and loud down, only its band, off again): 12 checks.
- `python tools/song_rules_test.py` - per-song rules (port 9376): rested never picked, power more
  often, slow/fast take turns with "1 in a row", the /api/songs errors, smooth tempo changes, moods
  (an hour's moods, 1 in a row): 18 checks.
- `python tools/plan_test.py` - voice tracking ahead (port 9372): a plan made from the clock, refused
  hours, a voice track's times, another song, several hours at once, the hour queued from the plan
  with what's over passed: 24 checks.
- `python tools/update_test.py` - check for updates (no engine; a local server on 9364; the window's
  settings in a temp APPDATA): versions, RadiQ's S3 update_metadata.json, GitHub's release and our own JSON,
  404, the daily check; installing in place (`updater.py`: download, SHA-512, unpack, a running program waited for,
  the old version back when a copy fails, `--apply-update`, old downloads cleared), Update to … at the menu bar's top
  right and the dialog (downloaded, checked, ready; a wrong checksum refused), this system's installer read: 21 checks.
- `python tools/unix_installer_test.py` - the .dmg / .deb (GitHub's macOS and Linux runners only; port 9327): Linux, with
  sudo apt (refuses when radiq-player is installed): installed with its dependencies, the files, exactly the zip's program,
  every library found (ldd, Qt's libqxcb.so), the command opens the window, the engine runs with its data in ~/.local/share,
  nothing written in /opt, removed with the data kept: 7 checks; macOS: the image opens, the app and the Applications
  link, the signature holds, exactly the zip's program, the engine runs from a copy: 6 checks.
- `python tools/installer_test.py` - the Windows installer, really installed into a temp folder and removed (ports 9330,
  9329; refuses when RadiQ Player is installed or running): files, Start menu, Apps & features, no Run entry written,
  `follow_logon_entry` (on a test key), installing over a running player closes it (a development engine left alone),
  the version after an update in place, uninstalled (what updates added too, another copy's Run entry kept): 18 checks.
- `python tools/deploy_test.py` - the release tool with a fake package and a fake S3 server on 9353 (nothing
  goes to AWS): the folder and PDFs, the metadata read by the window, upload order and public read, the
  links checked, no keys, a bucket without ACLs, a resumed upload, the macOS/Linux builds from a fake gh
  (`RADIQ_DEPLOY_FAKE_GH`), a version never reused, a package with data refused, the development
  and installed data folders apart, the installer (made, listed, uploaded before the metadata, added later, refused from
  a folder that isn't the zip's), the .dmg and .deb from the fake gh (listed in `installers`, uploaded): 26 checks.
- `python tools/guide_test.py` - the User Guide in English and Kiswahili (no engine): same pages, links,
  HTML, menu paths, switching language: 10 checks. A new guide page goes in both `help_windows.GUIDE`
  and `guide_sw.GUIDE`.
- `python tools/names_test.py` - every name the window's and tools' code uses is defined (no engine, no Qt; ast):
  catches a typo or a word typed into a file by accident (line 98 became `def configured_apican(` twice, and
  only start-up failed): 1 check. Run it before committing window changes.
- `python tools/intro_test.py` - quiet intros start sooner (port 9361): found, to the ms, not for a loud
  start or outside the library, after a mix point, expected starts vs the play log, the limit, off: 12 checks.
- `python tools/import_test.py` - cue points from mAirList's .mmd and RadioBOSS's database (port 9359):
  read, played, changed, own points first, cleared, imported/kept/missing/refused, replace, a database from another PC (songs found by file name): 14 checks.
- `python tools/queue_test.py` - the queue, Files and Log tabs (port 9358): folders added as songs,
  played now, the log read on, and the window run hidden (offscreen): drops, ▶/■, Files, Log (and its Played), Ask first, repeat track/playlist, mute,
  Play/Pause lit, double-click, jingle groups, jingles shown when the engine answers late, the jingle volume's
  arrows saving (per group), the New event dialog, events' dates (expired, refused), closing the engine with the
  window, editing an event, events at several times, blocks at one time in the list's order (hard and soft),
  the Events right-click menu (enable/disable, move), the times-and-days grid, cells' own colours, the alert before an event, closing to the tray, the Events menu, Start with Windows (faked), automatic update checks, the cue window's Listen without headphones, Song rules, Import cue points without RadioBOSS, the times grid drawn as boxes (ticked times in the accent), Voice tracks with none yet (Delete… off), their names, a silent mic told, Voice tracking ahead's times and boxes, Music scheduling's hints and week, a music category's folders, moods picked from a list, an hour clock's name, hours and days, a category outside the music folders, Music scheduling's Save line, Done in the tick lists, a category not twice in a row in a clock, a new category's songs counted at once, Start and stop the music on its own, Streaming's empty list, live connection state and Stop/Start, the Mic / line inputs list, the Silence alarm's dead-air page, who is told and the SMS services' fields, Voice tracks' Listen, what closing the window does (About), Ads today inactive until RadiQ Online is linked, the Events list by next run (then finished, then off), the check-before-a-break line, break recordings (Options, Tools › Break recordings…), the OnAir Phone as an SMS service once paired, Options › Output asking to restart the engine for a new output or delay (and keeping the card when saved before the cards are listed), the Schedule's Type (Local, Break, Program, Mention), its banner about ads when not linked, Edit/Run now/Delete greyed without a choice and the empty list's words, OnAir Phone not linked (what it needs, Link this player…, no pairing): 118 checks. `RADIQ_ENGINE_EXE` runs the
  tests on another build (e.g. `engine/target-test`, when the window here holds `target/release`).
- `python tools/window_watchdog_test.py` - the window's watchdog (port 9356, a temp data folder, the window
  offscreen): started under it, a second start brings it forward, killed / crashed / frozen (6 s here) opened
  again, reopened for a theme, closed on purpose it ends, reopening off (`restart_window`, the default) a crash ends
  it; the start-at-logon Run entry: 10 checks.
- `python tools/resume_test.py` - a song cut by a break carries on after it (port 9339; config `resume_after_break`, off
  by default): off the next song, on the song again right after the ad from 2 s before the cut (play log `resumed`,
  status, what is next during the ads), not with under 30 s left: 9 checks.
- `python tools/break_check_test.py` - the check before each break (port 9338, a local webhook on 9337): missing, empty and
  cut-short files found 5 min before, one 40 min off not yet, a Local item not checked, told once (webhook), mended goes, 0 off, 500 refused: 8 checks.
- `python tools/recording_test.py` - break recordings (port 9336): on by default, a day older than kept deleted, a break
  recorded 5 s before to 5 s after with its ads' offsets, the sound in it (waveform), a break cutting into another (one recording, both named), a Local item played but not recorded, the settings, off: 8 checks.
- `python tools/program_recording_test.py` - program recordings (port 9332, ~3 min: one-minute shows at the minute's turn): off by
  default, wrong settings refused, a show on air recorded from the player's sound to its end with what played, the next
  from an input ("test-tone"), an input that can't open falls back to the player's sound (and says why), turned off ends it;
  a show saved in parts (`split_minutes`, a file a minute here) with no gap between them;
  Tools › Program recordings (offscreen; `RADIQ_SHOTS` saves its pages as pictures; Save in the footer on Shows and settings only, an empty day saying why, Listen on each recording's row; the main window's light: `show_program_recording`, status `program_recordings_on`; a take cut short by a stopped engine, `aircheck::list`'s `cut_short`): 19 checks.
- `python tools/radiq_link_test.py` - the RadiQ Desktop adapter against the engine (port 9398): the mic, the volume
  left alone, RadiQ's mentions not opened in the window too: 23 checks.
- `python tools/online_test.py` - RadiQ Online linked directly (port 9345) against a fake RadiQ Online (9344): the link
  test, the key kept, ads downloaded and checked (a broken one left out), the week made events (today and tomorrow),
  a program from its recording, a break on air and its proof of play (ad, booking line, break time, start to the ms),
  the status report, "unchanged", a changed schedule (ids kept), RadiQ Desktop's events off, plays kept while it's
  down, unlinking, a mention's script shown and reported aired, the programs timetable (the shorter one inside
  another on air, named in each play; presenters' names only kept); Options › RadiQ Online, the bottom bar's light,
  Tools › Programs timetable and the script window (a .txt and a real PDF; offscreen); RadiQ OnAir: calls through
  the engine (the phone's own refused), a recording, the client SMS correction, Tools › OnAir Phone (feed, terms then
  QR pairing, a recording queued, client SMS saved), the phone light, the ringing bar and a new SMS; the station's
  profile and logo (Options, the window's title); today's ads (sent, missed) and the Ads today tab; the first link's window (not for a link older than the window, once per account, the first sync line by line, Ads today); the sync's order (profile, clients, ads, week, programs) and each ad's client; ad files no longer used (deleted after the grace, `RADIQ_UNUSED_GRACE_SECONDS` 4; queued kept; off); OnAir Phone opens at Phones; a jingle group for a program (picked from the timetable, shown while it is on air); the music dipped while a script is shown; a mention reported only once read (Done reading); the group window's program first, hidden when not linked; a group for a program not on air now not left shown, programs listed with their days; a missed ad played late (next, now, reported played with its break's time; the window's Play next, To play late, Played late); missed ads listed at once after a restart without internet (`online::run` applies the copy here first); the main window's missed-ads line (linked only, ✕ until more, Play them next); the check before a break names a booked ad not downloaded; a break that comes with a sync after its time played at once (`ARRIVED_LATE_SECONDS`, 5 min; `State::arrived_late`, `run_schedule`); GET /api/online/ads (`Online::ads_json`) and
  Tools › RadiQ Online ads… (`online_ads.py`, like RadiQ Bridge's Ads window), the status bar's sync line (`online_ads.sync_text`),
  a sync naming what is new (`Status::new_events`), the missed-ads line off by default (window.json `missed_line`), a break recording naming its ads by RadiQ Online's names (`Online::ad_title`), the silence alarm's SMS by the OnAir Phone, taking over from an earlier RadiQ (its folder read, its link, its ad files not downloaded again; Options' Import…), Join RadiQ Online hidden while linked; pairing after RadiQ Bridge's terms window (name, role, tick; Terms and privacy › to read), Tools › Messages (cards, new counted in the status bar, filters, search, A+, a recorded call's Play next; OnAir Phone has Phones and Client SMS only): 73 checks.
- `python tools/join_test.py` - Join RadiQ Online (`window/join_radiq.py`; no engine, offscreen) against a fake RadiQ Online
  (9333: GET plans/public, POST request_demo with source radiq_player, GET request_demo/status with X-Request-Token): the
  form's checks, plans and prices by country, the trial, a refused request, the token kept (window.json `join_request`),
  the state followed (approved: Options › RadiQ Online… offered; unknown), a new request, plans not there (404: write to sales; unreachable: Try again), "already have an account" to Options, the cards by billing period (Monthly … Yearly: a month's price, the total, % saved; the period in the request's message), the prices for where the player is (`guess_country`: Windows' region, the time zone, the language, each only if it fits the clock; no internet): 21 checks. Hidden (menu, Options) while the player is linked. The player is free:
  no tiers or licence in it (the user, 2026-11-24); RadiQ's team approves each station's request.
- `python tools/backup_test.py` - backups (port 9342): by hand (what's in, what's left out), media, another folder, a
  restore staged and put in place at the next start (a safety backup first, a damaged one refused); Options › Backup
  (offscreen): the list, Back up now, Restore… restarting the engine and the window told: 8 checks.
- `python tools/connection_test.py` - Options › RadiQ connection (port 9347, then 9346): the port, other PCs, the
  password (at once, never given back), RadiQ's last contact (`X-RadiQ-Client`) and a refused one, wrong values,
  the new port after a restart; the window's page (hidden; start-up entries faked): status, password, port: 16 checks.
- `python tools/service_test.py [--quick]` - the watchdog (kill, crash, hang 30 s, quit) and `service
  install/uninstall` (puts the Run entry back as it was), a watchdog stopping when another engine has its
  folder or port: 15 checks, port 9396.
- `python tools/latency_test.py [--delay 31]` - beeps on the Speaker recorded by WASAPI loopback
  (`engine/examples/loopback.rs`): play log vs. the card, and the `output_delay_ms` that matches it.
- This PC is **not** an on-air PC (the user said so on 2026-11-11): tests may play sound on its card
  (Speaker, Realtek). RadiQ and RadioBOSS are installed on it for development.

## Design rules

- Schedule (the user, 2026-11-27): what users read calls timed events the **Schedule** (tab, menu, Options page, guide
  "Ratiba"); its items are Break / Program / Mention (from RadiQ Online, or RadiQ Bridge's "radiq") or **Local** (made
  here; `schedule_kind` in the window). Manual events stay, but what is about ads is RadiQ Online's only:
  `Event::from_radiq` gates the check before a break and break recordings (proof of play, missed ads were already
  online-only). Code and API keep "event" (`/api/events`, `Event`, `events_table`).

- The audio thread (`audio.rs` Mixer::render) never locks, waits or allocates. The control thread talks
  to it only through the rtrb queues (`Cmd` in, `Note` out); finished decks are sent back to be freed.
- Time is frames played. Anything that must happen at a moment is sent as "at frame N", computed from
  the wall clock with `Engine::frame_of`; the play log converts back with `time_of`. The output's reported
  latency is included, so a frame's time is when it reaches the card's output.
- Silence trimming happens in the decoder (`Pusher::emit`): leading silence is never pushed, and
  `DeckShared::end_frames` (the last audible frame) stops the mixer and gives `final_length`.
- Loudness (`loudness.rs`): one worker thread measures files (`deck::measure`) into `loudness.json`;
  the gain is fixed when a deck opens and applied in `Pusher::emit` (the decoder thread, not the mixer).
  The limiter (`limiter.rs`) follows it there: it holds frames back inside but puts out as many as
  go in, in step (`finish` at the file's end), so lengths and starts stay exact. The mixer runs one
  more on the whole program (`Limiter::primed`/`step`, before the volume and the stream tap); its
  delay (`Mixer::delay`, 5 ms) is added to `plays_at` in `render`, so it counts as output latency.
  Before it, the on-air processor (`processor.rs`, config `processor`, `Cmd::Process`): three bands
  (LR4 at 200 Hz / 3 kHz), a compressor each; no delay, no allocation.
- Cue points (`cues.rs`, `cues.json`): cue in/out are cut in `Pusher::emit` (file positions at the
  engine's rate); `DeckShared::first_frame` is where in the file the deck began (cue in + trimmed
  silence), so `Engine::advance` turns a mix point into an engine frame. The automatic mix point is
  `loudness::Entry::fades` (measured in `deck::measure`), for library songs only. Cuts and the drawn
  level (`Cue::cuts`, `Cue::envelope`) are applied in `Pusher::emit` too (`Open::cuts`, `envelope_db`);
  `how_to_open` moves a later mix point back by the seconds cut before it. `Cues::get` falls back to
  mAirList's `.mmd` beside the file (`parse_mmd`, cached by its time); `Cue::plain` marks one cleared here.
  Quiet intros: `Engine::intro_lead` (from `loudness::Entry::rises`/`audible`), applied in `advance`,
  `timeline` (`lead_after`) and `fit_to` (`fit_seconds`), within `intro_room` (the ring ahead).
- Wall clock vs frames: `Engine::frame_of`/`time_of` allow for the wall clock's measured rate
  (`WallRate`, sampled each tick), so events stay on time while the system slews its clock.
- Music scheduling (`music.rs` the rules, `Engine::fill` in player.rs): each tick while playing, the
  queue is topped up to `keep_queued` from the clock of the hour the song is expected to start in.
  The expected start is a timeline (`air_seconds`, `through_events`); near a target (RadiQ's next
  event, the top of the hour) `music::fit` picks what lands nearest it (`Engine::fit_to`).
  Per-song rotation, tempo and mood are in `songs.rs` (`songs.json`); `Setup::rules` makes the `Rules`
  for a category (its own separations) and the tempo run, `Setup::with_moods` adds the mood run and the
  hour clock's moods (`music::mood_key` hashes, so `Rules` stays Copy); `best_tier` weighs rest by
  rotation.
  `Engine::timeline` gives each queued item's expected start (`starts_at`); after a hand edit
  (`State::edited`) `Engine::refit` takes back the scheduler's trailing picks (`QueueItem::auto`).
  Picking is `Engine::picker` (what the rules remember) + `Engine::pick` (one song), used by `fill`
  and by `make_plan`. Plans (`plans.rs`, `State::plans`, `plans.json`): an hour's items made ahead;
  `fill` takes them (`take_planned`, `Plan::taken`) when the expected start is in that hour.
  Started and stopped by the clocks (`Setup::start_stop`, off by default): `Engine::start_stop_music` (each
  tick) plays on the edge into hours the grid gives a clock (`music_due`; `State::music_due` remembers the
  last tick, so Stop in them is kept), and outside them takes the scheduler's picks (`auto`) out of the queue
  and stops once nothing is on air or queued; `fill` picks nothing outside them; `music_ends_after` is a
  timing target (`target_after`'s `end`); `clock_at` ignores `default_clock` then.
- The window's watchdog (`window/window_watchdog.py`, no Qt): `radiq_player_window.py` runs it first (unless
  `RADIQ_WINDOW_CHILD=1` or `--no-watchdog`); the window is its child, touches `window.alive` every 2 s (hung
  after 45 s), exits 0 when closed on purpose, `REOPEN` (75) for a new theme; it ends with `os._exit` (Qt's
  teardown crashed). One window per data folder: a `QLocalServer` (`instance_name`), a second start sends
  "show". Tray (`close_to_tray`), logon Run entry "RadiQ Player Window" (`set_window_at_logon`).
- The window's `Api` holds each network reply and its callback in `pending` until it is done (else
  the garbage collector could free the callback first: an access violation in `finished`).
- Items from timed events (`QueueItem::event_id`: ads, programs) are played whole (`Engine::plays_whole`): no
  crossfade, mix point or intro lead over their end; the next starts at their end (`advance`, `timeline`, `air_whole`).
  One after a song starts once the song has faded (its end, or mix point + crossfade: `air_faded`); `upcoming_events`
  counts events whole, a soft one plus the crossfade.
- A song a break cut carrying on (config `resume_after_break`): `Engine::cut_song` (in `fire_hard`, before `unschedule`)
  makes a copy with `QueueItem::resume` (file seconds, from `first_frame` + frames played to the fade's start, less
  `RESUME_BACK_SECONDS`), queued after the event's items; `start_item` opens it with that cue in and `seek`, faded in;
  no intro lead into it (`lead_after`), shorter in `timeline` and the queue's `seconds`; the play's `resumed`.
- Program recordings (`aircheck::ShowConfig`, config `program_recordings`, the user 2026-11-28): whole shows as they air, a
  second take (`Msg::ShowStart/ShowItem/ShowEnd`) in the break recorder's thread, from its tap or an input's ring (the desk's
  program out). Shows: the station's own list + RadiQ Online's timetable (`Online::shows`); `aircheck::show_at` the longest
  covering now (overnight ones too). `Engine::watch_shows` (tick) starts/ends them; an input is opened in its own thread
  (`input::start` blocks) and falls back to the tap (`show_note`). Its .json is written at start and each minute
  (`recording: true`). `split_minutes` saves it in parts: `Msg::ShowSplit` finishes one take and opens the next at the same sample, the input kept. API GET /api/program-recordings, POST .../settings; the window's `program_recordings.py` (Tools).
- The check before each break: `Engine::check_breaks` (its own thread, `main.rs`, every 15 s; config `break_check_minutes`,
  `break_check_alert`): `deck::check` decodes each file to its end (kept by modified time and size), `Online::break_contents`
  names a break's booked ads left out (not downloaded); `State::break_checks` in the status; the window's `break_banner`.
- Break recordings (`aircheck.rs`, config `recordings`): the mixer's own tap (`Cmd::RecordTap`, given once, never
  freed on the audio thread) into a thread that keeps 5 s back and writes an MP3 (LAME) + .json; `Engine::aircheck_item`
  (`drain_notes`) starts it at a break's first item (not a program's), `watch_aircheck` (tick) ends it, prunes hourly.
  The window's `RecordingsDialog` (Tools), Ads today › Listen to its break.
- Pause: the mixer holds the timeline of what is paused (`Mixer::render` moves started decks'
  `start_frame`, waiting voices' `at` and pending fades later each buffer; `Clock::paused_frames`), and
  `tick` moves `Active::at` of what waits by as much; a paused status shows `consumed` as the position.
- Timed events (`schedule.rs`): `Event::slots` (`time`/`days` + `more_times`), `next_at_or_after` the soonest.
  Events due at one moment fire in `State::events` order (`POST /api/events/order`); each goes after the
  queued items of the others fired for that moment (`Engine::block_queued`, from `fired`), hard and soft.
- Scripts' music dip: `Cmd::ScriptDuck` (the mixer's `script_duck`, in the dip's target with the jingles' and the mic's),
  `Engine::set_script_dip` (`State::script_dip`, lifted by `watch_script_dip` after `SCRIPT_DIP_MAX`); the window's
  `ScriptWindow.dip_music` at opening, lifted in its `closeEvent`. A RadiQ Online mention is reported aired only at
  Done reading (`ScriptWindow.done_reading` -> `Engine::script_read` -> `Online::aired`, at the shown time), not when shown.
- Jingle buttons: a group may be a RadiQ Online program's (`CartGroup::program`; the window's `CartGroupDialog`, and
  `follow_program` on `program_now`'s edge, window.json `carts_follow_program`). A `Voice` with `cart` set plays even when paused and is summed apart; the mixer
  dips the music (`duck`) while any plays, by the most of their `Voice::duck`. Groups (`Carts::groups`; API
  `/carts/{group}/{button}/play`); a looping one's next round is opened by `Engine::loop_carts` at its end. They live in `State::carts_playing`, not `active`, so the
  queue logic never sees them.
- Keep awake (config `keep_awake`, on by default): the control thread calls `SetThreadExecutionState` (system + display
  required; `keep_awake` at the end of player.rs) while the engine runs: a laptop's Modern Standby on its idle timer
  had silenced a station for minutes. Repeat playlist doesn't copy `QueueItem::auto` items (the scheduler picks again).
- Silence alarm: the mixer stores `Clock::last_loud` (the last frame above the threshold, before the
  volume); `Engine::watch_silence` (each tick) counts from it only while playing with the card there.
  Webhooks go through curl in a thread. Don't point a test's webhook at a real service.
  `alerts.rs`: e-mail (SMTP through curl) and SMS (curl; `Sms::provider`: Africa's Talking, Beem,
  NextSMS, Twilio, Infobip or a web address with {to}/{message}, `Sms::request` builds each; "onair": the paired studio
  phone, `online::alert_sms` -> RadiQ Online's POST phone/alert-sms, `Engine::send_sms` picks; the window's
  `SMS_PROVIDERS` names their fields, onair listed only when a phone is paired), sent by
  `Engine::send_alerts`; the stream listener (`alerts::listen`, a thread: curl into Symphonia) keeps
  when the stream was last loud, and `Engine::watch_stream` (each tick, while playing) raises its own
  alarm (`State::stream_watch`). The password and API key never leave config.json through the API.
- Mic/line input (`input.rs`): a thread holds the cpal input stream; its callback resamples into a
  ring the mixer reads (`audio::Live`, swapped with `Cmd::Live(index, ..)`; up to `MAX_INPUTS`: mic 1 is
  `Engine::input`, the others `more_inputs`, `Engine::side(i)`; voice tracks only from mic 1). Settings are atomics in
  `LiveShared`. The engine never holds the input lock and the state lock at once. The mic processing
  (`micfx.rs`: equalizer, de-esser, noise gate, compressor) runs in that callback; the mixer still applies
  the gain and the fade, so `Processor::process` returns the input times the processing only.
- Headphones (`preview.rs`, config `preview_device`): a second output with its own two-deck player
  (`BEFORE`, `AFTER`), lock-free like the mixer, opened when first used (`Engine::preview_out`).
  Recording with the songs: `record_voice` plays the song before and sets `PreviewSide::talk`;
  `watch_preview` (each tick) starts the recording when the preview reaches it. Its decks open with
  `Open::seek` (jump near the cue in); on air never seeks (positions count from the file's start).
- Voice tracks: the input callback also fills a recording ring while `LiveShared::recording`; a
  recorder thread writes the WAV. A queue item with `voice` plays as a `talk` voice (dips the music);
  `Engine::advance` starts it `overlap_before` before the song ends without fading the song.
- Streaming (`stream.rs`): the mixer copies the program (before the volume) into one tap ring per
  server (`Cmd::Taps`); a streamer thread per server encodes it (`stream::Encoder`: LAME, or
  libvorbis for Ogg, which re-titles by chaining a new Ogg stream) and sends it, reconnecting
  every 5 s and sending silence when nothing comes. Servers: config `stream` + `more_streams` (up to
  4); `start_stream` restarts them all in a background thread. Listeners: a second thread per server
  (`count_listeners`, ended by `stop` or a newer `StreamShared::run`) reads them while connected, 2 s after
  connecting then every 30 s (`stream::listeners`: Icecast status-json.xsl, else status.xsl's HTML for the
  mount; Shoutcast /stats?json=1, else /7.html) into `StreamShared::listeners`; shown in the status' streams.
- A deck starts once `START_READY_FRAMES` are decoded (or its file is all decoded): the mixer moves its `at` on
  until then (a song started as the engine starts used to lose its first ~0.2 s); `start_frame` is the real start.
- Each file has a decoder thread (`deck.rs`) filling an 8 s ring; the next song is scheduled when the
  current one's decoder reaches the end (its exact length is then known), so crossfades are exact and
  can be up to 6 s.
- RadiQ Online direct link (`online.rs`, config `online`, the user's direction 2026-11-17: a RadiQ Player station
  needs no RadiQ Desktop): a thread (`online::run`) syncs with the endpoints RadiQ Desktop uses, keeps the week in
  `online/state.json`, files in `online/ads/` (checked before use), and makes today's and tomorrow's breaks
  events (`source` "radiq-online", `Event::key`) through `Engine::set_online_events` (ids kept, RadiQ Desktop's
  "radiq" events turned off). `drain_notes` hands their plays to `Online::played` (outbox `online/plays.json`,
  POST played/ads). Mentions: screen events (`Engine::show_script` adds to `State::scripts`, GET /api/scripts,
  `Online::aired`); the window's `scripts.ScriptWindow` shows them (QPdfView; its QPdfDocument must not be the
  view's child: Qt 6.7 segfaulted drawing it; a Python error in a Qt callback aborts the window, 0xc0000409).
  Programs timetable: `online::Program`, `online::on_air` (RadiQ Online's `ProgramSchedule::onAir` rule), each
  play's `program`; the window's `ProgramsDialog` (Tools). RadiQ OnAir: `online::phone` (a list of allowed calls,
  `PHONE`), `online::recording`, `online::correct_sms` (each loop of the thread, from `Engine::online_air_times`);
  the window's `onair_phone.py` (RadiQ Desktop's text helpers, `FeedCursor`, the QR code with segno,
  `OnAirPhoneDialog`; `OnAirTermsDialog`, RadiQ Bridge's, opened before a pairing code when the terms aren't `current`)
  and the main window's `watch_phone` (light, `call_bar`, `sms_bar`). Tools › Messages (`messages_window.py`, RadiQ
  Bridge's Messages window and its `listener_messages` inbox): kept hidden from the first feed (`StudioWindow.inbox_window`,
  `phone_feed`: the first answer as read, `phone_fed`), asks the feed every 3 s while open (`ask_phone_feed`), programmes
  from /api/online/programs; the status bar's `messages_button` counts the new.
  The first link's window (`online_welcome.py`, like RadiQ Bridge's FirstConnectionDialog): the main window's
  `watch_first_link` opens it once per account (`online_welcomed` in window.json, "address|account id") when it sees
  the link made and the profile come; a link it finds at start-up is only remembered. It follows `state.step`,
  `downloads` and `next_break` (`Status::upcoming`, made in `apply`). `fetch` goes in RadiQ Bridge's order: profile,
  clients (`Stored::clients`, users/client/desktop_api; `Ad::client`, named in /online/today), ads, week, programs, downloads;
  then `clear_unused` (RadiQ Bridge's ad_files.py: `OnlineConfig::delete_unused`, on by default; in use = listed ads'
  files + `Engine::files_in_use`; online/unused.json; a day's grace); another account clears the profile
  (`Online::forget_station`). Taking over from an earlier RadiQ (Bridge or the older app): `window/radiq_import.py` reads
  its folder (Bridge's first_start places; settings.db shelve `radiq_online`, radiq.db `ad`), Options › RadiQ Online ›
  Import from an earlier RadiQ… tests the link, POST /api/online/import-ads (`online::import_files`, `{id}-{name}`; the
  sync's `kept_file` uses them), then saves the link.
- Backups (`backup.rs`, config `backup`, the `zip` crate): `make`, `list`, `prune`, `stage_restore` (restore_pending.json)
  and `apply_pending` in `main.rs` before `Config::load`; the daily thread `backup::run`. The window's Options › Backup;
  after a restore `StudioWindow::await_restore` asks GET /api/backups every 2 s (the engine_up edge isn't reliable for a
  quick restart). The station's profile: `Stored::profile` (online.rs, each sync, the logo in online/).
- The API (tiny_http, 4 threads) only calls `Engine` methods; all state is behind one mutex.
- The output owns the mixer through a `Slot` that sends it back when the output ends. `main.rs` watches
  the output: when it is lost it holds the mixer (nothing plays or is logged) and retries every second;
  `Mixer::resync` then puts it back on the wall-clock timeline (playing decks skip what they missed).

## Working with the user

- They run RadiQ stations in Tanzania; explanations in plain language, short updates.
- The player is for any radio station, not only RadiQ's (user, 2026-11-15): describe it as "an automation player
  for radio stations", never "for RadiQ stations" (splash, About, guide, PDFs, README).
- Mention a to-do for them once; don't repeat reminder lists.
- Pushes and uploads are public: confirm once unless they already asked to publish.
- GitHub: private repo AbbasiMussa/radiq_player (origin, branch main), created 2026-11-11. Code only:
  releases go to S3 (`tools/deploy.py`), not GitHub releases.
