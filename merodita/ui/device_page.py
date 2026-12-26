"""In-window device simulation workbench for Merodita."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..amp_options import OUTPUT_HELP, options_for, resolve_amp
from ..device_catalog import (
    DEVICE_SLOTS,
    SLOT_LABELS,
    DeviceCatalog,
    DeviceItem,
    load_device_catalog,
)
from ..device_chain import (
    MAX_TRIM_DB,
    DeviceChainSettings,
    DeviceSlotSettings,
    DeviceStateStore,
    default_chain,
)
from ..device_dsp import (
    device_chain_curve_db,
    device_chain_has_effect,
    maximum_linear_lift_db,
    slot_curve_db,
)
from .app_dialogs import AppMessageBox as QMessageBox
from .app_dialogs import ask_text
from .device_artwork import DeviceArtwork
from .theme import COLORS, style_combo_popup
from .widgets import TriangleDoubleSpinBox, TriangleSpinBox

CUSTOM_PRESET_ID = "__custom__"


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _set_property(widget: QWidget, name: str, value: str) -> None:
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    _repolish(widget)


class DeviceCurveGraph(QWidget):
    """Linear-only frequency response: dashed selected stage, solid whole chain."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DeviceCurveGraph")
        self.setMinimumWidth(320)
        self.setMinimumHeight(178)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._frequencies: np.ndarray | None = None
        self._selected: np.ndarray | None = None
        self._full: np.ndarray | None = None
        self._selected_label = ""

    def set_curves(
        self,
        frequencies: np.ndarray,
        selected: np.ndarray,
        full: np.ndarray,
        selected_label: str,
    ) -> None:
        self._frequencies = np.asarray(frequencies, dtype=np.float64)
        self._selected = np.asarray(selected, dtype=np.float64)
        self._full = np.asarray(full, dtype=np.float64)
        self._selected_label = selected_label
        self.update()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
        ):
            self.update()
        super().changeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._frequencies is None or self._selected is None or self._full is None:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            width, height = float(self.width()), float(self.height())
            left, right, top, bottom = 48.0, 16.0, 18.0, 28.0
            plot = QRectF(left, top, max(10.0, width - left - right), max(10.0, height - top - bottom))
            frequencies = self._frequencies
            log_lo, log_hi = math.log10(20.0), math.log10(20000.0)
            values = np.concatenate((self._selected[np.isfinite(self._selected)], self._full[np.isfinite(self._full)]))
            if values.size == 0:
                values = np.asarray([0.0])
            vmax_raw = max(0.0, float(np.max(values)))
            vmin_raw = min(0.0, float(np.min(values)))
            vmax = max(2.0, math.ceil((vmax_raw + 0.35) * 2.0) / 2.0)
            vmin = min(-2.0, math.floor((vmin_raw - 0.35) * 2.0) / 2.0)
            span = vmax - vmin
            tick_step = 1.0 if span <= 8 else (2.0 if span <= 16 else 5.0)

            def x_for(frequency: float) -> float:
                clipped = max(20.0, min(20000.0, float(frequency)))
                return plot.left() + (math.log10(clipped) - log_lo) / (log_hi - log_lo) * plot.width()

            def y_for(value: float) -> float:
                return plot.bottom() - (float(value) - vmin) / max(1e-9, span) * plot.height()

            grid_color = QColor(COLORS.get("text_muted", "#8A96A8"))
            grid_color.setAlpha(54)
            label_color = QColor(COLORS.get("text_muted", "#8A96A8"))
            zero_color = QColor(COLORS.get("text_muted", "#8A96A8"))
            zero_color.setAlpha(170)
            font = QFont(self.font())
            font.setPointSizeF(8.0)
            painter.setFont(font)
            fm = painter.fontMetrics()

            # horizontal dB grid
            first_tick = math.ceil(vmin / tick_step) * tick_step
            tick = first_tick
            while tick <= vmax + 1e-6:
                y = y_for(tick)
                pen = QPen(grid_color, 1.0)
                painter.setPen(pen)
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
                painter.setPen(label_color)
                text = f"{tick:+.0f}" if abs(tick) > 1e-8 else "0"
                text_width = fm.horizontalAdvance(text)
                painter.drawText(QRectF(0, y - 7, left - 7, 14), Qt.AlignRight | Qt.AlignVCenter, text)
                tick += tick_step
            painter.setPen(label_color)
            painter.drawText(QRectF(2, 0, left - 8, 15), Qt.AlignRight | Qt.AlignTop, "dB")
            # zero line is stronger than the grid
            if vmin <= 0.0 <= vmax:
                pen = QPen(zero_color, 1.2, Qt.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(plot.left(), y_for(0.0)), QPointF(plot.right(), y_for(0.0)))

            # logarithmic x axis
            x_ticks = (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
            for frequency in x_ticks:
                x = x_for(float(frequency))
                painter.setPen(QPen(grid_color, 1.0))
                painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
                label = "1k" if frequency == 1000 else ("10k" if frequency == 10000 else ("20k" if frequency == 20000 else str(frequency)))
                painter.setPen(label_color)
                painter.drawText(QRectF(x - 20, plot.bottom() + 5, 40, 16), Qt.AlignHCenter | Qt.AlignTop, label)
            painter.setPen(QPen(grid_color, 1.0))
            painter.drawRect(plot)

            # clip curves to the plot
            painter.save()
            painter.setClipRect(plot)
            full_color = QColor(COLORS.get("accent", "#5794EC"))
            selected_color = QColor(COLORS.get("teal", "#54BBAD"))
            for values_array, color, pen_style, pen_width in (
                (self._full, full_color, Qt.SolidLine, 2.0),
                (self._selected, selected_color, Qt.DashLine, 1.8),
            ):
                path = QPainterPath()
                started = False
                for frequency, value in zip(frequencies, values_array):
                    if not math.isfinite(float(value)):
                        continue
                    point = QPointF(x_for(float(frequency)), y_for(float(value)))
                    if not started:
                        path.moveTo(point)
                        started = True
                    else:
                        path.lineTo(point)
                if started:
                    painter.setPen(QPen(color, pen_width, pen_style))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(path)
            painter.restore()

            # legend (native painter text)
            legend_y = plot.top() + 3
            legend_x = max(plot.left() + 62, plot.right() - 178)
            painter.setPen(QPen(full_color, 2.0, Qt.SolidLine))
            painter.drawLine(QPointF(legend_x, legend_y), QPointF(legend_x + 20, legend_y))
            painter.setPen(label_color)
            painter.drawText(QRectF(legend_x + 24, legend_y - 7, 42, 14), Qt.AlignLeft | Qt.AlignVCenter, "全链")
            selected_x = legend_x + 72
            painter.setPen(QPen(selected_color, 1.8, Qt.DashLine))
            painter.drawLine(QPointF(selected_x, legend_y), QPointF(selected_x + 20, legend_y))
            painter.setPen(label_color)
            painter.drawText(QRectF(selected_x + 24, legend_y - 7, 90, 14), Qt.AlignLeft | Qt.AlignVCenter, "当前段")
        finally:
            painter.end()


class DeviceOptionCard(QFrame):
    """One gear tile in the six-slot chain."""

    selected = Signal(str)
    icon_clicked = Signal(str)
    icon_double_clicked = Signal(str)
    edited = Signal(str)

    def __init__(
        self,
        slot_name: str,
        slot_number: int,
        catalog: DeviceCatalog,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.slot_name = slot_name
        self.slot_number = slot_number
        self.catalog = catalog
        self._item: DeviceItem | None = None
        self._syncing = False
        self.setObjectName("DeviceCard")
        self.setProperty("selected", "false")
        self.setMinimumWidth(126)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        self.inner = QWidget()
        self.inner.setObjectName("DeviceCardInner")
        outer.addWidget(self.inner)
        self._effect = QGraphicsOpacityEffect(self.inner)
        self._effect.setOpacity(1.0)
        self.inner.setGraphicsEffect(self._effect)
        layout = QVBoxLayout(self.inner)
        layout.setContentsMargins(5, 6, 5, 7)
        layout.setSpacing(3)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(2)
        self.header_label = QLabel(f"{slot_number + 1:02d} {SLOT_LABELS[slot_name]}")
        self.header_label.setObjectName("DeviceCardHeader")
        self.header_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        header_row.addWidget(self.header_label)
        header_row.addStretch(1)
        self.bypass_check = QCheckBox("旁路")
        self.bypass_check.setObjectName("DeviceBypass")
        self.bypass_check.setToolTip("旁路这一段；其它段保持不变")
        self.bypass_check.setCursor(Qt.PointingHandCursor)
        header_row.addWidget(self.bypass_check)
        layout.addLayout(header_row)

        self.artwork = DeviceArtwork("", parent=self.inner)
        layout.addWidget(self.artwork, 0, Qt.AlignHCenter)
        self.name_label = QLabel("")
        self.name_label.setObjectName("DeviceCardName")
        self.name_label.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.name_label.setWordWrap(False)
        self.name_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.name_label)

        slider_row = QHBoxLayout()
        slider_row.setContentsMargins(0, 0, 0, 0)
        slider_row.setSpacing(3)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setObjectName("DeviceCardSlider")
        self.slider.setRange(0, 100)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(5)
        self.slider.setToolTip("这段器材的强度")
        self.slider.setMinimumWidth(34)
        slider_row.addWidget(self.slider, 1)
        self.value_spin = TriangleSpinBox()
        self.value_spin.setObjectName("DeviceCardSpin")
        self.value_spin.setRange(0, 100)
        self.value_spin.setSingleStep(1)
        self.value_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value_spin.setFixedWidth(66)
        self.value_spin.setKeyboardTracking(False)
        self.value_spin.setToolTip("这段器材的强度，可直接输入 0–100，或用上下三角逐格调整")
        self.value_spin.setAccessibleName(f"{SLOT_LABELS[slot_name]}强度")
        slider_row.addWidget(self.value_spin)
        layout.addLayout(slider_row)

        for target in (self.inner, self.header_label, self.artwork, self.name_label):
            target.installEventFilter(self)
        self.bypass_check.toggled.connect(self._on_bypass_toggled)
        self.slider.valueChanged.connect(self._on_slider_changed)
        self.value_spin.valueChanged.connect(self._on_spin_changed)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        # Qt replaces the second press of a fast click pair with a DblClick.
        if (watched is self.artwork and event.type() == QEvent.Type.MouseButtonDblClick
                and event.button() == Qt.MouseButton.LeftButton):
            self.icon_double_clicked.emit(self.slot_name)
            event.accept()
            return True
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton
        ):
            # The artwork behaves like a two-step device button: the first
            # click reveals this stage's settings, the next opens its device
            # chooser.  Header/name clicks still only select the stage.
            if watched is self.artwork:
                self.icon_clicked.emit(self.slot_name)
            else:
                self.selected.emit(self.slot_name)
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.slot_name)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.icon_clicked.emit(self.slot_name)
            event.accept()
            return
        super().keyPressEvent(event)

    def set_item(self, item: DeviceItem) -> None:
        self._item = item
        self.artwork.set_artwork(item.asset_path, item.name)
        self.name_label.setText(item.name)
        self.name_label.setToolTip(item.name)
        self.artwork.setToolTip(
            f"{item.description}\n单击进入该环节的设置；双击或再次单击选择设备。"
        )
        self.setAccessibleName(f"{SLOT_LABELS[self.slot_name]}：{item.name}")

    def set_selected(self, selected: bool) -> None:
        _set_property(self, "selected", "true" if selected else "false")

    def set_state(self, slot: DeviceSlotSettings) -> None:
        was_syncing = self._syncing
        self._syncing = True
        try:
            self.bypass_check.setChecked(slot.bypassed)
            self._set_control_value(int(round(float(slot.intensity) * 100.0)))
            self._effect.setOpacity(0.52 if slot.bypassed else 1.0)
            _set_property(self, "bypassed", "true" if slot.bypassed else "false")
        finally:
            self._syncing = was_syncing

    def _set_control_value(self, value: int) -> None:
        value = max(0, min(100, int(value)))
        for widget in (self.slider, self.value_spin):
            blocked = widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(blocked)

    def slot_value(self) -> DeviceSlotSettings:
        assert self._item is not None
        return DeviceSlotSettings(
            item_id=self._item.id,
            intensity=float(self.value_spin.value()) / 100.0,
            bypassed=bool(self.bypass_check.isChecked()),
        )

    def _on_slider_changed(self, value: int) -> None:
        self._set_control_value(value)
        if self._syncing:
            return
        self.selected.emit(self.slot_name)
        self.edited.emit(self.slot_name)

    def _on_spin_changed(self, value: int) -> None:
        self._set_control_value(value)
        if self._syncing:
            return
        self.selected.emit(self.slot_name)
        self.edited.emit(self.slot_name)

    def _on_bypass_toggled(self, checked: bool) -> None:
        self._effect.setOpacity(0.52 if checked else 1.0)
        _set_property(self, "bypassed", "true" if checked else "false")
        if self._syncing:
            return
        self.selected.emit(self.slot_name)
        self.edited.emit(self.slot_name)


class DeviceSimulationPage(QFrame):
    """Complete device-flavour workbench shown in the plugin workspace."""

    apply_requested = Signal(object)
    compare_changed = Signal(str, object)
    state_changed = Signal()

    def __init__(
        self,
        state_path,
        catalog: DeviceCatalog | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PluginPanel")
        self.catalog = catalog or load_device_catalog()
        self.store = DeviceStateStore(state_path, self.catalog)
        self._draft: DeviceChainSettings = self.store.applied_chain
        self._selected_slot = "source"
        self._armed_slot: str | None = None
        active_id = self.store.active_preset_id
        active_preset = self.store.preset(active_id) if active_id else None
        # A modification made by an older version may still carry the old
        # active preset id.  Treat it as a custom draft right away, while
        # remembering the named source for the "还原" button.
        self._preset_origin_id: str | None = active_id if active_preset is not None else None
        self._selected_preset_id: str | None = (
            active_id
            if active_preset is not None and active_preset.chain == self._draft
            else None
        )
        self._compare_mode = "off"
        self._compare_slot: str | None = None
        self._syncing = False
        self._loading = True
        self._sample_rate = 48000

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 15, 18, 14)
        root.setSpacing(8)

        self._build_header(root)
        self._build_preset_row(root)
        self._build_cards(root)
        self._build_lower(root)
        self._build_footer(root)
        self._rebuild_preset_combo()
        self._sync_all_from_draft()
        self._loading = False
        self._refresh_dirty_state()

    # construction ---------------------------------------------------------

    def _build_header(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        column = QVBoxLayout()
        column.setSpacing(1)
        title = QLabel("器材模拟")
        title.setObjectName("PluginPageTitle")
        column.addWidget(title)
        row.addLayout(column)
        row.addStretch(1)
        disclaimer = QLabel("风格化调音，非实物测量或 1:1 复刻")
        disclaimer.setObjectName("DeviceDisclaimer")
        disclaimer.setWordWrap(True)
        disclaimer.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        disclaimer.setMinimumWidth(330)
        row.addWidget(disclaimer)
        root.addLayout(row)

    def _build_preset_row(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        label = QLabel("搭配")
        label.setObjectName("PluginFieldLabel")
        row.addWidget(label)
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(190)
        self.preset_combo.setMaximumWidth(280)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(14)
        style_combo_popup(self.preset_combo)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_combo_changed)
        row.addWidget(self.preset_combo)
        self.preset_readonly = QLabel("内置搭配只读")
        self.preset_readonly.setObjectName("PluginMuted")
        row.addWidget(self.preset_readonly)
        row.addStretch(1)
        self.new_button = QPushButton("新建")
        self.new_button.clicked.connect(self._on_new_clicked)
        row.addWidget(self.new_button)
        self.save_as_button = QPushButton("另存")
        self.save_as_button.clicked.connect(self._on_save_as_clicked)
        row.addWidget(self.save_as_button)
        self.rename_button = QPushButton("重命名")
        self.rename_button.clicked.connect(self._on_rename_clicked)
        row.addWidget(self.rename_button)
        self.delete_button = QPushButton("删除自建")
        self.delete_button.clicked.connect(self._on_delete_clicked)
        row.addWidget(self.delete_button)
        self.revert_preset_button = QPushButton("还原")
        self.revert_preset_button.clicked.connect(self.revert_to_preset)
        row.addWidget(self.revert_preset_button)
        root.addLayout(row)

    def _build_cards(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.cards: dict[str, DeviceOptionCard] = {}
        for index, slot_name in enumerate(DEVICE_SLOTS):
            card = DeviceOptionCard(slot_name, index, self.catalog)
            card.selected.connect(self._on_card_selected)
            card.icon_clicked.connect(self._on_card_icon_clicked)
            card.icon_double_clicked.connect(self._open_device_chooser)
            card.edited.connect(self._on_card_edited)
            self.cards[slot_name] = card
            row.addWidget(card, 1)
            if index < len(DEVICE_SLOTS) - 1:
                arrow = QLabel("→")
                arrow.setObjectName("DeviceChainArrow")
                arrow.setAlignment(Qt.AlignCenter)
                arrow.setFixedWidth(15)
                row.addWidget(arrow)
        root.addLayout(row)

    def _build_lower(self, root: QVBoxLayout) -> None:
        self.param_scroll = QScrollArea()
        self.param_scroll.setObjectName("DeviceParamScroll")
        self.param_scroll.setWidgetResizable(True)
        self.param_scroll.setFrameShape(QFrame.NoFrame)
        self.param_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        lower = QWidget()
        lower.setObjectName("DeviceLowerContent")
        lower_layout = QHBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.setSpacing(12)

        left = QFrame()
        left.setObjectName("PluginSubpanel")
        left.setMinimumWidth(350)
        left.setMaximumWidth(430)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(15, 12, 15, 13)
        left_layout.setSpacing(7)
        self.slot_heading = QLabel("当前段")
        self.slot_heading.setObjectName("PluginSectionTitle")
        left_layout.addWidget(self.slot_heading)

        selector_row = QHBoxLayout()
        selector_row.setSpacing(6)
        self.selector_label = QLabel("器材")
        self.selector_label.setObjectName("PluginFieldLabel")
        selector_row.addWidget(self.selector_label)
        self.selector_combo = QComboBox()
        self.selector_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.selector_combo.setMinimumContentsLength(14)
        style_combo_popup(self.selector_combo)
        self.selector_combo.currentIndexChanged.connect(self._on_selector_changed)
        selector_row.addWidget(self.selector_combo, 1)
        left_layout.addLayout(selector_row)

        self.amp_panel = QWidget()
        grid = QGridLayout(self.amp_panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self.amp_combos = []
        for level, title in enumerate(("工作类别", "放大结构", "器件 / 对管", "输出耦合")):
            label = QLabel(title)
            label.setObjectName("PluginFieldLabel")
            combo = QComboBox()
            combo.setAccessibleName(title)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(4)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            style_combo_popup(combo)
            if level < 2:
                grid.addWidget(label, 0, level)
                grid.addWidget(combo, 1, level)
            else:
                row = QHBoxLayout()
                label.setMinimumWidth(76)
                row.addWidget(label)
                row.addWidget(combo, 1)
                grid.addLayout(row, level, 0, 1, 2)
            combo.currentIndexChanged.connect(self._on_amp_changed)
            self.amp_combos.append(combo)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 3)
        left_layout.addWidget(self.amp_panel)

        self.selector_desc = QLabel("")
        self.selector_desc.setObjectName("PluginHint")
        self.selector_desc.setWordWrap(True)
        left_layout.addWidget(self.selector_desc)
        self.selector_meta = QLabel("")
        self.selector_meta.setObjectName("PluginMuted")
        self.selector_meta.setWordWrap(True)
        left_layout.addWidget(self.selector_meta)
        self.creative_badge = QLabel("创意微 EQ：数字传输本应透明")
        self.creative_badge.setObjectName("DeviceCreativeBadge")
        self.creative_badge.setWordWrap(True)
        self.creative_badge.setVisible(False)
        left_layout.addWidget(self.creative_badge)

        intensity_header = QHBoxLayout()
        intensity_label = QLabel("本段强度")
        intensity_label.setObjectName("PluginFieldLabel")
        intensity_header.addWidget(intensity_label)
        intensity_header.addStretch(1)
        self.intensity_spin = TriangleSpinBox()
        self.intensity_spin.setObjectName("DeviceIntensitySpin")
        self.intensity_spin.setRange(0, 100)
        self.intensity_spin.setSingleStep(1)
        self.intensity_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.intensity_spin.setFixedWidth(70)
        self.intensity_spin.setKeyboardTracking(False)
        self.intensity_spin.setToolTip("本段强度 0–100，可直接输入或逐格调整")
        self.intensity_spin.setAccessibleName("当前段强度")
        self.intensity_spin.valueChanged.connect(self._on_intensity_spin_changed)
        intensity_header.addWidget(self.intensity_spin)
        left_layout.addLayout(intensity_header)
        self.intensity_slider = QSlider(Qt.Horizontal)
        self.intensity_slider.setObjectName("DeviceIntensitySlider")
        self.intensity_slider.setRange(0, 100)
        self.intensity_slider.valueChanged.connect(self._on_intensity_slider_changed)
        left_layout.addWidget(self.intensity_slider)

        advanced_title = QLabel("高级参数")
        advanced_title.setObjectName("PluginSectionTitle")
        left_layout.addWidget(advanced_title)

        trims = QHBoxLayout()
        trims.setSpacing(6)
        self.trim_spins: list[TriangleDoubleSpinBox] = []
        for caption in ("低 90 Hz", "中 900 Hz", "高 8 kHz"):
            column = QVBoxLayout()
            column.setSpacing(2)
            label = QLabel(caption)
            label.setObjectName("PluginMuted")
            column.addWidget(label)
            spin = TriangleDoubleSpinBox()
            spin.setRange(-MAX_TRIM_DB, MAX_TRIM_DB)
            spin.setDecimals(1)
            spin.setSingleStep(0.1)
            spin.setSuffix(" dB")
            spin.valueChanged.connect(self._on_trim_changed)
            column.addWidget(spin)
            trims.addLayout(column, 1)
            self.trim_spins.append(spin)
        left_layout.addLayout(trims)
        self.advanced_note = QLabel("高级微调叠加在器材风格上，并随本段强度与整体染色缩放。")
        self.advanced_note.setObjectName("PluginHint")
        self.advanced_note.setWordWrap(True)
        left_layout.addWidget(self.advanced_note)
        left_layout.addStretch(1)

        right = QFrame()
        right.setObjectName("PluginSubpanel")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(13, 12, 13, 10)
        right_layout.setSpacing(3)
        top = QHBoxLayout()
        graph_title = QLabel("线性频响")
        graph_title.setObjectName("PluginSectionTitle")
        top.addWidget(graph_title)
        top.addStretch(1)
        self.max_lift_label = QLabel("最大线性提升 +0.00 dB")
        self.max_lift_label.setObjectName("DeviceValueLabel")
        top.addWidget(self.max_lift_label)
        right_layout.addLayout(top)
        self.curve_graph = DeviceCurveGraph()
        right_layout.addWidget(self.curve_graph, 1)
        self.curve_note = QLabel("20 Hz–20 kHz 对数坐标；虚线为当前段，实线为全链。仅线性部分，不含谐波饱和。")
        self.curve_note.setObjectName("PluginHint")
        self.curve_note.setWordWrap(True)
        right_layout.addWidget(self.curve_note)

        lower_layout.addWidget(left, 0)
        lower_layout.addWidget(right, 1)
        self.param_scroll.setWidget(lower)
        root.addWidget(self.param_scroll, 1)

    def _build_footer(self, root: QVBoxLayout) -> None:
        self.compare_label = QLabel("")
        self.compare_label.setObjectName("PluginDirty")
        self.compare_label.setVisible(False)
        root.addWidget(self.compare_label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        global_label = QLabel("整体染色")
        global_label.setObjectName("PluginFieldLabel")
        row.addWidget(global_label)
        self.global_slider = QSlider(Qt.Horizontal)
        self.global_slider.setObjectName("DeviceGlobalSlider")
        self.global_slider.setRange(0, 150)
        self.global_slider.setSingleStep(1)
        self.global_slider.setPageStep(10)
        self.global_slider.setMinimumWidth(150)
        self.global_slider.setMaximumWidth(230)
        self.global_slider.valueChanged.connect(self._on_global_changed)
        row.addWidget(self.global_slider)
        self.global_spin = TriangleSpinBox()
        self.global_spin.setObjectName("DeviceGlobalSpin")
        self.global_spin.setRange(0, 150)
        self.global_spin.setSingleStep(1)
        self.global_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.global_spin.setFixedWidth(72)
        self.global_spin.setKeyboardTracking(False)
        self.global_spin.setToolTip("整体染色 0–150%，保留原有上限；可直接输入或逐格调整")
        self.global_spin.setAccessibleName("整体染色")
        self.global_spin.valueChanged.connect(self._on_global_spin_changed)
        row.addWidget(self.global_spin)
        row.addStretch(1)
        self.dirty_label = QLabel("有未应用修改")
        self.dirty_label.setObjectName("PluginDirty")
        self.dirty_label.setVisible(False)
        row.addWidget(self.dirty_label)
        self.save_state_label = QLabel("")
        self.save_state_label.setObjectName("PluginMuted")
        row.addWidget(self.save_state_label)
        self.restore_button = QPushButton("恢复")
        self.restore_button.setObjectName("GhostButton")
        self.restore_button.clicked.connect(self.restore_applied)
        row.addWidget(self.restore_button)
        self.compare_chain_button = QPushButton("整链直通对比")
        self.compare_chain_button.setCheckable(True)
        self.compare_chain_button.clicked.connect(self._on_compare_chain_clicked)
        row.addWidget(self.compare_chain_button)
        self.compare_stage_button = QPushButton("只对比当前段")
        self.compare_stage_button.setCheckable(True)
        self.compare_stage_button.clicked.connect(self._on_compare_stage_clicked)
        row.addWidget(self.compare_stage_button)
        self.apply_button = QPushButton("应用")
        self.apply_button.setObjectName("AccentButton")
        self.apply_button.clicked.connect(self._on_apply_clicked)
        row.addWidget(self.apply_button)
        root.addLayout(row)

    # selection / draft ----------------------------------------------------

    @property
    def applied_chain(self) -> DeviceChainSettings:
        return self.store.applied_chain

    @property
    def draft_chain(self) -> DeviceChainSettings:
        return self._draft

    @property
    def selected_slot(self) -> str:
        return self._selected_slot

    @property
    def selected_preset_id(self) -> str | None:
        return self._selected_preset_id

    @property
    def dirty(self) -> bool:
        return self._draft != self.store.applied_chain

    @property
    def compare_mode(self) -> str:
        return self._compare_mode

    @property
    def compare_slot(self) -> str | None:
        return self._compare_slot

    def set_sample_rate(self, sample_rate: int) -> None:
        try:
            rate = int(sample_rate)
        except (TypeError, ValueError):
            return
        if rate > 0 and rate != self._sample_rate:
            self._sample_rate = rate
            self._update_curve()

    def effective_chain_for_render(self) -> DeviceChainSettings:
        chain = self.store.applied_chain
        if self._compare_mode == "chain":
            return replace(chain, enabled=False)
        if self._compare_mode == "stage" and self._compare_slot:
            slot = chain.slot(self._compare_slot)
            return chain.with_slot(self._compare_slot, replace(slot, bypassed=True))
        return chain

    def card_status(self) -> tuple[str, bool]:
        chain = self.store.applied_chain
        if self._compare_mode == "chain":
            return "直通对比中", True
        if self._compare_mode == "stage" and self._compare_slot:
            return f"对比当前段：{SLOT_LABELS[self._compare_slot]}", True
        if not device_chain_has_effect(chain, self.catalog):
            return "未启用", False
        preset = self.store.preset(self.store.active_preset_id)
        label = preset.name if preset is not None and preset.chain == chain else "自定义"
        return f"已启用：{label}", True

    # data loading ---------------------------------------------------------

    def _preset_for(self, preset_id: str | None):
        return self.store.preset(preset_id) if preset_id else None

    def _rebuild_preset_combo(self) -> None:
        self._syncing = True
        try:
            self.preset_combo.clear()
            for preset in self.store.builtin:
                self.preset_combo.addItem(f"内置：{preset.name}", preset.id)
            for preset in self.store.custom_presets:
                self.preset_combo.addItem(f"自建：{preset.name}", preset.id)
            if self._preset_for(self._preset_origin_id) is None:
                self._preset_origin_id = None
            if self._preset_for(self._selected_preset_id) is None:
                self._selected_preset_id = None
            # “自定义” is always available so a user can leave a saved
            # preset without discarding the current draft.  It is the
            # explicit no-preset state rather than another named preset.
            self.preset_combo.addItem("自定义", CUSTOM_PRESET_ID)
            index = self.preset_combo.findData(self._selected_preset_id or CUSTOM_PRESET_ID)
            if index < 0:
                index = self.preset_combo.findData(CUSTOM_PRESET_ID)
                self._selected_preset_id = None
            self.preset_combo.setCurrentIndex(index)
        finally:
            self._syncing = False

    def _item_for_slot(self, slot_name: str) -> DeviceItem:
        slot = self._draft.slot(slot_name)
        item = self.catalog.get(slot.item_id)
        if item is None or item.slot != slot_name:
            item = self.catalog.default_item(slot_name)
        return item

    def _rebuild_selector_options(self) -> None:
        slot_name = self._selected_slot
        slot = self._draft.slot(slot_name)
        amp = slot_name == "amp"
        self.amp_panel.setVisible(amp)
        self.selector_label.setVisible(not amp)
        self.selector_combo.setVisible(not amp)
        was_syncing = self._syncing
        self._syncing = True
        try:
            self.selector_combo.clear()
            if amp:
                values = self._amp_values(slot)
                for combo, choices, value in zip(self.amp_combos, options_for(*values[:3]), values):
                    combo.clear()
                    for key, text in choices.items():
                        combo.addItem(text, key)
                    combo.setCurrentIndex(combo.findData(value))
                    combo.setEnabled(len(choices) > 1)
                    combo.setToolTip(combo.currentText() + ("\n" + OUTPUT_HELP if combo is self.amp_combos[3] else ""))
                return
            for item in self.catalog.options(slot_name):
                self.selector_combo.addItem(item.name, item.id)
            self.selector_combo.setCurrentIndex(self.selector_combo.findData(slot.item_id))
        finally:
            self._syncing = was_syncing

    @staticmethod
    def _amp_values(slot: DeviceSlotSettings):
        return resolve_amp(slot.item_id, slot.amp_mode, slot.amp_family, slot.amp_part, slot.amp_output)

    def _sync_card(self, slot_name: str, *, item_changed: bool = True) -> None:
        slot = self._draft.slot(slot_name)
        card = self.cards[slot_name]
        item = self.catalog.get(slot.item_id)
        if item is None or item.slot != slot_name:
            item = self.catalog.default_item(slot_name)
        if item_changed or card._item is None or card._item.id != item.id:
            card.set_item(item)
            if slot_name == "amp":
                values = self._amp_values(slot)
                titles = [d[v] for d, v in zip(options_for(*values[:3]), values)]
                if values[0] != "reference":
                    if values[2] == "default":
                        title = titles[0].split(" · ")[0] + " · " + titles[1].replace("分立 ", "")
                    else:
                        title = titles[2].split(" · ")[0]
                    card.name_label.setText(card.name_label.fontMetrics().elidedText(title, Qt.ElideRight, 108))
                summary = " → ".join(titles)
                card.name_label.setToolTip(summary)
                card.artwork.setToolTip(summary + "\n双击或再次单击选择工作类别")
                card.setAccessibleName("耳放：" + summary)
        card.set_state(slot)
        card.set_selected(slot_name == self._selected_slot)

    def _sync_all_from_draft(self) -> None:
        self._syncing = True
        try:
            for slot_name in DEVICE_SLOTS:
                self._sync_card(slot_name)
            self._set_intensity_controls(
                int(round(self._draft.slot(self._selected_slot).intensity * 100))
            )
            self._set_global_controls(int(round(self._draft.global_strength * 100)))
            self._sync_selected_details()
        finally:
            self._syncing = False
        self._update_curve()
        self._refresh_dirty_state()

    def _sync_selected_details(self) -> None:
        slot_name = self._selected_slot
        slot = self._draft.slot(slot_name)
        item = self._item_for_slot(slot_name)
        self.slot_heading.setText(f"当前段：{SLOT_LABELS[slot_name]}")
        self._rebuild_selector_options()
        was = self._syncing
        self._syncing = True
        try:
            self._set_intensity_controls(int(round(slot.intensity * 100)))
            for spin, value in zip(self.trim_spins, (slot.low_trim_db, slot.mid_trim_db, slot.high_trim_db)):
                spin.setValue(float(value))
        finally:
            self._syncing = was
        self.selector_meta.setVisible(slot_name != "amp")
        if slot_name == "amp":
            output = self.amp_combos[3].currentData()
            hint = {
                "otl_cap": "无输出变压器，使用电容隔直。",
                "otl_ocl": "直接耦合：无输出变压器，也无输出电容。",
                "transformer": "使用输出变压器耦合，模拟轻微的频带与饱和变化。",
                "btl": "桥接两端反相驱动负载，采用直接耦合。",
                "lc_btl": "开关功率级采用桥接输出与 LC 滤波。",
                "lc_half": "半桥输出经 LC 滤波，再用电容隔直。",
            }.get(output, "OTL 指无输出变压器，OCL 指无输出电容。")
            self.selector_desc.setText(hint)
        else:
            self.selector_desc.setText(item.description)
            self.selector_meta.setText(self._item_meta(item))
        self.creative_badge.setVisible(bool(item.creative_micro_eq))

    def _item_meta(self, item: DeviceItem) -> str:
        parts: list[str] = []
        if item.amp_class or item.amp_device:
            if item.amp_class:
                parts.append(f"结构类别：{item.amp_class}")
            if item.amp_device:
                parts.append(f"器件：{item.amp_device}")
        if item.h2_percent > 0.0 or item.h3_percent > 0.0:
            parts.append(f"饱和（满强度）：H2 {item.h2_percent:.2f}%，H3 {item.h3_percent:.2f}%")
        else:
            parts.append("线性 EQ（无谐波饱和）")
        return "，".join(parts)

    # draft mutations ------------------------------------------------------

    def _enable_draft(self) -> DeviceChainSettings:
        if not self._draft.enabled:
            self._draft = replace(self._draft, enabled=True)
        return self._draft

    def _draft_changed(self) -> None:
        self._enable_draft()
        selected = self._preset_for(self._selected_preset_id)
        if selected is not None and self._draft != selected.chain:
            # Editing any value detaches the draft from the named preset.
            # Keep its source id separately so "还原" can still return to
            # the saved values without losing the ability to save a new
            # custom preset.
            self._preset_origin_id = selected.id
            self._selected_preset_id = None
            self._rebuild_preset_combo()
        self._update_curve()
        self._refresh_dirty_state()

    def _on_card_selected(self, slot_name: str) -> None:
        self._armed_slot = None
        if slot_name == self._selected_slot:
            return
        self._selected_slot = slot_name
        self._syncing = True
        try:
            for name, card in self.cards.items():
                card.set_selected(name == slot_name)
            self._sync_selected_details()
        finally:
            self._syncing = False
        self._update_curve()
        if self._compare_mode == "stage":
            self._compare_slot = slot_name
            self._show_compare_label()
            self.compare_changed.emit("stage", slot_name)
            self.state_changed.emit()

    def _on_card_icon_clicked(self, slot_name: str) -> None:
        """First click opens settings; a second click opens the gear chooser."""

        self.cards[slot_name].setFocus(Qt.FocusReason.MouseFocusReason)
        if self._armed_slot == slot_name:
            self._open_device_chooser(slot_name)
            return
        self._on_card_selected(slot_name)
        self._armed_slot = slot_name

    def _open_device_chooser(self, slot_name: str) -> None:
        self._on_card_selected(slot_name)
        chooser = self.amp_combos[0] if slot_name == "amp" else self.selector_combo
        if chooser.isEnabled() and not chooser.view().isVisible():
            self.param_scroll.ensureWidgetVisible(chooser)
            chooser.setFocus(Qt.FocusReason.MouseFocusReason)
            chooser.showPopup()

    def _on_card_edited(self, slot_name: str) -> None:
        if self._syncing:
            return
        card = self.cards[slot_name]
        item = card._item
        if item is None:
            return
        old = self._draft.slot(slot_name)
        new = replace(old, item_id=item.id, intensity=card.slot_value().intensity, bypassed=card.slot_value().bypassed)
        self._draft = self._draft.with_slot(slot_name, new)
        if slot_name == self._selected_slot:
            self._syncing = True
            try:
                self._set_intensity_controls(int(round(new.intensity * 100)))
            finally:
                self._syncing = False
        self._draft_changed()

    def _on_selector_changed(self, _index: int) -> None:
        if self._syncing:
            return
        item_id = str(self.selector_combo.currentData() or "")
        item = self.catalog.get(item_id)
        if item is None or item.slot != self._selected_slot:
            return
        old = self._draft.slot(self._selected_slot)
        if old.item_id == item_id:
            return
        new = replace(
            old,
            item_id=item_id,
            low_trim_db=0.0,
            mid_trim_db=0.0,
            high_trim_db=0.0,
        )
        self._draft = self._draft.with_slot(self._selected_slot, new)
        self._syncing = True
        try:
            self._sync_card(self._selected_slot)
            for spin in self.trim_spins:
                spin.setValue(0.0)
        finally:
            self._syncing = False
        self.selector_desc.setText(item.description)
        self.selector_meta.setText(self._item_meta(item))
        self.creative_badge.setVisible(bool(item.creative_micro_eq))
        self._draft_changed()

    def _set_intensity_controls(self, value: int) -> None:
        value = max(0, min(100, int(value)))
        for widget in (self.intensity_slider, self.intensity_spin):
            blocked = widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(blocked)

    def _set_global_controls(self, value: int) -> None:
        value = max(0, min(150, int(value)))
        for widget in (self.global_slider, self.global_spin):
            blocked = widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(blocked)

    def _on_intensity_slider_changed(self, value: int) -> None:
        self._set_intensity_controls(value)
        self._apply_intensity_value(value)

    def _on_intensity_spin_changed(self, value: int) -> None:
        self._set_intensity_controls(value)
        self._apply_intensity_value(value)

    def _apply_intensity_value(self, value: int) -> None:
        if self._syncing:
            return
        slot_name = self._selected_slot
        old = self._draft.slot(slot_name)
        self._draft = self._draft.with_slot(slot_name, replace(old, intensity=float(value) / 100.0))
        self._syncing = True
        try:
            self._sync_card(slot_name)
        finally:
            self._syncing = False
        self._draft_changed()

    def _on_trim_changed(self, _value: float) -> None:
        if self._syncing:
            return
        slot_name = self._selected_slot
        old = self._draft.slot(slot_name)
        new = replace(
            old,
            low_trim_db=float(self.trim_spins[0].value()),
            mid_trim_db=float(self.trim_spins[1].value()),
            high_trim_db=float(self.trim_spins[2].value()),
        )
        self._draft = self._draft.with_slot(slot_name, new)
        self._draft_changed()

    def _on_global_changed(self, value: int) -> None:
        self._set_global_controls(value)
        self._apply_global_value(value)

    def _on_global_spin_changed(self, value: int) -> None:
        self._set_global_controls(value)
        self._apply_global_value(value)

    def _apply_global_value(self, value: int) -> None:
        if self._syncing:
            return
        self._draft = replace(self._draft, global_strength=float(value) / 100.0)
        self._draft_changed()

    def _on_amp_changed(self, _index: int) -> None:
        if self._syncing or self._selected_slot != "amp":
            return
        old = self._draft.slot("amp")
        keys = [combo.currentData() for combo in self.amp_combos]
        mode, family, part, output, item_id = resolve_amp(old.item_id, *keys)
        new = replace(old, item_id=item_id, amp_mode=mode, amp_family=family,
                      amp_part=part, amp_output=output)
        self._draft = self._draft.with_slot("amp", new)
        self._sync_card("amp")
        self._sync_selected_details()
        self._draft_changed()

    def _on_preset_combo_changed(self, _index: int) -> None:
        if self._syncing:
            return
        preset_id = self.preset_combo.currentData()
        if preset_id == CUSTOM_PRESET_ID or not preset_id:
            self._selected_preset_id = None
            # An explicit choice of "自定义" is a deliberate detach.  There
            # is no longer a named origin for "还原" to return to.
            self._preset_origin_id = None
        else:
            preset = self.store.preset(str(preset_id))
            if preset is None:
                return
            self._selected_preset_id = preset.id
            self._preset_origin_id = preset.id
            self._draft = preset.chain
        self._sync_all_from_draft()

    # curve / dirty --------------------------------------------------------

    def _update_curve(self) -> None:
        freqs = np.geomspace(20.0, 20000.0, 384)
        # Above Nyquist of a low-rate output device the digital biquad curve
        # is not a meaningful display; project rates are >= 44.1 kHz.
        selected = slot_curve_db(
            self._selected_slot, self._draft, self._sample_rate, freqs, self.catalog
        )
        full = device_chain_curve_db(self._draft, self._sample_rate, freqs, self.catalog)
        self.curve_graph.set_curves(
            freqs, selected, full, SLOT_LABELS[self._selected_slot]
        )
        self.max_lift_label.setText(
            f"最大线性提升 +{maximum_linear_lift_db(full):.2f} dB"
        )

    def _refresh_dirty_state(self) -> None:
        dirty = self.dirty
        self.dirty_label.setVisible(dirty)
        self.apply_button.setEnabled(dirty)
        self.restore_button.setEnabled(dirty)
        preset = self._preset_for(self._selected_preset_id)
        modified = preset is None or self._draft != preset.chain
        origin = self._preset_for(self._preset_origin_id)
        self.revert_preset_button.setEnabled(origin is not None and self._draft != origin.chain)
        self.rename_button.setEnabled(preset is not None and not preset.builtin)
        self.delete_button.setEnabled(preset is not None and not preset.builtin)
        self.preset_readonly.setVisible(preset is not None and preset.builtin)
        if preset is None:
            self.save_state_label.setText("自定义搭配，另存后保留")
        elif modified:
            self.save_state_label.setText("搭配已修改，另存后保留")
        else:
            self.save_state_label.setText("")
        self._refresh_compare_enabled()

    def _refresh_compare_enabled(self) -> None:
        enabled = device_chain_has_effect(self.store.applied_chain, self.catalog)
        self.compare_chain_button.setEnabled(enabled)
        self.compare_stage_button.setEnabled(enabled)
        if not enabled and self._compare_mode != "off":
            self._set_compare("off", None, emit=True)

    # presets and persistence ---------------------------------------------

    def _on_new_clicked(self) -> None:
        if self.dirty:
            answer = QMessageBox.question(
                self.window(),
                "新建搭配",
                "当前有未应用修改，新建会清空草稿。继续吗？",
            )
            if answer != QMessageBox.Yes:
                return
        self.new_draft()

    def new_draft(self) -> None:
        self.stop_compare(emit=True)
        self._selected_preset_id = None
        self._preset_origin_id = None
        self._draft = default_chain(enabled=False)
        self._rebuild_preset_combo()
        self._sync_all_from_draft()

    def _on_save_as_clicked(self) -> None:
        name, accepted = ask_text(
            self.window(), "另存搭配", "搭配名称", self.store.suggest_custom_name()
        )
        if not accepted:
            return
        try:
            self.save_as(name)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self.window(), "无法另存搭配", str(exc))

    def save_as(self, name: str) -> None:
        preset = self.store.add_custom(name, self._draft)
        self._selected_preset_id = preset.id
        self._preset_origin_id = preset.id
        self._rebuild_preset_combo()
        self._sync_all_from_draft()
        self.state_changed.emit()

    def _on_rename_clicked(self) -> None:
        preset = self._preset_for(self._selected_preset_id)
        if preset is None or preset.builtin:
            return
        name, accepted = ask_text(
            self.window(), "重命名搭配", "搭配名称", preset.name
        )
        if not accepted:
            return
        try:
            self.rename_selected(name)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self.window(), "无法重命名", str(exc))

    def rename_selected(self, name: str) -> None:
        if self._selected_preset_id is None:
            raise ValueError("当前没有可重命名的自建搭配")
        self.store.rename_custom(self._selected_preset_id, name)
        self._preset_origin_id = self._selected_preset_id
        self._rebuild_preset_combo()
        self._refresh_dirty_state()
        self.state_changed.emit()

    def _on_delete_clicked(self) -> None:
        preset = self._preset_for(self._selected_preset_id)
        if preset is None or preset.builtin:
            return
        answer = QMessageBox.question(
            self.window(),
            "删除自建搭配",
            f"确定删除自建搭配「{preset.name}」吗？当前已应用的声音不会自动改变。",
        )
        if answer != QMessageBox.Yes:
            return
        try:
            self.delete_selected()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self.window(), "无法删除", str(exc))

    def delete_selected(self) -> None:
        if self._selected_preset_id is None:
            raise ValueError("当前没有可删除的自建搭配")
        self.store.delete_custom(self._selected_preset_id)
        self._selected_preset_id = None
        self._preset_origin_id = None
        self._rebuild_preset_combo()
        self._refresh_dirty_state()
        self.state_changed.emit()

    def revert_to_preset(self) -> None:
        preset = self._preset_for(self._preset_origin_id or self._selected_preset_id)
        if preset is None:
            return
        self.stop_compare(emit=True)
        self._draft = preset.chain
        self._selected_preset_id = preset.id
        self._preset_origin_id = preset.id
        self._rebuild_preset_combo()
        self._sync_all_from_draft()

    def restore_applied(self) -> None:
        self.stop_compare(emit=True)
        self._draft = self.store.applied_chain
        active_id = self.store.active_preset_id
        active_preset = self.store.preset(active_id) if active_id else None
        self._preset_origin_id = active_id if active_preset is not None else None
        self._selected_preset_id = (
            active_id
            if active_preset is not None and active_preset.chain == self._draft
            else None
        )
        self._rebuild_preset_combo()
        self._sync_all_from_draft()

    # apply and compare ----------------------------------------------------

    def _on_apply_clicked(self) -> None:
        try:
            self.apply_draft()
        except OSError as exc:
            QMessageBox.warning(self.window(), "无法保存器材模拟", f"写入配置失败：{exc}")

    def apply_draft(self) -> None:
        """Persist the current draft as the applied chain and request a render."""

        if self._compare_mode != "off":
            self._set_compare("off", None, emit=False)
        self.store.set_applied(self._draft, self._selected_preset_id)
        self._sync_all_from_draft()
        self.state_changed.emit()
        self.apply_requested.emit(self._draft)

    def _set_compare(self, mode: str, slot: str | None, *, emit: bool) -> bool:
        if mode not in {"off", "chain", "stage"}:
            return False
        if mode == "chain":
            slot = None
        elif mode == "stage":
            if slot not in DEVICE_SLOTS:
                slot = self._selected_slot
            if not device_chain_has_effect(self.store.applied_chain, self.catalog):
                return False
        else:
            slot = None
        changed = mode != self._compare_mode or slot != self._compare_slot
        if not changed:
            return False
        self._compare_mode = mode
        self._compare_slot = slot
        self._syncing = True
        try:
            self.compare_chain_button.setChecked(mode == "chain")
            self.compare_stage_button.setChecked(mode == "stage")
        finally:
            self._syncing = False
        self._show_compare_label()
        if emit:
            self.compare_changed.emit(mode, slot)
            self.state_changed.emit()
        return True

    def stop_compare(self, *, emit: bool = True) -> None:
        if self._compare_mode != "off":
            self._set_compare("off", None, emit=emit)

    def _show_compare_label(self) -> None:
        if self._compare_mode == "chain":
            text = "临时对比中：整链直通，其它效果和设置保持不变；退出即恢复已应用器材链。"
        elif self._compare_mode == "stage" and self._compare_slot:
            text = (
                f"临时对比中：只旁路「{SLOT_LABELS[self._compare_slot]}」，"
                "其余五段保持已应用状态；退出即恢复。"
            )
        else:
            text = ""
        self.compare_label.setText(text)
        self.compare_label.setVisible(bool(text))

    def _on_compare_chain_clicked(self, checked: bool) -> None:
        if self._syncing:
            return
        if checked:
            self._set_compare("chain", None, emit=True)
        elif self._compare_mode == "chain":
            self._set_compare("off", None, emit=True)
        else:
            self.compare_chain_button.setChecked(False)

    def _on_compare_stage_clicked(self, checked: bool) -> None:
        if self._syncing:
            return
        if checked:
            self._set_compare("stage", self._selected_slot, emit=True)
        elif self._compare_mode == "stage":
            self._set_compare("off", None, emit=True)
        else:
            self.compare_stage_button.setChecked(False)
