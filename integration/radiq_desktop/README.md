# Linking RadiQ Player with RadiQ Bridge (RadiQ Desktop)

`RadiqPlayer/` is RadiQ Bridge's adapter for this player. Since 2026-11-17 it is installed in RadiQ Desktop
(`radiq_desktop_app_v3/Players/RadiqPlayer/`, with its settings page and tests there); this copy is the one
`python tools/radiq_link_test.py` checks against the real engine (23 checks). Change it here, run the test, and
copy `radiq_player.py` there.

## How it was installed in RadiQ Desktop

1. Copy `RadiqPlayer/` to `radiq_desktop_app_v3/Players/RadiqPlayer/`.
2. In `Players/registry.py`:
   ```python
   from Players.RadiqPlayer.radiq_player import RadiqPlayerPlayer
   ...
   PLAYERS = {player.name: player for player in (RadioBossPlayer, MAirListPlayer, ZaraRadioPlayer, JazlerPlayer,
                                                 PlayItLivePlayer, RadiqPlayerPlayer)}
   ```
3. The player settings screen: RadiQ Player takes the same settings as RadioBOSS (IP, port, password).
   Defaults: `127.0.0.1`, port `9310`; the password is the engine's `password` in `config.json`, sent as
   `X-RadiQ-Key`. The player shows what to enter in *Options › RadiQ connection* (and sets the port, the
   password and other PCs there). The adapter sends `X-RadiQ-Client: RadiQ Desktop`, so that page shows
   when RadiQ was last in touch (or refused).
4. Add the adapter's checks to RadiQ's `tests/` (a fake engine like `tests/test_players.py`, or run
   `tools/radiq_link_test.py`).

## How RadiQ's calls map

| RadiQ | Engine |
|---|---|
| `get_status` | `GET /api/status` (`version`) |
| `get_events` | `GET /api/events`; RadiQ's events (`source: "radiq"`) get the group "RadiQ Jingle", "RadiQ Program"...; `next_run` and `time_to_start` come from `next_at` / `in_seconds` |
| `add_event` | `POST /api/events`: `task_name` → name, `start_time` → time, `day` → days, `file_path` → files, hard, `source: "radiq"`; returns the id as text |
| `delete_event`, `run_event` | `DELETE /api/events/{id}`, `POST /api/events/{id}/run` |
| `get_last_played` | `GET /api/played?limit=500`: each track's file and start time, to the nearest second |
| `get_playback_info` | `GET /api/status` + the last plays |
| `set_volume` | `POST /api/volume` |

- **Dates:** RadiQ's `end_date` is the day the event is removed (at 00:00, as in RadioBOSS); the engine's
  is the last day it runs, so the adapter sends the day before and shows it back as RadiQ's.
- **Ad breaks:** the event's file is RadiQ's `.m3u`; the engine logs each ad inside it by its own file
  name, which is what RadiQ confirms.
- **Mentions:** an event whose file is a script (PDF...) or has no file is a screen event. The engine lists
  it with its countdown, so RadiQ opens the script on time, but plays nothing and doesn't stop the music.
  RadioBOSS needs RadiQ to keep these in a file of its own; RadiQ Player doesn't.
- **Microphone:** `get_microphone` / `set_microphone` are `GET /api/input` (`state.open`) and
  `POST /api/input/open` (mic 1). `set_volume` changes nothing: RadiQ turns the player down only while the mic is
  open for a mention, and RadiQ Player's volume is the whole program, the mic too; its mic dips the music itself.
- **Mentions:** RadiQ Bridge opens the script on its own screen, so the engine doesn't add RadiQ's (`source:
  "radiq"`) scripts to `/api/scripts` (the player's window would open it a second time).
