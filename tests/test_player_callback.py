from __future__ import annotations

import numpy as np

from merodita.player import PlaybackEngine


def test_callback_mixes_ab_and_advances() -> None:
    sample_rate = 48000
    frames = 6000
    processed = np.full((frames, 2), 0.2, dtype=np.float32)
    dry = np.full((frames, 2), 0.4, dtype=np.float32)
    engine = PlaybackEngine()
    engine.set_buffers(processed, dry, sample_rate, None)
    engine.set_volume(1.0)
    engine._playing = True
    out = np.zeros((1000, 2), dtype=np.float32)
    engine._callback(out, 1000, None, None)
    assert np.allclose(out, 0.2)
    assert engine.position_frames == 1000

    engine.set_original(True)
    engine._callback(out, 1000, None, None)
    assert out[0, 0] >= 0.2
    assert out[-1, 0] > 0.2
    assert out[-1, 0] <= 0.4
    engine._callback(out, 1000, None, None)
    assert out[0, 0] > 0.36
    assert out[-1, 0] > 0.3999
    engine._callback(out, 1000, None, None)
    assert np.allclose(out, 0.4)
    assert engine.position_frames == 4000

    engine.seek_frames(frames - 200)
    engine._playing = True
    out = np.zeros((500, 2), dtype=np.float32)
    engine._callback(out, 500, None, None)
    assert engine.finished
    assert not engine.playing
    assert np.allclose(out[200:], 0.0)


def test_callback_volume() -> None:
    frames = 1000
    data = np.full((frames, 2), 0.5, dtype=np.float32)
    engine = PlaybackEngine()
    engine.set_buffers(data, data, 48000, None)
    engine.set_volume(0.5)
    engine._playing = True
    out = np.zeros((200, 2), dtype=np.float32)
    engine._callback(out, 200, None, None)
    assert np.allclose(out, 0.25)


class _ActiveStream:
    active = True

    def __init__(self) -> None:
        self.stops = 0
        self.closes = 0

    def stop(self) -> None:
        self.stops += 1

    def close(self) -> None:
        self.closes += 1


def test_replace_buffers_keeps_stream_open_and_crossfades_at_live_position() -> None:
    engine = PlaybackEngine()
    old = np.full((8000, 2), 0.2, dtype=np.float32)
    engine.set_buffers(old, old, 48000, None)
    stream = _ActiveStream()
    engine._stream = stream
    engine._playing = True
    engine._position = 1000
    engine.set_volume(1.0)
    new = np.full((8000, 2), 0.8, dtype=np.float32)
    assert engine.replace_buffers(new, new, 48000, None, 1000, fade_ms=1.0)
    assert engine._stream is stream
    assert stream.stops == stream.closes == 0
    assert engine.playing and engine.position_frames == 1000
    out = np.zeros((128, 2), dtype=np.float32)
    engine._callback(out, 128, None, None)
    assert out[0, 0] < out[-1, 0]
    assert np.allclose(out[-1], 0.8, atol=1e-6)
    assert engine.position_frames == 1128


def test_preview_overlay_is_used_only_inside_its_window() -> None:
    engine = PlaybackEngine()
    old = np.full((8000, 2), 0.2, dtype=np.float32)
    engine.set_buffers(old, old, 48000, None)
    engine._stream = _ActiveStream()
    engine._playing = True
    engine._position = 1000
    engine.set_volume(1.0)
    preview = np.full((2000, 2), 0.7, dtype=np.float32)
    assert engine.set_preview(1000, 48000, preview, preview, fade_ms=1.0)
    out = np.zeros((128, 2), dtype=np.float32)
    engine._callback(out, 128, None, None)
    assert out[0, 0] < out[-1, 0]
    assert np.allclose(out[-1], 0.7, atol=1e-6)
    engine._position = 4000
    engine._callback(out, 128, None, None)
    assert np.allclose(out, 0.2)
    assert engine._preview_processed is None


def test_final_buffer_after_preview_fades_from_the_audible_preview() -> None:
    engine = PlaybackEngine()
    old = np.full((8000, 2), 0.2, dtype=np.float32)
    engine.set_buffers(old, old, 48000, None)
    engine._stream = _ActiveStream()
    engine._playing = True
    engine._position = 1000
    engine.set_volume(1.0)
    preview = np.full((2000, 2), 0.7, dtype=np.float32)
    engine.set_preview(1000, 48000, preview, preview, fade_ms=1.0)
    out = np.zeros((128, 2), dtype=np.float32)
    engine._callback(out, 128, None, None)
    position = engine.position_frames
    final = np.full((8000, 2), 0.5, dtype=np.float32)
    assert engine.replace_buffers(final, final, 48000, None, position, fade_ms=1.0)
    engine._callback(out, 128, None, None)
    assert out[0, 0] > 0.5
    assert np.allclose(out[-1], 0.5, atol=1e-6)
    assert engine._preview_processed is None
