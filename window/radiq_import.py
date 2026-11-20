"""Taking over from an earlier RadiQ (RadiQ Bridge, or the older RadiQ app) on this PC: Options › RadiQ Online ›
Import from an earlier RadiQ…

An earlier RadiQ keeps its data in <its folder>\\_internal\\radiq_app\\_internal\\{Database, files} (the watchdog
package), <its folder>\\_internal\\... (on its own), or next to app.py (from source) - RadiQ Bridge's
Controllers/first_start.py looks in the same places. What the player takes from it:

- the RadiQ Online link (Database\\settings.db, a shelve: `radiq_online` {api_url, account_id, api_key}), so the
  station doesn't type the account id and key again;
- the ad files it downloaded (Database\\radiq.db `ad`: online_id, file_url, file_path), copied by the engine
  (POST /api/online/import-ads) under the names its own downloads get, so the first sync doesn't download them again.

Everything else (the week's breaks, programs, clients, the station's profile) comes from RadiQ Online at the first sync.
The earlier RadiQ's folder is only read. No Qt here (tools/import_radiq_test.py runs it without a window).
"""
import dbm
import pathlib
import shelve
import sqlite3

# where an earlier RadiQ's data can be, from the folder picked (RadiQ Bridge's first_start.CANDIDATES)
CANDIDATES = (("_internal", "radiq_app", "_internal"), ("radiq_app", "_internal"), ("_internal",), ())


def has_data(folder):
    database = pathlib.Path(folder) / "Database"
    return (database / "radiq.db").is_file() or dbm.whichdb(str(database / "settings.db")) is not None


def find(folder):
    """The folder holding an earlier RadiQ's Database, from the one picked (its install folder, its radiq_app, its
    _internal, or Database itself); None when there's no RadiQ there."""
    folder = pathlib.Path(folder)
    starts = [folder] + ([folder.parent] if folder.name.lower() == "database" else [])
    for start in starts:
        for parts in CANDIDATES:
            candidate = start.joinpath(*parts)
            if has_data(candidate):
                return candidate
    return None


def settings(found):
    """The earlier RadiQ's settings (label -> value), read only; {} when they can't be read."""
    try:
        with shelve.open(str(pathlib.Path(found) / "Database" / "settings.db"), flag="r") as saved:
            return {key: saved[key] for key in saved.keys()}
    except Exception:
        return {}


def link(found):
    """Its RadiQ Online link as the player's settings take it ({api_url, station, api_key}), or None if it had none."""
    online = settings(found).get("radiq_online") or {}
    if not isinstance(online, dict):
        return None
    api_url = str(online.get("api_url") or "").strip().rstrip("/")
    station = str(online.get("account_id") or "").strip()
    api_key = str(online.get("api_key") or "").strip()
    if not (api_url and station and api_key):
        return None
    return {"api_url": api_url, "station": station, "api_key": api_key}


def ads(found):
    """The ads it downloaded that are still on this PC: [{id (RadiQ Online's), url, file, title}]. A file moved with
    the folder is looked for in its files\\ads."""
    found = pathlib.Path(found)
    database = found / "Database" / "radiq.db"
    if not database.is_file():
        return []
    try:
        connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
        try:
            rows = connection.execute("SELECT online_id, file_url, file_path, title FROM ad").fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return []
    listed, seen = [], set()
    for online_id, url, path, title in rows:
        if not online_id or not url or online_id in seen:
            continue
        candidates = [pathlib.Path(path)] if path else []
        name = pathlib.PureWindowsPath(path).name if path else pathlib.PurePosixPath(str(url).split("?")[0]).name
        candidates.append(found / "files" / "ads" / name)
        file = next((c for c in candidates if c.is_file()), None)
        if file:
            seen.add(online_id)
            listed.append({"id": int(online_id), "url": str(url), "file": str(file), "title": title or ""})
    return listed


def describe(found):
    """What an earlier RadiQ holds, for the station to confirm: {station, version, link, ads, plays, last_play}."""
    found = pathlib.Path(found)
    about = {"station": None, "version": (settings(found).get("app") or {}).get("installed_version"),
             "link": link(found), "ads": ads(found), "plays": None, "last_play": None}
    database = found / "Database" / "radiq.db"
    if database.is_file():
        try:
            connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
            try:
                def one(sql):
                    try:
                        return connection.execute(sql).fetchone()[0]
                    except (sqlite3.Error, TypeError):
                        return None
                about["station"] = one("SELECT name FROM radio ORDER BY id LIMIT 1")
                about["plays"] = one("SELECT COUNT(*) FROM eventrunninglog")
                about["last_play"] = one("SELECT MAX(date) FROM eventrunninglog")
            finally:
                connection.close()
        except sqlite3.Error:
            pass
    return about


def summary(found, about):
    """The lines the station confirms before anything is taken."""
    lines = [f"Found an earlier RadiQ in\n{found}", ""]
    if about["station"]:
        lines.append(f"Station: {about['station']}")
    if about["version"]:
        lines.append(f"Its version: {about['version']}")
    if about["link"]:
        lines.append(f"RadiQ Online: account {about['link']['station']} at {about['link']['api_url']}")
    lines.append(f"Ad files on this PC: {len(about['ads'])}")
    if about["plays"]:
        lines.append(f"Plays it recorded: {about['plays']}" + (f", the last on {about['last_play']}" if about["last_play"] else "")
                     + " (they stay with it: RadiQ Online has the ones it reported)")
    return "\n".join(lines)
