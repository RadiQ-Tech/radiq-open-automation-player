"""Scripts read on air: a screen event's files (a mention's PDF from RadiQ Online, or any event's script) shown at
their time, a tab each, like RadiQ Desktop's mention window. The engine says when (status `script`, GET
/api/scripts); the window opens this. Optionally the mic opens while it is shown (window.json `script_mic`).
"""
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QTabWidget, QTextBrowser, QVBoxLayout,
                             QWidget)

import theme

try:
    from PyQt6.QtPdf import QPdfDocument
    from PyQt6.QtPdfWidgets import QPdfView
except ImportError:   # a Qt without its PDF module: the script opens in the PC's own viewer
    QPdfDocument = QPdfView = None

TEXT = {".txt", ".text", ".md"}
HTML = {".html", ".htm"}


def page_for(path):
    """A tab's widget for one script file (a message if it can't be shown: the window must never fall over)."""
    try:
        return make_page(path)
    except Exception as error:   # noqa: BLE001
        return message(f"The script couldn't be shown: {path} ({error})")


def make_page(path):
    file = Path(path)
    if not file.is_file():
        return message(f"The script isn't on this PC: {path}")
    kind = file.suffix.lower()
    if kind == ".pdf" and QPdfView is not None:
        view = QPdfView(None)
        document = QPdfDocument(None)   # not the view's child: Qt 6.7 crashed drawing it then
        document.load(str(file))
        view.setDocument(document)
        view.setPageMode(QPdfView.PageMode.MultiPage)
        view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        view.document_ = document   # kept with the view
        return view
    if kind in TEXT or kind in HTML:
        browser = QTextBrowser()
        text = file.read_text(encoding="utf-8", errors="replace")
        if kind in HTML:
            browser.setHtml(text)
        else:
            browser.setPlainText(text)
        browser.setStyleSheet("font-size: 16pt;")
        return browser
    widget = message(f"{file.name} opens in this PC's own viewer.")
    button = QPushButton("Open it")
    button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(file))))
    widget.layout().addWidget(button, 0, Qt.AlignmentFlag.AlignCenter)
    widget.layout().addStretch()
    return widget


def message(text):
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.addStretch()
    label = QLabel(text)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setObjectName("muted")
    layout.addWidget(label)
    return widget


class ScriptWindow(QDialog):
    """The scripts to read now, a tab each; Done closes it (and the mic, if this opened it). While it is shown the
    music is down (window.json `script_dip`, `script_dip_db`; POST /api/scripts/dip), back up when it closes."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Read on air")
        self.resize(900, 700)
        self.opened_mic = False
        self.dipped = False
        layout = QVBoxLayout(self)
        self.heading = QLabel()
        self.heading.setStyleSheet(f"font-size: 15pt; font-weight: 600; color: {theme.AMBER};")
        layout.addWidget(self.heading)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.note = QLabel("")
        self.note.setObjectName("muted")
        row.addWidget(self.note, 1)
        done = QPushButton("Done reading")
        done.setObjectName("primary")
        done.setToolTip("Read on air: a RadiQ Online mention is reported as aired now (not when closed with ✕)")
        done.clicked.connect(self.done_reading)
        row.addWidget(done)
        layout.addLayout(row)
        self.shown = set()   # script ids

    def add(self, script):
        """A script from the engine: {id, name, files, titles, at}."""
        if script.get("id") in self.shown:
            return
        self.shown.add(script.get("id"))
        titles = script.get("titles") or []
        for n, path in enumerate(script.get("files") or []):
            title = titles[n] if n < len(titles) and titles[n] else Path(path).stem
            self.tabs.addTab(page_for(path), title)
        at = (script.get("at") or "")[11:16]
        self.heading.setText(f"🎙 Read on air: {script.get('name') or 'script'}" + (f"  ({at})" if at else ""))
        self.tabs.setCurrentIndex(self.tabs.count() - len(script.get("files") or []))

    def done_reading(self):
        """The presenter read them: each reported as aired (POST /api/scripts/{id}/read), then closed."""
        for script_id in sorted(self.shown):
            self.window.api.call("POST", f"/scripts/{script_id}/read", {})
        self.close()

    def dip_music(self, db):
        """The music `db` lower while the script is read (Options › Events); Done reading brings it back."""
        def done(answer, error):
            self.dipped = not error
            if error:
                self.note.setText("⚠ The music wasn't lowered: " + str(error))
            elif not self.opened_mic:
                self.note.setText(f"The music is {db} dB lower: Done reading brings it back")

        self.window.api.call("POST", "/scripts/dip", {"db": -abs(db)}, done)

    def open_mic(self):
        """Mic 1 on while the script is read (Options › Events: the music dips under it)."""
        def done(answer, error):
            self.opened_mic = not error
            self.note.setText("⚠ The mic didn't open: " + str(error) if error else "Mic 1 is on: Done reading turns it off")

        self.window.api.call("POST", "/input/open", {"value": True}, done)

    def closeEvent(self, event):
        if self.dipped:
            self.window.api.call("POST", "/scripts/dip", {"db": 0})
            self.dipped = False
        if self.opened_mic:
            self.window.api.call("POST", "/input/open", {"value": False})
            self.opened_mic = False
        self.tabs.clear()
        self.shown.clear()
        super().closeEvent(event)
