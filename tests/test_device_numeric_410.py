from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from merodita.device_catalog import DEVICE_SLOTS
from merodita.ui.device_page import DeviceSimulationPage
from merodita.ui.theme import STYLE_OPTIONS, THEME_OPTIONS, build_style_sheet


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _page(tmp_path: Path) -> DeviceSimulationPage:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.show()
    app.processEvents()
    return page


def test_all_device_card_sliders_have_0_to_100_direct_input_and_step_controls(
    tmp_path: Path,
) -> None:
    app = _app()
    page = _page(tmp_path)
    try:
        for slot_name in DEVICE_SLOTS:
            card = page.cards[slot_name]
            spin = card.value_spin
            assert spin.minimum() == 0 and spin.maximum() == 100
            assert spin.singleStep() == 1 and spin.suffix() == ""
            assert card.slider.minimum() == 0 and card.slider.maximum() == 100
            assert card.slider.singleStep() == 1

        card = page.cards["source"]
        spin = card.value_spin
        spin.setValue(37)
        app.processEvents()
        assert card.slider.value() == 37
        assert page.draft_chain.slot("source").intensity == 0.37
        assert page.selected_preset_id is None

        card.slider.setValue(64)
        app.processEvents()
        assert spin.value() == 64
        assert card.slot_value().intensity == 0.64

        # Entering text directly commits the same integer value as the slider.
        editor = spin.lineEdit()
        editor.setFocus()
        editor.selectAll()
        QTest.keyClicks(editor, "83")
        spin.interpretText()
        app.processEvents()
        assert spin.value() == 83 and card.slider.value() == 83
        assert page.draft_chain.slot("source").intensity == 0.83

        spin.setValue(101)
        assert spin.value() == card.slider.value() == 100
        spin.setValue(-8)
        assert spin.value() == card.slider.value() == 0
    finally:
        page.deleteLater()
        app.processEvents()


def test_selected_intensity_and_global_tint_have_synced_numeric_inputs(
    tmp_path: Path,
) -> None:
    app = _app()
    page = _page(tmp_path)
    try:
        page._on_card_selected("dac")
        assert page.intensity_spin.minimum() == 0
        assert page.intensity_spin.maximum() == 100
        assert page.intensity_spin.singleStep() == 1
        assert page.intensity_spin.suffix() == ""
        page.intensity_spin.setValue(42)
        app.processEvents()
        assert page.intensity_slider.value() == 42
        assert page.draft_chain.slot("dac").intensity == 0.42
        page.intensity_slider.setValue(19)
        app.processEvents()
        assert page.intensity_spin.value() == 19
        assert page.draft_chain.slot("dac").intensity == 0.19

        # The overall tint keeps its existing 0–150 capability and gets a
        # matching direct input and one-percent steps.
        assert page.global_spin.minimum() == 0
        assert page.global_spin.maximum() == 150
        assert page.global_spin.singleStep() == 1
        assert page.global_spin.suffix() == ""
        page.global_spin.setValue(127)
        app.processEvents()
        assert page.global_slider.value() == 127
        assert page.draft_chain.global_strength == 1.27
        page.global_slider.setValue(80)
        app.processEvents()
        assert page.global_spin.value() == 80
        assert page.draft_chain.global_strength == 0.8

        editor = page.global_spin.lineEdit()
        editor.setFocus()
        editor.selectAll()
        QTest.keyClicks(editor, "100")
        page.global_spin.interpretText()
        app.processEvents()
        assert page.global_spin.value() == page.global_slider.value() == 100
        assert page.draft_chain.global_strength == 1.0
    finally:
        page.deleteLater()
        app.processEvents()


def test_device_numeric_inputs_are_styled_for_every_theme_and_layout() -> None:
    for style, _label in STYLE_OPTIONS:
        for theme, _theme_label in THEME_OPTIONS:
            sheet = build_style_sheet("Microsoft YaHei UI", 13, theme, style)
            assert "QSpinBox#DeviceCardSpin" in sheet
            assert "QSpinBox#DeviceIntensitySpin" in sheet
            assert "QSpinBox#DeviceGlobalSpin" in sheet
