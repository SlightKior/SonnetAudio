"""主界面自定义控件。"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QImageReader,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionSpinBox,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ..audio_io import WaveformData
from ..curves import CurveData
from ..models import SegmentDraft, Track
from ..timeline import format_timecode
from .track_thumbnails import TrackThumbnails
from .theme import COLORS, is_light_theme, segment_color


def _paint_spin_arrows(spin: QAbstractSpinBox) -> None:
    """Overlay real arrowheads on Qt's numeric up/down sub-controls.

    Qt style sheets do not reliably turn the border-based CSS triangle trick
    into a triangle: depending on the platform style the arrow sub-control is
    painted as a filled square.  QSpinBox delegates that drawing inside its
    complex control, so a QProxyStyle primitive hook is not enough.  Painting
    two vector triangles after the native pass works with every theme and at
    any device-pixel ratio, without bitmaps or platform-specific assets.
    """

    option = QStyleOptionSpinBox()
    option.initFrom(spin)
    option.subControls = (
        QStyle.SubControl.SC_SpinBoxUp | QStyle.SubControl.SC_SpinBoxDown
    )
    option.activeSubControls = option.subControls
    option.buttonSymbols = QAbstractSpinBox.ButtonSymbols.UpDownArrows
    painter = QPainter(spin)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(
        QColor(COLORS.get("text" if enabled else "disabled_text", "#F4F8FC"))
    )
    try:
        for control, points_up in (
            (QStyle.SubControl.SC_SpinBoxUp, True),
            (QStyle.SubControl.SC_SpinBoxDown, False),
        ):
            rect = QRectF(
                spin.style().subControlRect(
                    QStyle.ComplexControl.CC_SpinBox, option, control, spin
                )
            )
            center = rect.center()
            half_width = max(3.0, min(5.0, rect.width() * 0.28))
            half_height = max(2.2, min(3.2, rect.height() * 0.22))
            if points_up:
                points = (
                    QPointF(center.x(), center.y() - half_height),
                    QPointF(center.x() - half_width, center.y() + half_height),
                    QPointF(center.x() + half_width, center.y() + half_height),
                )
            else:
                points = (
                    QPointF(center.x() - half_width, center.y() - half_height),
                    QPointF(center.x() + half_width, center.y() - half_height),
                    QPointF(center.x(), center.y() + half_height),
                )
            painter.drawPolygon(points)
    finally:
        painter.end()


class _TriangleSpinMixin:
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        _paint_spin_arrows(self)


class TriangleSpinBox(_TriangleSpinMixin, QSpinBox):
    """Integer step box with reliably painted up/down triangles."""


class TriangleDoubleSpinBox(_TriangleSpinMixin, QDoubleSpinBox):
    """Floating-point step box with reliably painted up/down triangles."""


def _grid_color(alpha: int) -> QColor:
    return QColor(33, 58, 89, alpha + 9) if is_light_theme() else QColor(255, 255, 255, alpha)


def make_transport_icon(kind: str, color: str = "#DCE8F5") -> QIcon:
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    if kind == "play":
        painter.drawPolygon(
            [
                QPointF(size * 0.34, size * 0.2),
                QPointF(size * 0.34, size * 0.8),
                QPointF(size * 0.82, size * 0.5),
            ]
        )
    elif kind == "pause":
        painter.drawRoundedRect(
            QRectF(size * 0.3, size * 0.2, size * 0.12, size * 0.6),
            size * 0.03,
            size * 0.03,
        )
        painter.drawRoundedRect(
            QRectF(size * 0.58, size * 0.2, size * 0.12, size * 0.6),
            size * 0.03,
            size * 0.03,
        )
    elif kind in {"prev", "next"}:
        if kind == "next":
            painter.translate(size, 0)
            painter.scale(-1, 1)
        painter.drawRoundedRect(
            QRectF(size * 0.18, size * 0.2, size * 0.08, size * 0.6),
            size * 0.02,
            size * 0.02,
        )
        painter.drawPolygon(
            [
                QPointF(size * 0.68, size * 0.2),
                QPointF(size * 0.36, size * 0.5),
                QPointF(size * 0.68, size * 0.8),
            ]
        )
        painter.drawPolygon(
            [
                QPointF(size * 0.88, size * 0.2),
                QPointF(size * 0.56, size * 0.5),
                QPointF(size * 0.88, size * 0.8),
            ]
        )
    painter.end()
    return QIcon(pixmap)


TRACK_ID_ROLE = Qt.UserRole
TRACK_TITLE_ROLE = Qt.UserRole + 1
TRACK_ARTIST_ROLE = Qt.UserRole + 2
TRACK_DURATION_ROLE = Qt.UserRole + 3
TRACK_FAVORITE_ROLE = Qt.UserRole + 4
TRACK_CURRENT_ROLE = Qt.UserRole + 5
TRACK_COVER_ROLE = Qt.UserRole + 6


def track_heart_rect(rect: QRectF) -> QRectF:
    # Keep the visible glyph unchanged but give it a larger, touch-friendly
    # 32 x 32 hit target.  The previous 24 x 22 target was easy to miss at
    # high DPI and with the larger UI fonts.
    return QRectF(rect.x() + 4, rect.center().y() - 16, 32, 32)


def _heart_path(center: QPointF, size: float) -> QPainterPath:
    radius = size / 2.0
    path = QPainterPath()
    path.moveTo(center.x(), center.y() + radius * 0.9)
    path.cubicTo(
        center.x() - radius * 1.3,
        center.y() + radius * 0.1,
        center.x() - radius * 1.1,
        center.y() - radius * 0.9,
        center.x() - radius * 0.45,
        center.y() - radius * 0.9,
    )
    path.cubicTo(
        center.x() - radius * 0.15,
        center.y() - radius * 0.9,
        center.x(),
        center.y() - radius * 0.6,
        center.x(),
        center.y() - radius * 0.38,
    )
    path.cubicTo(
        center.x(),
        center.y() - radius * 0.6,
        center.x() + radius * 0.15,
        center.y() - radius * 0.9,
        center.x() + radius * 0.45,
        center.y() - radius * 0.9,
    )
    path.cubicTo(
        center.x() + radius * 1.1,
        center.y() - radius * 0.9,
        center.x() + radius * 1.3,
        center.y() + radius * 0.1,
        center.x(),
        center.y() + radius * 0.9,
    )
    path.closeSubpath()
    return path


class TrackRowDelegate(QStyledItemDelegate):
    """轻量绘制左侧歌曲行，避免为每首歌创建一套控件。"""

    def __init__(self, parent: QListWidget | None = None) -> None:
        super().__init__(parent)
        self.thumbnails = TrackThumbnails(self)
        if parent is not None:
            self.thumbnails.changed.connect(parent.viewport().update)

    def _paint_thumbnail(self, painter, rect: QRectF, path: str) -> None:
        image = self.thumbnails.get(path)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 7, 7)
        painter.fillPath(clip, QColor(COLORS["sidebar_alt"]))
        if image is not None:
            painter.setClipPath(clip, Qt.IntersectClip)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawImage(rect, image)
        else:
            painter.setPen(QPen(QColor(COLORS["text_muted"]), 2, Qt.SolidLine, Qt.RoundCap))
            center = rect.center()
            for i, h in enumerate((4, 8, 5, 7, 3)):
                x = center.x() + (i - 2) * 4
                painter.drawLine(QPointF(x, center.y() - h), QPointF(x, center.y() + h))
        painter.restore()

    def sizeHint(self, option, index) -> QSize:
        size = index.data(Qt.SizeHintRole)
        if isinstance(size, QSize):
            return size
        return QSize(0, 54)

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)

        rect = option.rect
        current = bool(index.data(TRACK_CURRENT_ROLE))
        favorite = bool(index.data(TRACK_FAVORITE_ROLE))
        title = str(index.data(TRACK_TITLE_ROLE) or "")
        artist = str(index.data(TRACK_ARTIST_ROLE) or "")
        duration = str(index.data(TRACK_DURATION_ROLE) or "")

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if option.state & QStyle.State_MouseOver and not (
            option.state & QStyle.State_Selected
        ):
            painter.setPen(Qt.NoPen)
            hover = QColor(COLORS["accent"])
            hover.setAlpha(32)
            painter.setBrush(hover)
            painter.drawRoundedRect(QRectF(rect).adjusted(2, 2, -2, -2), 9, 9)

        if current:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS["accent"]))
            painter.drawRoundedRect(
                QRectF(rect.x() + 2, rect.y() + 12, 3, max(4, rect.height() - 24)),
                1.5,
                1.5,
            )

        heart_rect = track_heart_rect(QRectF(rect))
        heart_center = heart_rect.center()
        heart = _heart_path(heart_center, 15.0)
        if favorite:
            painter.setPen(QPen(QColor("#FF5C7A"), 1.2))
            painter.setBrush(QColor("#FF5C7A"))
        else:
            painter.setPen(QPen(QColor(COLORS["text_muted"]), 1.6))
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(heart)

        title_font = ui_font(10.0, bold=True)
        artist_font = ui_font(8.5)
        time_font = ui_font(8.0)
        title_metrics = QFontMetrics(title_font)
        artist_metrics = QFontMetrics(artist_font)
        time_metrics = QFontMetrics(time_font)

        right = rect.right() - 9
        duration_width = time_metrics.horizontalAdvance(duration) + 2
        duration_rect = QRectF(right - duration_width, rect.y(), duration_width, rect.height())

        side = min(40, rect.height() - 12)
        text_x = rect.x() + 36
        text_right = duration_rect.x() - 8
        if COLORS.get("mist") and side >= 26 and text_right - text_x >= side + 74:
            art = QRectF(text_x, rect.y() + (rect.height() - side) / 2, side, side)
            self._paint_thumbnail(painter, art, str(index.data(TRACK_COVER_ROLE) or ""))
            text_x += side + 9
        available = max(10.0, text_right - text_x)
        total_height = title_metrics.height() + 1 + artist_metrics.height()
        top = rect.y() + max(6.0, (rect.height() - total_height) / 2.0)

        painter.setFont(title_font)
        painter.setPen(QColor(COLORS.get("current_track", COLORS["white"]) if current else COLORS["text"]))
        painter.drawText(
            QRectF(text_x, top, available, title_metrics.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            title_metrics.elidedText(title, Qt.ElideRight, int(available)),
        )
        painter.setFont(artist_font)
        painter.setPen(QColor(COLORS["text_muted"]))
        painter.drawText(
            QRectF(
                text_x,
                top + title_metrics.height() + 1,
                available,
                artist_metrics.height(),
            ),
            Qt.AlignLeft | Qt.AlignVCenter,
            artist_metrics.elidedText(artist, Qt.ElideRight, int(available)),
        )
        painter.setFont(time_font)
        painter.setPen(QColor(COLORS["accent"]))
        painter.drawText(duration_rect, Qt.AlignRight | Qt.AlignVCenter, duration)
        painter.restore()


class TrackListWidget(QListWidget):
    heart_clicked = Signal(int)
    hover_tracked = Signal(int)
    hover_left = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._heart_track_id: int | None = None
        self._hovered_track_id: int | None = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def _heart_at(self, position):
        item = self.itemAt(position)
        if item is None:
            return None
        if track_heart_rect(QRectF(self.visualItemRect(item))).contains(position):
            return item
        return None

    def _heart_track_id_at(self, position) -> int | None:
        item = self._heart_at(position)
        if item is None:
            return None
        track_id = item.data(TRACK_ID_ROLE)
        return int(track_id) if track_id is not None else None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            track_id = self._heart_track_id_at(event.position().toPoint())
            if track_id is not None:
                # Remember the stable track id, not the item object: a list
                # rebuild can replace all QListWidgetItem objects between
                # press and release (favorite filtering, search, playback).
                self._heart_track_id = track_id
                event.accept()
                return
        self._heart_track_id = None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._heart_track_id is not None and event.button() == Qt.LeftButton:
            track_id = self._heart_track_id
            self._heart_track_id = None
            if self._heart_track_id_at(event.position().toPoint()) == track_id:
                self.heart_clicked.emit(track_id)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if item is not None:
            track_id = item.data(TRACK_ID_ROLE)
            if track_id is not None and int(track_id) != self._hovered_track_id:
                self._hovered_track_id = int(track_id)
                self.hover_tracked.emit(int(track_id))
        elif self._hovered_track_id is not None:
            self._hovered_track_id = None
            self.hover_left.emit()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_track_id is not None:
            self._hovered_track_id = None
            self.hover_left.emit()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._heart_at(
            event.position().toPoint()
        ) is not None:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class TrackHoverPreview(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName("TrackHoverPreview")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(7)
        self.cover = QLabel()
        self.cover.setFixedSize(164, 164)
        self.cover.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.cover, 0, Qt.AlignHCenter)
        self.title = QLabel()
        self.title.setObjectName("TrackPreviewTitle")
        self.title.setWordWrap(True)
        self.title.setFixedWidth(164)
        layout.addWidget(self.title)
        self.artist = QLabel()
        self.artist.setObjectName("TrackPreviewArtist")
        self.artist.setWordWrap(True)
        self.artist.setFixedWidth(164)
        layout.addWidget(self.artist)
        self.meta = QLabel()
        self.meta.setObjectName("TrackPreviewMeta")
        self.meta.setFixedWidth(164)
        layout.addWidget(self.meta)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(QColor(COLORS["accent"]), 1))
        painter.setBrush(QColor(COLORS["panel"]))
        painter.drawRoundedRect(rect, 14, 14)
        painter.end()

    def show_track(self, track, global_pos, cover_path: str | None = None) -> None:
        self.setStyleSheet(
            f"""
            QLabel#TrackPreviewTitle {{
                color: {COLORS['text']};
                font-size: 13px;
                font-weight: 600;
                background: transparent;
            }}
            QLabel#TrackPreviewArtist {{
                color: {COLORS['text_muted']};
                font-size: 11px;
                background: transparent;
            }}
            QLabel#TrackPreviewMeta {{
                color: {COLORS['accent']};
                font-size: 10px;
                background: transparent;
            }}
            """
        )
        if cover_path is None and track.cover is not None:
            cover_path = track.cover.path
        self.cover.setPixmap(make_image_icon(cover_path, 164, checker=False))
        self.title.setText(track.title or "未知歌曲")
        self.artist.setText(track.artist or "未知艺人")
        album = track.album or ""
        duration = format_timecode(track.duration_ms, compact=True)
        self.meta.setText(f"{album}    {duration}".strip() if album else duration)
        self.adjustSize()
        screen = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        x = global_pos.x() + 20
        y = global_pos.y() + 20
        if screen is not None:
            area = screen.availableGeometry()
            if x + self.width() > area.right():
                x = global_pos.x() - self.width() - 20
            if y + self.height() > area.bottom():
                y = area.bottom() - self.height() - 8
            x = max(area.left() + 8, x)
            y = max(area.top() + 8, y)
        self.move(x, y)
        self.show()
        self.raise_()


def ui_font(point_size: float = 10.0, *, bold: bool = False) -> QFont:
    """以应用当前界面字号为基准生成绘制字体。"""
    font = QFont(QApplication.font())
    base_size = font.pointSizeF()
    if base_size <= 0:
        base_size = 10.0
    font.setPointSizeF(max(1.0, base_size * point_size / 10.0))
    font.setBold(bold)
    return font


def load_pixmap(path: str | None) -> QPixmap | None:
    if not path:
        return None
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return None
    return QPixmap.fromImage(image)


def load_pixmap_scaled(path: str | None, max_size: int) -> QPixmap | None:
    if not path:
        return None
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    source_size = reader.size()
    if source_size.isValid():
        scale = min(
            max_size / max(1, source_size.width()),
            max_size / max(1, source_size.height()),
            1.0,
        )
        if scale < 1.0:
            reader.setScaledSize(
                QSize(
                    max(1, round(source_size.width() * scale)),
                    max(1, round(source_size.height() * scale)),
                )
            )
    image = reader.read()
    if image.isNull():
        return None
    return QPixmap.fromImage(image)


def make_image_qicon(
    path: str | None,
    size: int = 140,
    checker: bool = False,
    status_color: str | None = None,
) -> QIcon:
    pixmap = make_image_icon(path, size, checker, status_color)
    icon = QIcon()
    # 给所有状态放入同一张图，避免 Qt 在选中时给透明图片叠加蓝色高亮。
    for mode in (QIcon.Normal, QIcon.Disabled, QIcon.Active, QIcon.Selected):
        for state in (QIcon.Off, QIcon.On):
            icon.addPixmap(pixmap, mode, state)
    return icon


_IMAGE_ICON_CACHE: OrderedDict[tuple, QPixmap] = OrderedDict()
_IMAGE_ICON_CACHE_LIMIT = 700


def _image_cache_key(
    path: str | None, size: int, checker: bool, status_color: str | None
):
    if not path:
        return (None, size, checker, status_color, None, None)
    try:
        stat = Path(path).stat()
        signature = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        signature = (None, None)
    return (path, size, checker, status_color, *signature)


def make_image_icon(
    path: str | None,
    size: int = 140,
    checker: bool = False,
    status_color: str | None = None,
) -> QPixmap:
    key = _image_cache_key(path, size, checker, status_color)
    cached = _IMAGE_ICON_CACHE.get(key)
    if cached is not None:
        _IMAGE_ICON_CACHE.move_to_end(key)
        return cached
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    rect = QRectF(1, 1, size - 2, size - 2)
    clip = QPainterPath()
    clip.addRoundedRect(rect, 14, 14)
    painter.setClipPath(clip)
    if checker:
        tile = 12
        painter.fillRect(rect, QColor("#AFC3D8"))
        for row in range(int(size // tile) + 1):
            for column in range(int(size // tile) + 1):
                if (row + column) % 2 == 0:
                    painter.fillRect(
                        QRectF(column * tile, row * tile, tile, tile), QColor("#E6EEF7")
                    )
    else:
        painter.fillRect(rect, QColor(COLORS["paper_light"]))
    source = load_pixmap_scaled(path, max(1, size - 16))
    if source is not None:
        target = QRectF(8, 8, size - 16, size - 16)
        scaled = source.scaled(
            target.size().toSize(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        x = target.x() + (target.width() - scaled.width()) / 2.0
        y = target.y() + (target.height() - scaled.height()) / 2.0
        painter.drawPixmap(int(x), int(y), scaled)
    else:
        painter.setPen(QColor(COLORS["text_muted"]))
        painter.drawText(rect, Qt.AlignCenter, "无图片")
    if status_color:
        diameter = max(10.0, size * 0.12)
        radius = diameter / 2.0
        margin = max(7.0, size * 0.065)
        center = QPointF(margin + radius, margin + radius)
        painter.setPen(QPen(QColor(COLORS["white"]), max(1.5, size * 0.012)))
        painter.setBrush(QColor(status_color))
        painter.drawEllipse(center, radius, radius)
    painter.end()
    _IMAGE_ICON_CACHE[key] = pixmap
    while len(_IMAGE_ICON_CACHE) > _IMAGE_ICON_CACHE_LIMIT:
        _IMAGE_ICON_CACHE.popitem(last=False)
    return pixmap


class ElidedLabel(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        super().setText(text)
        self.setToolTip(text)

    def setText(self, text: str) -> None:
        self._full_text = text or ""
        self._apply_elision()

    def text(self) -> str:
        return self._full_text

    def _apply_elision(self) -> None:
        metrics = QFontMetrics(self.font())
        available = max(0, self.width())
        if available <= 0:
            super().setText(self._full_text)
        else:
            super().setText(metrics.elidedText(self._full_text, Qt.ElideRight, available))
        self.setToolTip(self._full_text)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elision()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._apply_elision()


class _StageHeading(QLabel):
    """三列的标题与对应曲线使用同一色标。"""

    def __init__(self, role: str = "text_muted") -> None:
        super().__init__("")
        self.setObjectName("Overline")
        self.setAlignment(Qt.AlignHCenter)
        self.role = role

    def paintEvent(self, event) -> None:
        if not COLORS.get("mist") or not self.text():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width = self.fontMetrics().horizontalAdvance(self.text())
        center = QPointF((self.width() - width) / 2 - 8, self.height() / 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS[self.role]))
        painter.drawEllipse(center, 3.5, 3.5)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(self.rect().adjusted(14, 0, 0, 0), Qt.AlignCenter, self.text())
        painter.end()


class ImageCard(QWidget):
    clicked = Signal()

    def __init__(
        self,
        kind: str = "cover",
        placeholder: str = "等待内容",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._kind = kind
        self._placeholder = placeholder
        self._pixmap: QPixmap | None = None
        self._scaled_image: QPixmap | None = None
        self._scaled_key = None
        self._badge = ""
        self._clickable = True
        self._card_margins = (18.0, 10.0, 18.0, 20.0)
        self.setMouseTracking(True)
        self.setMinimumSize(160, 220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self) -> QSize:
        if COLORS.get("mist") and self._kind == "cover":
            return QSize(180, self.width() + 11)
        return super().sizeHint()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if COLORS.get("mist") and self._kind == "cover" and event.size().width() != event.oldSize().width():
            self.updateGeometry()

    def set_card_margins(
        self, left: float, top: float, right: float, bottom: float
    ) -> None:
        self._card_margins = (float(left), float(top), float(right), float(bottom))
        self.update()

    def _card_rect(self) -> QRectF:
        left, top, right, bottom = self._card_margins
        if self._kind == "cover" and COLORS.get("mist"):
            left, top, right, bottom = 5, 5, 5, 16
        card = QRectF(self.rect()).adjusted(left, top, -right, -bottom)
        if self._kind == "cover":
            available = card
            side = min(available.width(), available.height())
            card = QRectF(
                available.center().x() - side / 2.0,
                available.center().y() - side / 2.0,
                side,
                side,
            )
        return card

    def mouseMoveEvent(self, event) -> None:
        if self._clickable:
            over_card = self._card_rect().contains(event.position())
            self.setCursor(
                Qt.PointingHandCursor if over_card else Qt.ArrowCursor
            )
        super().mouseMoveEvent(event)

    def set_kind(self, kind: str, placeholder: str | None = None) -> None:
        self._kind = kind
        if placeholder is not None:
            self._placeholder = placeholder
        self.update()

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        self._scaled_image = None
        self._pixmap = pixmap
        self.update()

    def set_badge(self, badge: str) -> None:
        self._badge = badge
        self.update()

    def set_clickable(self, clickable: bool) -> None:
        self._clickable = clickable
        self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)

    def mouseReleaseEvent(self, event) -> None:
        if (
            event.button() == Qt.LeftButton
            and self._clickable
            and self._card_rect().contains(event.position())
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        if width < 80 or height < 100:
            return
        card = self._card_rect()

        if COLORS.get("mist"):
            self._paint_mist_card(painter, card)
            painter.end()
            return

        # 柔和阴影，用多层半透明圆角矩形模拟。
        for spread, alpha, offset in ((9.0, 4, 14.0), (5.0, 8, 11.0), (2.0, 14, 9.0)):
            shadow_rect = card.adjusted(-spread, -spread + offset, spread, spread + offset)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(2, 12, 24, alpha))
            painter.drawRoundedRect(shadow_rect, 27, 27)

        painter.setPen(QPen(QColor(10, 30, 50, 28), 1))
        painter.setBrush(QColor(COLORS["card"]))
        painter.drawRoundedRect(card, 24, 24)

        content = card.adjusted(18, 18, -18, -18)
        if self._kind == "cover":
            self._paint_cover(painter, content)
        elif self._kind == "original":
            self._paint_original(painter, content)
        else:
            self._paint_headphone(painter, content)

        if self._badge:
            self._paint_badge(painter, card)
        painter.end()

    def _paint_mist_card(self, painter: QPainter, card: QRectF) -> None:
        cover = self._kind == "cover"
        has_photo = self._pixmap is not None and not self._pixmap.isNull()
        painter.setPen(Qt.NoPen)
        if cover:
            for spread in range(8, 0, -1):
                painter.setBrush(QColor(21, 30, 55, 2 * (9 - spread)))
                shadow = card.adjusted(-spread / 2, 7 - spread, spread / 2, 7 + spread)
                painter.drawRoundedRect(shadow, 18 + spread, 18 + spread)

        # 保留白底照片与透明耳机素材的原始颜色，不执行抠图或染色。
        surface = QColor(255, 255, 255, 164) if is_light_theme() else QColor(14, 22, 38, 138)
        if has_photo and not cover:
            surface = QColor("white")
        painter.setBrush(surface)
        painter.setPen(QPen(QColor(255, 255, 255, 96 if is_light_theme() else 32), 1))
        painter.drawRoundedRect(card, 18, 18)

        if self._kind == "original":
            self._paint_original(painter, card)
        elif has_photo:
            self._paint_mist_photo(painter, card, cover)
        elif self._kind == "headphone":
            # A missing headphone photo should read as a name, not as a
            # generic headphone pictogram.  The title remains the main label
            # under the tile; the card itself becomes the large wordmark.
            self._paint_headphone_name(painter, card.adjusted(18, 18, -18, -18))
        else:
            self._draw_placeholder_icon(painter, card.translated(0, -9))
            if self._placeholder:
                painter.setFont(ui_font(9.5))
                painter.setPen(QColor(COLORS["text_muted"]))
                label = QRectF(card.left() + 8, card.center().y() + 26, card.width() - 16, 26)
                text = painter.fontMetrics().elidedText(self._placeholder, Qt.ElideRight, int(label.width()))
                painter.drawText(label, Qt.AlignCenter, text)
        if self._badge:
            self._paint_badge(painter, card)

    def _paint_mist_photo(self, painter: QPainter, card: QRectF, cover: bool) -> None:
        # 按屏幕物理像素缩放一次；跨屏和窗口尺寸变化时再重建。
        inset = 0 if cover else 8
        area = card.adjusted(inset, inset, -inset, -inset)
        ratio = self.devicePixelRatioF()
        size = QSize(round(area.width() * ratio), round(area.height() * ratio))
        key = (size, ratio)
        if self._scaled_image is None or self._scaled_key != key:
            self._scaled_image = self._pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self._scaled_image.setDevicePixelRatio(ratio)
            self._scaled_key = key
        target = QRectF(QPointF(), self._scaled_image.deviceIndependentSize())
        target.moveCenter(card.center())
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(card, 18, 18)
        painter.setClipPath(clip)
        painter.drawPixmap(target.topLeft(), self._scaled_image)
        painter.restore()

    def _paint_cover(self, painter: QPainter, content: QRectF) -> None:
        if self._pixmap is None:
            painter.setPen(QColor(COLORS["text_muted"]))
            painter.setFont(ui_font(10.0))
            self._draw_placeholder_icon(painter, content)
            if self._placeholder:
                painter.drawText(
                    QRectF(content.left(), content.center().y() + 48, content.width(), 22),
                    Qt.AlignHCenter | Qt.AlignTop,
                    self._placeholder,
                )
            return
        target = content.adjusted(8, 8, -8, -8)
        scaled = self._pixmap.scaled(
            target.size().toSize(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        x = target.x() + (target.width() - scaled.width()) / 2.0
        y = target.y() + (target.height() - scaled.height()) / 2.0
        clip = QPainterPath()
        clip.addRoundedRect(target, 14, 14)
        painter.save()
        painter.setClipPath(clip)
        painter.drawPixmap(int(x), int(y), scaled)
        painter.restore()

    def _paint_headphone(self, painter: QPainter, content: QRectF) -> None:
        if self._pixmap is None:
            self._paint_headphone_name(painter, content)
            return
        target = content.adjusted(10, 6, -10, -6)
        scaled = self._pixmap.scaled(
            target.size().toSize(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        x = target.x() + (target.width() - scaled.width()) / 2.0
        y = target.y() + (target.height() - scaled.height()) / 2.0
        painter.drawPixmap(int(x), int(y), scaled)

    def _paint_headphone_name(self, painter: QPainter, content: QRectF) -> None:
        if not self._placeholder:
            return
        color = COLORS["text"] if COLORS.get("mist") else COLORS["text_dark"]
        painter.setPen(QColor(color))
        painter.setFont(ui_font(15.0, bold=True))
        painter.drawText(
            content.adjusted(20, 24, -20, -24),
            Qt.AlignCenter | Qt.TextWordWrap,
            self._placeholder,
        )

    def _paint_original(self, painter: QPainter, content: QRectF) -> None:
        center = content.center()
        radius = min(content.width(), content.height()) * 0.16
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS["light_accent"]))
        painter.drawEllipse(center, radius, radius)
        painter.setPen(QPen(QColor(COLORS["border_light"]), 3))
        # 简单扬声器与声波图形。
        speaker = QPainterPath()
        speaker.moveTo(center.x() - 12, center.y() - 6)
        speaker.lineTo(center.x() - 3, center.y() - 6)
        speaker.lineTo(center.x() + 7, center.y() - 14)
        speaker.lineTo(center.x() + 7, center.y() + 14)
        speaker.lineTo(center.x() - 3, center.y() + 6)
        speaker.lineTo(center.x() - 12, center.y() + 6)
        speaker.closeSubpath()
        speaker_color = QColor(COLORS["wave" if COLORS.get("mist") else "border_light"])
        painter.setBrush(speaker_color)
        painter.setPen(Qt.NoPen)
        painter.drawPath(speaker)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(speaker_color, 2.5))
        painter.drawArc(
            int(center.x() + 8), int(center.y() - 12), 20, 24, -55 * 16, 110 * 16
        )
        painter.setPen(QColor(COLORS["text_muted"]))
        painter.setFont(ui_font(10.0))

    def _draw_placeholder_icon(self, painter: QPainter, content: QRectF) -> None:
        if self._kind == "cover":
            center = QPointF(content.center().x(), content.center().y() - 8)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS["light_accent"]))
            painter.drawEllipse(center, 20, 20)
            painter.setBrush(QColor(COLORS["paper_light"]))
            painter.drawEllipse(center, 6, 6)
            painter.setPen(QPen(QColor(COLORS["accent"]), 4))
            painter.drawLine(
                int(center.x() + 18), int(center.y() - 26), int(center.x() + 18), int(center.y() - 4)
            )
            painter.drawLine(
                int(center.x() + 18), int(center.y() - 26), int(center.x() + 34), int(center.y() - 31)
            )
        else:
            center = QPointF(content.center().x(), content.center().y() - 8)
            painter.setPen(QPen(QColor(COLORS["accent"]), 5))
            painter.setBrush(Qt.NoBrush)
            painter.drawArc(
                int(center.x() - 32), int(center.y() - 28), 64, 64, 0, 180 * 16
            )
            painter.drawLine(
                int(center.x() - 32), int(center.y()), int(center.x() - 32), int(center.y() + 6)
            )
            painter.drawLine(
                int(center.x() + 32), int(center.y()), int(center.x() + 32), int(center.y() + 6)
            )
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS["light_accent"]))
            painter.drawRoundedRect(
                QRectF(center.x() - 42, center.y() - 4, 20, 28), 8, 8
            )
            painter.drawRoundedRect(
                QRectF(center.x() + 22, center.y() - 4, 20, 28), 8, 8
            )

    def _paint_badge(self, painter: QPainter, card: QRectF) -> None:
        font = ui_font(9.0)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(self._badge) + 22
        rect = QRectF(card.right() - width - 14, card.top() + 14, width, 26)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS["accent"]))
        painter.drawRoundedRect(rect, 13, 13)
        painter.setPen(QColor(COLORS["accent_text"]))
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignCenter, self._badge)


class MediaTile(QWidget):
    image_clicked = Signal()
    link_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AlbumTile")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.card = ImageCard()
        self.card.clicked.connect(self.image_clicked.emit)
        layout.addWidget(self.card, 1)
        self.overline = _StageHeading()
        self.title = ElidedLabel("")
        self.title.setObjectName("CardTitle")
        self.title.setAlignment(Qt.AlignHCenter)
        self.subtitle = ElidedLabel("")
        self.subtitle.setObjectName("CardSub")
        self.subtitle.setAlignment(Qt.AlignHCenter)
        self.link = QPushButton("")
        self.link.setObjectName("StageLink")
        self.link.setCursor(Qt.PointingHandCursor)
        self.link.clicked.connect(self.link_clicked.emit)
        layout.addWidget(self.overline)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addWidget(self.link, 0, Qt.AlignHCenter)
        self.setMinimumWidth(180)
        self._mist_layout = False
        self._sync_layout()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and hasattr(self, "_mist_layout"):
            self._sync_layout()

    def _sync_layout(self) -> None:
        mist = bool(COLORS.get("mist"))
        if mist == self._mist_layout:
            return
        self._mist_layout = mist
        layout = self.layout()
        layout.removeWidget(self.overline)
        if mist:
            layout.insertWidget(0, self.overline)
            layout.insertStretch(1, 1)
            layout.addStretch(1)
            layout.setStretch(2, 0)
            layout.setSpacing(10)
            self.card.setMinimumHeight(180)
        else:
            layout.takeAt(layout.count() - 1)
            layout.takeAt(0)
            layout.insertWidget(1, self.overline)
            layout.setStretch(0, 1)
            layout.setSpacing(5)
            self.card.setMinimumHeight(220)

    def set_content(
        self,
        *,
        overline: str,
        title: str,
        subtitle: str = "",
        kind: str = "headphone",
        placeholder: str = "",
        image_path: str | None = None,
        badge: str = "",
        link_text: str = "",
        clickable: bool = True,
    ) -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.overline.setText(overline)
        self.card.set_kind(kind, placeholder or "等待内容")
        self.card.set_pixmap(load_pixmap(image_path))
        self.card.set_badge(badge)
        self.card.set_clickable(clickable)
        self.card.setVisible(True)
        self.link.setText(link_text)
        self.link.setVisible(bool(link_text))
        self.subtitle.setVisible(bool(subtitle))
        self.link.setMaximumWidth(160)


@dataclass
class ChartCurve:
    label: str
    curve: CurveData
    color: QColor


class CurveChart(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._curves: list[ChartCurve] = []
        self._title = ""
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_curves(self, curves: list[ChartCurve], title: str = "") -> None:
        self._curves = list(curves)
        self._title = title
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        painter.fillRect(self.rect(), QColor(COLORS["topbar"]))
        left, right, top, bottom = 52.0, 18.0, 40.0, 28.0
        plot = QRectF(left, top, max(10.0, width - left - right), max(10.0, height - top - bottom))

        painter.setFont(ui_font(9.0))
        self._draw_legend(painter, width)
        if not self._curves:
            painter.setPen(QColor(COLORS["accent"]))
            painter.drawText(plot, Qt.AlignCenter, "导入曲线后在这里查看频响")
            painter.end()
            return

        values: list[np.ndarray] = []
        f_min, f_max = 20.0, 20000.0
        for item in self._curves:
            curve = item.curve
            low = max(f_min, curve.f_min)
            high = min(f_max, curve.f_max)
            if high <= low:
                continue
            sample_freq = np.geomspace(low, high, 400)
            values.append(np.interp(np.log10(sample_freq), np.log10(curve.freq), curve.spl))
        if values:
            merged = np.concatenate(values)
            min_db = float(np.min(merged))
            max_db = float(np.max(merged))
        else:
            min_db, max_db = -12.0, 12.0
        pad = max(2.0, (max_db - min_db) * 0.16)
        low_db = math.floor((min_db - pad) / 5.0) * 5.0
        high_db = math.ceil((max_db + pad) / 5.0) * 5.0
        if high_db - low_db < 10.0:
            center = (high_db + low_db) / 2.0
            low_db = math.floor((center - 5.0) / 5.0) * 5.0
            high_db = low_db + 10.0

        # 网格
        painter.setPen(QPen(_grid_color(18), 1))
        frequency_ticks = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]
        for tick in frequency_ticks:
            x = plot.left() + (math.log10(tick) - math.log10(f_min)) / (
                math.log10(f_max) - math.log10(f_min)
            ) * plot.width()
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        step_db = 5.0 if high_db - low_db <= 35.0 else 10.0
        tick_db = math.ceil(low_db / step_db) * step_db
        while tick_db <= high_db + 0.001:
            y = plot.bottom() - (tick_db - low_db) / (high_db - low_db) * plot.height()
            painter.setPen(QPen(_grid_color(18 if tick_db != 0 else 32), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(COLORS["text_muted"]))
            painter.drawText(
                QRectF(0, y - 8, left - 8, 16), Qt.AlignRight | Qt.AlignVCenter, f"{tick_db:g}"
            )
            tick_db += step_db
        painter.setPen(QColor(COLORS["text_muted"]))
        painter.drawText(QRectF(plot.right() - 40, top - 22, 40, 16), Qt.AlignRight, "Hz")

        for tick in frequency_ticks:
            x = plot.left() + (math.log10(tick) - math.log10(f_min)) / (
                math.log10(f_max) - math.log10(f_min)
            ) * plot.width()
            label = format_frequency_label(tick)
            painter.setPen(QColor(COLORS["text_muted"]))
            width_label = QFontMetrics(painter.font()).horizontalAdvance(label)
            painter.drawText(
                QRectF(x - width_label / 2.0, plot.bottom() + 5, width_label, 16),
                Qt.AlignCenter,
                label,
            )

        for item in self._curves:
            curve = item.curve
            low = max(f_min, curve.f_min)
            high = min(f_max, curve.f_max)
            if high <= low:
                continue
            sample_freq = np.geomspace(low, high, 500)
            sample_db = np.interp(np.log10(sample_freq), np.log10(curve.freq), curve.spl)
            path = QPainterPath()
            for index, (frequency, level) in enumerate(zip(sample_freq, sample_db)):
                x = plot.left() + (math.log10(frequency) - math.log10(f_min)) / (
                    math.log10(f_max) - math.log10(f_min)
                ) * plot.width()
                y = plot.bottom() - (level - low_db) / (high_db - low_db) * plot.height()
                y = max(plot.top(), min(plot.bottom(), y))
                if index == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            painter.setPen(QPen(item.color, 2.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        painter.end()

    def _draw_legend(self, painter: QPainter, width: int) -> None:
        x = 18.0
        for item in self._curves:
            if x > width - 80:
                break
            painter.setPen(QPen(item.color, 2.5))
            painter.drawLine(QPointF(x, 18), QPointF(x + 18, 18))
            painter.setPen(QColor(COLORS.get("transport", COLORS["light_accent"])))
            painter.setFont(ui_font(9.0))
            text_width = QFontMetrics(painter.font()).horizontalAdvance(item.label)
            painter.drawText(QRectF(x + 24, 10, text_width + 6, 16), Qt.AlignLeft, item.label)
            x += 24 + text_width + 20


def format_frequency_label(frequency: float) -> str:
    if frequency >= 1000:
        value = frequency / 1000.0
        return f"{value:g}k"
    return f"{frequency:g}"


class WaveformTimeline(QWidget):
    seek_requested = Signal(int)
    segment_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(122)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self._duration_ms = 0
        self._waveform: WaveformData | None = None
        self._segments: list[SegmentDraft] = []
        self._playhead_ms = 0
        self._selected_index = -1
        self._target_names: dict[int | None, str] = {}
        self._dragging = False
        self._bar_key: tuple | None = None
        self._bar_layers: tuple[QPixmap, QPixmap] | None = None

    def set_waveform(self, duration_ms: int, waveform: WaveformData | None) -> None:
        self._duration_ms = max(0, int(duration_ms))
        self._waveform = waveform
        self._bar_key = self._bar_layers = None
        self.update()

    @property
    def playhead_ms(self) -> int:
        return self._playhead_ms

    def set_segments(self, segments: list[SegmentDraft], target_names: dict[int | None, str]) -> None:
        self._segments = [segment.copy() for segment in segments]
        self._target_names = dict(target_names)
        self.update()

    def set_playhead(self, position_ms: int) -> None:
        position = max(0, min(self._duration_ms, int(position_ms)))
        if position != self._playhead_ms:
            old_position = self._playhead_ms
            self._playhead_ms = position
            if COLORS.get("mist"):
                old = self._ms_to_x(old_position)
                new = self._ms_to_x(position)
                # Only the head and the strip between its old/new positions change.
                left, right = math.floor(min(old, new)), math.ceil(max(old, new))
                self.update(left - 6, 0, right - left + 12, self.height())
            else:
                self.update()

    def set_selected_index(self, index: int) -> None:
        if index != self._selected_index:
            self._selected_index = index
            self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(10, 4, max(1, self.width() - 20), max(1, self.height() - 8))

    def _usable_rect(self) -> QRectF:
        return QRectF(14, 6, max(1, self.width() - 28), max(1, self.height() - 12))

    def _ms_to_x(self, milliseconds: int) -> float:
        if self._duration_ms <= 0:
            return self._usable_rect().left()
        usable = self._usable_rect()
        ratio = max(0.0, min(1.0, milliseconds / self._duration_ms))
        return usable.left() + ratio * usable.width()

    def _x_to_ms(self, x: float) -> int:
        usable = self._usable_rect()
        ratio = (x - usable.left()) / max(1.0, usable.width())
        ratio = max(0.0, min(1.0, ratio))
        return int(round(ratio * self._duration_ms))

    def _mist_bars(self, area: QRectF) -> tuple[QPixmap, QPixmap]:
        """Cache both tints at native resolution, not the changing play position."""
        dpr = self.devicePixelRatioF()
        key = (self.size(), area, dpr, COLORS["accent"], COLORS["text_muted"])
        if self._bar_key == key and self._bar_layers is not None:
            return self._bar_layers

        data = self._waveform
        assert data is not None and data.bins > 0
        count = max(1, int(area.width() / 3))
        stride = area.width() / count
        edges = np.linspace(0, data.bins, count + 1, dtype=np.intp)
        path = QPainterPath()
        center = area.center().y()
        amplitude = area.height() * 0.48
        for i, start in enumerate(edges[:-1]):
            stop = max(start + 1, edges[i + 1])
            top = center - float(data.maximum[start:stop].max()) * amplitude
            bottom = center - float(data.minimum[start:stop].min()) * amplitude
            x = area.left() + (i + 0.5) * stride
            path.moveTo(x, top - 0.25)
            path.lineTo(x, bottom + 0.25)

        def layer(color: QColor) -> QPixmap:
            pixmap = QPixmap(math.ceil(self.width() * dpr), math.ceil(self.height() * dpr))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.transparent)
            brush = QPainter(pixmap)
            brush.setRenderHint(QPainter.Antialiasing)
            brush.setPen(QPen(color, 1.9, Qt.SolidLine, Qt.RoundCap))
            brush.drawPath(path)
            brush.end()
            return pixmap

        muted = QColor(COLORS["text_muted"])
        muted.setAlpha(148)
        self._bar_layers = layer(muted), layer(QColor(COLORS["accent"]))
        self._bar_key = key
        return self._bar_layers

    def _paint_mist(self, painter: QPainter) -> None:
        usable = self._usable_rect()
        painter.setFont(ui_font(9.5))
        metrics = QFontMetrics(painter.font())
        label_height = max(30, metrics.height() + 8)
        wave = usable.adjusted(0, 5, 0, -label_height - 10)
        head = self._ms_to_x(self._playhead_ms)
        accent = QColor(COLORS["accent"])
        if self._waveform is not None and self._waveform.bins > 0:
            future, past = self._mist_bars(wave)
            painter.drawPixmap(0, 0, future)
            painter.save()
            painter.setClipRect(QRectF(0, 0, head, self.height()))
            painter.drawPixmap(0, 0, past)
            painter.restore()
        else:
            painter.setPen(QColor(COLORS["text_muted"]))
            painter.drawText(wave, Qt.AlignCenter, "正在准备音频")

        light = is_light_theme()
        for index, segment in enumerate(self._segments):
            left = self._ms_to_x(segment.start_ms)
            right = self._ms_to_x(segment.end_ms)
            width = max(1.0, right - left - 2)
            rect = QRectF(left, usable.bottom() - label_height, width, label_height)
            selected = index == self._selected_index
            fill = segment_color(segment.target_id)
            fill.setAlpha((53 if light else 82) if selected else (31 if light else 48))
            painter.setBrush(fill)
            painter.setPen(QPen(accent, 1.3) if selected else Qt.NoPen)
            painter.drawRoundedRect(rect, 7, 7)
            if width < 24:
                continue
            label = self._target_names.get(segment.target_id)
            if label is None:
                label = "原声" if segment.target_id is None else f"目标 {segment.target_id}"
            if abs(segment.manual_gain_db) > 0.05:
                label = f"{segment.manual_gain_db:+.1f} dB  {label}"
            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(rect.adjusted(9, 0, -9, 0), Qt.AlignLeft | Qt.AlignVCenter,
                             metrics.elidedText(label, Qt.ElideRight, int(width - 18)))

        painter.setPen(QPen(accent, 1.8))
        # Draw the playhead across the complete timeline, including the
        # headphone-name band.  Stopping at the waveform edge made the line
        # look clipped whenever a name chip sat underneath it.
        painter.drawLine(QPointF(head, usable.top()), QPointF(head, usable.bottom() + 1))
        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(head, usable.top()), 3.6, 3.6)
        painter.drawEllipse(QPointF(head, usable.bottom() + 1), 2.7, 2.7)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        full = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if COLORS.get("mist"):
            if self._duration_ms > 0:
                self._paint_mist(painter)
            else:
                painter.setPen(QColor(COLORS["text_muted"]))
                painter.setFont(ui_font(10.0))
                painter.drawText(full, Qt.AlignCenter, "导入歌曲后在这里查看时间轴")
            painter.end()
            return
        painter.setPen(QPen(QColor(255, 255, 255, 12), 1))
        painter.setBrush(QColor(COLORS["ink"]))
        painter.drawRoundedRect(full, 14, 14)

        if self._duration_ms <= 0:
            painter.setPen(QColor(COLORS["accent"]))
            painter.setFont(ui_font(10.0))
            painter.drawText(full, Qt.AlignCenter, "导入歌曲后在这里查看时间轴")
            painter.end()
            return

        usable = self._usable_rect()
        label_height = 24.0
        wave_top = usable.top() + label_height
        wave_bottom = usable.bottom() - 6.0
        center_y = (wave_top + wave_bottom) / 2.0
        half_height = max(4.0, (wave_bottom - wave_top) / 2.0)

        # 段落背景与标签
        painter.setFont(ui_font(9.0))
        metrics = QFontMetrics(painter.font())
        for index, segment in enumerate(self._segments):
            start_x = self._ms_to_x(segment.start_ms)
            end_x = self._ms_to_x(segment.end_ms)
            segment_rect = QRectF(start_x, usable.top(), max(1.0, end_x - start_x), usable.height())
            color = segment_color(segment.target_id)
            fill = QColor(color)
            fill.setAlpha(80 if index == self._selected_index else 40)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(segment_rect.adjusted(1, 0, -1, 0), 8, 8)
            if index == self._selected_index:
                painter.setPen(QPen(QColor(COLORS.get("current_track", "#D2EAF2FA")), 1.4))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(segment_rect.adjusted(1, 0, -1, 0), 8, 8)

            label = self._target_names.get(segment.target_id)
            if label is None:
                label = "原声" if segment.target_id is None else f"目标 {segment.target_id}"
            if abs(float(getattr(segment, "manual_gain_db", 0.0))) > 0.05:
                label = f"{segment.manual_gain_db:+.1f} dB  {label}"
            label_color = QColor(COLORS["text"])
            label_color.setAlpha(225 if index == self._selected_index else 190)
            painter.setPen(label_color)
            if end_x - start_x > 18:
                painter.save()
                painter.setClipRect(QRectF(start_x + 8, usable.top(), end_x - start_x - 16, label_height))
                painter.drawText(
                    QRectF(start_x + 8, usable.top() + 4, end_x - start_x - 16, 16),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    metrics.elidedText(label, Qt.ElideRight, int(max(0, end_x - start_x - 16))),
                )
                painter.restore()

        # 波形
        if self._waveform is not None and self._waveform.bins > 0:
            painter.setRenderHint(QPainter.Antialiasing, False)
            center_line_color = QColor(255, 255, 255, 14)
            painter.setPen(QPen(center_line_color, 1))
            painter.drawLine(QPointF(usable.left(), center_y), QPointF(usable.right(), center_y))
            painter.setPen(QPen(QColor(COLORS["wave"]), 1))
            bins = self._waveform.bins
            minima = self._waveform.minimum
            maxima = self._waveform.maximum
            left_pixel = int(math.floor(usable.left()))
            right_pixel = int(math.ceil(usable.right()))
            width = max(1, right_pixel - left_pixel)
            for x in range(left_pixel, left_pixel + width):
                ratio0 = max(0.0, min(1.0, (x - usable.left()) / usable.width()))
                ratio1 = max(0.0, min(1.0, (x + 1 - usable.left()) / usable.width()))
                start_bin = min(bins - 1, int(ratio0 * bins))
                end_bin = min(bins, max(start_bin + 1, int(ratio1 * bins)))
                min_value = float(np.min(minima[start_bin:end_bin]))
                max_value = float(np.max(maxima[start_bin:end_bin]))
                y_top = center_y - max_value * half_height * 0.9
                y_bottom = center_y - min_value * half_height * 0.9
                painter.drawLine(QPointF(x + 0.5, y_bottom), QPointF(x + 0.5, y_top))
            painter.setRenderHint(QPainter.Antialiasing, True)
        else:
            painter.setPen(QColor(COLORS["accent"]))
            painter.setFont(ui_font(10.0))
            painter.drawText(
                QRectF(usable.left(), wave_top, usable.width(), wave_bottom - wave_top),
                Qt.AlignCenter,
                "正在准备音频",
            )

        # 播放头
        playhead_x = self._ms_to_x(self._playhead_ms)
        painter.setPen(QPen(QColor(COLORS.get("transport", "#DCEAF2FA")), 1.5))
        painter.drawLine(QPointF(playhead_x, usable.top() - 1), QPointF(playhead_x, usable.bottom() + 1))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.get("transport", "#EAF2FA")))
        painter.drawEllipse(QPointF(playhead_x, usable.top() + 1), 3.2, 3.2)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._duration_ms <= 0:
            return
        self._dragging = True
        position_ms = self._x_to_ms(event.position().x())
        self.seek_requested.emit(position_ms)
        for index, segment in enumerate(self._segments):
            if segment.start_ms <= position_ms < segment.end_ms:
                self.segment_clicked.emit(index)
                break
        else:
            if position_ms >= self._duration_ms and self._segments:
                self.segment_clicked.emit(len(self._segments) - 1)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging and self._duration_ms > 0:
            self.seek_requested.emit(self._x_to_ms(event.position().x()))

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False


class ResponseCurveCard(QWidget):
    """源耳机/目标耳机下方的频响曲线小卡片。"""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._curve: CurveData | None = None
        self._placeholder = "暂无频响曲线"
        self._flat = False
        self._color_role = "accent"
        self._color = None
        self.setMinimumHeight(112)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.PointingHandCursor)

    def set_curve(
        self,
        curve: CurveData | None,
        *,
        placeholder: str = "暂无频响曲线",
        flat: bool = False,
        color: str | None = None,
    ) -> None:
        self._curve = curve
        self._placeholder = placeholder
        self._flat = flat
        self._color_role = "wave" if color == COLORS["wave"] else "accent"
        self._color = color if color not in (COLORS["wave"], COLORS["accent"]) else None
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def _mist_header(self, painter: QPainter, rect: QRectF, color: QColor) -> QRectF:
        light = is_light_theme()
        painter.setPen(QPen(QColor(255, 255, 255, 94 if light else 28), 1))
        painter.setBrush(QColor(255, 255, 255, 132) if light else QColor(14, 22, 38, 132))
        painter.drawRoundedRect(rect, 16, 16)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(16, 19), 3.5, 3.5)
        painter.setFont(ui_font(9, bold=True))
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QRectF(26, 7, 84, 24), Qt.AlignLeft | Qt.AlignVCenter, "频响曲线")
        note_start = 32 + painter.fontMetrics().horizontalAdvance("频响曲线")
        painter.setFont(ui_font(7.5))
        painter.setPen(QColor(COLORS["text_muted"]))
        note = "原声 dB" if self._flat else ("1 kHz 归零 dB" if self._curve is not None else "")
        space = rect.width() - note_start - 10
        if painter.fontMetrics().horizontalAdvance(note) > space:
            note = "原声" if self._flat else "dB"
        painter.drawText(QRectF(note_start, 7, space, 24), Qt.AlignRight | Qt.AlignVCenter, note)
        return rect.adjusted(34, 40, -19, -25)

    def _mist_axes(self, painter: QPainter, plot: QRectF, low: float, high: float, x_for) -> None:
        painter.setFont(ui_font(7.5))
        metrics = painter.fontMetrics()
        muted = QColor(COLORS["text_muted"])
        ticks = [-18, 0, 18] if plot.height() < 4 * (metrics.height() + 2) else [-18, -9, 0, 9, 18]
        for db in ticks:
            y = plot.center().y() - db / 36.0 * plot.height()
            painter.setPen(QPen(_grid_color(36 if db == 0 else 16), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(muted)
            painter.drawText(QRectF(2, y - 10, 26, 20), Qt.AlignRight | Qt.AlignVCenter, str(db))

        # 端点、1 kHz 优先，窄列和非全频测量不强行挤入次要刻度。
        used = []
        for tick in (low, high, 1000, 100, 5000):
            if not low <= tick <= high:
                continue
            x = x_for(tick)
            label = f"{tick / 1000:.2g}k" if tick >= 1000 else str(round(tick))
            width = metrics.horizontalAdvance(label) + 5
            left = max(3, min(x - width / 2, self.width() - 3 - width))
            box = QRectF(left, plot.bottom() + 2, width, 20)
            if any(box.intersects(prev) for prev in used):
                continue
            used.append(box)
            painter.setPen(QPen(_grid_color(16), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(muted)
            painter.drawText(box, Qt.AlignCenter, label)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        mist = bool(COLORS.get("mist"))
        color = QColor(self._color or COLORS[self._color_role])
        if mist:
            plot = self._mist_header(painter, rect, color)
        else:
            painter.setPen(QPen(QColor(COLORS["border"]), 1))
            painter.setBrush(QColor(COLORS["panel"]))
            painter.drawRoundedRect(rect, 16, 16)
            painter.setFont(ui_font(8.0))
            painter.setPen(QColor(COLORS["text_muted"]))
            painter.drawText(QRectF(12, 6, 120, 16), Qt.AlignLeft | Qt.AlignVCenter, "频响曲线")
            plot = rect.adjusted(18, 25, -18, -18)
        if plot.width() < 30 or plot.height() < 20:
            painter.end()
            return

        if self._flat:
            normalized = None
        elif self._curve is None:
            painter.setPen(QColor(COLORS["text_muted"]))
            area = rect.adjusted(9, 31, -9, -9) if mist else plot
            painter.drawText(area, Qt.AlignCenter, self._placeholder)
            painter.end()
            return
        else:
            try:
                normalized = self._curve.normalized(1000.0, require_anchor=False)
            except Exception:
                normalized = None
            if normalized is None or normalized.freq.size < 2:
                painter.setPen(QColor(COLORS["text_muted"]))
                painter.drawText(plot, Qt.AlignCenter, self._placeholder)
                painter.end()
                return

        low = max(20.0, float(normalized.f_min) if normalized is not None else 20.0)
        high = min(20000.0, float(normalized.f_max) if normalized is not None else 20000.0)
        if high <= low:
            low, high = 20.0, 20000.0
        log_low = math.log10(low)
        log_high = math.log10(high)

        def x_for(frequency: float) -> float:
            return plot.left() + (math.log10(frequency) - log_low) / (log_high - log_low) * plot.width()

        if mist:
            self._mist_axes(painter, plot, low, high, x_for)
        else:
            self._classic_axes(painter, plot, low, high, x_for)

        if normalized is None:
            y = plot.center().y()
            painter.setPen(QPen(color, 2.0))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            if not mist:
                painter.setFont(ui_font(7.0))
                painter.setPen(QColor(COLORS["text_muted"]))
                painter.drawText(QRectF(rect.right() - 74, 6, 62, 16), Qt.AlignRight, "原声")
            painter.end()
            return

        samples = max(220, round(plot.width() * self.devicePixelRatioF())) if mist else 220
        frequencies = np.geomspace(low, high, samples)
        responses = np.interp(
            np.log10(frequencies),
            np.log10(normalized.freq),
            normalized.spl,
        )
        path = QPainterPath()
        for index, (frequency, response) in enumerate(zip(frequencies, responses)):
            x = x_for(float(frequency))
            y = plot.center().y() - max(-18.0, min(18.0, float(response))) / 36.0 * plot.height()
            if index == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        painter.setPen(QPen(color, 1.8 if mist else 2.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        if not mist:
            painter.setFont(ui_font(7.0))
            painter.setPen(QColor(COLORS["text_muted"]))
            painter.drawText(QRectF(rect.right() - 86, 6, 74, 16), Qt.AlignRight, "1 kHz 归零")
        painter.end()

    def _classic_axes(self, painter: QPainter, plot: QRectF, low: float, high: float, x_for) -> None:
        painter.setPen(QPen(_grid_color(18), 1))
        for tick in (20, 100, 1000, 10000, 20000):
            if low <= tick <= high:
                x = x_for(tick)
                painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        for db in (-18, 0, 18):
            y = plot.center().y() - db / 36.0 * plot.height()
            painter.setPen(QPen(_grid_color(30 if db == 0 else 16), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

        painter.setFont(ui_font(7.0))
        painter.setPen(QColor(COLORS["text_muted"]))
        high_label = f"{round(high / 1000.0):g}k" if high >= 1000.0 else f"{high:g}"
        for tick, label in ((low, format_frequency_label(low)), (1000, "1k"), (high, high_label)):
            if low <= tick <= high:
                painter.drawText(QRectF(x_for(tick) - 16, plot.bottom() + 1, 32, 14), Qt.AlignCenter, label)


class HeadphoneTile(QWidget):
    """上方图片/名称，下方频响曲线；用于源耳机和目标耳机。"""

    image_clicked = Signal()
    curve_clicked = Signal()
    link_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.overline = _StageHeading("accent")
        layout.addWidget(self.overline)
        self.image_card = ImageCard("headphone")
        self.image_card.set_card_margins(1.0, 1.0, 1.0, 1.0)
        self.image_card.setMinimumSize(160, 150)
        self.image_card.clicked.connect(self.image_clicked.emit)
        layout.addWidget(self.image_card, 4)
        self.curve_card = ResponseCurveCard()
        self.curve_card.clicked.connect(self.curve_clicked.emit)
        layout.addWidget(self.curve_card, 3)
        self.title = ElidedLabel("")
        self.title.setObjectName("CardTitle")
        self.title.setAlignment(Qt.AlignHCenter)
        self.subtitle = ElidedLabel("")
        self.subtitle.setObjectName("CardSub")
        self.subtitle.setAlignment(Qt.AlignHCenter)
        self.link = QPushButton("")
        self.link.setObjectName("StageLink")
        self.link.setCursor(Qt.PointingHandCursor)
        self.link.clicked.connect(self.link_clicked.emit)
        layout.addWidget(self.title)
        layout.addWidget(self.subtitle)
        layout.addWidget(self.link, 0, Qt.AlignHCenter)
        self.link.setVisible(False)
        self.setMinimumWidth(180)
        self._sync_layout()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and hasattr(self, "curve_card"):
            self._sync_layout()

    def _sync_layout(self) -> None:
        mist = bool(COLORS.get("mist"))
        self.layout().setSpacing(11 if mist else 5)
        self.layout().setStretch(1, 7 if mist else 4)
        self.layout().setStretch(2, 5 if mist else 3)

    def set_content(
        self,
        *,
        overline: str,
        title: str,
        subtitle: str = "",
        kind: str = "headphone",
        placeholder: str = "",
        image_path: str | None = None,
        badge: str = "",
        link_text: str = "",
        clickable: bool = True,
        curve: CurveData | None = None,
        curve_placeholder: str = "暂无频响曲线",
        flat_curve: bool = False,
        curve_color: str | None = None,
    ) -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.overline.setText(overline)
        self.image_card.set_kind(kind, placeholder or "等待内容")
        self.image_card.set_pixmap(load_pixmap(image_path))
        self.image_card.set_badge(badge)
        self.image_card.set_clickable(clickable)
        self.overline.role = "wave" if curve_color == COLORS["wave"] else "accent"
        self.overline.update()
        self.curve_card.set_curve(
            curve,
            placeholder=curve_placeholder,
            flat=flat_curve,
            color=curve_color,
        )
        self.link.setText(link_text)
        self.link.setVisible(bool(link_text))
        self.subtitle.setVisible(bool(subtitle))
        self.link.setMaximumWidth(160)


class TrackItemWidget(QWidget):
    def __init__(self, track: Track, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.track = track
        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 7, 9, 7)
        layout.setSpacing(9)
        self.indicator = QFrame()
        self.indicator.setFixedWidth(3)
        self.indicator.setStyleSheet(
            f"background: {COLORS['accent']}; border-radius: 1px;"
        )
        self.indicator.setVisible(False)
        layout.addWidget(self.indicator)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        self.title = ElidedLabel(track.title)
        self.title.setObjectName("TrackTitle")
        self.artist = ElidedLabel(track.artist or "未知艺人")
        self.artist.setObjectName("TrackArtist")
        text_layout.addWidget(self.title)
        text_layout.addWidget(self.artist)
        layout.addLayout(text_layout, 1)
        self.favorite = QLabel("★")
        self.favorite.setObjectName("TrackFavorite")
        self.favorite.setVisible(bool(track.favorite))
        layout.addWidget(self.favorite)
        self.duration = QLabel(format_timecode(track.duration_ms, compact=True))
        self.duration.setObjectName("TrackDuration")
        self.duration.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.duration)

    def set_current(self, current: bool) -> None:
        self.indicator.setVisible(current)
        self.title.setProperty("current", "true" if current else "false")
        self.title.style().unpolish(self.title)
        self.title.style().polish(self.title)
