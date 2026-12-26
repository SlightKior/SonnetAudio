"""设置中的歌词管理与荒原颜文字显示选项。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..lyrics import (
    KAOMOJI_DWELL_DEFAULT_MS,
    KAOMOJI_DWELL_MAX_MS,
    KAOMOJI_DWELL_MIN_MS,
    LyricsError,
    LyricsManager,
    normalize_lyrics_text,
    parse_lyrics,
    read_lrc_file,
)
from .app_dialogs import AppMessageBox
from .theme import style_combo_popup
from .widgets import TriangleDoubleSpinBox


class LyricsSettingsPanel(QWidget):
    """Compact lyric editor plus automatic LRC library matching."""

    lyrics_changed = Signal(int)

    def __init__(
        self,
        manager: LyricsManager | None,
        tracks: list | None = None,
        current_track_id: int | None = None,
        dwell_ms: int = KAOMOJI_DWELL_DEFAULT_MS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("LyricsSettingsPanel")
        self.setMaximumWidth(920)
        self._manager = manager
        self._tracks = sorted(
            list(tracks or []),
            key=lambda track: (
                (track.title or "").casefold(),
                (track.artist or "").casefold(),
                track.id,
            ),
        )
        self._track_by_id = {track.id: track for track in self._tracks}
        self._track: object | None = None
        self._loading = False
        self._dirty = False
        self._pending_origin: str | None = None
        self._pending_origin_name = ""
        self._loaded_raw = ""
        self._loaded_offset_ms = 0
        self._loaded_has_custom = False
        self._loaded_origin = ""
        self._loaded_origin_name = ""
        self._resolved = None
        self._build_ui(dwell_ms)
        self._populate_tracks(current_track_id)

    def _build_ui(self, dwell_ms: int) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 12, 0, 4)
        root.setSpacing(12)

        display_panel = QFrame()
        display_panel.setObjectName("Panel")
        display_layout = QVBoxLayout(display_panel)
        display_layout.setContentsMargins(18, 12, 18, 12)
        display_layout.setSpacing(7)
        display_row = QHBoxLayout()
        display_row.setSpacing(10)
        display_title = QLabel("歌词显示")
        display_title.setObjectName("SideTitle")
        display_row.addWidget(display_title)
        display_row.addStretch(1)
        dwell_label = QLabel("荒原颜文字停留")
        dwell_label.setObjectName("PluginFieldLabel")
        display_row.addWidget(dwell_label)
        self.dwell_spin = TriangleDoubleSpinBox()
        self.dwell_spin.setObjectName("LyricsDwellSpin")
        self.dwell_spin.setRange(
            KAOMOJI_DWELL_MIN_MS / 1000.0, KAOMOJI_DWELL_MAX_MS / 1000.0
        )
        self.dwell_spin.setDecimals(1)
        self.dwell_spin.setSingleStep(0.1)
        self.dwell_spin.setSuffix(" 秒")
        self.dwell_spin.setValue(
            max(
                KAOMOJI_DWELL_MIN_MS,
                min(KAOMOJI_DWELL_MAX_MS, int(dwell_ms)),
            )
            / 1000.0
        )
        self.dwell_spin.setMinimumWidth(128)
        self.dwell_spin.setToolTip("每个颜文字停留的时间，可输入或逐格调整")
        self.dwell_spin.setAccessibleName("荒原颜文字停留时间")
        display_row.addWidget(self.dwell_spin)
        display_layout.addLayout(display_row)
        dwell_note = QLabel(
            "没有歌词时显示“这里是一片歌词的荒原”，下面的颜文字按给定列表顺序缓慢滚动。"
        )
        dwell_note.setObjectName("DialogMuted")
        dwell_note.setWordWrap(True)
        display_layout.addWidget(dwell_note)
        root.addWidget(display_panel)

        manage_panel = QFrame()
        manage_panel.setObjectName("Panel")
        manage_layout = QVBoxLayout(manage_panel)
        manage_layout.setContentsMargins(18, 13, 18, 13)
        manage_layout.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title = QLabel("歌词管理")
        title.setObjectName("SideTitle")
        title_row.addWidget(title)
        title_row.addStretch(1)
        self.auto_match_button = QPushButton("导入 LRC 并自动匹配…")
        self.auto_match_button.setObjectName("GhostButton")
        self.auto_match_button.setToolTip(
            "可一次选择多个 LRC，按文件名、[ti:] 或其中的歌名与曲库匹配"
        )
        self.auto_match_button.clicked.connect(lambda: self.auto_match())
        title_row.addWidget(self.auto_match_button)
        manage_layout.addLayout(title_row)

        track_row = QHBoxLayout()
        track_row.setSpacing(8)
        track_label = QLabel("歌曲")
        track_label.setObjectName("PluginFieldLabel")
        track_row.addWidget(track_label)
        self.track_combo = QComboBox()
        self.track_combo.setObjectName("LyricsTrackCombo")
        self.track_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.track_combo.setMinimumContentsLength(20)
        self.track_combo.setMaxVisibleItems(16)
        style_combo_popup(self.track_combo)
        track_row.addWidget(self.track_combo, 1)
        self.source_badge = QLabel("无歌词")
        self.source_badge.setObjectName("PluginBadge")
        self.source_badge.setProperty("active", "false")
        self.source_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.source_badge.setMinimumWidth(82)
        track_row.addWidget(self.source_badge)
        manage_layout.addLayout(track_row)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("LyricsEditor")
        self.editor.setPlaceholderText(
            "在这里粘贴或编辑歌词。\n"
            "LRC 时间标签示例：[00:12.50]歌词正文\n"
            "也可以直接输入没有时间轴的分行歌词。"
        )
        self.editor.setMinimumHeight(168)
        self.editor.setTabChangesFocus(True)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.editor.setAccessibleName("歌词编辑区")
        self.editor.textChanged.connect(self._on_editor_changed)
        manage_layout.addWidget(self.editor, 1)

        options_row = QHBoxLayout()
        options_row.setSpacing(8)
        offset_label = QLabel("时间偏移")
        offset_label.setObjectName("PluginFieldLabel")
        options_row.addWidget(offset_label)
        self.offset_spin = TriangleDoubleSpinBox()
        self.offset_spin.setObjectName("LyricsOffsetSpin")
        self.offset_spin.setRange(-30.0, 30.0)
        self.offset_spin.setDecimals(1)
        self.offset_spin.setSingleStep(0.1)
        self.offset_spin.setSuffix(" 秒")
        self.offset_spin.setMinimumWidth(128)
        self.offset_spin.setToolTip("正值让歌词晚出现，负值让歌词早出现；只影响带时间轴的歌词")
        self.offset_spin.valueChanged.connect(self._on_offset_changed)
        options_row.addWidget(self.offset_spin)
        offset_hint = QLabel("正值让歌词晚出现")
        offset_hint.setObjectName("DialogMuted")
        options_row.addWidget(offset_hint)
        options_row.addStretch(1)
        self.dirty_label = QLabel("有未保存的修改")
        self.dirty_label.setObjectName("PluginDirty")
        self.dirty_label.setVisible(False)
        options_row.addWidget(self.dirty_label)
        manage_layout.addLayout(options_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("DialogMuted")
        self.status_label.setWordWrap(True)
        manage_layout.addWidget(self.status_label)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.import_button = QPushButton("导入到编辑区…")
        self.import_button.setObjectName("GhostButton")
        self.import_button.setToolTip("选择 LRC 或文本歌词，先载入编辑区再保存")
        self.import_button.clicked.connect(lambda: self.import_to_editor())
        button_row.addWidget(self.import_button)
        self.remove_button = QPushButton("移除自定义歌词")
        self.remove_button.setObjectName("GhostButton")
        self.remove_button.setToolTip("删除手动保存或导入的歌词，恢复同名 LRC 或内嵌歌词")
        self.remove_button.clicked.connect(self.remove_custom)
        button_row.addWidget(self.remove_button)
        button_row.addStretch(1)
        self.save_button = QPushButton("保存歌词")
        self.save_button.setObjectName("AccentButton")
        self.save_button.clicked.connect(self.save_current)
        button_row.addWidget(self.save_button)
        manage_layout.addLayout(button_row)
        root.addWidget(manage_panel, 1)

    def _populate_tracks(self, current_track_id: int | None) -> None:
        self._loading = True
        try:
            self.track_combo.clear()
            for track in self._tracks:
                caption = track.title or Path(track.path).stem
                if track.artist:
                    caption += " - " + track.artist
                self.track_combo.addItem(caption, track.id)
                self.track_combo.setItemData(
                    self.track_combo.count() - 1, caption, Qt.ItemDataRole.ToolTipRole
                )
            index = self.track_combo.findData(current_track_id)
            if index < 0 and self.track_combo.count():
                index = 0
            if index >= 0:
                self.track_combo.setCurrentIndex(index)
            self.track_combo.currentIndexChanged.connect(self._on_track_combo_changed)
        finally:
            self._loading = False
        track_id = self.track_combo.currentData()
        if self._manager is None or track_id is None:
            self._set_controls_enabled(False)
            self._set_status("先播放或选择一首歌曲，再编辑歌词。")
            self._refresh_dirty()
            return
        self._load_track(int(track_id))

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.track_combo.setEnabled(enabled)
        self.editor.setEnabled(enabled)
        self.import_button.setEnabled(enabled)
        self.offset_spin.setEnabled(enabled)
        self.remove_button.setEnabled(enabled and self._loaded_has_custom)
        self.save_button.setEnabled(enabled and self._dirty)
        self.auto_match_button.setEnabled(
            enabled or (self._manager is not None and bool(self._tracks))
        )

    def _set_badge(self, text: str, active: bool) -> None:
        self.source_badge.setText(text)
        self.source_badge.setProperty("active", "true" if active else "false")
        style = self.source_badge.style()
        if style is not None:
            style.unpolish(self.source_badge)
            style.polish(self.source_badge)
        self.source_badge.update()

    def _set_status(self, text: str, *, tooltip: str = "") -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(tooltip)

    def _load_track(self, track_id: int) -> None:
        track = self._track_by_id.get(int(track_id))
        self._track = track
        if track is None or self._manager is None:
            self._loading = True
            try:
                self.editor.clear()
                self.offset_spin.setValue(0.0)
            finally:
                self._loading = False
            self._resolved = None
            self._loaded_raw = ""
            self._loaded_offset_ms = 0
            self._loaded_has_custom = False
            self._loaded_origin = ""
            self._loaded_origin_name = ""
            self._pending_origin = None
            self._pending_origin_name = ""
            self._dirty = False
            self._set_badge("无歌词", False)
            self._set_status("没有可编辑的歌曲。")
            self._set_controls_enabled(False)
            return
        resolved = self._manager.resolve(track)
        self._resolved = resolved
        self._loading = True
        try:
            self.editor.setPlainText(resolved.raw)
            self.offset_spin.setValue(resolved.offset_ms / 1000.0)
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self.editor.setTextCursor(cursor)
        finally:
            self._loading = False
        self._loaded_raw = normalize_lyrics_text(resolved.raw)
        self._loaded_offset_ms = int(resolved.offset_ms)
        self._loaded_has_custom = resolved.has_custom
        self._loaded_origin = resolved.source if resolved.has_custom else ""
        self._loaded_origin_name = resolved.origin_name
        self._pending_origin = None
        self._pending_origin_name = ""
        self._dirty = False
        document = resolved.document
        if not resolved.has_content:
            self._set_badge("无歌词", False)
            self._set_status(
                "没有找到歌词。主界面会显示歌词荒原；可导入 LRC，或在上方直接输入后保存。"
            )
        else:
            self._set_badge(resolved.source_label, True)
            sync = "，按时间同步" if document.timed else "，无时间轴"
            suffix = f"，来源文件 {resolved.origin_name}" if resolved.origin_name else ""
            self._set_status(
                f"{resolved.source_label}，{document.line_count} 行{sync}{suffix}。"
            )
        self._set_controls_enabled(True)
        self.offset_spin.setEnabled(document.timed)
        self.remove_button.setEnabled(resolved.has_custom)
        self._refresh_dirty()

    def _refresh_dirty(self) -> None:
        if self._loading:
            return
        raw = normalize_lyrics_text(self.editor.toPlainText())
        offset_ms = int(round(self.offset_spin.value() * 1000.0))
        self._dirty = (
            raw != self._loaded_raw
            or offset_ms != self._loaded_offset_ms
            or self._pending_origin is not None
        )
        self.dirty_label.setVisible(self._dirty)
        if self._manager is not None and self._track is not None:
            self.save_button.setEnabled(self._dirty)
            self.remove_button.setEnabled(self._loaded_has_custom)
            self.offset_spin.setEnabled(parse_lyrics(raw).timed)

    def _on_editor_changed(self) -> None:
        if self._loading:
            return
        self._refresh_dirty()

    def _on_offset_changed(self, _value: float) -> None:
        if self._loading:
            return
        self._refresh_dirty()

    def _on_track_combo_changed(self, _index: int) -> None:
        if self._loading:
            return
        if not self._confirm_leave_dirty():
            self._loading = True
            try:
                previous = self._track.id if self._track is not None else -1
                index = self.track_combo.findData(previous)
                if index >= 0:
                    self.track_combo.setCurrentIndex(index)
            finally:
                self._loading = False
            return
        track_id = self.track_combo.currentData()
        if track_id is not None:
            self._load_track(int(track_id))

    def _confirm_leave_dirty(self) -> bool:
        if not self._dirty:
            return True
        answer = AppMessageBox.question(
            self,
            "歌词尚未保存",
            "当前歌词有未保存的修改。是否先保存再切换歌曲？\n"
            "选“是”保存，选“否”放弃修改，选“取消”继续编辑。",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            return self.save_current()
        return answer == QMessageBox.StandardButton.No

    def dwell_ms(self) -> int:
        return int(round(self.dwell_spin.value() * 1000.0))

    def save_current(self) -> bool:
        if self._manager is None or self._track is None:
            return False
        raw = normalize_lyrics_text(self.editor.toPlainText())
        document = parse_lyrics(raw)
        if not document.has_content:
            self._set_status("歌词为空，未保存。请输入歌词或导入 LRC。")
            return False
        offset_ms = int(round(self.offset_spin.value() * 1000.0))
        try:
            if (
                raw == self._loaded_raw
                and self._pending_origin is None
                and not self._loaded_has_custom
            ):
                self._manager.save_offset(self._track.id, offset_ms)
            else:
                origin = self._pending_origin or (
                    self._loaded_origin if self._loaded_has_custom else "manual"
                )
                origin_name = (
                    self._pending_origin_name
                    if self._pending_origin is not None
                    else (
                        self._loaded_origin_name if self._loaded_has_custom else ""
                    )
                )
                self._manager.save_text(
                    self._track.id,
                    raw,
                    origin=origin,
                    origin_name=origin_name,
                    offset_ms=offset_ms,
                )
        except (LyricsError, OSError, sqlite3.Error) as exc:
            self._set_status(f"无法保存歌词：{exc}")
            return False
        track_id = int(self._track.id)
        self._load_track(track_id)
        self._set_status("歌词已保存。 " + self.status_label.text())
        self.lyrics_changed.emit(track_id)
        return True

    def remove_custom(self) -> None:
        if self._manager is None or self._track is None or not self._loaded_has_custom:
            return
        answer = AppMessageBox.question(
            self,
            "移除自定义歌词",
            "将删除这首歌手动保存或导入的歌词。若有同名 LRC 或内嵌歌词，会恢复显示它们。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        track_id = int(self._track.id)
        self._manager.remove_custom(track_id)
        self._load_track(track_id)
        self._set_status("已移除自定义歌词。 " + self.status_label.text())
        self.lyrics_changed.emit(track_id)

    def import_to_editor(self, path: str | None = None) -> bool:
        if self._track is None:
            self._set_status("请先选择一首歌曲。")
            return False
        if not path:
            start = str(Path(self._track.path).parent)
            path, _selected = QFileDialog.getOpenFileName(
                self,
                "选择歌词文件",
                start,
                "LRC 歌词 (*.lrc);;文本歌词 (*.txt);;所有文件 (*)",
            )
        if not path:
            return False
        try:
            raw = read_lrc_file(path)
        except LyricsError as exc:
            self._set_status(str(exc))
            return False
        self._loading = True
        try:
            self.editor.setPlainText(raw)
        finally:
            self._loading = False
        self._pending_origin = "lrc"
        self._pending_origin_name = Path(path).name
        self._set_status(
            f"已载入 {Path(path).name} 到编辑区。点击“保存歌词”后生效，仍可修改内容。"
        )
        self._refresh_dirty()
        return True

    def auto_match(self, paths: list[str] | None = None):
        if self._manager is None or not self._tracks:
            self._set_status("曲库里没有可匹配的歌曲。")
            return None
        if self._dirty:
            self._set_status("请先保存或放弃当前歌词的修改，再运行自动匹配。")
            return None
        if paths is None:
            start = str(Path(self._tracks[0].path).parent) if self._tracks else ""
            paths, _selected = QFileDialog.getOpenFileNames(
                self,
                "选择要自动匹配的 LRC 歌词",
                start,
                "LRC 歌词 (*.lrc);;所有文件 (*)",
            )
        if not paths:
            return None
        report = self._manager.match_lrc_files(paths, self._tracks)
        reason_text = {
            "no_match": "没有找到同名歌曲",
            "ambiguous": "有多首同名歌曲，未自动选择",
            "duplicate": "同一歌曲已有另一个 LRC 被导入",
            "manual_exists": "已有手动编辑的歌词，未覆盖",
        }
        details = []
        for item in report.items:
            name = Path(item.path).name
            if item.imported:
                details.append(f"{name} → {item.track_title}")
            elif item.reason.startswith("invalid:"):
                details.append(f"{name}：{item.reason.split(':', 1)[1]}")
            else:
                details.append(f"{name}：{reason_text.get(item.reason, item.reason)}")
        self._set_status(report.summary + "。" + (details[0] if details else ""), tooltip="\n".join(details))
        current_id = int(self._track.id) if self._track is not None else None
        for item in report.imported:
            if item.track_id is not None:
                self.lyrics_changed.emit(int(item.track_id))
        if current_id is not None and any(
            item.imported and item.track_id == current_id for item in report.items
        ):
            self._load_track(current_id)
            self._set_status(report.summary + "。当前歌曲已更新。", tooltip="\n".join(details))
        return report

    def commit_pending(self) -> bool:
        if not self._dirty:
            return True
        return self.save_current()


__all__ = ["LyricsSettingsPanel"]
