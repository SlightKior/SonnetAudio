from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from merodita.db import Repository
from merodita.library import LibraryService
from merodita.paths import AppPaths
from merodita.ui import main_window as ui
from merodita.ui.theme import (
    DEFAULT_FONT_FAMILY,
    DEFAULT_FONT_SIZE,
    DEFAULT_STYLE,
    DEFAULT_THEME,
    apply_ui_theme,
)
from merodita.ui.widgets import (
    ImageCard,
    TRACK_FAVORITE_ROLE,
    TRACK_ID_ROLE,
    track_heart_rect,
)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _window_with_tracks(tmp_path: Path, count: int = 3):
    app = _app()
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    ids = []
    for number in range(count):
        path = tmp_path / f"song-{number}.wav"
        audio = np.zeros((4410, 2), dtype=np.float32)
        sf.write(path, audio, 44100)
        track = repo.add_track(
            str(path), f"Song {number}", "Artist", "Album", 100, 44100, 2, "wav"
        )
        ids.append(track.id)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    app.processEvents()
    return app, repo, win, ids


def test_missing_headphone_photo_draws_only_the_centered_name() -> None:
    app = _app()
    apply_ui_theme(app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE)
    try:
        card = ImageCard("headphone", "HIFIMAN HE1000")
        card.resize(320, 220)
        card.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        card.show()
        app.processEvents()
        icons: list[object] = []
        names: list[str] = []
        draw_name = card._paint_headphone_name

        def icon_spy(*args) -> None:
            icons.append(args)

        def name_spy(painter, content) -> None:
            names.append(card._placeholder)
            draw_name(painter, content)

        card._draw_placeholder_icon = icon_spy
        card._paint_headphone_name = name_spy
        image = QImage(card.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        card.render(image)
        assert icons == []
        assert names == ["HIFIMAN HE1000"]
        # The name is actually painted inside the large image card, so it
        # is not an empty rectangle left behind by the removed pictogram.
        ink = sum(
            image.pixelColor(x, y).alpha() > 0 and image.pixelColor(x, y).lightness() < 170
            for x in range(40, 280, 4)
            for y in range(40, 180, 4)
        )
        assert ink > 10
        card.close()
        card.deleteLater()
        app.processEvents()
    finally:
        apply_ui_theme(app, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_THEME, DEFAULT_STYLE)


def test_song_heart_click_enlarged_target_and_real_favorite_toggle(tmp_path: Path) -> None:
    app, repo, win, ids = _window_with_tracks(tmp_path)
    try:
        item = win.track_list.item(0)
        rect = win.track_list.visualItemRect(item)
        heart = track_heart_rect(QRectF(rect))
        assert (heart.width(), heart.height()) == (32, 32)
        # A point left of the old 24 x 22 target still toggles favorite.
        point = QPoint(6, rect.center().y())
        assert heart.contains(point)
        track_id = int(item.data(TRACK_ID_ROLE))
        before = repo.get_track(track_id).favorite
        QTest.mouseClick(win.track_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()
        assert repo.get_track(track_id).favorite is (not before)
        assert item.data(TRACK_FAVORITE_ROLE) is (not before)
        QTest.mouseClick(win.track_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()
        assert repo.get_track(track_id).favorite is before
        assert item.data(TRACK_FAVORITE_ROLE) is before
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def test_song_heart_keeps_a_pressed_click_when_rows_are_rebuilt(tmp_path: Path) -> None:
    app, repo, win, ids = _window_with_tracks(tmp_path)
    try:
        item = win.track_list.item(0)
        rect = win.track_list.visualItemRect(item)
        point = track_heart_rect(QRectF(rect)).center().toPoint()
        track_id = int(item.data(TRACK_ID_ROLE))
        assert not repo.get_track(track_id).favorite
        QTest.mousePress(win.track_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        # Search, filtering or a playback refresh can replace every item
        # while the mouse button is held down.
        win._rebuild_track_list()
        app.processEvents()
        assert win.track_list.item(0) is not item
        QTest.mouseRelease(win.track_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()
        assert repo.get_track(track_id).favorite is True
        assert win.track_list.item(0).data(TRACK_ID_ROLE) == track_id
        assert win.track_list.item(0).data(TRACK_FAVORITE_ROLE) is True
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def test_favorite_heart_updates_every_duplicate_row_in_the_play_queue(tmp_path: Path) -> None:
    app, repo, win, ids = _window_with_tracks(tmp_path)
    try:
        win._left_mode = "queue"
        win._queue_ids = [ids[0], ids[0], ids[0]]
        win._rebuild_track_list()
        app.processEvents()
        assert win.track_list.count() == 3
        row = 1
        rect = win.track_list.visualItemRect(win.track_list.item(row))
        point = track_heart_rect(QRectF(rect)).center().toPoint()
        QTest.mouseClick(win.track_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()
        assert repo.get_track(ids[0]).favorite is True
        assert [
            win.track_list.item(i).data(TRACK_FAVORITE_ROLE) for i in range(3)
        ] == [True, True, True]
        QTest.mouseClick(win.track_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        app.processEvents()
        assert repo.get_track(ids[0]).favorite is False
        assert [
            win.track_list.item(i).data(TRACK_FAVORITE_ROLE) for i in range(3)
        ] == [False, False, False]
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()
