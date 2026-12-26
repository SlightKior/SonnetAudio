"""右侧边栏的手动 16 段 PEQ 面板。"""

from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..manual_eq import (
    BAND_COUNT,
    FILTER_TYPES,
    GAIN_MAX_DB,
    GAIN_MIN_DB,
    PREAMP_MAX_DB,
    PREAMP_MIN_DB,
    Q_MAX,
    Q_MIN,
    ManualEq,
    PeqBand,
    default_manual_eq,
)
from .theme import style_combo_popup
from .widgets import TriangleDoubleSpinBox


class ManualEqPanel(QFrame):
    eq_changed = Signal(object)

    def __init__(self, eq: ManualEq | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._updating = True
        self._bands: list[PeqBand] = list((eq or default_manual_eq()).bands)
        self._band_rows: list[
            tuple[QLabel, QComboBox, TriangleDoubleSpinBox, TriangleDoubleSpinBox]
        ] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(320)
        self._timer.timeout.connect(self._emit_eq)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        title = QLabel("手动 EQ")
        title.setObjectName("SideTitle")
        header.addWidget(title)
        hint = QLabel("16 段 PEQ")
        hint.setObjectName("SideMuted")
        header.addWidget(hint)
        header.addStretch(1)
        self.enabled_check = QCheckBox("生效")
        self.enabled_check.setToolTip("关闭后手动 EQ 整体旁路，仍保留参数")
        self.enabled_check.toggled.connect(self._on_changed)
        header.addWidget(self.enabled_check)
        self.toggle_button = QPushButton("展开")
        self.toggle_button.setObjectName("GhostButton")
        self.toggle_button.setCheckable(True)
        self.toggle_button.toggled.connect(self.set_expanded)
        header.addWidget(self.toggle_button)
        layout.addLayout(header)

        self.content = QFrame()
        self.content.setObjectName("ManualEqContent")
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(7)

        preamp_row = QHBoxLayout()
        preamp_row.setSpacing(7)
        preamp_label = QLabel("预增益")
        preamp_label.setObjectName("SideMuted")
        preamp_row.addWidget(preamp_label)
        self.preamp_spin = TriangleDoubleSpinBox()
        self.preamp_spin.setRange(PREAMP_MIN_DB, PREAMP_MAX_DB)
        self.preamp_spin.setDecimals(1)
        self.preamp_spin.setSingleStep(0.5)
        self.preamp_spin.setKeyboardTracking(False)
        self.preamp_spin.setSuffix(" dB")
        self.preamp_spin.setToolTip("在均衡器之前整体衰减或提升，留出增益余量")
        self.preamp_spin.valueChanged.connect(self._on_changed)
        preamp_row.addWidget(self.preamp_spin, 1)
        reset_button = QPushButton("重置")
        reset_button.setObjectName("GhostButton")
        reset_button.clicked.connect(self.reset_defaults)
        preamp_row.addWidget(reset_button)
        content_layout.addLayout(preamp_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        for column, text in enumerate(("频点", "类型", "增益 dB", "Q")):
            label = QLabel(text)
            label.setObjectName("SideMuted")
            grid.addWidget(label, 0, column)
        for index in range(BAND_COUNT):
            frequency = QLabel("")
            frequency.setObjectName("SideMuted")
            frequency.setMinimumWidth(52)
            grid.addWidget(frequency, index + 1, 0)
            type_combo = QComboBox()
            for key, label in FILTER_TYPES:
                type_combo.addItem(label, key)
            type_combo.setMinimumWidth(80)
            style_combo_popup(type_combo)
            type_combo.currentIndexChanged.connect(self._on_changed)
            grid.addWidget(type_combo, index + 1, 1)
            gain_spin = TriangleDoubleSpinBox()
            gain_spin.setRange(GAIN_MIN_DB, GAIN_MAX_DB)
            gain_spin.setDecimals(1)
            gain_spin.setSingleStep(0.5)
            gain_spin.setKeyboardTracking(False)
            gain_spin.setFixedWidth(62)
            gain_spin.setToolTip("增益（dB）")
            gain_spin.valueChanged.connect(self._on_changed)
            grid.addWidget(gain_spin, index + 1, 2)
            q_spin = TriangleDoubleSpinBox()
            q_spin.setRange(Q_MIN, Q_MAX)
            q_spin.setDecimals(2)
            q_spin.setSingleStep(0.1)
            q_spin.setKeyboardTracking(False)
            q_spin.setFixedWidth(58)
            q_spin.setToolTip("Q 品质因数")
            q_spin.valueChanged.connect(self._on_changed)
            grid.addWidget(q_spin, index + 1, 3)
            self._band_rows.append((frequency, type_combo, gain_spin, q_spin))
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)
        content_layout.addLayout(grid)

        note = QLabel("补偿之后叠加的手动均衡会参与等响度匹配；A/B 原声始终播放未处理的原声。")
        note.setObjectName("DialogMuted")
        note.setWordWrap(True)
        content_layout.addWidget(note)
        layout.addWidget(self.content)
        self.set_expanded(False)
        self.set_eq(eq or default_manual_eq())

    def set_expanded(self, expanded: bool) -> None:
        self.content.setVisible(bool(expanded))
        self.toggle_button.setText("收起" if expanded else "展开")

    def _on_changed(self, *_args) -> None:
        if self._updating:
            return
        self._timer.start()

    def _emit_eq(self) -> None:
        self.eq_changed.emit(self.current_eq())

    def set_eq(self, eq: ManualEq) -> None:
        self._updating = True
        self._timer.stop()
        self.enabled_check.setChecked(bool(eq.enabled))
        self.preamp_spin.setValue(float(eq.preamp_db))
        bands = list(eq.bands)
        while len(bands) < BAND_COUNT:
            bands.append(default_manual_eq().bands[len(bands)])
        self._bands = bands[:BAND_COUNT]
        for (label, type_combo, gain_spin, q_spin), band in zip(
            self._band_rows, self._bands
        ):
            label.setText(f"{band.frequency_hz:g} Hz")
            index = type_combo.findData(band.filter_type)
            type_combo.setCurrentIndex(index if index >= 0 else 0)
            gain_spin.setValue(float(band.gain_db))
            q_spin.setValue(float(band.q))
        self._updating = False

    def current_eq(self) -> ManualEq:
        bands: list[PeqBand] = []
        for index, (_label, type_combo, gain_spin, q_spin) in enumerate(self._band_rows):
            base = self._bands[index]
            bands.append(
                PeqBand(
                    frequency_hz=base.frequency_hz,
                    gain_db=float(gain_spin.value()),
                    q=float(q_spin.value()),
                    filter_type=str(type_combo.currentData() or "peak"),
                )
            )
        return ManualEq(
            enabled=bool(self.enabled_check.isChecked()),
            preamp_db=float(self.preamp_spin.value()),
            bands=tuple(bands),
        )

    def reset_defaults(self) -> None:
        self.set_eq(default_manual_eq())
        self._timer.start()
