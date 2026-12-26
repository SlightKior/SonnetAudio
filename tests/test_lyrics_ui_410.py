from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from merodita.db import Repository
from merodita.library import LibraryService
from merodita.lyrics import (
    EMPTY_LYRICS_MESSAGE,
    LyricsManager,
    ResolvedLyrics,
    parse_lyrics,
)
from merodita.paths import AppPaths
from merodita.ui import main_window as ui
from merodita.ui.lyrics_settings import LyricsSettingsPanel
from merodita.ui.lyrics_view import LyricsView
from merodita.ui.theme import apply_ui_theme, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE


def _app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    apply_ui_theme(app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, "mist_blue", "modern")
    return app


def _render(widget) -> QImage:
    image = QImage(widget.size(), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    widget.render(image)
    return image


def _ink(image: QImage) -> int:
    return sum(
        image.pixelColor(x, y).alpha() > 0
        for x in range(0, image.width(), 3)
        for y in range(0, image.height(), 3)
    )


def _add_track(repo: Repository, path: Path, title: str, artist: str = "") -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    track = repo.add_track(
        str(path), title, artist, "", 180000, 44100, 2, path.suffix.lstrip(".")
    )
    return track.id


def _add_wav_track(
    repo: Repository, path: Path, title: str, artist: str = ""
) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, np.zeros((44100, 2), dtype=np.float32), 44100)
    track = repo.add_track(
        str(path), title, artist, "", 1000, 44100, 2, "wav"
    )
    return track.id


def _wait_until(app: QApplication, condition, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        app.processEvents()
        time.sleep(0.003)
        if time.monotonic() > deadline:
            raise TimeoutError("condition did not become true")
    app.processEvents()


def test_empty_lyrics_stage_shows_wilderness_and_rotates_the_supplied_kaomoji() -> None:
    app = _app()
    view = LyricsView()
    view.resize(900, 360)
    view.set_kaomoji_dwell(700)
    view.set_content(ResolvedLyrics(), track_id=None, title="", artist="", dwell_ms=700)
    view.show()
    app.processEvents()
    try:
        assert EMPTY_LYRICS_MESSAGE == "这里是一片歌词的荒原"
        assert view._lines == ()
        assert view._kaomoji_index == 0
        assert view._timer.isActive()
        image = _render(view)
        assert image.width() == 900 and image.height() == 360
        # Both the background and rendered text contribute visible pixels.
        assert _ink(image) > 10000
        # After the dwell expires the old kaomoji slides out and the next
        # supplied kaomoji slides in.
        view._kaomoji_phase_started = time.monotonic() - 1.0
        view._on_animation_tick()
        assert view._kaomoji_transition_started is not None
        assert view._kaomoji_to == 1
        view._kaomoji_transition_started = time.monotonic() - 1.0
        view._on_animation_tick()
        assert view._kaomoji_index == 1
        assert view._kaomoji_transition_started is None
        # Dwell changes are applied without replacing the supplied list.
        view.set_kaomoji_dwell(2500)
        assert view._dwell_ms == 2500
        view.hide()
        app.processEvents()
        assert not view._timer.isActive()
    finally:
        view.stop_animation()
        view.deleteLater()
        app.processEvents()


def test_timed_lyrics_follow_playback_offset_and_animate_between_lines() -> None:
    app = _app()
    raw = "[00:01.00]第一句\n[00:03.00]第二句\n[00:05.00]第三句"
    document = parse_lyrics(raw)
    resolved = ResolvedLyrics(
        raw=raw,
        document=document,
        source="lrc",
        source_label="导入 LRC",
        offset_ms=200,
    )
    view = LyricsView()
    view.resize(900, 360)
    view.set_content(
        resolved,
        track_id=7,
        title="测试歌曲",
        artist="歌手",
        dwell_ms=3000,
    )
    view.show()
    app.processEvents()
    try:
        view.set_position(1100)
        assert view._current_index == -1  # 1.2 s after the +200 ms user offset
        view.set_position(1300)
        assert view._current_index == 0
        view.set_position(3300)
        assert view._current_index == 1
        assert view._animating and view._timer.isActive()
        view._visual_started -= 1.0
        view._on_animation_tick()
        assert not view._animating and view._visual_index == 1.0
        view.set_position(5400)
        assert view._current_index == 2
        view._visual_started -= 1.0
        view._on_animation_tick()
        assert view._visual_index == 2.0
        assert _ink(_render(view)) > 10000
    finally:
        view.stop_animation()
        view.deleteLater()
        app.processEvents()


def test_plain_tag_lyrics_are_scrollable_and_do_not_pretend_to_be_timed() -> None:
    app = _app()
    raw = "\n".join(f"第 {index} 行没有时间轴" for index in range(1, 41))
    resolved = ResolvedLyrics(
        raw=raw,
        document=parse_lyrics(raw),
        source="embedded",
        source_label="内嵌歌词",
    )
    view = LyricsView()
    view.resize(720, 240)
    view.set_content(resolved, track_id=8, title="纯文本歌词")
    view.show()
    app.processEvents()
    try:
        assert not view._timed and len(view._lines) == 40
        _render(view)
        assert view._plain_max_scroll > 0
        before = view._plain_scroll
        view._plain_scroll = min(view._plain_max_scroll, before + 130.0)
        view.update()
        assert _ink(_render(view)) > 1000
    finally:
        view.stop_animation()
        view.deleteLater()
        app.processEvents()


def test_lyrics_settings_panel_edits_imports_removes_and_auto_matches(
    tmp_path: Path,
) -> None:
    app = _app()
    repo = Repository(tmp_path / "library.db")
    manager = LyricsManager(repo)
    first = _add_track(repo, tmp_path / "first.flac", "第一首", "歌手甲")
    second = _add_track(repo, tmp_path / "second.flac", "第二首", "歌手乙")
    tracks = repo.list_tracks()
    panel = LyricsSettingsPanel(manager, tracks, first, 3500)
    panel.resize(760, 590)
    panel.show()
    app.processEvents()
    changed: list[int] = []
    panel.lyrics_changed.connect(changed.append)
    try:
        assert panel.dwell_ms() == 3500
        assert panel.track_combo.currentData() == first
        assert panel.source_badge.text() == "无歌词"
        assert not panel.save_button.isEnabled()
        assert not panel.offset_spin.isEnabled()

        panel.editor.setPlainText("[00:01.00]手动写的第一句\n[00:03.00]手动写的第二句")
        app.processEvents()
        assert panel._dirty and panel.save_button.isEnabled()
        assert panel.save_current()
        assert changed[-1] == first
        resolved = manager.resolve(repo.get_track(first))
        assert resolved.has_custom and resolved.source == "manual"
        assert resolved.document.timed and resolved.document.line_count == 2
        assert panel.offset_spin.isEnabled()
        assert panel.remove_button.isEnabled()

        # Import loads the file into the editor without committing until Save.
        lrc = tmp_path / "imported.lrc"
        lrc.write_text("[00:01.00]导入并修改后的歌词", encoding="utf-8")
        assert panel.import_to_editor(str(lrc))
        assert panel._pending_origin == "lrc"
        assert manager.resolve(repo.get_track(first)).document.lines[0].text.startswith("手动写的")
        panel.editor.setPlainText("[00:01.00]导入后我改了一句")
        panel.offset_spin.setValue(0.5)
        assert panel.save_current()
        resolved = manager.resolve(repo.get_track(first))
        assert resolved.source == "lrc" and resolved.origin_name == "imported.lrc"
        assert resolved.offset_ms == 500
        assert resolved.document.lines[0].text == "导入后我改了一句"

        # Automatic matching works across the library by song name.
        auto = tmp_path / "第二首 - 歌手乙.lrc"
        auto.write_text("[00:02.00]自动匹配到第二首", encoding="utf-8")
        report = panel.auto_match([str(auto)])
        assert report is not None and len(report.imported) == 1
        assert report.imported[0].track_id == second
        assert manager.resolve(repo.get_track(second)).document.lines[0].text == "自动匹配到第二首"
        assert "已匹配并导入 1 首" in panel.status_label.text()

        # Removing the custom override falls back to the empty wilderness.
        from merodita.ui import lyrics_settings as lyrics_settings_module

        original_question = lyrics_settings_module.AppMessageBox.question
        lyrics_settings_module.AppMessageBox.question = staticmethod(
            lambda *args, **kwargs: lyrics_settings_module.QMessageBox.StandardButton.Yes
        )
        try:
            panel.remove_custom()
        finally:
            lyrics_settings_module.AppMessageBox.question = original_question
        assert not manager.resolve(repo.get_track(first)).has_custom
        assert panel.source_badge.text() == "无歌词"
    finally:
        panel.deleteLater()
        repo.close()
        app.processEvents()


def test_main_window_cover_toggles_lyrics_and_settings_applies_dwell_and_edits(
    tmp_path: Path,
) -> None:
    app = _app()
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    manager = LyricsManager(repo)
    first = _add_wav_track(repo, tmp_path / "晴天.wav", "晴天", "周杰伦")
    (tmp_path / "晴天.lrc").write_text(
        "[ti:晴天]\n[00:01.00]故事的小黄花\n[00:03.00]从出生那年就飘着",
        encoding="utf-8",
    )
    second = _add_wav_track(repo, tmp_path / "empty.wav", "没有歌词的歌", "歌手")
    third = _add_wav_track(repo, tmp_path / "matched.wav", "待自动匹配", "歌手")
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    _wait_until(app, lambda: win._current_track is not None and not win._render_pending)
    try:
        assert win.stage_stack.currentWidget() is win._stage_tiles
        assert not win._lyrics_visible
        win._load_track(first, autoplay=False)
        _wait_until(app, lambda: not win._render_pending)
        assert win._current_track.id == first
        assert win.album_tile.link.text() == "选歌"

        # The album image itself now flips to lyrics; the separate link still
        # exists for choosing another song.
        QTest.mouseClick(win.album_tile.card, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert win._lyrics_visible
        assert win.stage_stack.currentWidget() is win.lyrics_view
        assert win._resolved_lyrics is not None
        assert win._resolved_lyrics.source == "sidecar"
        assert win.lyrics_view._timed and len(win.lyrics_view._lines) == 2
        win.lyrics_view.set_position(1100)
        assert win.lyrics_view._current_index == 0
        QTest.mouseClick(
            win.lyrics_view,
            Qt.MouseButton.LeftButton,
            pos=win.lyrics_view.rect().center(),
        )
        app.processEvents()
        assert not win._lyrics_visible
        assert win.stage_stack.currentWidget() is win._stage_tiles

        win._load_track(second, autoplay=False)
        _wait_until(app, lambda: not win._render_pending)
        assert win._current_track.id == second
        QTest.mouseClick(win.album_tile.card, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert win._lyrics_visible
        assert win._resolved_lyrics is not None and not win._resolved_lyrics.has_content
        assert win.lyrics_view._lines == ()
        assert win.lyrics_view._timer.isActive()
        assert _ink(_render(win.lyrics_view)) > 1000

        win.top_settings_button.click()
        app.processEvents()
        dialog = win._embedded_pages["settings"]
        assert dialog.tabs.currentWidget() is dialog.lyrics_page or dialog.tabs.indexOf(dialog.lyrics_page) >= 0
        panel = dialog.lyrics_panel
        assert panel.dwell_ms() == 3000
        assert panel.track_combo.currentData() == second
        panel.dwell_spin.setValue(4.2)
        panel.editor.setPlainText("[00:01.00]设置里改写的歌词\n[00:03.00]保存后主界面马上更新")
        app.processEvents()
        assert panel._dirty
        dialog.accept()
        app.processEvents()
        assert win._current_page == "player"
        assert win._lyrics_dwell_ms == 4200
        assert int(win.settings.value("lyrics/kaomoji_dwell_ms")) == 4200
        assert win.lyrics_view._dwell_ms == 4200
        saved = manager.resolve(repo.get_track(second))
        assert saved.has_custom and saved.source == "manual"
        assert win._resolved_lyrics is not None and win._resolved_lyrics.has_custom
        assert win.lyrics_view._lines[0].text == "设置里改写的歌词"

        # A second visit can auto-match another song without leaving the page.
        win.top_settings_button.click()
        app.processEvents()
        dialog = win._embedded_pages["settings"]
        panel = dialog.lyrics_panel
        assert panel.dwell_ms() == 4200
        auto = tmp_path / "待自动匹配 - 歌手.lrc"
        auto.write_text("[00:00.50]按歌名匹配成功", encoding="utf-8")
        report = panel.auto_match([str(auto)])
        assert report is not None and report.imported[0].track_id == third
        assert manager.resolve(repo.get_track(third)).has_custom
        dialog.reject()
        app.processEvents()
        assert win._current_page == "player"
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()
