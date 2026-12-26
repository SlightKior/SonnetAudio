"""In-window plugin workspace for Crossfeed and scene reverb."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..audio_fx import (
    CROSSFEED_PRESET_LABELS,
    CROSSFEED_PRESET_VALUES,
    CROSSFEED_PRESETS,
    DEFAULT_REVERB_MIX,
    REVERB_PRESET_LABELS,
    REVERB_PRESET_VALUES,
    REVERB_PRESETS,
    REVERB_RECOMMENDED_MIX,
    AudioFxSettings,
)
from .theme import style_combo_popup
from .device_page import DeviceSimulationPage
from .widgets import TriangleDoubleSpinBox


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _set_active_style(widget: QLabel, active: bool) -> None:
    value = "true" if active else "false"
    if widget.property("active") == value:
        return
    widget.setProperty("active", value)
    _repolish(widget)


def _format_number(value: float, decimals: int = 3) -> str:
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return text or "0"


class PluginCard(QPushButton):
    """Checkable card used in the plugin rail."""

    def __init__(self, glyph: str, title: str, description: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PluginCard")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(88)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 11, 12, 11)
        layout.setSpacing(11)

        glyph_label = QLabel(glyph)
        glyph_label.setObjectName("PluginGlyph")
        glyph_label.setAlignment(Qt.AlignCenter)
        glyph_label.setFixedWidth(38)
        layout.addWidget(glyph_label)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        title_label = QLabel(title)
        title_label.setObjectName("PluginCardTitle")
        description_label = QLabel(description)
        description_label.setObjectName("PluginCardDescription")
        description_label.setVisible(bool(description))
        self.status_label = QLabel("未启用")
        self.status_label.setObjectName("PluginCardStatus")
        for label in (title_label, description_label, self.status_label):
            label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            text_column.addWidget(label)
        layout.addLayout(text_column, 1)

        arrow = QLabel("›")
        arrow.setObjectName("PluginCardArrow")
        arrow.setAlignment(Qt.AlignCenter)
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(arrow)

        self.glyph_label = glyph_label
        self.title_label = title_label
        self.description_label = description_label
        self.arrow_label = arrow

    def set_status(self, text: str, active: bool = False) -> None:
        self.status_label.setText(text)
        _set_active_style(self.status_label, active)
        self.setAccessibleName(f"{self.title_label.text()}。{self.description_label.text()}。{text}")


class CrossfeedPage(QFrame):
    apply_requested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PluginPanel")
        self._applied_fx: AudioFxSettings | None = None
        self._loading = False
        self._dirty = False

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 26, 30, 26)
        root.setSpacing(13)

        header = QHBoxLayout()
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(3)
        title = QLabel("Crossfeed")
        title.setObjectName("PluginPageTitle")
        subtitle = QLabel("交叉馈送：把左右声道适度混合，减轻耳机上的硬分离感。")
        subtitle.setObjectName("PluginPageSubtitle")
        subtitle.setWordWrap(True)
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header.addLayout(title_column, 1)
        self.status_badge = QLabel("未启用")
        self.status_badge.setObjectName("PluginBadge")
        self.status_badge.setAlignment(Qt.AlignCenter)
        header.addWidget(self.status_badge, 0, Qt.AlignTop)
        root.addLayout(header)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(18)
        preset_column = QVBoxLayout()
        preset_column.setSpacing(5)
        preset_label = QLabel("预设风格")
        preset_label.setObjectName("PluginFieldLabel")
        self.preset_combo = QComboBox()
        for key, label in CROSSFEED_PRESETS:
            self.preset_combo.addItem(label, key)
        self.preset_combo.setMinimumWidth(250)
        self.preset_combo.setMaximumWidth(360)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(12)
        style_combo_popup(self.preset_combo)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        preset_column.addWidget(preset_label)
        preset_column.addWidget(self.preset_combo)
        preset_row.addLayout(preset_column)
        self.preset_hint = QLabel("")
        self.preset_hint.setObjectName("PluginHint")
        self.preset_hint.setWordWrap(True)
        self.preset_hint.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        preset_row.addWidget(self.preset_hint, 1)
        root.addLayout(preset_row)

        manual_frame = QFrame()
        manual_frame.setObjectName("PluginSubpanel")
        manual_layout = QVBoxLayout(manual_frame)
        manual_layout.setContentsMargins(20, 17, 20, 18)
        manual_layout.setSpacing(13)
        manual_header = QHBoxLayout()
        manual_title = QLabel("手动参数")
        manual_title.setObjectName("PluginSectionTitle")
        self.manual_hint = QLabel("选择“手动”后可编辑")
        self.manual_hint.setObjectName("PluginMuted")
        manual_header.addWidget(manual_title)
        manual_header.addStretch(1)
        manual_header.addWidget(self.manual_hint)
        manual_layout.addLayout(manual_header)

        fields = QHBoxLayout()
        fields.setSpacing(20)
        level_column = QVBoxLayout()
        level_column.setSpacing(5)
        level_label = QLabel("交叉电平")
        level_label.setObjectName("PluginFieldLabel")
        self.level_spin = TriangleDoubleSpinBox()
        self.level_spin.setRange(-30.0, 0.0)
        self.level_spin.setDecimals(1)
        self.level_spin.setSingleStep(0.5)
        self.level_spin.setSuffix(" dB")
        self.level_spin.setToolTip("对侧声道送入本声道的电平，越低越轻微")
        level_column.addWidget(level_label)
        level_column.addWidget(self.level_spin)
        fields.addLayout(level_column, 1)

        delay_column = QVBoxLayout()
        delay_column.setSpacing(5)
        delay_label = QLabel("延迟")
        delay_label.setObjectName("PluginFieldLabel")
        self.delay_spin = TriangleDoubleSpinBox()
        self.delay_spin.setRange(0.0, 2.0)
        self.delay_spin.setDecimals(2)
        self.delay_spin.setSingleStep(0.05)
        self.delay_spin.setSuffix(" ms")
        delay_column.addWidget(delay_label)
        delay_column.addWidget(self.delay_spin)
        fields.addLayout(delay_column, 1)

        cutoff_column = QVBoxLayout()
        cutoff_column.setSpacing(5)
        cutoff_label = QLabel("低通截止")
        cutoff_label.setObjectName("PluginFieldLabel")
        self.cutoff_spin = TriangleDoubleSpinBox()
        self.cutoff_spin.setRange(500.0, 20000.0)
        self.cutoff_spin.setDecimals(0)
        self.cutoff_spin.setSingleStep(100.0)
        self.cutoff_spin.setSuffix(" Hz")
        cutoff_column.addWidget(cutoff_label)
        cutoff_column.addWidget(self.cutoff_spin)
        fields.addLayout(cutoff_column, 1)
        manual_layout.addLayout(fields)
        root.addWidget(manual_frame)

        self.level_spin.valueChanged.connect(self._on_field_changed)
        self.delay_spin.valueChanged.connect(self._on_field_changed)
        self.cutoff_spin.valueChanged.connect(self._on_field_changed)

        note = QLabel(
            "对侧声道会经过延迟和低通后混入本耳。设置对 A/B 原声和补偿声同时生效。"
        )
        note.setObjectName("PluginHint")
        note.setWordWrap(True)
        root.addWidget(note)
        root.addStretch(1)

        footer = QHBoxLayout()
        self.dirty_label = QLabel("有未应用的更改")
        self.dirty_label.setObjectName("PluginDirty")
        self.dirty_label.setVisible(False)
        footer.addWidget(self.dirty_label)
        footer.addStretch(1)
        self.reset_button = QPushButton("恢复当前设置")
        self.reset_button.setObjectName("GhostButton")
        self.reset_button.clicked.connect(self._reset)
        self.apply_button = QPushButton("应用")
        self.apply_button.setObjectName("AccentButton")
        self.apply_button.clicked.connect(self._apply)
        footer.addWidget(self.reset_button)
        footer.addWidget(self.apply_button)
        root.addLayout(footer)
        self._refresh_controls()
        self._set_dirty(False)

    def load_fx(self, fx: AudioFxSettings, force: bool = False) -> None:
        self._applied_fx = fx
        preset = fx.crossfeed_preset if fx.crossfeed_preset in CROSSFEED_PRESET_LABELS else "off"
        active = preset != "off"
        self.status_badge.setText(f"已启用：{CROSSFEED_PRESET_LABELS.get(preset, '')}" if active else "未启用")
        _set_active_style(self.status_badge, active)
        if self._dirty and not force:
            return

        self._loading = True
        try:
            index = self.preset_combo.findData(preset)
            self.preset_combo.setCurrentIndex(index if index >= 0 else 0)
            self.level_spin.setValue(float(fx.crossfeed_level_db))
            self.delay_spin.setValue(float(fx.crossfeed_delay_ms))
            self.cutoff_spin.setValue(float(fx.crossfeed_cutoff_hz))
        finally:
            self._loading = False
        self._dirty = False
        self._refresh_controls()
        self._set_dirty(False)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        self.dirty_label.setVisible(dirty)
        self.apply_button.setEnabled(dirty)
        self.reset_button.setEnabled(dirty)

    def _mark_dirty(self) -> None:
        if not self._loading and not self._dirty:
            self._set_dirty(True)

    def _on_preset_changed(self, _index: int) -> None:
        if self._loading:
            return
        preset = str(self.preset_combo.currentData() or "off")
        if preset in CROSSFEED_PRESET_VALUES:
            level, delay, cutoff = CROSSFEED_PRESET_VALUES[preset]
            self._loading = True
            try:
                self.level_spin.setValue(level)
                self.delay_spin.setValue(delay)
                self.cutoff_spin.setValue(cutoff)
            finally:
                self._loading = False
        self._refresh_controls()
        self._mark_dirty()

    def _on_field_changed(self, *_args) -> None:
        self._mark_dirty()

    def _refresh_controls(self) -> None:
        preset = str(self.preset_combo.currentData() or "off")
        manual = preset == "manual"
        for widget in (self.level_spin, self.delay_spin, self.cutoff_spin):
            widget.setEnabled(manual)
        self.manual_hint.setText("可自由调整" if manual else "选择“手动”后可编辑")
        if preset == "off":
            hint = "关闭：不处理左右声道混合。"
        elif preset == "manual":
            hint = "手动参数可自由调整，适合细调混合程度、延迟和低通。"
        elif preset in CROSSFEED_PRESET_VALUES:
            level, delay, cutoff = CROSSFEED_PRESET_VALUES[preset]
            hint = f"固定参数：{level:g} dB，{delay:g} ms，{cutoff:g} Hz"
        else:
            hint = ""
        self.preset_hint.setText(hint)

    def _reset(self) -> None:
        if self._applied_fx is not None:
            self.load_fx(self._applied_fx, force=True)

    def _apply(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self.apply_requested.emit(
            {
                "crossfeed_preset": str(self.preset_combo.currentData() or "off"),
                "crossfeed_level_db": float(self.level_spin.value()),
                "crossfeed_delay_ms": float(self.delay_spin.value()),
                "crossfeed_cutoff_hz": float(self.cutoff_spin.value()),
            }
        )


class ReverbPage(QFrame):
    apply_requested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PluginPanel")
        self._applied_fx: AudioFxSettings | None = None
        self._loading = False
        self._dirty = False
        self._last_preset = "off"

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 26, 30, 26)
        root.setSpacing(13)

        header = QHBoxLayout()
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(3)
        title = QLabel("场景混响")
        title.setObjectName("PluginPageTitle")
        subtitle = QLabel("为音乐加入空间尾音、距离感和环境氛围。")
        subtitle.setObjectName("PluginPageSubtitle")
        subtitle.setWordWrap(True)
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header.addLayout(title_column, 1)
        self.status_badge = QLabel("未启用")
        self.status_badge.setObjectName("PluginBadge")
        self.status_badge.setAlignment(Qt.AlignCenter)
        header.addWidget(self.status_badge, 0, Qt.AlignTop)
        root.addLayout(header)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(18)
        preset_column = QVBoxLayout()
        preset_column.setSpacing(5)
        preset_label = QLabel("场景预设")
        preset_label.setObjectName("PluginFieldLabel")
        self.preset_combo = QComboBox()
        for key, label in REVERB_PRESETS:
            self.preset_combo.addItem(label, key)
        self.preset_combo.setMinimumWidth(280)
        self.preset_combo.setMaximumWidth(390)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(14)
        style_combo_popup(self.preset_combo)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        preset_column.addWidget(preset_label)
        preset_column.addWidget(self.preset_combo)
        preset_row.addLayout(preset_column)

        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        self.metric_values: list[QLabel] = []
        for caption in ("RT60", "预延迟", "高频低通"):
            metric = QFrame()
            metric.setObjectName("PluginMetric")
            metric_layout = QVBoxLayout(metric)
            metric_layout.setContentsMargins(11, 7, 11, 7)
            metric_layout.setSpacing(1)
            value = QLabel("—")
            value.setObjectName("PluginMetricValue")
            caption_label = QLabel(caption)
            caption_label.setObjectName("PluginMetricLabel")
            metric_layout.addWidget(value)
            metric_layout.addWidget(caption_label)
            metrics.addWidget(metric)
            self.metric_values.append(value)
        preset_row.addLayout(metrics, 1)
        root.addLayout(preset_row)

        mix_row = QVBoxLayout()
        mix_row.setSpacing(6)
        mix_header = QHBoxLayout()
        mix_label = QLabel("干湿比")
        mix_label.setObjectName("PluginFieldLabel")
        mix_header.addWidget(mix_label)
        mix_header.addStretch(1)
        self.mix_value = QLabel("18%")
        self.mix_value.setObjectName("PluginMixValue")
        self.mix_value.setMinimumWidth(48)
        self.mix_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        mix_header.addWidget(self.mix_value)
        mix_row.addLayout(mix_header)
        self.mix_slider = QSlider(Qt.Horizontal)
        self.mix_slider.setRange(0, 100)
        self.mix_slider.setSingleStep(1)
        self.mix_slider.setPageStep(5)
        self.mix_slider.valueChanged.connect(self._on_mix_changed)
        mix_row.addWidget(self.mix_slider)
        root.addLayout(mix_row)

        self.preset_hint = QLabel("")
        self.preset_hint.setObjectName("PluginHint")
        self.preset_hint.setWordWrap(True)
        root.addWidget(self.preset_hint)

        note = QLabel(
            "干（Dry）是原声，湿（Wet）是场景混响声。0% 只有原声，100% 只有混响。"
            "平时建议 15% 到 20%；超过 50% 会明显像在浴室里听歌。"
            "场景混响会同时作用于 A/B 两个版本。"
        )
        note.setObjectName("PluginHint")
        note.setWordWrap(True)
        root.addWidget(note)
        root.addStretch(1)

        footer = QHBoxLayout()
        self.dirty_label = QLabel("有未应用的更改")
        self.dirty_label.setObjectName("PluginDirty")
        self.dirty_label.setVisible(False)
        footer.addWidget(self.dirty_label)
        footer.addStretch(1)
        self.reset_button = QPushButton("恢复当前设置")
        self.reset_button.setObjectName("GhostButton")
        self.reset_button.clicked.connect(self._reset)
        self.apply_button = QPushButton("应用")
        self.apply_button.setObjectName("AccentButton")
        self.apply_button.clicked.connect(self._apply)
        footer.addWidget(self.reset_button)
        footer.addWidget(self.apply_button)
        root.addLayout(footer)
        self._refresh_details()
        self._set_dirty(False)

    def load_fx(self, fx: AudioFxSettings, force: bool = False) -> None:
        self._applied_fx = fx
        preset = fx.reverb_preset if fx.reverb_preset in REVERB_PRESET_LABELS else "off"
        active = preset != "off" and fx.reverb_mix > 1e-6
        if active:
            self.status_badge.setText(
                f"已启用：{REVERB_PRESET_LABELS.get(preset, '')}，{round(fx.reverb_mix * 100)}%"
            )
        else:
            self.status_badge.setText("未启用")
        _set_active_style(self.status_badge, active)
        if self._dirty and not force:
            return

        self._loading = True
        try:
            index = self.preset_combo.findData(preset)
            self.preset_combo.setCurrentIndex(index if index >= 0 else 0)
            self.mix_slider.setValue(int(round(float(fx.reverb_mix) * 100.0)))
            self.mix_value.setText(f"{self.mix_slider.value()}%")
            self._last_preset = preset
        finally:
            self._loading = False
        self._dirty = False
        self._refresh_details()
        self._set_dirty(False)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        self.dirty_label.setVisible(dirty)
        self.apply_button.setEnabled(dirty)
        self.reset_button.setEnabled(dirty)

    def _mark_dirty(self) -> None:
        if not self._loading and not self._dirty:
            self._set_dirty(True)

    def _on_preset_changed(self, _index: int) -> None:
        if self._loading:
            return
        preset = str(self.preset_combo.currentData() or "off")
        previous = self._last_preset
        if preset in REVERB_RECOMMENDED_MIX:
            self._set_mix(int(round(REVERB_RECOMMENDED_MIX[preset] * 100.0)))
        elif previous in REVERB_RECOMMENDED_MIX:
            previous_mix = int(round(REVERB_RECOMMENDED_MIX[previous] * 100.0))
            if self.mix_slider.value() == previous_mix:
                self._set_mix(int(round(DEFAULT_REVERB_MIX * 100.0)))
        elif preset != "off" and previous == "off" and self.mix_slider.value() == 0:
            self._set_mix(int(round(DEFAULT_REVERB_MIX * 100.0)))
        self._last_preset = preset
        self._refresh_details()
        self._mark_dirty()

    def _set_mix(self, value: int) -> None:
        self._loading = True
        try:
            self.mix_slider.setValue(max(0, min(100, int(value))))
        finally:
            self._loading = False
        self.mix_value.setText(f"{self.mix_slider.value()}%")

    def _on_mix_changed(self, value: int) -> None:
        self.mix_value.setText(f"{int(value)}%")
        self._mark_dirty()

    def _refresh_details(self) -> None:
        preset = str(self.preset_combo.currentData() or "off")
        values = REVERB_PRESET_VALUES.get(preset)
        if values is None:
            for label in self.metric_values:
                label.setText("—")
            self.preset_hint.setText("关闭：不使用场景混响。")
            return
        rt60, predelay_ms, damping_hz = values
        self.metric_values[0].setText(f"{_format_number(rt60)} s")
        self.metric_values[1].setText(f"{_format_number(predelay_ms)} ms")
        damping = f"{damping_hz / 1000:.1f} kHz" if damping_hz >= 1000.0 else f"{damping_hz:g} Hz"
        self.metric_values[2].setText(damping)
        recommended = REVERB_RECOMMENDED_MIX.get(preset)
        if recommended is not None:
            self.preset_hint.setText(
                f"户外场景：较长预延迟、柔和低通和低湿声；推荐湿声 {round(recommended * 100)}%。"
            )
        else:
            self.preset_hint.setText("选择预设后可用干湿比微调空间感的强弱。")

    def _reset(self) -> None:
        if self._applied_fx is not None:
            self.load_fx(self._applied_fx, force=True)

    def _apply(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        self.apply_requested.emit(
            {
                "reverb_preset": str(self.preset_combo.currentData() or "off"),
                "reverb_mix": float(self.mix_slider.value()) / 100.0,
            }
        )


class ComingSoonPage(QFrame):
    def __init__(self, glyph: str, title: str, description: str, details: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PluginPanel")
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(15)

        header = QHBoxLayout()
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(3)
        heading = QLabel(title)
        heading.setObjectName("PluginPageTitle")
        subtitle = QLabel(description)
        subtitle.setObjectName("PluginPageSubtitle")
        subtitle.setWordWrap(True)
        title_column.addWidget(heading)
        title_column.addWidget(subtitle)
        header.addLayout(title_column, 1)
        badge = QLabel("即将推出")
        badge.setObjectName("PluginBadge")
        badge.setAlignment(Qt.AlignCenter)
        header.addWidget(badge, 0, Qt.AlignTop)
        root.addLayout(header)

        panel = QFrame()
        panel.setObjectName("PluginSubpanel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(24, 24, 24, 24)
        panel_layout.setSpacing(8)
        glyph_label = QLabel(glyph)
        glyph_label.setObjectName("PluginComingGlyph")
        glyph_label.setAlignment(Qt.AlignCenter)
        panel_layout.addWidget(glyph_label)
        coming_title = QLabel("这个插件会在后续版本加入")
        coming_title.setObjectName("PluginComingTitle")
        coming_title.setAlignment(Qt.AlignCenter)
        panel_layout.addWidget(coming_title)
        details_label = QLabel(details)
        details_label.setObjectName("PluginHint")
        details_label.setAlignment(Qt.AlignCenter)
        details_label.setWordWrap(True)
        panel_layout.addWidget(details_label)
        root.addWidget(panel)
        root.addStretch(1)


class PluginWorkspace(QWidget):
    """Plugin chooser + per-plugin pages, displayed in place of the player body."""

    fx_apply_requested = Signal(str, object)
    return_requested = Signal()

    def __init__(self, fx: AudioFxSettings, device_state_path=None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PluginWorkspace")

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 16, 26, 20)
        root.setSpacing(14)

        header = QHBoxLayout()
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(2)
        title = QLabel("插件")
        title.setObjectName("PluginHeading")
        subtitle = QLabel("选择并调整声音模块。应用后的设置会作用于当前播放与 A/B。")
        subtitle.setObjectName("PluginSubtitle")
        subtitle.setWordWrap(True)
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header.addLayout(title_column, 1)
        return_button = QPushButton("← 返回播放器")
        return_button.setObjectName("GhostButton")
        return_button.setCursor(Qt.PointingHandCursor)
        return_button.clicked.connect(self.return_requested.emit)
        header.addWidget(return_button, 0, Qt.AlignVCenter)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(18)

        rail = QFrame()
        rail.setObjectName("PluginRail")
        rail.setFixedWidth(320)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(14, 17, 14, 15)
        rail_layout.setSpacing(9)
        rail_title = QLabel("声音模块")
        rail_title.setObjectName("PluginRailTitle")
        rail_layout.addWidget(rail_title)

        definitions = (
            ("⇄", "Crossfeed", "交叉馈送"),
            ("≈", "场景混响", "空间与场景尾音"),
            ("◈", "器材模拟", ""),
            ("♫", "环境声", "环境底声与氛围"),
        )
        self._cards: list[PluginCard] = []
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for index, (glyph, card_title, card_description) in enumerate(definitions):
            card = PluginCard(glyph, card_title, card_description)
            self._group.addButton(card, index)
            rail_layout.addWidget(card)
            self._cards.append(card)
        rail_layout.addStretch(1)
        rail_note = QLabel("应用前不会改变正在播放的音频。\n器材模拟只提供风格化风味，不是实物复刻。")
        rail_note.setObjectName("PluginRailNote")
        rail_note.setWordWrap(True)
        rail_layout.addWidget(rail_note)
        body.addWidget(rail, 0)

        self._detail = QStackedWidget()
        self._detail.setObjectName("PluginPages")
        self.crossfeed_page = CrossfeedPage()
        self.reverb_page = ReverbPage()
        self.equipment_page = DeviceSimulationPage(device_state_path)
        self.device_page = self.equipment_page
        self.environment_page = ComingSoonPage(
            "♫",
            "环境声",
            "环境底声与氛围。",
            "后续版本会加入环境底声、空气感与氛围层。当前先提供 Crossfeed、场景混响与器材模拟。",
        )
        self.pages = [
            self.crossfeed_page,
            self.reverb_page,
            self.equipment_page,
            self.environment_page,
        ]
        for page in self.pages:
            self._detail.addWidget(page)
        self.crossfeed_page.apply_requested.connect(
            lambda payload: self.fx_apply_requested.emit("crossfeed", payload)
        )
        self.reverb_page.apply_requested.connect(
            lambda payload: self.fx_apply_requested.emit("reverb", payload)
        )
        self.device_page.state_changed.connect(self._refresh_device_card)
        self._group.idClicked.connect(self.select_plugin)
        body.addWidget(self._detail, 1)
        root.addLayout(body, 1)

        self.set_audio_fx(fx)
        self.select_plugin(0)

    def set_audio_fx(self, fx: AudioFxSettings) -> None:
        self.crossfeed_page.load_fx(fx)
        self.reverb_page.load_fx(fx)
        preset = fx.crossfeed_preset
        self._cards[0].set_status(
            "已启用：" + CROSSFEED_PRESET_LABELS.get(preset, "") if preset != "off" else "未启用",
            preset != "off",
        )
        if fx.reverb_enabled:
            label = REVERB_PRESET_LABELS.get(fx.reverb_preset, "")
            self._cards[1].set_status(
                f"已启用：{label}，{round(fx.reverb_mix * 100)}%",
                True,
            )
        else:
            self._cards[1].set_status("未启用", False)
        self._refresh_device_card()
        self._cards[3].set_status("即将推出", False)

    def _refresh_device_card(self) -> None:
        if not hasattr(self, "device_page"):
            return
        status, active = self.device_page.card_status()
        self._cards[2].set_status(status, active)

    def select_plugin(self, index: int) -> None:
        index = max(0, min(len(self._cards) - 1, int(index)))
        self._detail.setCurrentIndex(index)
        card = self._cards[index]
        if not card.isChecked():
            card.setChecked(True)

    @property
    def current_index(self) -> int:
        return self._detail.currentIndex()

    @property
    def selected_plugin(self) -> str:
        return ("crossfeed", "reverb", "equipment", "ambient")[self.current_index]
