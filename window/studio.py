"""The studio window's own pieces: the on-air waveform (how far the song is, drawn over its sound) and
the colours the log gives each kind of item."""
import zlib

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPalette
from PyQt6.QtWidgets import QLabel, QSizePolicy, QWidget

import theme

class ElidedLabel(QLabel):
    """One line that ends with "…" when it is longer than the room it has (it never pushes or runs into
    what is beside it, such as the countdown); the whole text is in its tooltip."""

    def __init__(self, text=""):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(1)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        self.style().drawItemText(painter, rect, int(self.alignment() | Qt.AlignmentFlag.AlignVCenter), self.palette(),
                                  self.isEnabled(), text, QPalette.ColorRole.WindowText)


# a category's colour comes from its name, so it stays the same everywhere and between runs
CATEGORY_COLOURS = ["#00C8F5", "#7C5CFF", "#22C55E", "#EC4899", "#14B8A6", "#EAB308", "#60A5FA", "#F472B6", "#A3E635"]
EVENT_COLOUR = "#F97316"
VOICE_COLOUR = "#A78BFA"


def item_colour(entry):
    """The colour of a queue item's bar: RadiQ's events orange, voice tracks violet, a category its own."""
    if entry.get("event_name") or entry.get("event_id"):
        return EVENT_COLOUR
    if entry.get("voice"):
        return VOICE_COLOUR
    category = entry.get("category")
    if category:
        return CATEGORY_COLOURS[zlib.crc32(category.lower().encode()) % len(CATEGORY_COLOURS)]
    return theme.TEXT_FAINT


def item_kind(entry):
    if entry.get("event_name") or entry.get("event_id"):
        return entry.get("event_name") or "Scheduled"
    if entry.get("voice"):
        return "Voice track"
    if entry.get("resume") is not None:   # a song a break cut, carrying on after it
        return f"Carries on from {length_text(entry['resume'])}"
    return entry.get("category") or "Added"


def length_text(seconds):
    if seconds is None:
        return ""
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds < 3600 else f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


class WaveProgress(QWidget):
    """The song on air: its waveform, bright up to where it is, with the playhead; a plain bar until the
    waveform arrives. setValue(0-1000) as a QProgressBar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.peaks = []
        self.fraction = 0.0
        self.setMinimumHeight(58)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def set_peaks(self, peaks):
        self.peaks = [max(0.0, min(1.0, float(p))) for p in (peaks or [])]
        self.update()

    def setValue(self, value):
        fraction = max(0.0, min(1.0, value / 1000.0))
        if abs(fraction - self.fraction) > 1e-4:
            self.fraction = fraction
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width, height = self.width(), self.height()
        middle = height / 2
        played = width * self.fraction
        bright = QLinearGradient(0, 0, width, 0)
        bright.setColorAt(0, QColor(theme.CYAN))
        bright.setColorAt(1, QColor(theme.PURPLE))
        dim = QColor(theme.TEXT_FAINT if theme.DARK else theme.BORDER_STRONG)
        dim.setAlpha(150)
        if not self.peaks:
            painter.setBrush(QColor(theme.TRACK))
            painter.drawRoundedRect(QRectF(0, middle - 3, width, 6), 3, 3)
            painter.setBrush(bright)
            painter.drawRoundedRect(QRectF(0, middle - 3, played, 6), 3, 3)
        else:
            step = 3.0  # a bar every 3 px (2 px wide)
            bars = max(1, int(width / step))
            count = len(self.peaks)
            for n in range(bars):
                first, last = int(n * count / bars), max(int(n * count / bars) + 1, int((n + 1) * count / bars))
                peak = max(self.peaks[first:last])
                h = max(2.0, peak * (height - 4))
                x = n * step
                painter.setBrush(bright if x < played else dim)
                painter.drawRoundedRect(QRectF(x, middle - h / 2, step - 1, h), 1, 1)
        if self.fraction > 0:
            painter.setBrush(QColor(theme.TEXT_STRONG))
            painter.drawRect(QRectF(min(played, width - 2), 0, 2, height))
