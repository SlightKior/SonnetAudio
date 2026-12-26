from pathlib import Path

import numpy as np
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from merodita.db import Repository
from merodita.folders import FolderStore
from merodita.library import LibraryService
from merodita.paths import AppPaths
from merodita.ui.folder_sync import FolderSync, SyncDialog
from merodita.ui import main_window as ui
from merodita.ui.theme import COLORS, load_ui_style, load_ui_theme


def test_folder_sync_keeps_library_and_playlist(tmp_path):
    app = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / 'profile')
    paths.ensure()
    folder = tmp_path / '音乐'
    folder.mkdir()
    store = FolderStore(paths)
    root = store.add(folder)
    song = folder / 'song.flac'
    sf.write(song, np.zeros(44100), 44100)
    repo = Repository(paths.db_path)
    try:
        def sync():
            job = FolderSync(paths, store, root)
            SyncDialog(None, job).run()
            assert not job.isRunning()
            return job

        assert sync().added == 1
        track = repo.list_tracks()[0]
        playlist = repo.create_playlist('保留')
        repo.add_tracks_to_playlist(playlist.id, [track.id])
        repo.set_track_favorite(track.id, True)
        assert sync().added == 0
        folder.rename(tmp_path / '离线')
        assert sync().failure and store.tracks(root, repo.list_tracks())
        (tmp_path / '离线').rename(folder)
        song.rename(tmp_path / 'moved.flac')
        assert sync().total == 0 and not store.tracks(root, repo.list_tracks())
        assert repo.get_track(track.id).favorite and repo.playlist_track_ids(playlist.id) == [track.id]
        (tmp_path / 'moved.flac').rename(song)
        assert sync().added == 0 and len(store.tracks(root, repo.list_tracks())) == 1
    finally:
        repo.close()
        app.processEvents()


def test_main_window_browse_and_switch_style(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / 'profile')
    paths.ensure()
    repo = Repository(paths.db_path)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.show()
    try:
        root = win._folders.add(tmp_path / 'music')
        sub = Path(root) / 'rain'
        a, b = [repo.add_track(p, p.stem, '夏', '海', 1234, 44100, 2, 'flac')
                for p in (sub / 'sky.flac', tmp_path / 'other.flac')]
        win._all_tracks = repo.list_tracks()
        win._queue_ids = [b.id, b.id]
        win._save_queue_state()

        # Folder browsing is now an in-window page, not a modal dialog.
        win._browse_folders()
        app.processEvents()
        dialog = win.content_stack.currentWidget()
        assert isinstance(dialog, ui.FolderBrowser)
        assert win._current_page == "folders"
        assert not dialog.isWindow()
        assert dialog.window_bar.close_button.text() == "返回主界面"
        assert dialog.select_folder(root, str(sub))
        dialog._finish('browse')
        app.processEvents()
        assert [t.id for t in win._tracks] == [a.id]
        assert win._queue_ids == [b.id, b.id]
        assert win.content_stack.currentWidget() is win.player_page
        win._browser_playback('append', [a.id])
        assert win._queue_ids == [b.id, b.id, a.id]

        win._browse_playlists()
        app.processEvents()
        dialog = win.content_stack.currentWidget()
        assert isinstance(dialog, ui.PlaylistBrowser)
        assert win._current_page == "playlists"
        assert not dialog.isWindow()
        dialog.lists.setCurrentRow(0)
        dialog._finish('browse', [])
        app.processEvents()
        assert not win._folder_root and len(win._tracks) == 2
        assert win._queue_ids == [b.id, b.id, a.id]
        assert win.content_stack.currentWidget() is win.player_page

        for style in ('classic', 'modern'):
            win._open_settings()
            app.processEvents()
            dialog = win.content_stack.currentWidget()
            assert isinstance(dialog, ui.SettingsDialog)
            assert not dialog.isWindow()
            assert win._current_page == "settings"
            dialog.style_combo.setCurrentIndex(dialog.style_combo.findData(style))
            dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData('blue'))
            dialog.accept()
            app.processEvents()
            assert load_ui_style(paths.settings_path) == style
            assert load_ui_theme(paths.settings_path) == 'blue'
            assert bool(COLORS.get('mist')) == (style == 'modern')
            assert win._footer_controls.indexOf(win.time_label) == (0 if style == 'modern' else 3)
            assert win.content_stack.currentWidget() is win.player_page
    finally:
        win.close()
        app.processEvents()
        repo.close()
