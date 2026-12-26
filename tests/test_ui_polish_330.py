from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QStyle,
    QStyleOptionButton,
    QStyleOptionSpinBox,
)

from merodita.audio_io import WaveformData
from merodita.db import Repository
from merodita.library import LibraryService
from merodita.models import SegmentDraft
from merodita.paths import AppPaths
from merodita.ui import main_window as ui
from merodita.ui.device_page import DeviceSimulationPage
from merodita.ui.theme import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_STYLE,
    DEFAULT_THEME,
    MAX_FONT_SIZE,
    COLORS,
    apply_ui_theme,
    build_style_sheet,
)
from merodita.ui.widgets import (
    TriangleDoubleSpinBox,
    TriangleSpinBox,
    WaveformTimeline,
)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _window(tmp_path: Path):
    app = _app()
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    app.processEvents()
    return app, paths, repo, win


def _close(app: QApplication, repo: Repository, win: ui.MainWindow) -> None:
    win._shutdown_resources()
    win.close()
    win.deleteLater()
    repo.close()
    app.processEvents()


def test_topbar_library_settings_and_plugin_pages_switch_inside_the_window(
    tmp_path: Path,
) -> None:
    app, _paths, repo, win = _window(tmp_path)
    try:
        assert win.content_stack.currentWidget() is win.player_page
        assert win.top_add_button.isVisible()

        win.top_library_button.click()
        app.processEvents()
        library = win.content_stack.currentWidget()
        assert isinstance(library, ui.LibraryDialog)
        assert not library.isWindow() and win._current_page == "library"
        assert win.top_library_button.isChecked()
        assert not win.top_settings_button.isChecked()
        assert not win.top_plugins_button.isChecked()
        assert win.top_add_button.isHidden() and win.sidebar_toggle_button.isHidden()

        win.top_settings_button.click()
        app.processEvents()
        settings = win.content_stack.currentWidget()
        assert isinstance(settings, ui.SettingsDialog)
        assert not settings.isWindow() and win._current_page == "settings"
        assert win.top_settings_button.isChecked()
        assert not win.top_library_button.isChecked()
        assert settings.window_bar.min_button.isHidden()
        assert settings.window_bar.max_button.isHidden()
        assert settings.window_bar.close_button.text() == "返回主界面"
        assert library not in win._embedded_pages.values()

        # A top-bar toggle also acts as a way back to the player.
        win.top_settings_button.click()
        app.processEvents()
        assert win.content_stack.currentWidget() is win.player_page
        assert win._current_page == "player"
        assert win.top_add_button.isVisible()

        win.top_plugins_button.click()
        app.processEvents()
        assert isinstance(win.content_stack.currentWidget(), ui.PluginWorkspace)
        assert win.top_plugins_button.isChecked()
        assert {button.objectName() for button in (
            win.top_library_button, win.top_plugins_button, win.top_settings_button
        )} == {"TopBarButton"}
        # Library/settings stay visible so every main view is one click away.
        assert win.top_library_button.isVisible()
        assert win.top_settings_button.isVisible()

        win.top_library_button.click()
        app.processEvents()
        assert isinstance(win.content_stack.currentWidget(), ui.LibraryDialog)
        assert not win.top_plugins_button.isChecked()
        assert not win._plugin_mode

        win.top_library_button.click()
        app.processEvents()
        assert win.content_stack.currentWidget() is win.player_page
    finally:
        _close(app, repo, win)


def test_playlist_and_folder_back_buttons_leave_the_embedded_page(tmp_path: Path) -> None:
    app, _paths, repo, win = _window(tmp_path)
    try:
        win._browse_playlists()
        app.processEvents()
        page = win.content_stack.currentWidget()
        assert isinstance(page, ui.PlaylistBrowser) and not page.isWindow()
        assert win._current_page == "playlists"
        page.reject()
        app.processEvents()
        assert win.content_stack.currentWidget() is win.player_page
        assert win._current_page == "player"

        win._browse_folders()
        app.processEvents()
        page = win.content_stack.currentWidget()
        assert isinstance(page, ui.FolderBrowser) and not page.isWindow()
        assert win._current_page == "folders"
        page.reject()
        app.processEvents()
        assert win.content_stack.currentWidget() is win.player_page
    finally:
        _close(app, repo, win)


def test_sidebar_captions_fit_when_the_largest_ui_font_is_used(tmp_path: Path) -> None:
    app, _paths, repo, win = _window(tmp_path)
    try:
        playlist = repo.create_playlist("长歌单名称")
        win._playlist_id = playlist.id
        win._update_queue_actions()
        assert win.remove_track_button.text() == "从歌单移除"

        apply_ui_theme(
            app, DEFAULT_FONT_FAMILY, MAX_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE
        )
        win._ui_font_size = MAX_FONT_SIZE
        win.topbar.setFixedHeight(win._topbar_height())
        win._sync_interface_style()
        app.processEvents()

        buttons = (
            win.add_tracks_button,
            win.import_folder_button,
            win.remove_track_button,
        )
        for button in buttons:
            option = QStyleOptionButton()
            option.initFrom(button)
            contents = button.style().subElementRect(
                QStyle.SubElement.SE_PushButtonContents, option, button
            )
            assert button.fontMetrics().horizontalAdvance(button.text()) <= contents.width()
            assert button.sizeHint().width() <= button.width()
        assert win.add_tracks_button.y() == win.import_folder_button.y()
        assert win.remove_track_button.geometry().top() > win.add_tracks_button.geometry().bottom()
        assert win.remove_track_button.width() >= win.library_sidebar.contentsRect().width() - 40
    finally:
        apply_ui_theme(
            app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE
        )
        _close(app, repo, win)


def test_numeric_inputs_draw_triangle_arrows_not_rectangular_blocks() -> None:
    app = _app()
    apply_ui_theme(app, DEFAULT_FONT_FAMILY, MAX_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE)
    try:
        spin = TriangleSpinBox()
        spin.setRange(0, 100)
        spin.setValue(27)
        spin.resize(180, 40)
        spin.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        spin.show()
        app.processEvents()
        option = QStyleOptionSpinBox()
        option.initFrom(spin)
        option.subControls = (
            QStyle.SubControl.SC_SpinBoxUp | QStyle.SubControl.SC_SpinBoxDown
        )
        option.activeSubControls = option.subControls
        option.buttonSymbols = QAbstractSpinBox.ButtonSymbols.UpDownArrows
        image = QImage(spin.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        spin.render(image)

        widths: list[list[int]] = []
        for control in (
            QStyle.SubControl.SC_SpinBoxUp,
            QStyle.SubControl.SC_SpinBoxDown,
        ):
            rect = spin.style().subControlRect(
                QStyle.ComplexControl.CC_SpinBox, option, control, spin
            )
            row_widths = []
            for y in range(rect.top(), rect.bottom() + 1):
                dark = sum(
                    image.pixelColor(x, y).lightness() < 120
                    for x in range(rect.left(), rect.right() + 1)
                )
                if dark:
                    row_widths.append(dark)
            assert row_widths
            widths.append(row_widths)

        # A triangle tapers: the up arrow starts narrow and ends wide; the
        # down arrow does the reverse.  The former CSS rule produced an
        # equally-wide rectangular block on Windows.
        up, down = widths
        assert up[0] <= max(up) * 0.4
        assert up[-1] >= max(up) * 0.7
        assert down[0] >= max(down) * 0.7
        assert down[-1] <= max(down) * 0.4

        up_rect = spin.style().subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxUp,
            spin,
        )
        down_rect = spin.style().subControlRect(
            QStyle.ComplexControl.CC_SpinBox,
            option,
            QStyle.SubControl.SC_SpinBoxDown,
            spin,
        )
        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=up_rect.center())
        app.processEvents()
        assert spin.value() == 28
        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=down_rect.center())
        app.processEvents()
        assert spin.value() == 27
        spin.close()
        spin.deleteLater()
        app.processEvents()
    finally:
        apply_ui_theme(
            app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE
        )


def test_every_spin_box_uses_the_triangle_subclass(tmp_path: Path) -> None:
    app, _paths, repo, win = _window(tmp_path)
    try:
        win._open_settings()
        app.processEvents()
        spins = win.findChildren(QAbstractSpinBox)
        assert len(spins) >= 20
        assert all(isinstance(spin, (TriangleSpinBox, TriangleDoubleSpinBox)) for spin in spins)
        for style, _label in (("modern", "现代"), ("classic", "经典")):
            sheet = build_style_sheet(DEFAULT_FONT_FAMILY, 16, "mist_blue", style)
            assert "::up-arrow" not in sheet
            assert "::down-arrow" not in sheet
    finally:
        _close(app, repo, win)


@pytest.mark.parametrize("theme", ["mist_blue", "mist_navy"])
def test_timeline_playhead_is_drawn_over_the_headphone_name_band(theme: str) -> None:
    app = _app()
    apply_ui_theme(app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, theme, "modern")
    try:
        timeline = WaveformTimeline()
        timeline.resize(640, 108)
        timeline.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        timeline.show()
        bins = 240
        timeline.set_waveform(
            60000,
            WaveformData(
                np.full(bins, -0.45, dtype=np.float32),
                np.full(bins, 0.45, dtype=np.float32),
                bins,
            ),
        )
        timeline.set_segments(
            [SegmentDraft(0, 60000, 1)],
            {1: "Beyerdynamic DT 990 (fresh earpads)"},
        )
        timeline.set_playhead(30000)
        app.processEvents()
        image = QImage(timeline.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        timeline.render(image)

        head_x = int(round(timeline._ms_to_x(30000)))
        usable = timeline._usable_rect()
        label_height = max(30, timeline.fontMetrics().height() + 8)
        name_band_top = int(usable.bottom() - label_height)
        accent = QColor(COLORS["accent"])
        # The vector playhead is drawn after the name chip, so its accent
        # line must still be present across the whole chip height.
        for y in range(name_band_top + 4, int(usable.bottom()) - 3, 4):
            nearby = [image.pixelColor(head_x + dx, y) for dx in (-1, 0, 1)]
            assert any(
                abs(color.red() - accent.red())
                + abs(color.green() - accent.green())
                + abs(color.blue() - accent.blue())
                < 60
                for color in nearby
            ), (theme, y, nearby)
        timeline.close()
        timeline.deleteLater()
        app.processEvents()
    finally:
        apply_ui_theme(app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE)
