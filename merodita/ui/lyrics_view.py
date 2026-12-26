"""主舞台的歌词显示：逐行滚动、静态歌词和无歌词荒原。"""

from __future__ import annotations

import bisect
import math
import time

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..lyrics import (
    KAOMOJI,
    KAOMOJI_CATEGORIES,
    KAOMOJI_DWELL_DEFAULT_MS,
    KAOMOJI_DWELL_MAX_MS,
    KAOMOJI_DWELL_MIN_MS,
    EMPTY_LYRICS_MESSAGE,
    LyricsDocument,
    ResolvedLyrics,
)
from .theme import COLORS
from .widgets import ui_font


def _ease_out_cubic(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return 1.0 - (1.0 - value) ** 3


def _ease_in_out(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - 2.0 * value)


class LyricsView(QWidget):
    """Theme-aware lyric stage. Clicking it returns to the album cover."""

    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LyricsView")
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("歌词，点击返回专辑封面")
        self._track_id: int | None = None
        self._signature: tuple | None = None
        self._title = ""
        self._artist = ""
        self._source_label = ""
        self._document = LyricsDocument()
        self._lines = ()
        self._times: list[int] = []
        self._timed = False
        self._position_ms = 0
        self._current_index = -1
        self._visual_index = -0.8
        self._visual_from = 0.0
        self._visual_to = 0.0
        self._visual_started = 0.0
        self._animating = False
        self._dwell_ms = KAOMOJI_DWELL_DEFAULT_MS
        self._kaomoji_index = 0
        self._kaomoji_phase_started = time.monotonic()
        self._kaomoji_transition_started: float | None = None
        self._kaomoji_from = 0
        self._kaomoji_to = 0
        self._plain_scroll = 0.0
        self._plain_max_scroll = 0.0
        self._cover_path = ""
        self._cover: QPixmap | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_animation_tick)

    def sizeHint(self) -> QSize:
        return QSize(680, 300)

    def minimumSizeHint(self) -> QSize:
        return QSize(320, 190)

    def set_kaomoji_dwell(self, dwell_ms: int) -> None:
        self._dwell_ms = max(
            KAOMOJI_DWELL_MIN_MS, min(KAOMOJI_DWELL_MAX_MS, int(dwell_ms))
        )
        self._sync_timer()
        self.update()

    def set_content(
        self,
        resolved: ResolvedLyrics | None,
        *,
        track_id: int | None,
        title: str = "",
        artist: str = "",
        cover_path: str | None = None,
        dwell_ms: int | None = None,
    ) -> None:
        resolved = resolved or ResolvedLyrics()
        if dwell_ms is not None:
            self._dwell_ms = max(
                KAOMOJI_DWELL_MIN_MS, min(KAOMOJI_DWELL_MAX_MS, int(dwell_ms))
            )
        self._title = title or ""
        self._artist = artist or ""
        self._source_label = resolved.source_label if resolved.has_content else ""
        self._track_id = track_id
        cover_path = cover_path or ""
        if cover_path != self._cover_path:
            self._cover_path = cover_path
            self._cover = QPixmap(cover_path) if cover_path else None
            if self._cover is not None and self._cover.isNull():
                self._cover = None
        signature = (track_id, resolved.raw, int(resolved.offset_ms))
        if signature != self._signature:
            self._signature = signature
            self._document = resolved.document
            self._lines = resolved.document.lines
            self._timed = resolved.document.timed and bool(self._lines)
            if self._timed:
                base_offset = int(resolved.document.offset_ms) + int(resolved.offset_ms)
                self._times = [
                    int(line.time_ms or 0) + base_offset for line in self._lines
                ]
            else:
                self._times = []
            self._current_index = -1
            self._animating = False
            self._visual_index = -0.8
            self._plain_scroll = 0.0
            if not self._lines:
                self._kaomoji_index = 0
                self._kaomoji_from = 0
                self._kaomoji_to = 0
                self._kaomoji_phase_started = time.monotonic()
                self._kaomoji_transition_started = None
            self._apply_position(animate=False)
        self._sync_timer()
        self.update()

    def set_position(self, position_ms: int) -> None:
        position = max(0, int(position_ms))
        if position == self._position_ms:
            return
        self._position_ms = position
        if self._timed:
            self._apply_position(animate=True)

    def _apply_position(self, *, animate: bool) -> None:
        if not self._timed or not self._times:
            return
        index = bisect.bisect_right(self._times, self._position_ms) - 1
        if index == self._current_index:
            return
        old = self._current_index
        self._current_index = index
        target = float(index) if index >= 0 else -0.8
        now = time.monotonic()
        if animate and old != -1 and self.isVisible():
            self._visual_from = self._visual_index
            self._visual_to = target
            self._visual_started = now
            self._animating = True
        else:
            self._visual_index = target
            self._animating = False
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        if not self.isVisible():
            self._timer.stop()
            return
        needs_tick = (self._timed and self._animating) or not self._lines
        interval = (
            16
            if (self._timed and self._animating)
            or (not self._lines and self._kaomoji_transition_started is not None)
            else 50
        )
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)
        if needs_tick and not self._timer.isActive():
            self._timer.start()
        elif not needs_tick and self._timer.isActive():
            self._timer.stop()

    def _on_animation_tick(self) -> None:
        now = time.monotonic()
        changed = False
        if self._timed and self._animating:
            progress = (now - self._visual_started) / 0.24
            eased = _ease_out_cubic(progress)
            self._visual_index = self._visual_from + (
                self._visual_to - self._visual_from
            ) * eased
            changed = True
            if progress >= 1.0:
                self._visual_index = self._visual_to
                self._animating = False
        elif not self._lines:
            if self._kaomoji_transition_started is not None:
                changed = True
                if now - self._kaomoji_transition_started >= 0.42:
                    self._kaomoji_index = self._kaomoji_to
                    self._kaomoji_phase_started = now
                    self._kaomoji_transition_started = None
            elif now - self._kaomoji_phase_started >= self._dwell_ms / 1000.0:
                self._kaomoji_from = self._kaomoji_index
                self._kaomoji_to = (self._kaomoji_index + 1) % len(KAOMOJI)
                self._kaomoji_transition_started = now
                changed = True
        if changed:
            self.update()
        self._sync_timer()

    def _advance_kaomoji(self, step: int) -> None:
        if self._lines:
            return
        self._kaomoji_index = (self._kaomoji_index + step) % len(KAOMOJI)
        self._kaomoji_from = self._kaomoji_index
        self._kaomoji_to = self._kaomoji_index
        self._kaomoji_transition_started = None
        self._kaomoji_phase_started = time.monotonic()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._timer.stop()
        super().hideEvent(event)

    def stop_animation(self) -> None:
        self._timer.stop()

    def _background_path(self, rect: QRectF) -> QPainterPath:
        path = QPainterPath()
        path.addRoundedRect(rect, 22.0, 22.0)
        return path

    def _paint_background(self, painter: QPainter) -> None:
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = self._background_path(rect)
        painter.save()
        painter.setClipPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        panel = QColor(COLORS["panel"])
        panel.setAlpha(215)
        painter.fillPath(path, panel)
        if self._cover is not None:
            target = rect.toRect()
            scaled = self._cover.scaled(
                target.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.setOpacity(0.13)
            painter.drawPixmap(
                round(rect.center().x() - scaled.width() / 2.0),
                round(rect.center().y() - scaled.height() / 2.0),
                scaled,
            )
            painter.setOpacity(1.0)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        start = QColor(COLORS["panel"])
        start.setAlpha(225)
        middle = QColor(COLORS["sidebar"])
        middle.setAlpha(160)
        end = QColor(COLORS["sidebar_alt"])
        end.setAlpha(115)
        gradient.setColorAt(0.0, start)
        gradient.setColorAt(0.55, middle)
        gradient.setColorAt(1.0, end)
        painter.fillPath(path, QBrush(gradient))
        glow = QRadialGradient(
            QPointF(rect.right() - rect.width() * 0.14, rect.top() + rect.height() * 0.1),
            max(160.0, rect.width() * 0.5),
        )
        accent = QColor(COLORS["accent"])
        accent.setAlpha(48)
        clear = QColor(accent)
        clear.setAlpha(0)
        glow.setColorAt(0.0, accent)
        glow.setColorAt(1.0, clear)
        painter.fillPath(path, QBrush(glow))
        painter.restore()
        border = QColor(COLORS["border"])
        border.setAlpha(190)
        painter.setPen(QPen(border, 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _paint_header(self, painter: QPainter, rect: QRectF) -> None:
        badge_text = self._source_label or "歌词"
        badge_font = ui_font(8.6, bold=True)
        badge_metrics = QFontMetrics(badge_font)
        badge_width = badge_metrics.horizontalAdvance(badge_text) + 24.0
        badge_rect = QRectF(rect.left() + 24.0, rect.top() + 17.0, badge_width, 26.0)
        accent = QColor(COLORS["accent"])
        accent.setAlpha(48)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(badge_rect, 13.0, 13.0)
        painter.setFont(badge_font)
        painter.setPen(QColor(COLORS["accent"]))
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

        hint = "点击返回封面"
        hint_font = ui_font(8.4)
        hint_width = QFontMetrics(hint_font).horizontalAdvance(hint)
        hint_rect = QRectF(
            rect.right() - 24.0 - hint_width - 8.0,
            rect.top() + 17.0,
            hint_width + 8.0,
            26.0,
        )
        muted = QColor(COLORS["text_muted"])
        muted.setAlpha(205)
        painter.setFont(hint_font)
        painter.setPen(muted)
        painter.drawText(hint_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, hint)

        if self._title:
            info = self._title + (f"  {self._artist}" if self._artist else "")
            info_left = badge_rect.right() + 13.0
            info_right = hint_rect.left() - 16.0
            if info_right - info_left > 50.0:
                info_font = ui_font(9.1)
                metrics = QFontMetrics(info_font)
                info = metrics.elidedText(info, Qt.TextElideMode.ElideRight, int(info_right - info_left))
                painter.setFont(info_font)
                info_color = QColor(COLORS["text"])
                info_color.setAlpha(205)
                painter.setPen(info_color)
                painter.drawText(
                    QRectF(info_left, rect.top() + 17.0, info_right - info_left, 26.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    info,
                )

    def _kaomoji_font(self, point_size: float) -> QFont:
        font = ui_font(point_size)
        families = [font.family()]
        for candidate in (
            "Segoe UI Symbol",
            "Microsoft Himalaya",
            "Yu Gothic UI",
            "Malgun Gothic",
            "Segoe UI Emoji",
        ):
            if candidate not in families:
                families.append(candidate)
        font.setFamilies(families)
        return font

    def _paint_empty(self, painter: QPainter, rect: QRectF) -> None:
        center = rect.center()
        compact = rect.height() < 235.0
        phrase = EMPTY_LYRICS_MESSAGE
        phrase_font = ui_font(16.0 if compact else 19.0, bold=True)
        painter.setFont(phrase_font)
        phrase_color = QColor(COLORS["text_strong"])
        painter.setPen(phrase_color)
        phrase_y = center.y() - (38.0 if compact else 54.0)
        painter.drawText(
            QRectF(rect.left() + 30.0, phrase_y - 23.0, rect.width() - 60.0, 46.0),
            Qt.AlignmentFlag.AlignCenter,
            phrase,
        )
        category = KAOMOJI_CATEGORIES[self._kaomoji_index]
        category_font = ui_font(8.9)
        category_color = QColor(COLORS["text_muted"])
        category_color.setAlpha(200)
        painter.setFont(category_font)
        painter.setPen(category_color)
        category_y = center.y() + (0.0 if compact else 8.0)
        painter.drawText(
            QRectF(rect.left() + 30.0, category_y - 14.0, rect.width() - 60.0, 28.0),
            Qt.AlignmentFlag.AlignCenter,
            category,
        )
        emoji_font = self._kaomoji_font(21.0 if compact else 28.0)
        emoji_y = center.y() + (39.0 if compact else 54.0)
        emoji_area = QRectF(
            rect.left() + 24.0, emoji_y - 30.0, rect.width() - 48.0, 60.0
        )
        painter.save()
        painter.setClipRect(emoji_area)
        if self._kaomoji_transition_started is None:
            entries = ((self._kaomoji_index, emoji_y, 1.0),)
        else:
            progress = _ease_in_out(
                (time.monotonic() - self._kaomoji_transition_started) / 0.42
            )
            rise = 38.0
            entries = (
                (self._kaomoji_from, emoji_y - progress * rise, 1.0 - progress),
                (self._kaomoji_to, emoji_y + (1.0 - progress) * rise, progress),
            )
        painter.setFont(emoji_font)
        metrics = QFontMetrics(emoji_font)
        for index, y, opacity in entries:
            if opacity <= 0.0:
                continue
            color = QColor(COLORS["text_strong"])
            color.setAlpha(max(0, min(255, round(255 * opacity))))
            painter.setPen(color)
            text = KAOMOJI[index]
            width = metrics.horizontalAdvance(text)
            painter.drawText(
                QPointF(center.x() - width / 2.0, y + metrics.capHeight() / 2.0),
                text,
            )
        painter.restore()

    def _line_font(self, point_size: float, bold: bool) -> QFont:
        return ui_font(point_size, bold=bold)

    def _measure_parts(
        self, text: str, width: float, weight: float, compact: bool
    ) -> list[tuple[str, QFont, QFontMetrics, int, bool]]:
        large = 16.5 if compact else 19.5
        small = 9.6 if compact else 10.5
        active_size = small + (large - small) * (weight**1.25)
        result: list[tuple[str, QFont, QFontMetrics, int, bool]] = []
        for index, part in enumerate(text.split("\n")):
            primary = index == 0
            if primary:
                font = self._line_font(active_size, weight > 0.32)
            else:
                font = self._line_font(max(8.8, active_size * 0.64), False)
            metrics = QFontMetrics(font)
            height = metrics.boundingRect(
                QRect(0, 0, max(1, int(width)), 4000),
                int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignHCenter),
                part,
            ).height()
            result.append((part, font, metrics, max(height, metrics.height()), primary))
        return result

    def _line_height(
        self, text: str, width: float, weight: float, compact: bool
    ) -> float:
        parts = self._measure_parts(text, width, weight, compact)
        gap = 4.0 if compact else 5.0
        return sum(part[3] for part in parts) + gap * max(0, len(parts) - 1)

    def _draw_lyric_line(
        self,
        painter: QPainter,
        text: str,
        center_x: float,
        center_y: float,
        width: float,
        weight: float,
        compact: bool,
    ) -> float:
        parts = self._measure_parts(text, width, weight, compact)
        gap = 4.0 if compact else 5.0
        total = sum(part[3] for part in parts) + gap * max(0, len(parts) - 1)
        y = center_y - total / 2.0
        alpha = int(24 + 231 * (max(0.0, weight) ** 2.2))
        for part, font, _metrics, height, primary in parts:
            painter.setFont(font)
            if primary:
                color = QColor(
                    COLORS["text_strong"] if weight > 0.6 else COLORS["text"]
                )
                color.setAlpha(max(0, min(255, alpha)))
            else:
                color = QColor(COLORS["text_muted"])
                color.setAlpha(max(0, min(255, int(alpha * 0.78))))
            painter.setPen(color)
            painter.drawText(
                QRectF(center_x - width / 2.0, y, width, height + 1.0),
                Qt.AlignmentFlag.AlignHCenter
                | Qt.AlignmentFlag.AlignTop
                | Qt.TextFlag.TextWordWrap,
                part,
            )
            y += height + gap
        return total

    def _paint_timed(self, painter: QPainter, rect: QRectF) -> None:
        compact = rect.height() < 245.0
        width = min(rect.width() - 112.0, 980.0)
        if width < 120.0:
            width = max(80.0, rect.width() - 40.0)
        center_x = rect.center().x()
        active_index = max(0, min(len(self._lines) - 1, self._current_index))
        active_weight = 1.0 if self._current_index >= 0 else 0.72
        active_height = self._line_height(
            self._lines[active_index].text, width, active_weight, compact
        )
        step = max(60.0 if compact else 70.0, active_height + (25.0 if compact else 32.0))
        visual = self._visual_index
        painter.save()
        painter.setClipRect(rect.adjusted(0.0, -5.0, 0.0, 5.0))
        first = max(0, int(math.floor(visual)) - 2)
        last = min(len(self._lines), int(math.ceil(visual)) + 3)
        for index in range(first, last):
            distance = abs(index - visual)
            if distance >= 2.35:
                continue
            raw_weight = 1.0 - distance / 2.35
            weight = raw_weight * raw_weight * (3.0 - 2.0 * raw_weight)
            center_y = rect.center().y() + (index - visual) * step
            self._draw_lyric_line(
                painter,
                self._lines[index].text,
                center_x,
                center_y,
                width,
                weight,
                compact,
            )
        painter.restore()

    def _plain_font(self) -> QFont:
        return ui_font(11.6)

    def _plain_layout(self, width: float) -> tuple[list[tuple[str, float, float]], float]:
        font = self._plain_font()
        metrics = QFontMetrics(font)
        gap = max(8.0, metrics.height() * 0.38)
        entries: list[tuple[str, float, float]] = []
        y = 0.0
        for line in self._lines:
            height = metrics.boundingRect(
                QRect(0, 0, max(1, int(width)), 4000),
                int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignHCenter),
                line.text,
            ).height()
            height = max(height, metrics.height())
            entries.append((line.text, y, height))
            y += height + gap
        return entries, max(0.0, y - gap)

    def _paint_plain(self, painter: QPainter, rect: QRectF) -> None:
        width = min(rect.width() - 120.0, 900.0)
        if width < 120.0:
            width = max(80.0, rect.width() - 48.0)
        entries, total = self._plain_layout(width)
        viewport = rect.adjusted(0.0, 8.0, 0.0, -10.0)
        self._plain_max_scroll = max(0.0, total - viewport.height() + 8.0)
        self._plain_scroll = max(0.0, min(self._plain_max_scroll, self._plain_scroll))
        font = self._plain_font()
        painter.setFont(font)
        color = QColor(COLORS["text"])
        color.setAlpha(225)
        painter.setPen(color)
        painter.save()
        painter.setClipRect(viewport)
        left = rect.center().x() - width / 2.0
        for text, y, height in entries:
            draw_y = viewport.top() + y - self._plain_scroll
            if draw_y + height < viewport.top() - 8.0 or draw_y > viewport.bottom() + 8.0:
                continue
            painter.drawText(
                QRectF(left, draw_y, width, height + 1.0),
                Qt.AlignmentFlag.AlignHCenter
                | Qt.AlignmentFlag.AlignTop
                | Qt.TextFlag.TextWordWrap,
                text,
            )
        painter.restore()
        if self._plain_max_scroll > 0.0:
            track_x = rect.right() - 19.0
            track = QRectF(track_x, viewport.top() + 4.0, 4.0, viewport.height() - 8.0)
            painter.setPen(Qt.PenStyle.NoPen)
            track_color = QColor(COLORS["text_muted"])
            track_color.setAlpha(45)
            painter.setBrush(track_color)
            painter.drawRoundedRect(track, 2.0, 2.0)
            fraction = viewport.height() / max(1.0, viewport.height() + self._plain_max_scroll)
            handle_height = max(28.0, track.height() * fraction)
            travel = max(0.0, track.height() - handle_height)
            ratio = self._plain_scroll / self._plain_max_scroll if self._plain_max_scroll else 0.0
            handle = QRectF(track_x, track.top() + travel * ratio, 4.0, handle_height)
            handle_color = QColor(COLORS["accent"])
            handle_color.setAlpha(190)
            painter.setBrush(handle_color)
            painter.drawRoundedRect(handle, 2.0, 2.0)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._paint_background(painter)
        outer = QRectF(self.rect()).adjusted(0.0, 0.0, 0.0, 0.0)
        self._paint_header(painter, outer)
        content = QRectF(
            outer.left() + 16.0,
            outer.top() + 50.0,
            outer.width() - 32.0,
            max(40.0, outer.height() - 60.0),
        )
        if not self._lines:
            self._paint_empty(painter, content)
        elif self._timed:
            self._paint_timed(painter, content)
        else:
            self._paint_plain(painter, content)
        painter.end()

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API
        delta = event.angleDelta().y()
        if not self._lines:
            if delta:
                self._advance_kaomoji(-1 if delta > 0 else 1)
                event.accept()
                return
        elif not self._timed:
            if delta:
                self._plain_scroll = max(
                    0.0,
                    min(
                        self._plain_max_scroll,
                        self._plain_scroll - (delta / 120.0) * 52.0,
                    ),
                )
                self.update()
                event.accept()
                return
        event.ignore()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            if (
                self._lines
                and not self._timed
                and self._plain_max_scroll > 0.0
                and event.position().x() >= self.width() - 24.0
            ):
                return
            self.back_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
            Qt.Key.Key_Escape,
        ):
            self.back_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["LyricsView"]
