"""RadiQ Player's look: the RadiQ colours (dark navy, cyan to purple), the stylesheet, line icons drawn
from SVG, the RadiQ Q logo, level meters and dark Windows title bars.
"""
import sys
import tempfile
import time
from pathlib import Path

from PyQt6.QtCore import QByteArray, QEvent, QObject, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPalette, QPen, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox, QLineEdit, QPushButton, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView, QTreeView, QWidget

# the window's files (PyInstaller puts them under _MEIPASS)
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
RESOURCES = HERE / "resources"

# The two themes (Settings > Options > Appearance). use() makes one current before the window is built;
# the names below are then the current theme's colours.
PALETTES = {
    "dark": dict(
        BACKGROUND="#0E1320", BAR="#0A0F1A", PANEL="#121827", CARD="#141B2B", FIELD="#0D1220", BUTTON="#1A2233",
        HOVER="#222C42", PRESSED="#151C2B", DISABLED_BG="#141A27", BORDER="#263149", BORDER_STRONG="#3A4766",
        LINE="#1C2436", TEXT="#E8ECF4", TEXT_STRONG="#F2F5FA", TEXT_SOFT="#C9D1E0", TEXT_DIM="#8B95A8",
        TEXT_FAINT="#5B6578", MENU_SELECT="#1F2A40", TRACK="#222C40", ALT_ROW="#151C2C", SELECTION="#1E3A5F",
        SELECTION_TEXT="#FFFFFF", GROUP="#111726", SCROLL="#2A3550", SCROLL_HOVER="#3A4766", HANDLE_HOVER="#FFFFFF",
        STOP_TEXT="#FCA5A5", STOP_HOVER_BG="#2A1A22", STOP_HOVER_BORDER="#7F1D1D",
        OK_BG="#0F3D2A", OK_TEXT="#4ADE80", WARN_BG="#4A2E0A", WARN_TEXT="#FBBF24",
        CART="#1C2740", CART_EMPTY="#101624", CYAN="#00C8F5", BLUE="#00A6E0", DARK=True),
    "light": dict(
        BACKGROUND="#F1F4F9", BAR="#FFFFFF", PANEL="#FFFFFF", CARD="#FFFFFF", FIELD="#FFFFFF", BUTTON="#EEF1F6",
        HOVER="#E2E7EF", PRESSED="#D8DEE8", DISABLED_BG="#F3F5F8", BORDER="#CBD3DF", BORDER_STRONG="#AEB9C9",
        LINE="#E0E5ED", TEXT="#1A2233", TEXT_STRONG="#0E1320", TEXT_SOFT="#2E3A50", TEXT_DIM="#5B6578",
        TEXT_FAINT="#9AA3B2", MENU_SELECT="#E6EEFB", TRACK="#D8DEE8", ALT_ROW="#F7F9FC", SELECTION="#CFE2FF",
        SELECTION_TEXT="#0E1320", GROUP="#FAFBFD", SCROLL="#C6CEDA", SCROLL_HOVER="#A9B4C4", HANDLE_HOVER="#0E1320",
        STOP_TEXT="#DC2626", STOP_HOVER_BG="#FDECEC", STOP_HOVER_BORDER="#F3B4B4",
        OK_BG="#DCFCE7", OK_TEXT="#15803D", WARN_BG="#FEF3C7", WARN_TEXT="#B45309",
        CART="#E4EAF4", CART_EMPTY="#F7F9FC", CYAN="#00A6E0", BLUE="#0090D0", DARK=False),
}
THEMES = {"dark": "Dark", "light": "Light", "system": "Same as Windows"}
CURRENT = "dark"
PURPLE = "#7C5CFF"
GREEN = "#22C55E"
AMBER = "#F59E0B"
RED = "#EF4444"
globals().update(PALETTES["dark"])


def system_is_light():
    """Windows' "app mode" (Settings > Personalisation > Colours); dark elsewhere."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 1
    except OSError:
        return False


def use(name):
    """Makes a theme current ("dark", "light" or "system"): call before building the windows."""
    global CURRENT
    if name == "system":
        name = "light" if system_is_light() else "dark"
    CURRENT = name if name in PALETTES else "dark"
    globals().update(PALETTES[CURRENT])
    _icon_cache.clear()


FONT = "Segoe UI" if sys.platform == "win32" else "Helvetica Neue" if sys.platform == "darwin" else "Noto Sans"

# Line icons, 24x24, drawn with the colour given ({c})
_ICONS = {
    "play": '<path d="M7 4.5v15a1 1 0 0 0 1.5.86l12.5-7.5a1 1 0 0 0 0-1.72L8.5 3.64A1 1 0 0 0 7 4.5Z" fill="{c}"/>',
    "pause": '<rect x="6" y="4" width="4" height="16" rx="1" fill="{c}"/><rect x="14" y="4" width="4" height="16" rx="1" fill="{c}"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2" fill="{c}"/>',
    "next": '<path d="M5 5v14l10-7z" fill="{c}"/><path d="M19 5v14"/>',
    "mic": '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v1a7 7 0 0 1-14 0v-1"/><path d="M12 18v4M8 22h8"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "play-next": '<path d="M3 6h12M3 12h8M3 18h8"/><path d="M15 12v8l6-4z" fill="{c}"/>',
    "trash": '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/>',
    "clear": '<path d="M18 6 6 18M6 6l12 12"/>',
    "voice": '<rect x="2" y="4" width="8" height="10" rx="4"/><path d="M14 8h8M14 12h8M14 16h5"/><path d="M6 18v3"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
    "refresh": '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16"/><path d="M3 12A9 9 0 0 1 18.5 5.8L21 8"/><path d="M21 3v5h-5M3 21v-5h5"/>',
    "stream": '<circle cx="12" cy="12" r="2" fill="{c}"/><path d="M8.5 15.5a5 5 0 0 1 0-7M15.5 8.5a5 5 0 0 1 0 7"/><path d="M5.6 18.4a9 9 0 0 1 0-12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>',
    "bell": '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a2 2 0 0 0 3.4 0"/>',
    "sliders": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "queue": '<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="3.5" cy="6" r="1" fill="{c}"/><circle cx="3.5" cy="12" r="1" fill="{c}"/><circle cx="3.5" cy="18" r="1" fill="{c}"/>',
    "library": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/><path d="M12 3a9 9 0 0 1 9 9" opacity=".5"/>',
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "calendar": '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/><path d="M12 13v3l2 1"/>',
    "history": '<path d="M3 12a9 9 0 1 0 2.6-6.4L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "power": '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.8 0"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
    "volume": '<path d="M11 5 6 9H2v6h4l5 4z" fill="{c}"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/>',
    "volume-off": '<path d="M11 5 6 9H2v6h4l5 4z" fill="{c}"/><path d="m22 9-6 6M16 9l6 6"/>',
    "repeat": '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
    "repeat-one": '<path d="m17 2 4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v1a4 4 0 0 1-4 4H3"/><path d="M11 10h1v4"/>',
    "crossfade": '<path d="M2 17c6 0 8-10 14-10h6M2 7c6 0 8 10 14 10h6"/><path d="m19 4 3 3-3 3M19 14l3 3-3 3"/>',
    "edit": '<path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
    "up": '<path d="m18 15-6-6-6 6"/>',
    "down": '<path d="m6 9 6 6 6-6"/>',
    "save": '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2Z"/><path d="M17 21v-8H7v8M7 3v5h8"/>',
    "exit": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5M21 12H9"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M10 13h4M10 17h4"/>',
    "keyboard": '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M6 13h.01M18 13h.01M8 16h8"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "megaphone": '<path d="M3 10v4a1 1 0 0 0 1 1h3l8 5V4L7 9H4a1 1 0 0 0-1 1Z"/><path d="M7 15l1.5 5h3L10 16.5"/><path d="M19 9a4 4 0 0 1 0 6"/>',
    "download": '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>',
    "record": '<circle cx="12" cy="12" r="6" fill="{c}"/>',
    # break recordings: a record dot and a short stretch of sound (one break as it went out)
    "record-break": '<circle cx="6" cy="12" r="3.5" fill="{c}"/><path d="M12 9v6M15 5v14M18 8v8M21 11v2"/>',
    # program recordings: a cassette (a whole show kept to play again)
    "cassette": '<rect x="2" y="5" width="20" height="14" rx="2"/><circle cx="8" cy="11" r="2"/><circle cx="16" cy="11" r="2"/><path d="M10 11h4M6 19l1.5-3.5h9L18 19"/>',
    "event": '<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>',
    "mail": '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-10 6L2 7"/>',
    "bug": '<rect x="8" y="6" width="8" height="14" rx="4"/><path d="M12 20v-9M8 10H4M16 10h4M8 15H3M16 15h5M9 6 7 3M15 6l2-3"/>',
    "palette": '<path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.7-.8 1.7-1.7 0-.5-.2-.9-.5-1.2-.3-.3-.5-.7-.5-1.2 0-.9.8-1.7 1.7-1.7H16a5 5 0 0 0 5-5c0-4-4-7.2-9-7.2Z"/><circle cx="7.5" cy="11" r="1.2" fill="{c}"/><circle cx="10" cy="7" r="1.2" fill="{c}"/><circle cx="14.5" cy="7" r="1.2" fill="{c}"/><circle cx="17" cy="11" r="1.2" fill="{c}"/>',
    "phone": '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>',
    "cloud": '<path d="M7 18a4.5 4.5 0 0 1-.6-9 6 6 0 0 1 11.4 1.5A3.75 3.75 0 0 1 17.5 18z"/>',
    "cloud-plus": '<path d="M7 18a4.5 4.5 0 0 1-.6-9 6 6 0 0 1 11.4 1.5A3.75 3.75 0 0 1 17.5 18z"/><path d="M12 10.5v5M9.5 13h5"/>',
    "link": '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
    "book": '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>',
}


def _svg(name, color):
    body = _ICONS[name].replace("{c}", color)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="%s" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round">%s</svg>' % (color, body)).encode()


def pixmap(name, color=None, size=18, ratio=2.0):
    color = color or TEXT
    image = QImage(int(size * ratio), int(size * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(_svg(name, color))).render(painter, QRectF(0, 0, image.width(), image.height()))
    painter.end()
    result = QPixmap.fromImage(image)
    result.setDevicePixelRatio(ratio)
    return result


_icon_cache = {}


def icon(name, color=None, active=None):
    """A crisp icon at the usual sizes; faint when disabled; `active` is its colour when checked/on."""
    color = color or TEXT
    key = (name, color, active)
    if key not in _icon_cache:
        result = QIcon()
        for size in (16, 18, 20, 24, 32):
            result.addPixmap(pixmap(name, color, size), QIcon.Mode.Normal, QIcon.State.Off)
            result.addPixmap(pixmap(name, TEXT_FAINT, size), QIcon.Mode.Disabled, QIcon.State.Off)
            if active:
                result.addPixmap(pixmap(name, active, size), QIcon.Mode.Normal, QIcon.State.On)
        _icon_cache[key] = result
    return _icon_cache[key]


def logo_tile(size, ratio=2.0):
    """The white RadiQ Q on a dark rounded tile with a faint edge (as on the splash and in RadiQ Online)."""
    image = QImage(int(size * ratio), int(size * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    rect = QRectF(0.5, 0.5, size - 1, size - 1)
    tile = QLinearGradient(rect.topLeft(), rect.bottomRight())
    tile.setColorAt(0, QColor("#16233A"))
    tile.setColorAt(1, QColor("#0A0F16"))
    painter.setBrush(tile)
    painter.setPen(QPen(QColor(255, 255, 255, 30), 1))
    painter.drawRoundedRect(rect, size * 12 / 44, size * 12 / 44)
    mark = QPixmap(str(RESOURCES / "radiq_q_white.png"))
    if not mark.isNull():
        inset = size * 6 / 44
        target = rect.adjusted(inset, inset, -inset, -inset)
        mark = mark.scaled(int(target.width() * ratio), int(target.height() * ratio),
                           Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        mark.setDevicePixelRatio(ratio)
        painter.drawPixmap(QPointF(target.x() + (target.width() - mark.width() / ratio) / 2,
                                   target.y() + (target.height() - mark.height() / ratio) / 2), mark)
    painter.end()
    return QPixmap.fromImage(image)


def app_icon():
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        result.addPixmap(logo_tile(size, 1.0))
    return result


def _asset_dir():
    """PNGs the stylesheet points at (arrows, the check mark): written once to the temp folder."""
    folder = Path(tempfile.gettempdir()) / "radiq_player_theme" / CURRENT
    folder.mkdir(parents=True, exist_ok=True)
    for name, color in (("up", TEXT_DIM), ("down", TEXT_DIM), ("check", "#FFFFFF")):
        path = folder / f"{name}.png"
        if not path.exists():
            image = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            QSvgRenderer(QByteArray(_svg(name, color).replace(b'stroke-width="2"', b'stroke-width="3"'))).render(painter, QRectF(0, 0, 32, 32))
            painter.end()
            image.save(str(path))
    return folder.as_posix()


def stylesheet():
    a = _asset_dir()
    return f"""
* {{ font-family: '{FONT}'; font-size: 10pt; color: {TEXT}; }}
QMainWindow, QDialog, QMessageBox, QInputDialog {{ background: {BACKGROUND}; }}
QWidget#page {{ background: {PANEL}; }}
QLabel {{ background: transparent; }}
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: {TEXT_FAINT}; }}
QToolTip {{ background: {CARD}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 8px; border-radius: 4px; }}

QMenuBar {{ background: {BAR}; padding: 2px 6px; border-bottom: 1px solid {LINE}; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 5px; color: {TEXT_SOFT}; }}
QMenuBar::item:selected {{ background: {BUTTON}; color: {TEXT}; }}
QMenu {{ background: {CARD}; border: 1px solid {BORDER}; padding: 6px; border-radius: 8px; }}
QMenu::item {{ padding: 7px 34px 7px 30px; border-radius: 5px; background: transparent; }}
QMenu::item:selected {{ background: {MENU_SELECT}; }}
QMenu::item:disabled {{ color: {TEXT_FAINT}; }}
QMenu::icon {{ padding-left: 10px; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 5px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 8px; border: 1px solid {BORDER_STRONG}; border-radius: 3px; background: {FIELD}; }}
QMenu::indicator:checked {{ background: {BLUE}; border-color: {CYAN}; image: url("{a}/check.png"); }}

QToolBar {{ background: {BAR}; border: none; border-bottom: 1px solid {LINE}; padding: 4px 8px; spacing: 2px; }}
QToolBar::separator {{ background: {LINE}; width: 1px; margin: 6px 8px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px 7px; color: {TEXT_SOFT}; }}
QToolButton:hover {{ background: {BUTTON}; border-color: {BORDER}; color: {TEXT}; }}
QToolButton:pressed, QToolButton:checked {{ background: {MENU_SELECT}; }}

QStatusBar {{ background: {BAR}; border-top: 1px solid {LINE}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {TEXT_DIM}; padding: 0 10px; font-size: 9pt; }}
QStatusBar QLabel#divider {{ background: {LINE}; padding: 0; min-width: 1px; max-width: 1px; margin: 6px 0; }}

QFrame#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#vline {{ background: {LINE}; max-width: 1px; min-width: 1px; border: none; }}

QPushButton {{ background: {BUTTON}; border: 1px solid {BORDER}; border-radius: 7px; padding: 7px 14px; }}
QPushButton:hover {{ background: {HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton:pressed {{ background: {PRESSED}; }}
QPushButton:disabled {{ color: {TEXT_FAINT}; background: {DISABLED_BG}; border-color: {LINE}; }}
QPushButton#primary, QPushButton#play, QDialog QPushButton:default {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {BLUE}, stop:1 {PURPLE});
    border: 1px solid #4F7BFF; color: #FFFFFF; font-weight: 600; }}
QPushButton#primary:hover, QPushButton#play:hover, QDialog QPushButton:default:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {CYAN}, stop:1 #8F74FF); }}
QPushButton#primary:disabled, QDialog QPushButton:default:disabled {{ background: {DISABLED_BG}; color: {TEXT_FAINT};
    border-color: {LINE}; }}
QPushButton#transport {{ padding: 8px 4px; font-weight: 600; }}
QPushButton#play {{ padding: 8px 4px; }}
QPushButton#stop {{ padding: 8px 4px; }}
QPushButton#play[lit="false"] {{ background: {BUTTON}; border: 1px solid {BORDER}; color: {TEXT}; font-weight: 600; }}
QPushButton#play[lit="false"]:hover {{ background: {HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton#transport[lit="true"] {{ background: {WARN_BG}; border-color: {AMBER}; color: {WARN_TEXT}; }}
QPushButton#repeat {{ padding: 8px 4px; }}
QPushButton#repeat:checked {{ background: {SELECTION}; border-color: {BLUE}; }}
QPushButton#mute {{ background: transparent; border-color: transparent; padding: 2px; }}
QPushButton#mute:hover {{ background: {HOVER}; }}
QPushButton#stop {{ color: {STOP_TEXT}; }}
QPushButton#stop:hover {{ border-color: {STOP_HOVER_BORDER}; background: {STOP_HOVER_BG}; }}
QPushButton#mic {{ padding: 8px 16px; font-weight: 600; }}
QPushButton#mic:checked {{ background: #B91C1C; border-color: {RED}; color: #FFFFFF; }}
QPushButton#flat {{ background: transparent; border-color: transparent; padding: 6px 10px; color: {TEXT_SOFT}; }}
QPushButton#flat:hover {{ background: {BUTTON}; border-color: {BORDER}; }}

QLineEdit, QAbstractSpinBox, QComboBox, QTimeEdit {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px;
    padding: 5px 8px; selection-background-color: {BLUE}; min-height: 18px; }}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus {{ border-color: {CYAN}; }}
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {{ color: {TEXT_FAINT}; border-color: {LINE}; }}
QPlainTextEdit {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 6px;
    selection-background-color: {BLUE}; color: {TEXT}; }}
QPlainTextEdit:focus {{ border-color: {CYAN}; }}
QAbstractSpinBox {{ padding-right: 22px; }}
QAbstractSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 20px;
    border-left: 1px solid {BORDER}; border-top-right-radius: 6px; background: {CARD}; }}
QAbstractSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 20px;
    border-left: 1px solid {BORDER}; border-bottom-right-radius: 6px; background: {CARD}; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {HOVER}; }}
QAbstractSpinBox::up-arrow {{ image: url("{a}/up.png"); width: 9px; height: 9px; }}
QAbstractSpinBox::down-arrow {{ image: url("{a}/down.png"); width: 9px; height: 9px; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{a}/down.png"); width: 11px; height: 11px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {BORDER}; selection-background-color: {MENU_SELECT};
    outline: 0; padding: 4px; }}
QComboBox QAbstractItemView::item:disabled {{ color: {TEXT_FAINT}; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER_STRONG}; border-radius: 4px; background: {FIELD}; }}
QCheckBox::indicator:hover {{ border-color: {CYAN}; }}
QCheckBox::indicator:checked {{ background: {BLUE}; border-color: {CYAN}; image: url("{a}/check.png"); }}

QSlider::groove:horizontal {{ height: 4px; background: {TRACK}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {CYAN}, stop:1 {PURPLE}); border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QSlider::handle:horizontal:hover {{ background: {HANDLE_HOVER}; }}

QProgressBar {{ background: {BUTTON}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ border-radius: 3px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {CYAN}, stop:1 {PURPLE}); }}
QProgressBar#meter::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {GREEN}, stop:0.8 #EAB308, stop:1 {RED}); }}

QTabWidget::pane {{ border: 1px solid {LINE}; border-radius: 10px; background: {PANEL}; top: -1px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {TEXT_DIM}; padding: 9px 16px 9px 12px; border: none;
    border-bottom: 2px solid transparent; margin-right: 4px; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {CYAN}; }}
QTabBar::tab:hover:!selected {{ color: {TEXT_SOFT}; }}

QTableWidget, QTableView, QListWidget {{ background: {PANEL}; alternate-background-color: {ALT_ROW}; border: none;
    gridline-color: {LINE}; selection-background-color: {SELECTION}; selection-color: {SELECTION_TEXT}; outline: 0; }}
QTableWidget::item, QListWidget::item {{ padding: 4px 6px; }}
QListWidget::item:selected, QTableWidget::item:selected {{ background: {SELECTION}; }}
QListWidget#bordered, QTableWidget#bordered {{ border: 1px solid {LINE}; border-radius: 8px; }}
QTreeView {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; color: {TEXT}; }}
QTreeView::item {{ padding: 3px 2px; }}
QTreeView::item:selected {{ background: {SELECTION}; color: {TEXT_STRONG}; }}
QHeaderView {{ background: {PANEL}; }}
QHeaderView::section {{ background: {PANEL}; color: {TEXT_DIM}; border: none; border-bottom: 1px solid {LINE};
    padding: 7px 8px; font-weight: 600; font-size: 9pt; }}
QHeaderView::section:vertical {{ border-bottom: none; border-right: 1px solid {LINE}; padding: 0 6px; }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}

QGroupBox {{ border: 1px solid {LINE}; border-radius: 10px; margin-top: 16px; padding: 12px 8px 8px 8px; background: {GROUP}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {TEXT_DIM}; font-weight: 600; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle {{ background: {SCROLL}; border-radius: 3px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {SCROLL_HOVER}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QLabel#title {{ font-size: 21pt; font-weight: 600; color: {TEXT_STRONG}; }}
QLabel#clock {{ font-size: 26pt; font-weight: 300; color: {TEXT}; }}
QLabel#muted {{ color: {TEXT_DIM}; }}
QLabel#faint {{ color: {TEXT_FAINT}; }}
QLabel#warning {{ color: {WARN_TEXT}; }}
QLabel#section {{ color: {TEXT_FAINT}; font-size: 8pt; font-weight: 700; }}
QLabel#time {{ color: {TEXT_DIM}; font-size: 9pt; }}
QLabel#badge {{ border-radius: 10px; padding: 3px 12px; font-weight: 700; font-size: 8pt; }}

/* the studio window */
QWidget#studio {{ background: {BACKGROUND}; }}
QFrame#topbar {{ background: {BAR}; border-bottom: 1px solid {LINE}; }}
QFrame#topbar QLabel#clock {{ font-size: 22pt; font-weight: 300; color: {TEXT_STRONG}; }}
QLabel#brand {{ font-size: 12pt; font-weight: 600; color: {TEXT_STRONG}; }}
QLabel#readout {{ font-size: 15pt; font-weight: 500; color: {TEXT_STRONG}; }}
QLabel#readout[alert="soon"] {{ color: {CYAN}; }}
QLabel#event_alert {{ background: {SELECTION}; color: {TEXT_STRONG}; font-size: 11pt; font-weight: 500;
    padding: 5px 16px; border-bottom: 2px solid {CYAN}; }}
QFrame#missed_bar {{ background: {SELECTION}; border-bottom: 2px solid {RED}; border-left: 4px solid {RED}; }}
QPushButton#missed_close {{ padding: 0; font-size: 12pt; color: {TEXT_STRONG}; }}
QLabel#missed_text {{ color: {TEXT_STRONG}; font-size: 10.5pt; font-weight: 500; background: transparent; }}
QFrame#deck {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {CARD}, stop:1 {PANEL}); border: 1px solid {LINE};
    border-radius: 12px; }}
QLabel#onair {{ border-radius: 4px; padding: 2px 8px; font-weight: 800; font-size: 8pt; }}
QLabel#chip {{ font-weight: 700; font-size: 8pt; }}
QLabel#deck_title {{ font-size: 20pt; font-weight: 600; color: {TEXT_STRONG}; }}
QLabel#countdown {{ font-size: 32pt; font-weight: 300; color: {TEXT_STRONG}; }}
QLabel#next {{ font-size: 11pt; font-weight: 600; color: {TEXT_SOFT}; }}
QFrame#hline {{ background: {LINE}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#transport {{ background: {BAR}; border-top: 1px solid {LINE}; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {LINE}; }}
QTableWidget#log::item {{ padding: 4px 8px; }}
QPushButton::menu-indicator {{ image: none; width: 0px; }}
QPushButton#picker {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 30px 5px 2px;
    text-align: left; font-weight: 400; min-height: 18px; }}
QPushButton#picker:hover {{ border-color: {BORDER_STRONG}; }}
QPushButton#tick {{ padding: 6px 4px; min-width: 52px; font-weight: 500; }}
QPushButton#tick:checked {{ background: {BLUE}; border-color: {BLUE}; color: #FFFFFF; font-weight: 600; }}
QPushButton#picker:disabled {{ color: {TEXT_FAINT}; border-color: {LINE}; }}
QPushButton#picker::menu-indicator {{ image: url("{a}/down.png"); width: 11px; height: 11px;
    subcontrol-origin: padding; subcontrol-position: center right; right: 10px; }}
QScrollArea#music_scroll, QWidget#music_page {{ background: transparent; }}
QScrollArea#cart_scroll, QWidget#cart_wall {{ background: transparent; }}
QScrollArea#join_scroll, QWidget#join_body, QScrollArea#plain_scroll, QWidget#plain_body {{ background: transparent; }}
QFrame#join_footer {{ background: {BAR}; border-top: 1px solid {LINE}; }}
QTabWidget#side QTabBar::tab {{ padding: 9px 10px 9px 8px; margin-right: 2px; }}
"""


class LevelMeter(QWidget):
    """A horizontal level meter (one bar per channel), -60 to 0 dBFS, green to amber to red, with a held peak."""

    FLOOR = -60.0

    def __init__(self, channels=2, width=150, parent=None):
        super().__init__(parent)
        self.channels = channels
        self.levels = [self.FLOOR] * channels
        self.peaks = [(self.FLOOR, 0.0)] * channels
        self.setFixedSize(width, channels * 5 + (channels - 1) * 3)

    def set_levels(self, levels):
        levels = list(levels or [])[:self.channels]
        levels += [levels[-1] if levels else self.FLOOR] * (self.channels - len(levels))
        now = time.monotonic()
        self.levels = [max(self.FLOOR, min(0.0, float(v if v is not None else self.FLOOR))) for v in levels]
        self.peaks = [(level, now) if level >= peak or now - since > 1.5 else (peak, since)
                      for level, (peak, since) in zip(self.levels, self.peaks)]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width = self.width()
        gradient = QLinearGradient(0, 0, width, 0)
        gradient.setColorAt(0.0, QColor(GREEN))
        gradient.setColorAt(0.75, QColor(GREEN))
        gradient.setColorAt(0.88, QColor("#EAB308"))
        gradient.setColorAt(1.0, QColor(RED))
        for n, level in enumerate(self.levels):
            y = n * 8
            painter.setBrush(QColor(TRACK))
            painter.drawRoundedRect(QRectF(0, y, width, 5), 2, 2)
            fill = width * (level - self.FLOOR) / -self.FLOOR
            if fill > 0:
                painter.setBrush(gradient)
                painter.drawRoundedRect(QRectF(0, y, fill, 5), 2, 2)
            peak = self.peaks[n][0]
            if peak > self.FLOOR + 1:
                x = width * (peak - self.FLOOR) / -self.FLOOR
                painter.setBrush(QColor(TEXT))
                painter.drawRect(QRectF(max(0.0, x - 2), y, 2, 5))


class ReductionMeter(QWidget):
    """How much the program limiter turns the music down (0 to -12 dB), growing from the right in amber,
    red past -6 dB; grey when the limiter is off."""

    RANGE = 12.0

    def __init__(self, width=60, parent=None):
        super().__init__(parent)
        self.db = 0.0
        self.on = True
        self.setFixedSize(width, 5)

    def set_reduction(self, db, on=True):
        self.db = max(-self.RANGE, min(0.0, float(db or 0.0)))
        self.on = bool(on)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width = self.width()
        painter.setBrush(QColor(TRACK))
        painter.drawRoundedRect(QRectF(0, 0, width, 5), 2, 2)
        fill = width * -self.db / self.RANGE
        if self.on and fill > 0.5:
            painter.setBrush(QColor(RED if self.db < -6 else AMBER))
            painter.drawRoundedRect(QRectF(width - fill, 0, fill, 5), 2, 2)


class TextColours(QStyledItemDelegate):
    """Draws a cell's own text colour (an item's setForeground): Windows 11's style (Qt 6.7) draws every cell
    in one colour whatever the cell says, so greyed, amber or event-coloured rows looked like the others. A
    coloured cell's background, selection and icon are drawn by the style; its text here."""

    def paint(self, painter, option, index):
        colour = index.data(Qt.ItemDataRole.ForegroundRole)
        opt = QStyleOptionViewItem(option)
        if colour is None:
            # every cell's text drawn here too: the style moved a selected row's text a few pixels right (its selection
            # mark), so a chosen row didn't line up with the others; in the table's own text colour
            self.initStyleOption(opt, index)
            if not opt.text:
                super().paint(painter, option, index)
                return
            colour = opt.palette.color(QPalette.ColorRole.Text)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, widget)
        text = opt.text
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        rect = text_rect   # where the style puts a cell's text (the stylesheet's padding included)
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(colour.color() if hasattr(colour, "color") else QColor(colour))
        if widget is not None and widget.property("wrap_cells"):
            # a table that asks for it (the programs timetable): wrapped to the cell, its rows sized to fit
            painter.drawText(rect, int(opt.displayAlignment) | int(Qt.TextFlag.TextWordWrap), text)
        elif chr(10) in text:
            # lines of their own: each on its line, each cut to the width (not run together as one)
            lines = [opt.fontMetrics.elidedText(line, opt.textElideMode, rect.width()) for line in text.split(chr(10))]
            painter.drawText(rect, int(opt.displayAlignment), chr(10).join(lines))
        else:
            # Qt's tables wrap by default, but their rows are one line high: a long text is cut with "…", never wrapped
            painter.drawText(rect, int(opt.displayAlignment), opt.fontMetrics.elidedText(text, opt.textElideMode, rect.width()))
        painter.restore()


class DarkTitleBars(QObject):
    """Gives every window and dialog a title bar in the theme's colours (Windows 10 2004+ / 11), every
    table and tree the cells' own text colours (`TextColours`), and keeps a dialog's OK (or Save) its
    Enter button (`keep_ok_default`)."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Polish and isinstance(obj, (QTableView, QTreeView)) \
                and type(obj.itemDelegate()) is QStyledItemDelegate:   # Qt's own, not one set by the window
            obj.setItemDelegate(TextColours(obj))
        if event.type() == QEvent.Type.Polish and isinstance(obj, QLineEdit) and isinstance(obj.parent(), QComboBox)                 and not obj.property("in_combo"):
            # an editable box's typing part: without the text boxes' own padding and border (it pushed the
            # text 12 px right of the other boxes'); the app's "QComboBox QLineEdit" rule didn't reach it
            obj.setProperty("in_combo", True)
            obj.setStyleSheet("padding: 0; margin: 0; border: none; background: transparent;")
            obj.setTextMargins(-2, 0, 0, 0)
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow() \
                and obj.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog) and not obj.property("dark_title"):
            obj.setProperty("dark_title", True)
            dark_title_bar(obj)
            if isinstance(obj, QDialog):
                keep_ok_default(obj)
        return False


def keep_ok_default(dialog):
    """A dialog with OK/Cancel (a QDialogButtonBox): its other buttons (Add folder…, Remove…) don't take Enter
    once clicked (Qt's auto-default), so Enter is always OK, and OK keeps its colour."""
    if dialog.findChild(QDialogButtonBox) is None:
        return
    for button in dialog.findChildren(QPushButton):
        if not isinstance(button.parent(), QDialogButtonBox):
            button.setAutoDefault(False)
            button.setDefault(False)


def dark_title_bar(widget):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi

        def colorref(hex_color):
            color = QColor(hex_color)
            return ctypes.c_int(color.red() | color.green() << 8 | color.blue() << 16)

        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1 if DARK else 0)), 4)   # dark mode
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref(BAR)), 4)               # caption (Windows 11)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(colorref(TEXT)), 4)              # caption text
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(colorref(BORDER)), 4)            # border
    except Exception:
        pass


def set_app_id():
    """So Windows shows RadiQ Player's own icon in the taskbar (not Python's) when run from source."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RadiQ.Player")
        except Exception:
            pass

