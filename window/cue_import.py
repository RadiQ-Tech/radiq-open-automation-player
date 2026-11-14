"""Cue points from other players. RadioBOSS keeps them in its database (tracks.db, SQLite, in
milliseconds, -1 for none); this reads a copy of it (RadioBOSS may be running) and the engine saves them
(POST /api/cues/import). mAirList keeps them in an .mmd file beside each song, which the engine reads by
itself."""
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path


def radioboss_database():
    """RadioBOSS's track database on this PC, or None."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    path = Path(appdata) / "djsoft.net" / "tracks.db"
    return path if path.is_file() else None


def read_radioboss(database):
    """[{file, cue_in, mix, cue_out}] (seconds) for the tracks with any of them set. The mix is
    RadioBOSS's mix point, else where its fade-out begins."""
    database = Path(database)
    work = Path(tempfile.mkdtemp(prefix="radiq_rb_"))
    try:
        # a copy with its write-ahead log, so a running RadioBOSS is neither locked nor missed
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(database) + suffix)
            if source.is_file():
                shutil.copyfile(source, work / ("tracks.db" + suffix))
        connection = sqlite3.connect(str(work / "tracks.db"))
        try:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            found = {}
            for table in ("tracks", "tracks2"):  # tracks2 is the newer one: it wins
                if table not in tables:
                    continue
                columns = {row[1].lower() for row in connection.execute(f"PRAGMA table_info({table})")}
                if not {"fn", "cuein", "cueout", "mixpoint"} <= columns:
                    continue
                fade = "fadeout" if "fadeout" in columns else "-1"
                for fn, cue_in, cue_out, mix, fade_out in connection.execute(
                        f"SELECT fn, cuein, cueout, mixpoint, {fade} FROM {table}"):
                    item = {"file": fn, "cue_in": seconds(cue_in), "mix": seconds(mix) or seconds(fade_out),
                            "cue_out": seconds(cue_out)}
                    if fn and (item["cue_in"] or item["mix"] or item["cue_out"]):
                        found[fn.lower()] = item
            return list(found.values())
        finally:
            connection.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def seconds(milliseconds):
    """RadioBOSS's milliseconds to seconds; -1, 0 or not a number: none."""
    try:
        value = float(milliseconds)
    except (TypeError, ValueError):
        return None
    return round(value / 1000.0, 3) if value > 0 else None
