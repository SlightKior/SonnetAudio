from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from merodita.audio_fx import load_audio_fx
from merodita.db import Repository
from merodita.library import LibraryService
from merodita.paths import AppPaths
from merodita.ui import main_window as ui
from merodita.ui.theme import build_style_sheet


def _window(tmp_path):
    app = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.show()
    app.processEvents()
    return app, paths, repo, win


def test_plugins_replace_legacy_effect_buttons_and_switch_main_views(tmp_path) -> None:
    app, paths, repo, win = _window(tmp_path)
    try:
        assert not hasattr(win, "top_crossfeed_button")
        assert not hasattr(win, "top_reverb_button")
        assert win.top_plugins_button.text() == "插件"
        assert win.content_stack.currentWidget() is win.player_page

        win.top_plugins_button.click()
        app.processEvents()
        workspace = win.plugin_workspace
        assert win.content_stack.currentWidget() is workspace
        assert win.top_plugins_button.isChecked()
        assert win.top_add_button.isHidden()
        # Library and settings remain available in the top bar so the user
        # can jump directly between in-window pages.
        assert not win.top_library_button.isHidden()
        assert not win.top_settings_button.isHidden()
        assert win.sidebar_toggle_button.isHidden()
        assert [card.title_label.text() for card in workspace._cards] == [
            "Crossfeed",
            "场景混响",
            "器材模拟",
            "环境声",
        ]
        assert [card.status_label.text() for card in workspace._cards][-2:] == [
            "未启用",
            "即将推出",
        ]
        assert card_title(workspace._cards[2]) == "器材模拟"
        assert workspace.device_page.applied_chain.enabled is False
        assert len(workspace.pages) == 4
        assert workspace.selected_plugin == "crossfeed"

        workspace.select_plugin(1)
        app.processEvents()
        assert workspace.selected_plugin == "reverb"
        assert not win.plugin_workspace.crossfeed_page.isVisible()
        assert win.plugin_workspace.reverb_page.isVisible()
        workspace.select_plugin(2)
        assert workspace.selected_plugin == "equipment"
        workspace.select_plugin(3)
        assert workspace.selected_plugin == "ambient"

        win.top_plugins_button.click()
        app.processEvents()
        assert win.content_stack.currentWidget() is win.player_page
        assert not win.top_plugins_button.isChecked()
        assert not win.top_add_button.isHidden()
        assert win._plugin_mode is False
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def card_title(card) -> str:
    return card.title_label.text()


def test_crossfeed_page_applies_manual_values_and_reset_restores_applied(tmp_path) -> None:
    app, paths, repo, win = _window(tmp_path)
    try:
        win.top_plugins_button.click()
        page = win.plugin_workspace.crossfeed_page
        assert not page.apply_button.isEnabled()
        assert not page.level_spin.isEnabled()

        page.preset_combo.setCurrentIndex(page.preset_combo.findData("manual"))
        assert page.level_spin.isEnabled()
        page.level_spin.setValue(-15.5)
        page.delay_spin.setValue(0.55)
        page.cutoff_spin.setValue(4200.0)
        assert page.apply_button.isEnabled()
        page.apply_button.click()
        app.processEvents()

        fx = win._audio_fx
        assert fx.crossfeed_preset == "manual"
        assert fx.crossfeed_level_db == -15.5
        assert fx.crossfeed_delay_ms == 0.55
        assert fx.crossfeed_cutoff_hz == 4200.0
        assert load_audio_fx(paths.settings_path).crossfeed_preset == "manual"
        assert win.plugin_workspace._cards[0].status_label.text() == "已启用：手动"
        assert not page.apply_button.isEnabled()

        page.level_spin.setValue(-20.0)
        assert page.apply_button.isEnabled()
        page.reset_button.click()
        assert page.level_spin.value() == -15.5
        assert not page.apply_button.isEnabled()

        page.preset_combo.setCurrentIndex(page.preset_combo.findData("off"))
        page.apply_button.click()
        app.processEvents()
        assert win._audio_fx.crossfeed_preset == "off"
        assert win.plugin_workspace._cards[0].status_label.text() == "未启用"
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def test_reverb_page_uses_outdoor_recommendation_and_keeps_independent_settings(tmp_path) -> None:
    app, paths, repo, win = _window(tmp_path)
    try:
        win.top_plugins_button.click()
        workspace = win.plugin_workspace
        workspace.select_plugin(1)
        page = workspace.reverb_page
        assert workspace.selected_plugin == "reverb"
        assert workspace.current_index == 1
        assert page.mix_slider.value() == 18
        assert page.preset_combo.findData("off") >= 0
        assert page.preset_combo.count() == 28

        page.preset_combo.setCurrentIndex(page.preset_combo.findData("seaside_seawall"))
        assert page.mix_slider.value() == 9
        assert page.metric_values[0].text() == "0.65 s"
        assert page.apply_button.isEnabled()
        page.apply_button.click()
        app.processEvents()
        assert win._audio_fx.reverb_preset == "seaside_seawall"
        assert win._audio_fx.reverb_mix == 0.09
        assert load_audio_fx(paths.settings_path).reverb_mix == 0.09
        assert workspace._cards[1].status_label.text() == "已启用：海边防波堤，9%"

        page.preset_combo.setCurrentIndex(page.preset_combo.findData("european_stone_church"))
        assert page.mix_slider.value() == 18
        page.apply_button.click()
        app.processEvents()
        assert win._audio_fx.reverb_preset == "european_stone_church"
        assert win._audio_fx.reverb_mix == 0.18

        page.preset_combo.setCurrentIndex(page.preset_combo.findData("off"))
        page.apply_button.click()
        app.processEvents()
        assert win._audio_fx.reverb_preset == "off"
        assert workspace._cards[1].status_label.text() == "未启用"
        assert win._audio_fx.crossfeed_preset == "off"
        page.preset_combo.setCurrentIndex(page.preset_combo.findData("classroom"))
        assert page.mix_slider.value() == 18
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def test_plugin_workspace_has_modern_theme_styles() -> None:
    sheet = build_style_sheet("Microsoft YaHei UI", 13, "mist_blue", "modern")
    assert "QFrame#PluginRail" in sheet
    assert "QPushButton#PluginCard" in sheet
    assert "QWidget#TopBar QPushButton#TopBarButton:checked" in sheet
    assert "border-bottom: 2px solid" in sheet
    assert "QFrame#PluginPanel" in sheet
