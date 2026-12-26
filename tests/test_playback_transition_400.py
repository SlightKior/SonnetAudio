from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from merodita.audio_fx import AudioFxSettings
from merodita.db import Repository
from merodita.library import LibraryService
from merodita.paths import AppPaths
from merodita.ui import main_window as ui


class _ActiveStream:
    active = True

    def stop(self) -> None:
        pass

    def close(self) -> None:
        self.active = False


def _wait_until(app: QApplication, condition, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        app.processEvents()
        time.sleep(0.002)
        if time.monotonic() > deadline:
            raise TimeoutError("condition did not become true")
    app.processEvents()


def test_audio_effect_change_keeps_old_audio_and_stream_until_preview(
    tmp_path: Path,
) -> None:
    """A live effect change must not silence or reopen the output stream."""

    app = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    audio_path = tmp_path / "long.wav"
    sf.write(audio_path, np.zeros((44100 * 31, 2), dtype=np.float32), 44100)
    first_track = repo.add_track(
        str(audio_path), "Long", "Artist", "Album", 31000, 44100, 2, "wav"
    )
    next_path = tmp_path / "next.wav"
    sf.write(next_path, np.zeros((44100 * 31, 2), dtype=np.float32), 44100)
    repo.add_track(
        str(next_path), "Next", "Artist", "Album", 31000, 44100, 2, "wav"
    )
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    try:
        win._load_track(first_track.id, autoplay=False)
        _wait_until(app, lambda: not win._render_pending)
        # Establish the all-off baseline used by the latency test.
        win._apply_audio_fx(AudioFxSettings(crossfeed_preset="off", reverb_preset="off"))
        _wait_until(app, lambda: not win._render_pending)
        old_result = win._current_result
        assert old_result is not None
        stream = _ActiveStream()
        win.player._stream = stream
        win.player._playing = True
        win.player._position = 44100
        preview_events: list[tuple[object, bool]] = []

        def on_preview(job, preview) -> None:
            preview_events.append(
                (preview, win.player._preview_processed is not None)
            )

        win.render_controller.render_preview.connect(on_preview)
        new_fx = replace(win._audio_fx, crossfeed_preset="standard")
        started = time.perf_counter()
        win._apply_audio_fx(new_fx)
        returned = time.perf_counter() - started
        # The UI call returns immediately; the old buffers stay logically
        # playing on the same stream while the new result is prepared.
        assert returned < 0.5
        assert win._render_pending and win._render_keep_playing
        assert win.player.playing is True and win.player._stream is stream
        assert win._current_result is old_result
        # The next-track prefetch is restarted immediately, in its own worker,
        # rather than being starved until the foreground render completes.
        assert win._prefetch_tasks
        _wait_until(app, lambda: not win._render_pending)
        assert preview_events, "the short preview should be delivered before the full render"
        assert preview_events[0][0].track_id == old_result.track_id
        assert preview_events[0][0].sample_rate == old_result.sample_rate
        assert len(preview_events[0][0].processed) < old_result.frames // 4
        assert win.player._stream is stream
        assert win.player.playing is True
        assert win._current_result is not old_result
        assert win._current_result.job_id == win._latest_job_id
        assert win._render_keep_playing is False
    finally:
        win.player._playing = False
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def test_unprefetched_next_track_opens_from_a_fast_start_window(tmp_path: Path) -> None:
    """Even a cold seam gets sound before the full multi-minute render ends."""

    app = QApplication.instance() or QApplication([])
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    ids = []
    for name in ("first.wav", "second.wav"):
        path = tmp_path / name
        sf.write(path, np.zeros((44100 * 31, 2), dtype=np.float32), 44100)
        track = repo.add_track(
            str(path), name, "Artist", "Album", 31000, 44100, 2, "wav"
        )
        ids.append(track.id)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    # Make sure the seam is genuinely cold for this test.
    win._prefetch_previous = 0
    win._prefetch_next = 0
    win.prefetch_controller.cancel()
    win._prefetch_tasks = []
    win._prefetch_cache.clear()
    win.show()
    try:
        win._load_track(ids[0], autoplay=False)
        _wait_until(app, lambda: not win._render_pending)
        opened: list[object] = []

        def fake_open() -> None:
            stream = _ActiveStream()
            opened.append(stream)
            win.player._stream = stream

        win.player._open_stream_locked = fake_open  # type: ignore[method-assign]
        preview_events: list[tuple[object, bool]] = []
        win.render_controller.render_preview.connect(
            lambda _job, preview: preview_events.append(
                (preview, win.player.playing and win.player.ready)
            )
        )
        win._load_track(ids[1], autoplay=True)
        assert win._render_pending and win._current_result is None
        assert win._pending_resume is True
        _wait_until(app, lambda: bool(preview_events) or not win._render_pending)
        assert preview_events
        preview = preview_events[0][0]
        assert preview.track_id == ids[1] and preview.start_frame == 0
        assert preview.processed.shape[0] < 44100 * 3
        assert preview_events[0][1] is True
        assert win.player._stream in opened
        assert win.player.playing is True
        _wait_until(app, lambda: not win._render_pending)
        assert win._current_result is not None
        assert win._current_result.track_id == ids[1]
        assert win.player._stream is opened[0]
        assert win.player.playing is True
        assert win._render_keep_playing is False
        assert len(opened) == 1
    finally:
        win.player._playing = False
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()
