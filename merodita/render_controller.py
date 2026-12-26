"""Qt 后台渲染线程。"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot

from .rendering import RenderCancelled, RenderEngine, RenderRequest


class _RenderWorker(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)
    progress = Signal(int, str)
    preview = Signal(int, object)

    def __init__(self) -> None:
        super().__init__()
        self.engine = RenderEngine()

    @Slot(object)
    def render(self, request: RenderRequest) -> None:
        try:
            request.progress = lambda message: self.progress.emit(request.job_id, message)
            preview_start = getattr(request, "preview_start_frame", None)
            preview_frames = int(getattr(request, "preview_frames", 0) or 0)
            if preview_start is not None and preview_frames > 0:
                try:
                    preview = self.engine.render_preview(request, preview_start, preview_frames)
                    if preview is not None:
                        self.preview.emit(request.job_id, preview)
                except RenderCancelled:
                    return
                except Exception:
                    # Preview is an optional latency bridge.  A failure must
                    # never prevent the authoritative full render below.
                    pass
            result = self.engine.render(request)
            self.finished.emit(request.job_id, result)
        except RenderCancelled:
            # 更新后的请求已经排在队列里，这个旧任务直接放弃。
            return
        except Exception as exc:
            self.failed.emit(request.job_id, str(exc) or exc.__class__.__name__)


class _PrefetchWorker(QObject):
    finished = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.engine = RenderEngine()

    @Slot(object, object, object)
    def render(self, key, request, cancel_event) -> None:
        try:
            request.progress = None
            request.should_cancel = cancel_event.is_set
            result = self.engine.render(request)
            if not cancel_event.is_set():
                self.finished.emit(key, result)
        except RenderCancelled:
            return
        except Exception:
            return


class PrefetchController(QObject):
    prefetched = Signal(object, object)
    _requested = Signal(object, object, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cancel_event = threading.Event()
        self._thread = QThread()
        self._worker = _PrefetchWorker()
        self._worker.moveToThread(self._thread)
        self._requested.connect(self._worker.render)
        self._worker.finished.connect(self.prefetched, Qt.QueuedConnection)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.start()

    def start_batch(self, tasks: list[tuple[object, RenderRequest]]) -> None:
        self.cancel()
        event = threading.Event()
        self._cancel_event = event
        for key, request in tasks:
            self._requested.emit(key, request, event)

    def cancel(self) -> None:
        self._cancel_event.set()

    def shutdown(self) -> None:
        self.cancel()
        self._thread.quit()
        # A native convolution may still own Python/Qt objects. Let it reach
        # the next cancellation checkpoint before destroying the worker.
        self._thread.wait()


class RenderController(QObject):
    render_finished = Signal(int, object)
    render_failed = Signal(int, str)
    render_progress = Signal(int, str)
    render_preview = Signal(int, object)
    _requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread = QThread()
        self._worker = _RenderWorker()
        self._worker.moveToThread(self._thread)
        self._requested.connect(self._worker.render)
        self._worker.finished.connect(self.render_finished, Qt.QueuedConnection)
        self._worker.failed.connect(self.render_failed, Qt.QueuedConnection)
        self._worker.progress.connect(self.render_progress, Qt.QueuedConnection)
        self._worker.preview.connect(self.render_preview, Qt.QueuedConnection)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.start()

    def request_render(self, request: RenderRequest) -> None:
        self._requested.emit(request)

    def shutdown(self) -> None:
        self._thread.quit()
        self._thread.wait()
