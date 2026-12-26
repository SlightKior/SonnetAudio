"""Exercise the real close event, with a simulated tray for headless runners."""

import sys
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from merodita.db import Repository
from merodita.library import LibraryService
from merodita.paths import AppPaths
from merodita.single_instance import LaunchGate
from merodita.ui.main_window import MainWindow


@pytest.fixture
def tray_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    previous_policy = app.quitOnLastWindowClosed()
    previous_icon = app.windowIcon()
    image = QPixmap(16, 16)
    image.fill(Qt.blue)
    app.setWindowIcon(QIcon(image))
    paths = AppPaths(tmp_path)
    paths.ensure()
    settings = QSettings(str(paths.settings_path), QSettings.IniFormat)
    settings.setValue('ui/close_action', 'tray')
    settings.sync()
    db = Repository(paths.db_path)
    monkeypatch.setattr(QSystemTrayIcon, 'isSystemTrayAvailable', staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, 'setVisible', lambda tray, on: tray.setProperty('testVisible', on))
    monkeypatch.setattr(QSystemTrayIcon, 'isVisible', lambda tray: bool(tray.property('testVisible')))
    monkeypatch.setattr(QSystemTrayIcon, 'showMessage', lambda *args: None)
    win = MainWindow(paths, db, LibraryService(db, paths))
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.show()
    try:
        yield app, win
    finally:
        win._quitting = True
        win.close()
        win.deleteLater()
        app.setQuitOnLastWindowClosed(previous_policy)
        app.setWindowIcon(previous_icon)
        db.close()


def test_close_and_restore_keep_workers_alive_until_tray_exit(tray_window, monkeypatch):
    app, win = tray_window
    request_quit = Mock()
    monkeypatch.setattr(app, 'quit', request_quit)
    assert win._tray_icon.isVisible() and not app.quitOnLastWindowClosed()
    win.window_close_button.click()
    assert not win.isVisible() and not win._resources_closed
    assert win._timer.isActive() and win.render_controller._thread.isRunning()
    assert win.prefetch_controller._thread.isRunning()
    win._tray_menu.actions()[0].trigger()
    assert win.isVisible()
    win.windowHandle().close()  # native title-bar close / Alt+F4 path
    assert not win.isVisible() and win._tray_icon.isVisible()
    request_quit.assert_not_called()
    win._tray_menu.actions()[-1].trigger()
    request_quit.assert_called_once()
    assert app.quitOnLastWindowClosed() and win._resources_closed
    assert not win._tray_icon.isVisible()
    assert not win.render_controller._thread.isRunning()
    assert not win.prefetch_controller._thread.isRunning()


@pytest.mark.parametrize('reason', ['tray_unavailable', 'direct_exit', 'session_end'])
def test_real_close_when_tray_cannot_be_used(tray_window, monkeypatch, reason):
    app, win = tray_window
    if reason == 'tray_unavailable':
        monkeypatch.setattr(QSystemTrayIcon, 'isSystemTrayAvailable', staticmethod(lambda: False))
    elif reason == 'direct_exit':
        win._close_action = 'exit'
        win._apply_close_action()
        assert not win._tray_icon.isVisible()
    else:
        monkeypatch.setattr(app, 'isSavingSession', lambda: True)
    assert win.close()
    assert win._resources_closed and app.quitOnLastWindowClosed()
    assert not win._tray_icon.isVisible()


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows session events')
def test_shortcut_restores_original_window_and_releases_gate(tray_window):
    from PySide6.QtTest import QTest

    app, win = tray_window
    name = 'Local\\Merodita.test.' + uuid4().hex
    gate = LaunchGate(name)
    try:
        assert gate.primary
        for i in range(3):
            if i == 1:
                win.showMinimized()
            else:
                win.window_close_button.click()
                assert not win.isVisible()
            again = LaunchGate(name)
            try:
                assert not again.primary
            finally:
                again.close()
            if not i:  # queued even if a second launch precedes window setup
                gate.listen(win._restore_from_tray)
            QTest.qWait(350)
            assert win.isVisible() and not win.isMinimized()
            assert win._timer.isActive() and not win._resources_closed
    finally:
        gate.close()
    fresh = LaunchGate(name)
    try:
        assert fresh.primary
    finally:
        fresh.close()
