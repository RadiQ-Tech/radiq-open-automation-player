"""The splash shown while the window connects to (or starts) the engine, in RadiQ's style: one dark card with
the studio photo on the left, and on the right the RadiQ mark, what's happening now over a slim moving bar,
and the version.
"""
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QVBoxLayout,
                             QWidget)

import theme

WIDTH, HEIGHT = 600, 340
SHADOW = 18                      # room around the card for its shadow
RADIUS = 16
PHOTO_WIDTH = 230                # where the text starts (plus a margin)
FADE_WIDTH = 34                  # the photo carries on this far under the text, fading out
BACKGROUND_TOP = "#0D1424"
BACKGROUND_BOTTOM = "#0A0F1B"


class Card(QFrame):
    """The rounded card: its gradient, its border, and the photo on its left, faded into the card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.photo = QPixmap(str(theme.RESOURCES / "banner.jpg"))
        self.panel = None

    def faded_photo(self, height):
        ratio = self.devicePixelRatioF() or 1.0
        width, height = PHOTO_WIDTH + FADE_WIDTH, int(height)
        if self.panel is not None and self.panel.size() == QSize(int(width * ratio), int(height * ratio)):
            return self.panel
        image = QImage(int(width * ratio), int(height * ratio), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        scaled = self.photo.scaled(int(width * ratio), int(height * ratio), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
        source = QRectF((scaled.width() - width * ratio) / 2, (scaled.height() - height * ratio) / 2, width * ratio, height * ratio)
        target = QRectF(0, 0, width, height)
        painter.drawPixmap(target, scaled, source)
        painter.fillRect(target, QColor(10, 15, 27, 110))
        tint = QLinearGradient(0, height - 140, 0, height)
        tint.setColorAt(0, QColor(124, 92, 255, 0))
        tint.setColorAt(1, QColor(124, 92, 255, 55))
        painter.fillRect(target, tint)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        mask = QLinearGradient(0, 0, width, 0)
        mask.setColorAt(0.0, QColor(0, 0, 0, 255))
        mask.setColorAt(0.5, QColor(0, 0, 0, 230))
        mask.setColorAt(0.8, QColor(0, 0, 0, 80))
        mask.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(target, mask)
        painter.end()
        self.panel = image
        return image

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        shape = QPainterPath()
        shape.addRoundedRect(rect, RADIUS, RADIUS)
        background = QLinearGradient(0, 0, 0, rect.height())
        background.setColorAt(0, QColor(BACKGROUND_TOP))
        background.setColorAt(1, QColor(BACKGROUND_BOTTOM))
        painter.fillPath(shape, background)
        if not self.photo.isNull():
            painter.save()
            painter.setClipPath(shape)
            painter.drawImage(QPointF(0, 0), self.faded_photo(self.height()))
            painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.drawPath(shape)


class ActivityBar(QWidget):
    """A slim track with a cyan-to-purple light sweeping across it: work is going on."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(4)
        self.position = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.step)
        self.timer.start(16)

    def step(self):
        self.position = (self.position + 0.012) % 1.4
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width, height = self.width(), self.height()
        painter.setBrush(QColor(255, 255, 255, 18))
        painter.drawRoundedRect(QRectF(0, 0, width, height), height / 2, height / 2)
        light = width * 0.35
        left = (self.position - 0.35) * width
        sweep = QLinearGradient(left, 0, left + light, 0)
        sweep.setColorAt(0.0, QColor(0, 200, 245, 0))
        sweep.setColorAt(0.4, QColor(theme.CYAN))
        sweep.setColorAt(0.8, QColor(theme.PURPLE))
        sweep.setColorAt(1.0, QColor(124, 92, 255, 0))
        painter.setBrush(sweep)
        start = max(0.0, left)
        painter.drawRoundedRect(QRectF(start, 0, max(0.0, min(left + light, width) - start), height), height / 2, height / 2)


class BrandName(QWidget):
    """'RadiQ' in heavy type with a soft white-to-blue gradient, then 'Player' in cyan."""

    def __init__(self, parent=None, size=26):
        super().__init__(parent)
        self.font_name = QFont(theme.FONT)
        self.font_name.setPixelSize(size)
        self.font_name.setWeight(QFont.Weight.ExtraBold)
        self.font_player = QFont(theme.FONT)
        self.font_player.setPixelSize(size)
        self.font_player.setWeight(QFont.Weight.Light)
        self.name_width = QFontMetrics(self.font_name).horizontalAdvance("RadiQ")
        player = QFontMetrics(self.font_player).horizontalAdvance("Player")
        self.setFixedSize(self.name_width + 8 + player + 2, QFontMetrics(self.font_name).height())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ascent = QFontMetrics(self.font_name).ascent()
        path = QPainterPath()
        path.addText(0, ascent, self.font_name, "RadiQ")
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0, QColor("#F8FAFF"))
        shade.setColorAt(1, QColor("#C0D8E6"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shade)
        painter.drawPath(path)
        painter.setFont(self.font_player)
        painter.setPen(QColor(theme.CYAN))
        painter.drawText(QPointF(self.name_width + 8, ascent), "Player")


def text_label(parent, text, size, colour, weight=QFont.Weight.Normal):
    label = QLabel(text, parent)
    font = QFont(theme.FONT)
    font.setPointSizeF(size)
    font.setWeight(weight)
    label.setFont(font)
    label.setStyleSheet(f"color: {colour}; background: transparent;")
    return label


class Splash(QWidget):
    def __init__(self, version=""):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("RadiQ Player")
        self.setWindowIcon(theme.app_icon())
        self.setFixedSize(WIDTH + 2 * SHADOW, HEIGHT + 2 * SHADOW)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        card = Card(self)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 160))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)

        content = QVBoxLayout(card)
        content.setContentsMargins(PHOTO_WIDTH + 34, 34, 34, 22)
        content.setSpacing(0)
        brand = QHBoxLayout()
        brand.setSpacing(14)
        logo = QLabel(card)
        logo.setPixmap(theme.logo_tile(52, self.devicePixelRatioF() or 1.0))
        logo.setFixedSize(52, 52)
        brand.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)
        names = QVBoxLayout()
        names.setSpacing(1)
        names.addStretch()
        names.addWidget(BrandName(card, 26))
        names.addWidget(text_label(card, "An automation player for radio stations", 9, theme.TEXT_DIM, QFont.Weight.Medium))
        names.addStretch()
        brand.addLayout(names)
        brand.addStretch()
        content.addLayout(brand)
        content.addStretch()
        self.info = text_label(card, "Starting…", 9.5, theme.TEXT)
        self.info.setWordWrap(True)
        content.addWidget(self.info)
        content.addSpacing(10)
        content.addWidget(ActivityBar(card))
        content.addSpacing(26)
        footer = QHBoxLayout()
        footer.addWidget(text_label(card, f"Version {version}" if version else "", 8, theme.TEXT_FAINT))
        footer.addStretch()
        footer.addWidget(text_label(card, "radiq.io", 8, theme.TEXT_FAINT))
        content.addLayout(footer)

        screen = QApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            self.move(area.center().x() - self.width() // 2, area.center().y() - self.height() // 2)

    def say(self, text):
        self.info.setText(text)
        QApplication.processEvents()
