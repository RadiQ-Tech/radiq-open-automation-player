"""RadiQ Player, the RadiQ automation player, driven by RadiQ Bridge (this app) through its engine's local web API.

Kept in step with the radiq_player repo's integration/radiq_desktop/RadiqPlayer/ (its tools/radiq_link_test.py
checks it against the engine). Standard library only.
"""
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from Players.base import RadioPlayer, WEEKDAYS, format_countdown, player_event, radiq_group_name

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9310
TIMEOUT_SECONDS = 5
# Enough plays to cover RadiQ's confirmation window (an hour of short ads and songs)
PLAYED_LIMIT = 500
RADIQ_SOURCE = "radiq"


def _day_before(text):
    return (date.fromisoformat(str(text)) - timedelta(days=1)).isoformat()


def _day_after(text):
    return (date.fromisoformat(str(text)) + timedelta(days=1)).isoformat()


def engine_event(event):
    """RadiQ's event (Controllers/week_schedule.py: task_name, file_path, start_time, start_date, end_date,
    day, category) as the engine's event, or raises ValueError."""
    weekday = WEEKDAYS.get(event.get('day'))
    if weekday is None:
        raise ValueError(f"unknown day {event.get('day')!r}")
    start_time = str(event.get('start_time') or '').strip()
    if not start_time:
        raise ValueError("the event has no start time")
    start_date = str(event.get('start_date') or '') or None
    # RadiQ's end_date is when the event is removed (that day at 00:00, as in RadioBOSS); the engine's is
    # the last day it runs
    end_date = event.get('end_date')
    if end_date:
        end_date = _day_before(end_date)
        if start_date and end_date < start_date:
            end_date = start_date
    file_path = str(event.get('file_path') or '')
    return {
        'name': event.get('task_name') or '',
        'time': start_time,
        'days': [weekday],
        'start_date': start_date,
        'end_date': end_date or None,
        # a mention's PDF script (or no file) makes a screen event: listed with its countdown, plays nothing
        'files': [file_path] if file_path else [],
        'hard': True,
        'enabled': True,
        'category': event.get('category') or None,
        'source': RADIQ_SOURCE,
    }


def to_player_event(item):
    """One engine event (GET /api/events) in RadiQ's player_event shape."""
    category = item.get('category') or ''
    if item.get('source') == RADIQ_SOURCE:
        group = radiq_group_name(category)
    else:
        group = category
    time_text = str(item.get('time') or '')
    if len(time_text) == 5:
        time_text += ":00"
    start = f"{item['start_date']} {time_text}" if item.get('start_date') else ''
    end = f"{_day_after(item['end_date'])} 00:00:00" if item.get('end_date') else ''
    next_at = item.get('next_at')
    in_seconds = item.get('in_seconds')
    files = item.get('files') or []
    return player_event(
        id=str(item.get('id', '')),
        name=item.get('name'),
        group=group,
        file_path=files[0] if files else '',
        start=start,
        end=end,
        next_run=next_at[11:19] if next_at else '',
        time_to_start=format_countdown(timedelta(seconds=in_seconds)) if in_seconds is not None else '',
    )


def _played_time(text):
    # "2026-11-11T09:30:00.012" -> datetime to the nearest second, as the other players report it
    return (datetime.fromisoformat(str(text)) + timedelta(milliseconds=500)).replace(microsecond=0)


def _track_name(track):
    if not track:
        return ''
    return track.get('title') or track.get('file') or ''


class RadiqPlayerPlayer(RadioPlayer):
    """RadiQ Player (the RadiQ automation player) through its engine's local web API."""

    name = "radiqplayer"
    display_name = "RadiQ Player"

    def __init__(self, ip="", port="", password="", **options):
        super().__init__(ip, port, password, **options)
        host = (ip or DEFAULT_HOST).strip()
        self.base_url = f"http://{host}:{port or DEFAULT_PORT}/api"

    def _call(self, method, path, body=None):
        # {'response': <JSON answer>} or {'error': str}
        data = json.dumps(body).encode('utf-8') if body is not None else None
        # X-RadiQ-Client: the player's Options › RadiQ connection shows RadiQ's last contact by it
        headers = {'Content-Type': 'application/json', 'X-RadiQ-Client': 'RadiQ Desktop'}
        if self.password:
            headers['X-RadiQ-Key'] = str(self.password)
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as reply:
                return {'response': json.loads(reply.read().decode('utf-8') or 'null')}
        except urllib.error.HTTPError as error:
            try:
                message = json.loads(error.read().decode('utf-8')).get('error')
            except (ValueError, AttributeError):
                message = None
            return {'error': f"RadiQ Player: {message or error.reason} ({error.code})"}
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, 'reason', error)
            return {'error': f"RadiQ Player is not answering at {self.base_url}: {reason}"}
        except ValueError as error:
            return {'error': f"RadiQ Player sent a reply that isn't JSON: {error}"}

    # --- required ---

    def get_status(self):
        result = self._call('GET', '/status')
        if 'error' in result:
            return result
        status = result['response'] or {}
        version = status.get('version', '')
        return {'response': {**status, 'version': version, 'player_version': version}}

    def get_events(self):
        result = self._call('GET', '/events')
        if 'error' in result:
            return {'error': f"{result['error']} fail to load events!"}
        return {'response': [to_player_event(item) for item in result['response'] or [] if isinstance(item, dict)]}

    def add_event(self, event):
        try:
            body = engine_event(event)
        except ValueError as error:
            return {'error': str(error)}
        result = self._call('POST', '/events', body)
        if 'error' in result:
            return {'error': f"RadiQ Player rejected event: {result['error']}"}
        event_id = (result['response'] or {}).get('id')
        if event_id is None:
            return {'error': "RadiQ Player added the event but sent no id"}
        return {'response': str(event_id)}

    def delete_event(self, event_id):
        result = self._call('DELETE', f"/events/{urllib.parse.quote(str(event_id))}")
        if 'error' in result:
            return {'error': "fail to delete event!"}
        return {'response': 'Player event have been deleted'}

    def run_event(self, event_id):
        result = self._call('POST', f"/events/{urllib.parse.quote(str(event_id))}/run", {})
        if 'error' in result:
            return {'error': "fail to play event!"}
        return {'response': 'Playing event'}

    def get_last_played(self):
        result = self._call('GET', f"/played?limit={PLAYED_LIMIT}")
        if 'error' in result:
            return {'error': f"{result['error']} fail to load last played tracks!"}
        played = []
        for track in result['response'] or []:
            try:
                start_time = _played_time(track['start_time'])
            except (KeyError, TypeError, ValueError):
                continue
            played.append({'filename': track.get('file', ''), 'start_time': start_time})
        return {'response': played}

    # --- optional ---

    def get_playback_info(self):
        status = self._call('GET', '/status')
        if 'error' in status:
            return {'error': f"Player connection fail, {status['error']}"}
        played = self._call('GET', '/played?limit=2')
        info = status['response'] or {}
        now_playing = info.get('now_playing')
        # newest first: while a track is on air, the newest play is that track and the previous is the next one
        recent = played.get('response') or []
        if now_playing and recent and recent[0].get('file') == now_playing.get('file'):
            recent = recent[1:]
        previous = _track_name(recent[0]) if recent else ''
        return {'response': {'current_track': _track_name(now_playing), 'prev_track': previous,
                             'next_track': _track_name(info.get('next'))}}

    def get_microphone(self):
        result = self._call('GET', '/input')
        if 'error' in result:
            return result
        return {'response': bool(((result['response'] or {}).get('state') or {}).get('open'))}

    def set_microphone(self, on):
        result = self._call('POST', '/input/open', {'value': bool(on)})
        if 'error' in result:
            return {'error': f"{result['error']} (set the mic in RadiQ Player: Settings › Mic / line input)"}
        return {'response': f"Microphone is {'ON' if on else 'OFF'}"}

    def set_volume(self, volume):
        # RadiQ lowers the player's volume only while it opens the mic for a mention, and puts it back after.
        # RadiQ Player dips the music under its mic by itself, and its volume is the whole program, the mic
        # too: turning it down would silence the presenter. So nothing changes here.
        return {'response': volume}
