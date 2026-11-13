"""Checking for a new version: the address gives either GitHub's latest release (api.github.com/repos/
OWNER/REPO/releases/latest) or a small JSON file of our own: {"version": "0.17.0", "url": "https://...",
"notes": "..."}. It only tells; the download opens in the browser."""
import json
import re
import sys

from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

DEFAULT_ADDRESS = "https://api.github.com/repos/AbbasiMussa/radiq_player/releases/latest"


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
    """{version, url, notes} from GitHub's release or our own file; ValueError when neither."""
    if not isinstance(payload, dict):
        raise ValueError("not release information")
    if "tag_name" in payload:  # GitHub
        url = payload.get("html_url") or ""
        zips = [a.get("browser_download_url") for a in payload.get("assets") or []
                if str(a.get("name", "")).lower().endswith(".zip") and a.get("browser_download_url")]
        mine = [u for u in zips if any(w in u.lower() for w in platform_words())]
        download = (mine or zips or [url])[0]
        version, notes = payload["tag_name"], payload.get("body") or ""
    else:
        version, url, notes = payload.get("version"), payload.get("url") or "", payload.get("notes") or ""
        download = url
    if version_key(version) is None:
        raise ValueError(f"no version in it ({version!r})")
    if not str(url).startswith(("http://", "https://")) or not str(download).startswith(("http://", "https://")):
        raise ValueError("no web address to download it from")
    return {"version": str(version).lstrip("vV").strip(), "url": url, "download": download, "notes": str(notes).strip()}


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
                error = ("no release information there (404). A private GitHub repository can't be read without "
                         "signing in: use a public address (Options › General › Updates)")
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
