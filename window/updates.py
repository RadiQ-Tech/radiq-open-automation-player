"""Checking for a new version. The address gives one of:
- RadiQ's update_metadata.json on S3 (the default, made by tools/deploy.py, like RadiQ Desktop's and RadiQ
  OnAir's): {"version", "release_date", "release_notes": [...], "download_url", "downloads": {"windows":
  ..., "linux": ..., "macos": ...}, "checksum"};
- GitHub's latest release (api.github.com/repos/OWNER/REPO/releases/latest);
- a small JSON file of our own: {"version": "0.17.0", "url": "https://...", "notes": "..."}.
It tells; the installed Windows player can then download and install it in place (updater.py), checked against the
metadata's SHA-512 (`checksums` per system, else `checksum`); elsewhere the download opens in the browser."""
import json
import re
import sys

from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

DOWNLOADS = "https://radiqdownloads.s3.amazonaws.com/radiqplayer"
DEFAULT_ADDRESS = f"{DOWNLOADS}/update_metadata.json"
# the address of the GitHub days (before 0.17.0): a window that still has it saved uses the default instead
OLD_ADDRESS = "https://api.github.com/repos/AbbasiMussa/radiq_player/releases/latest"


def version_key(text):
    """(0, 17, 0) from "0.17.0" or "v0.17.0"; None when it isn't a version."""
    match = re.fullmatch(r"\s*[vV]?(\d+(?:\.\d+)*)\s*", str(text or ""))
    if not match:
        return None
    parts = [int(p) for p in match.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def newer(latest, current):
    a, b = version_key(latest), version_key(current)
    return a is not None and b is not None and a > b


def platform_words():
    if sys.platform == "win32":
        return ("windows", "win")
    if sys.platform == "darwin":
        return ("macos", "mac", "darwin")
    return ("linux",)


def read_answer(payload):
    """{version, url, download, notes} from RadiQ's metadata, GitHub's release or our own file;
    ValueError when none."""
    if not isinstance(payload, dict):
        raise ValueError("not release information")
    checksum = None   # SHA-512 of this system's zip: only RadiQ's metadata has one
    installer = None  # this system's installer (the .dmg, the .deb, Windows' setup): only RadiQ's metadata has one
    if "tag_name" in payload:  # GitHub
        url = payload.get("html_url") or ""
        zips = [a.get("browser_download_url") for a in payload.get("assets") or []
                if str(a.get("name", "")).lower().endswith(".zip") and a.get("browser_download_url")]
        mine = [u for u in zips if any(w in u.lower() for w in platform_words())]
        download = (mine or zips or [url])[0]
        version, notes = payload["tag_name"], payload.get("body") or ""
    elif "download_url" in payload or "downloads" in payload:  # RadiQ's update_metadata.json
        downloads = payload.get("downloads") if isinstance(payload.get("downloads"), dict) else {}
        mine = [downloads[w] for w in platform_words() if downloads.get(w)]
        download = (mine or [payload.get("download_url") or ""])[0]
        url = download
        version, notes = payload.get("version"), payload.get("release_notes") or ""
        sums = payload.get("checksums") if isinstance(payload.get("checksums"), dict) else {}
        checksum = next((sums[w] for w in platform_words() if sums.get(w)), None) or (
            payload.get("checksum") if not mine or download == payload.get("download_url") else None)
        if isinstance(notes, list):
            notes = "\n".join(f"- {n}" for n in notes)
        setups = payload.get("installers") if isinstance(payload.get("installers"), dict) else {}
        installer = next((setups[w] for w in platform_words()
                          if str(setups.get(w) or "").startswith(("http://", "https://"))), None)
    else:
        version, url, notes = payload.get("version"), payload.get("url") or "", payload.get("notes") or ""
        download = url
    if version_key(version) is None:
        raise ValueError(f"no version in it ({version!r})")
    if not str(url).startswith(("http://", "https://")) or not str(download).startswith(("http://", "https://")):
        raise ValueError("no web address to download it from")
    return {"version": str(version).lstrip("vV").strip(), "url": url, "download": download, "notes": str(notes).strip(),
            "checksum": str(checksum).lower() if checksum else None, "installer": installer}


class UpdateCheck(QObject):
    """Fetches the address and calls done(info, error): info is read_answer's dict."""

    def __init__(self, current_version, parent=None):
        super().__init__(parent)
        self.current = current_version
        self.net = QNetworkAccessManager(self)
        self.pending = {}  # replies and their callbacks, held until finished (see the window's Api)

    def check(self, address, done):
        request = QNetworkRequest(QUrl(address))
        request.setRawHeader(b"User-Agent", f"RadiQ-Player/{self.current}".encode())
        request.setRawHeader(b"Accept", b"application/json")
        request.setTransferTimeout(15000)
        reply = self.net.get(request)

        def finished():
            self.pending.pop(id(reply), None)
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            raw = bytes(reply.readAll())
            error, info = None, None
            if status == 404:
                error = ("no release information there (404): nothing published at that address yet, or it isn't "
                         "public (Options › General › Updates)")
            elif reply.error() != QNetworkReply.NetworkError.NoError:
                error = reply.errorString()
            else:
                try:
                    info = read_answer(json.loads(raw))
                except ValueError as e:  # JSONDecodeError is a ValueError
                    error = f"the answer isn't release information: {e}"
            reply.deleteLater()
            done(info, error)

        self.pending[id(reply)] = (reply, finished)
        reply.finished.connect(finished)
