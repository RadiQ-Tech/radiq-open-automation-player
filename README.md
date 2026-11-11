# RadiQ Player

A radio automation player for RadiQ stations: plays the station's music and programs, runs ad breaks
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

python window\radiq_player_window.py         # starts the engine itself if it isn't running
```

Settings, the schedule (`events.json`), the queue and the play log (`playlog.jsonl`) are kept in
`%APPDATA%\RadiQ Player` (Windows), `~/Library/Application Support/RadiQ Player` (macOS) or
`~/.local/share/radiq-player` (Linux), or `--data-dir`.

## Test

```
cd engine && cargo test                # schedule rules, playlists
python tools\e2e_test.py               # whole engine, no sound card: crossfade timing, hard event to the ms
```
