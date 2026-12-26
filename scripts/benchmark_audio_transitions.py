"""Measure the current track when audio-effect settings change.

Run this only against a disposable copy of a Merodita data directory.  The
benchmark changes audio_fx and device_chain settings in that copy and never
opens an audio output stream.

Example:
    python scripts/benchmark_audio_transitions.py --home .testdata/perfhome
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Sample:
    category: str
    enabled: bool
    seconds: float
    request_return_seconds: float
    preview_seconds: float | None


class _ActiveStream:
    """A live-stream stand-in; no real audio device is opened by this tool."""

    active = True

    def stop(self) -> None:
        pass

    def close(self) -> None:
        self.active = False


def _summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    p95_index = max(0, min(len(ordered) - 1, int(0.95 * len(ordered) + 0.999) - 1))
    return {
        "n": len(ordered),
        "min": ordered[0],
        "median": statistics.median(ordered),
        "p95": ordered[p95_index],
        "max": ordered[-1],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, help="disposable Merodita data directory")
    parser.add_argument("--track-id", type=int, default=None, help="track to test (default: current)")
    parser.add_argument("--rounds", type=int, default=3, help="disable/enable pairs per category")
    parser.add_argument("--csv", help="optional raw CSV output path")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be at least 1")
    home = Path(args.home).expanduser().resolve()
    if not (home / "merodita.db").is_file():
        parser.error(f"not a Merodita data directory: {home}")
    # Imported after MERODITA_HOME is set.  Use --home with a copy, never the
    # directory used by the installed application.
    os.environ["MERODITA_HOME"] = str(home)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from merodita.db import Repository
    from merodita.library import LibraryService
    from merodita.paths import AppPaths
    from merodita.rendering import render_request_key
    from merodita.ui import main_window as ui

    app = QApplication.instance() or QApplication([])
    paths = AppPaths()
    repo = Repository(paths.db_path)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    app.processEvents()
    results: list[Sample] = []
    preview_arrivals: list[float] = []
    win.render_controller.render_preview.connect(
        lambda _job, _preview: preview_arrivals.append(time.perf_counter())
    )

    def wait_done(timeout: float = 180.0) -> float:
        start = time.perf_counter()
        while win._render_pending:
            app.processEvents()
            time.sleep(0.002)
            if time.perf_counter() - start > timeout:
                raise TimeoutError("render did not finish")
        app.processEvents()
        return time.perf_counter() - start

    def measure(category: str, enabled: bool, action) -> None:
        # This is the cold-variant path: a brand-new audio effect combination
        # cannot be answered by a previously prefetched result.
        win._prefetch_cache.clear()
        first_preview = len(preview_arrivals)
        started = time.perf_counter()
        action()
        returned = time.perf_counter() - started
        wait_done()
        seconds = time.perf_counter() - started
        preview_seconds = (
            preview_arrivals[first_preview] - started
            if len(preview_arrivals) > first_preview
            else None
        )
        results.append(Sample(category, enabled, seconds, returned, preview_seconds))
        preview_text = (
            "none" if preview_seconds is None else f"{preview_seconds * 1000:.0f}ms"
        )
        print(
            f"{category:10s} enabled={str(enabled):5s} "
            f"preview={preview_text:>6s} full={seconds:.3f}s",
            flush=True,
        )

    try:
        track_id = args.track_id
        if track_id is None:
            track_id = win._current_track.id if win._current_track is not None else None
        if track_id is None:
            raise RuntimeError("no current track; pass --track-id")
        started = time.perf_counter()
        win._load_track(track_id, autoplay=False)
        wait_done()
        print(f"initial {time.perf_counter() - started:.3f}s, track={track_id}, "
              f"font={win._ui_font_size}", flush=True)
        # Simulate a live stream without opening a sound device.  This makes
        # the benchmark exercise the same keep-playing + preview path as a
        # user changing a setting during playback.
        win.player._stream = _ActiveStream()
        win.player._playing = True
        win.player._position = max(0, min(44100, win.player.duration_frames // 3))
        base_fx = win._audio_fx
        page = win.plugin_workspace.device_page
        base_chain = page.store.applied_chain
        for index in range(args.rounds):
            measure("crossfeed", False, lambda: win._apply_audio_fx(
                replace(base_fx, crossfeed_preset="off")))
            measure("crossfeed", True, lambda: win._apply_audio_fx(
                replace(base_fx, crossfeed_preset="standard")))
        for index in range(args.rounds):
            measure("reverb", False, lambda: win._apply_audio_fx(
                replace(base_fx, reverb_preset="off")))
            measure("reverb", True, lambda: win._apply_audio_fx(
                replace(base_fx, reverb_preset="work_desk", reverb_mix=0.19)))
        for index in range(args.rounds):
            for enabled in (False, True):
                chain = replace(base_chain, enabled=enabled)

                def apply_chain(chain=chain) -> None:
                    page.store.set_applied(chain, None)
                    win._request_render(keep_playing=True)

                measure("device", enabled, apply_chain)

        # The prefetch hit path is useful context: it is already far below the
        # slow path when the next track was prepared before the seam.
        win.player._playing = False
        next_track = win._queue_neighbor(1, wrap=True)
        if next_track is not None and next_track.id != win._current_track.id:
            request = win._build_prefetch_request(next_track)
            key = render_request_key(request) if request is not None else None
            if key is not None:
                started = time.perf_counter()
                while key not in win._prefetch_cache and time.perf_counter() - started < 120:
                    app.processEvents()
                    time.sleep(0.01)
                if key in win._prefetch_cache:
                    print(f"next-prefetch ready after {time.perf_counter() - started:.3f}s")
                    started = time.perf_counter()
                    win._next_track()
                    wait_done()
                    print(f"next-track cache-hit switch {time.perf_counter() - started:.3f}s")
                else:
                    print("next-prefetch did not finish within 120s")

        print("\ncategory    enabled n    min    median p95    max")
        for category in ("crossfeed", "reverb", "device"):
            for enabled in (False, True):
                values = [s.seconds for s in results
                          if s.category == category and s.enabled is enabled]
                summary = _summary(values)
                print(f"{category:11s} {str(enabled):7s} {summary['n']:2d} "
                      f"{summary['min']:6.3f} {summary['median']:6.3f} "
                      f"{summary['p95']:6.3f} {summary['max']:6.3f}")
        previews = [s.preview_seconds for s in results if s.preview_seconds is not None]
        if previews:
            summary = _summary(previews)
            print("\npreview latency (ms)")
            print(f"n={summary['n']} min={summary['min'] * 1000:.1f} "
                  f"median={summary['median'] * 1000:.1f} "
                  f"p95={summary['p95'] * 1000:.1f} max={summary['max'] * 1000:.1f}")
        print("preview missing:", sum(s.preview_seconds is None for s in results))
        if args.csv:
            with Path(args.csv).open("w", newline="", encoding="utf-8") as handle:
                import csv

                writer = csv.writer(handle)
                writer.writerow([
                    "category", "enabled", "seconds", "request_return_seconds",
                    "preview_latency_seconds",
                ])
                for sample in results:
                    writer.writerow([
                        sample.category, int(sample.enabled), f"{sample.seconds:.6f}",
                        f"{sample.request_return_seconds:.6f}",
                        "" if sample.preview_seconds is None
                        else f"{sample.preview_seconds:.6f}",
                    ])
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
