"""设置对话框。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QComboBox,
    QDialogButtonBox,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..paths import AppPaths, package_asset
from .app_dialogs import FramelessDialog, WindowBar
from .shortcuts import ShortcutEditor
from .lyrics_settings import LyricsSettingsPanel
from .theme import (
    MAX_FONT_SIZE,
    MIN_FONT_SIZE,
    THEME_OPTIONS,
    STYLE_OPTIONS,
    load_ui_style,
    _theme_palette,
    style_combo_popup,
)
from .widgets import TriangleDoubleSpinBox, TriangleSpinBox


class SettingsDialog(FramelessDialog):
    def __init__(
        self,
        paths: AppPaths,
        font_family: str,
        font_size: int,
        wheel_enabled: bool = False,
        theme: str = "blue",
        shortcuts: dict[str, list[str]] | None = None,
        close_action: str = "exit",
        balance: float = 0.0,
        left_trim_db: float = 0.0,
        right_trim_db: float = 0.0,
        default_cover_path: str | None = None,
        prefetch_previous: int = 1,
        prefetch_next: int = 1,
        kaomoji_dwell_ms: int = 3000,
        lyrics_manager=None,
        tracks: list | None = None,
        current_track_id: int | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.paths = paths
        self._default_cover_source: str | None = None
        self.setWindowTitle("设置")
        self.setMinimumSize(760, 700)
        self.resize(800, 780)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)
        self.window_bar = WindowBar(self, "设置")
        self.attach_window_bar(self.window_bar)
        root.addWidget(self.window_bar)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("SettingsTabs")
        root.addWidget(self.tabs, 1)

        general = QWidget()
        general_layout = QVBoxLayout(general)
        general_layout.setContentsMargins(0, 12, 0, 4)
        general_layout.setSpacing(14)

        font_panel = QFrame()
        font_panel.setObjectName("Panel")
        font_layout = QFormLayout(font_panel)
        font_layout.setContentsMargins(18, 16, 18, 16)
        font_layout.setHorizontalSpacing(18)
        font_layout.setVerticalSpacing(12)

        self.style_combo = QComboBox()
        for key, label in STYLE_OPTIONS:
            self.style_combo.addItem(label, key)
        self.style_combo.setCurrentIndex(self.style_combo.findData(load_ui_style(paths.settings_path)))
        self.style_combo.setToolTip("现代：大封面、半透明面板与分段波形。经典：传统卡片与波形。切换不改变配色。")
        style_combo_popup(self.style_combo)
        font_layout.addRow("界面风格", self.style_combo)
        self.theme_combo = QComboBox()
        for key, label in THEME_OPTIONS:
            colors = _theme_palette(key)
            swatch = QPixmap(40, 32)
            swatch.fill(Qt.transparent)
            painter = QPainter(swatch)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["sidebar_alt"]))
            painter.drawRoundedRect(0, 0, 40, 32, 9, 9)
            painter.setBrush(QColor(colors["accent"]))
            painter.drawEllipse(12, 8, 16, 16)
            painter.end()
            self.theme_combo.addItem(QIcon(swatch), label, key)
        theme_index = self.theme_combo.findData(theme)
        if theme_index >= 0:
            self.theme_combo.setCurrentIndex(theme_index)
        style_combo_popup(self.theme_combo)
        font_layout.addRow("界面配色", self.theme_combo)

        self.font_combo = QFontComboBox()
        self.font_combo.setCurrentFont(QFont(font_family))
        style_combo_popup(self.font_combo)
        font_layout.addRow("界面字体", self.font_combo)

        self.font_size = TriangleSpinBox()
        self.font_size.setRange(MIN_FONT_SIZE, MAX_FONT_SIZE)
        self.font_size.setValue(font_size)
        self.font_size.setSuffix(" px")
        font_layout.addRow("界面字号", self.font_size)
        general_layout.addWidget(font_panel)

        wheel_panel = QFrame()
        wheel_panel.setObjectName("Panel")
        wheel_layout = QVBoxLayout(wheel_panel)
        wheel_layout.setContentsMargins(18, 14, 18, 14)
        wheel_layout.setSpacing(6)
        self.wheel_checkbox = QCheckBox("允许鼠标滚轮修改下拉框、数值框和滑块")
        self.wheel_checkbox.setChecked(bool(wheel_enabled))
        wheel_layout.addWidget(self.wheel_checkbox)
        wheel_note = QLabel("默认关闭。关闭后，滚轮不会误改右侧边栏的音量、段落淡化、输出设备等选项。")
        wheel_note.setObjectName("DialogMuted")
        wheel_note.setWordWrap(True)
        wheel_layout.addWidget(wheel_note)
        general_layout.addWidget(wheel_panel)

        close_panel = QFrame()
        close_panel.setObjectName("Panel")
        close_layout = QVBoxLayout(close_panel)
        close_layout.setContentsMargins(18, 14, 18, 14)
        close_layout.setSpacing(8)
        close_title = QLabel("关闭窗口时")
        close_title.setObjectName("SideTitle")
        close_layout.addWidget(close_title)
        self.close_action_combo = QComboBox()
        self.close_action_combo.addItem("直接退出程序", "exit")
        self.close_action_combo.addItem("隐藏到托盘，继续播放", "tray")
        close_index = self.close_action_combo.findData(close_action)
        if close_index >= 0:
            self.close_action_combo.setCurrentIndex(close_index)
        style_combo_popup(self.close_action_combo)
        close_layout.addWidget(self.close_action_combo)
        close_note = QLabel(
            "选择隐藏到托盘后，关闭窗口不会停止音乐。单击或双击托盘图标可以重新打开，"
            "右键托盘图标可以播放、切歌或真正退出。"
        )
        close_note.setObjectName("DialogMuted")
        close_note.setWordWrap(True)
        close_layout.addWidget(close_note)
        general_layout.addWidget(close_panel)

        data_panel = QFrame()
        data_panel.setObjectName("Panel")
        data_layout = QVBoxLayout(data_panel)
        data_layout.setContentsMargins(18, 16, 18, 16)
        data_layout.setSpacing(8)

        data_title = QLabel("数据目录")
        data_title.setObjectName("SideTitle")
        data_layout.addWidget(data_title)
        self.data_label = QLabel(str(paths.root))
        self.data_label.setObjectName("PanelPath")
        self.data_label.setWordWrap(True)
        self.data_label.setTextInteractionFlags(
            self.data_label.textInteractionFlags() | Qt.TextSelectableByMouse
        )
        data_layout.addWidget(self.data_label)

        info = QLabel(
            "设置、曲线、耳机照片、封面、歌曲记录和歌单都保存在这里。"
            "更新程序不会删除这个目录。每天首次启动时会在 backups 中保留数据库备份。"
        )
        info.setObjectName("DialogMuted")
        info.setWordWrap(True)
        data_layout.addWidget(info)

        row = QHBoxLayout()
        open_button = QPushButton("打开数据目录")
        open_button.setObjectName("GhostButton")
        open_button.clicked.connect(self._open_data_dir)
        row.addWidget(open_button)
        license_button = QPushButton("第三方许可")
        license_button.setObjectName("GhostButton")
        license_button.clicked.connect(self._open_license_file)
        row.addWidget(license_button)
        row.addStretch(1)
        data_layout.addLayout(row)
        general_layout.addWidget(data_panel)
        general_layout.addStretch(1)
        self.tabs.addTab(general, "常规")

        self.channel_page = QWidget()
        channel_layout = QVBoxLayout(self.channel_page)
        channel_layout.setContentsMargins(0, 12, 0, 4)
        channel_layout.setSpacing(14)
        channel_panel = QFrame()
        channel_panel.setObjectName("Panel")
        channel_form = QFormLayout(channel_panel)
        channel_form.setContentsMargins(18, 16, 18, 16)
        channel_form.setHorizontalSpacing(18)
        channel_form.setVerticalSpacing(14)
        channel_title = QLabel("声道平衡与左右耳微调")
        channel_title.setObjectName("SideTitle")
        channel_form.addRow(channel_title)

        self.balance_spin = TriangleDoubleSpinBox()
        self.balance_spin.setRange(-100.0, 100.0)
        self.balance_spin.setDecimals(0)
        self.balance_spin.setSingleStep(5.0)
        self.balance_spin.setSuffix(" %")
        self.balance_spin.setValue(float(balance) * 100.0)
        self.balance_spin.setToolTip("负数偏左耳，正数偏右耳，0 为居中")
        channel_form.addRow("左右平衡", self.balance_spin)

        self.left_trim_spin = TriangleDoubleSpinBox()
        self.left_trim_spin.setRange(-12.0, 12.0)
        self.left_trim_spin.setDecimals(1)
        self.left_trim_spin.setSingleStep(0.5)
        self.left_trim_spin.setSuffix(" dB")
        self.left_trim_spin.setValue(float(left_trim_db))
        channel_form.addRow("左耳微调", self.left_trim_spin)

        self.right_trim_spin = TriangleDoubleSpinBox()
        self.right_trim_spin.setRange(-12.0, 12.0)
        self.right_trim_spin.setDecimals(1)
        self.right_trim_spin.setSingleStep(0.5)
        self.right_trim_spin.setSuffix(" dB")
        self.right_trim_spin.setValue(float(right_trim_db))
        channel_form.addRow("右耳微调", self.right_trim_spin)

        channel_note = QLabel(
            "负值降低该侧，正值提高该侧。左右平衡和独立微调作用于整条播放链路，"
            "A/B 原声也会同步应用，避免 A/B 之间出现声道偏差。"
        )
        channel_note.setObjectName("DialogMuted")
        channel_note.setWordWrap(True)
        channel_form.addRow(channel_note)
        channel_layout.addWidget(channel_panel)
        channel_layout.addStretch(1)
        self.tabs.addTab(self.channel_page, "声道")

        self.cover_page = QWidget()
        cover_layout = QVBoxLayout(self.cover_page)
        cover_layout.setContentsMargins(0, 12, 0, 4)
        cover_layout.setSpacing(14)
        cover_panel = QFrame()
        cover_panel.setObjectName("Panel")
        cover_panel_layout = QVBoxLayout(cover_panel)
        cover_panel_layout.setContentsMargins(18, 16, 18, 16)
        cover_panel_layout.setSpacing(10)
        cover_title = QLabel("没有封面时使用的默认图片")
        cover_title.setObjectName("SideTitle")
        cover_panel_layout.addWidget(cover_title)
        self.cover_preview = QLabel()
        self.cover_preview.setAlignment(Qt.AlignCenter)
        self.cover_preview.setFixedSize(210, 210)
        self.cover_preview.setStyleSheet("border: 1px solid rgba(124,156,192,90); border-radius: 8px;")
        cover_panel_layout.addWidget(self.cover_preview, 0, Qt.AlignHCenter)
        self.cover_info = QLabel("")
        self.cover_info.setObjectName("DialogMuted")
        self.cover_info.setWordWrap(True)
        cover_panel_layout.addWidget(self.cover_info)
        cover_buttons = QHBoxLayout()
        choose_button = QPushButton("更换默认封面...")
        choose_button.setObjectName("GhostButton")
        choose_button.clicked.connect(self._choose_default_cover)
        cover_buttons.addWidget(choose_button)
        reset_button = QPushButton("恢复内置默认")
        reset_button.setObjectName("GhostButton")
        reset_button.clicked.connect(self._reset_default_cover)
        cover_buttons.addWidget(reset_button)
        cover_buttons.addStretch(1)
        cover_panel_layout.addLayout(cover_buttons)
        cover_layout.addWidget(cover_panel)
        cover_layout.addStretch(1)
        self.tabs.addTab(self.cover_page, "默认封面")
        self._set_cover_preview(default_cover_path)

        self.prefetch_page = QWidget()
        prefetch_layout = QVBoxLayout(self.prefetch_page)
        prefetch_layout.setContentsMargins(0, 12, 0, 4)
        prefetch_layout.setSpacing(14)
        prefetch_panel = QFrame()
        prefetch_panel.setObjectName("Panel")
        prefetch_form = QFormLayout(prefetch_panel)
        prefetch_form.setContentsMargins(18, 16, 18, 16)
        prefetch_form.setHorizontalSpacing(18)
        prefetch_form.setVerticalSpacing(14)
        prefetch_title = QLabel("后台预渲染上一首和下一首")
        prefetch_title.setObjectName("SideTitle")
        prefetch_form.addRow(prefetch_title)
        self.prefetch_previous_spin = TriangleSpinBox()
        self.prefetch_previous_spin.setRange(0, 3)
        self.prefetch_previous_spin.setSuffix(" 首")
        self.prefetch_previous_spin.setValue(max(0, min(3, int(prefetch_previous))))
        prefetch_form.addRow("预渲染上一首", self.prefetch_previous_spin)
        self.prefetch_next_spin = TriangleSpinBox()
        self.prefetch_next_spin.setRange(0, 3)
        self.prefetch_next_spin.setSuffix(" 首")
        self.prefetch_next_spin.setValue(max(0, min(3, int(prefetch_next))))
        prefetch_form.addRow("预渲染下一首", self.prefetch_next_spin)
        prefetch_note = QLabel(
            "当前歌曲准备好后，后台使用当前曲线、EQ、Crossfeed、场景混响和声道设置预渲染相邻歌曲，"
            "结果保存在内存 LRU 缓存中。两边都设为 0 表示不预加载。"
            "每首约占用 100 MB 内存，建议先各设 1 首。"
        )
        prefetch_note.setObjectName("DialogMuted")
        prefetch_note.setWordWrap(True)
        prefetch_form.addRow(prefetch_note)
        prefetch_layout.addWidget(prefetch_panel)
        prefetch_layout.addStretch(1)
        self.tabs.addTab(self.prefetch_page, "预渲染")

        self.lyrics_page = QScrollArea()
        self.lyrics_page.setObjectName("LyricsSettingsScroll")
        self.lyrics_page.setWidgetResizable(True)
        self.lyrics_page.setFrameShape(QFrame.Shape.NoFrame)
        self.lyrics_page.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.lyrics_page.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
        )
        self.lyrics_panel = LyricsSettingsPanel(
            lyrics_manager,
            tracks,
            current_track_id,
            kaomoji_dwell_ms,
            self.lyrics_page,
        )
        self.lyrics_panel.lyrics_changed.connect(self._on_lyrics_changed)
        self.lyrics_page.setWidget(self.lyrics_panel)
        self.tabs.addTab(self.lyrics_page, "歌词")

        self.shortcut_page = QWidget()
        shortcut_layout = QVBoxLayout(self.shortcut_page)
        shortcut_layout.setContentsMargins(0, 12, 0, 4)
        self.shortcut_editor = ShortcutEditor(shortcuts, self.shortcut_page)
        shortcut_layout.addWidget(self.shortcut_editor)
        self.tabs.addTab(self.shortcut_page, "快捷键")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.Ok)
        if self.ok_button is not None:
            self.ok_button.setText("应用")
        cancel_button = buttons.button(QDialogButtonBox.Cancel)
        if cancel_button is not None:
            cancel_button.setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.shortcut_editor.changed.connect(self._update_apply_state)
        self._update_apply_state()

    def _update_apply_state(self) -> None:
        if self.ok_button is not None:
            self.ok_button.setEnabled(not self.shortcut_editor.has_conflicts())

    def accept(self) -> None:
        if self.shortcut_editor.has_conflicts():
            self.tabs.setCurrentWidget(self.shortcut_page)
            return
        if not self.lyrics_panel.commit_pending():
            self.tabs.setCurrentWidget(self.lyrics_page)
            return
        super().accept()

    def _on_lyrics_changed(self, _track_id: int) -> None:
        """Propagate explicit save/import actions to the main window immediately."""

        parent = self.parent()
        callback = getattr(parent, "_on_lyrics_changed", None)
        if callable(callback):
            callback(_track_id)

    def values(
        self,
    ) -> tuple[str, int, bool, str, dict[str, list[str]], str]:
        return (
            self.font_combo.currentFont().family(),
            int(self.font_size.value()),
            bool(self.wheel_checkbox.isChecked()),
            str(self.theme_combo.currentData() or "blue"),
            self.shortcut_editor.bindings(),
            str(self.close_action_combo.currentData() or "exit"),
        )

    def prefetch_values(self) -> tuple[int, int]:
        return int(self.prefetch_previous_spin.value()), int(self.prefetch_next_spin.value())

    def lyrics_values(self) -> int:
        return self.lyrics_panel.dwell_ms()

    def cover_source(self) -> str | None:
        return self._default_cover_source

    def _set_cover_preview(self, path: str | None) -> None:
        pixmap = QPixmap(path) if path else QPixmap()
        if pixmap.isNull():
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText("暂无默认封面")
            self.cover_info.setText("未设置默认封面。点击下方按钮选择一张图片。")
            return
        self.cover_preview.setText("")
        self.cover_preview.setPixmap(
            pixmap.scaled(200, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        self.cover_info.setText(str(path))

    def _choose_default_cover(self) -> None:
        start = self._default_cover_source or str(self.paths.root)
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "选择默认封面",
            start,
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)",
        )
        if not path:
            return
        self._default_cover_source = path
        self._set_cover_preview(path)

    def _reset_default_cover(self) -> None:
        bundled = package_asset("default_cover.png")
        if not bundled.is_file():
            return
        self._default_cover_source = str(bundled)
        self._set_cover_preview(str(bundled))

    def channel_values(self) -> tuple[float, float, float]:
        return (
            float(self.balance_spin.value()) / 100.0,
            float(self.left_trim_spin.value()),
            float(self.right_trim_spin.value()),
        )

    def _open_data_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.paths.root)))

    def _open_license_file(self) -> None:
        notice = package_asset("THIRD_PARTY_NOTICES.txt")
        if notice.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(notice)))
