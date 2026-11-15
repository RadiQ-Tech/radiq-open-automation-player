# RadiQ Player

RadiQ Player is an automation player for radio stations: plays the station's music and programs, runs ad breaks
exactly on time, and logs every play to the millisecond for RadiQ's proof of play.

- **engine/** - Rust. Plays the audio, keeps the schedule and the play log, and answers a local web API.
  Runs with no window, so the music never depends on the screen. Windows, macOS and Linux.
- **window/** - Python + Qt. The studio window: what's on air, the queue, timed events, the play log.
- **docs/API.md** - the engine's API (also what RadiQ Desktop uses).
- **docs/ROADMAP.md** - what's done and what's next.

## Run it

```
cd engine
cargo build --release
target\release\radiq-engine.exe              # default sound output
target\release\radiq-engine.exe --list-devices
target\release\radiq-engine.exe --device null   # no sound card: silent clock (tests)

target\release\radiq-engine.exe --supervise  # under its watchdog: restarted if it crashes or hangs
target\release\radiq-engine.exe service install   # start the watchdog at logon (status, uninstall)

python window\radiq_player_window.py         # starts the engine (with its watchdog) if it isn't running
```

## Package

```
python tools\make_package.py    # dist\RadiQ Player\ (window + engine) and dist\RadiQ-Player-<version>-windows.zip
```

## Release

```
python tools\deploy.py            # builds and saves ..\deployment\RadiQ_Player_<version>\ (package, zip, update_metadata.json, 3 PDFs)
python tools\deploy.py --upload   # ...and publishes it to s3://radiqdownloads/radiqplayer/ (zip first, metadata last), then checks the links
```

A portable folder: unzip it anywhere (not under Program Files) and open `RadiQ Player.exe`. Its
"Start with Windows" option (Options › General) opens the player at logon, which starts the engine; if
it was playing, it plays on.

Settings, the schedule (`events.json`), the queue and the play log (`playlog.jsonl`) are kept in
`%APPDATA%\RadiQ Player` (Windows), `~/Library/Application Support/RadiQ Player` (macOS) or
`~/.local/share/radiq-player` (Linux), or `--data-dir`.

## Test

```
cd engine && cargo test                # schedule rules, playlists
python tools\e2e_test.py               # whole engine, no sound card: crossfade timing, hard event to the ms
python tools\radiq_link_test.py        # the RadiQ Desktop adapter against the engine
python tools\service_test.py           # watchdog: kill, crash, hang, quit; start at logon
python tools\latency_test.py           # on the sound card: play log vs. what the card plays (audible)
```
