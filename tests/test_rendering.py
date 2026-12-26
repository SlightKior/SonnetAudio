from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import dataclasses

from merodita.loudness import integrated_loudness
from merodita.manual_eq import default_manual_eq
from merodita.models import SegmentDraft
from merodita.rendering import (
    CurveRef,
    RenderCancelled,
    RenderEngine,
    RenderRequest,
    render_request_key,
)
from merodita.audio_fx import AudioFxSettings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def _asset(name: str) -> Path:
    return FIXTURES / name


def _make_track(path: Path, sample_rate: int = 48000, seconds: float = 2.0) -> None:
    frames = int(sample_rate * seconds)
    time_axis = np.arange(frames) / sample_rate
    left = 0.12 * np.sin(2 * np.pi * 180 * time_axis) + 0.05 * np.sin(2 * np.pi * 1200 * time_axis)
    right = 0.12 * np.sin(2 * np.pi * 220 * time_axis) + 0.05 * np.sin(2 * np.pi * 900 * time_axis)
    sf.write(str(path), np.stack([left, right], axis=1).astype(np.float32), sample_rate)


def _request(track_path: Path, job_id: int = 1, **overrides) -> RenderRequest:
    request = RenderRequest(
        job_id=job_id,
        track_id=7,
        track_path=str(track_path),
        duration_ms=2000,
        sample_rate=48000,
        source=CurveRef(2, "Source", str(_asset("Sennheiser HD 480 Pro L.csv"))),
        targets={1: CurveRef(1, "Target", str(_asset("Sennheiser HD 660S2.csv")))},
        segments=[SegmentDraft(0, 1000, 1), SegmentDraft(1000, 2000, None)],
        crossfade_ms=30,
    )
    for key, value in overrides.items():
        setattr(request, key, value)
    return request


def test_render_segments_and_peak_guard(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path)
    engine = RenderEngine()
    result = engine.render(_request(track_path))
    assert result.processed.shape == (96000, 2)
    assert result.dry.shape == (96000, 2)
    assert result.sample_rate == 48000
    assert result.duration_ms == 2000
    assert result.warnings == []
    assert np.max(np.abs(result.processed)) <= 0.9801
    assert np.max(np.abs(result.dry)) <= 0.9801
    assert result.safety_gain_db <= 0.0
    assert result.waveform.bins > 100
    # 第一段做了补偿，第二段是原声，两者不应整段完全等同。
    assert not np.allclose(result.dry, result.processed, atol=1e-5)


def test_render_matches_original_loudness_and_applies_manual_eq(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path)
    engine = RenderEngine()
    reference = engine.render(_request(track_path))
    assert reference.loudness_matched
    reference_lufs = integrated_loudness(reference.dry, reference.sample_rate)
    processed_lufs = integrated_loudness(reference.processed, reference.sample_rate)
    assert reference_lufs is not None and processed_lufs is not None
    assert abs(reference_lufs - processed_lufs) < 0.05
    assert reference.normalized_lufs is not None
    assert abs(reference.normalized_lufs - reference_lufs) < 0.05

    default = default_manual_eq()
    band = dataclasses.replace(default.bands[9], gain_db=6.0, q=2.0)
    eq = dataclasses.replace(
        default,
        bands=default.bands[:9] + (band,) + default.bands[10:],
    )
    edited = engine.render(_request(track_path, job_id=2, manual_eq=eq))
    edited_lufs = integrated_loudness(edited.processed, edited.sample_rate)
    assert edited_lufs is not None
    assert abs(edited_lufs - reference_lufs) < 0.05
    assert not np.allclose(edited.processed, reference.processed)
    assert edited.loudness_matched


def test_manual_interval_loudness_is_local_and_overrides_only_selected_range(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path)
    engine = RenderEngine()
    base = engine.render(_request(track_path))
    assert not base.manual_loudness_applied
    boosted = engine.render(
        _request(
            track_path,
            job_id=2,
            segments=[
                SegmentDraft(0, 1000, 1),
                SegmentDraft(1000, 2000, None, 3.0),
            ],
        )
    )
    assert boosted.manual_loudness_applied
    assert boosted.loudness_gain_db == pytest.approx(base.loudness_gain_db)
    assert np.allclose(boosted.dry, base.dry)
    sample_rate = 48000
    # 前半段不在手动范围内，沿用完全相同的自动响度增益。
    np.testing.assert_allclose(
        boosted.processed[: int(sample_rate * 0.9)],
        base.processed[: int(sample_rate * 0.9)],
        atol=1e-6,
    )
    # 后半段做了 +3 dB 手动增益，过渡区之外应为约 1.413 倍。
    left = int(sample_rate * 1.1)
    ratio = float(
        np.sqrt(np.mean(boosted.processed[left:] ** 2))
        / np.sqrt(np.mean(base.processed[left:] ** 2))
    )
    assert abs(20.0 * np.log10(ratio) - 3.0) < 0.05
    assert integrated_loudness(boosted.processed, sample_rate) > integrated_loudness(
        base.processed, sample_rate
    )


def test_render_bypass_and_cache(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path)
    engine = RenderEngine()
    request = _request(track_path, source=None)
    result = engine.render(request)
    assert result.bypass_all
    assert result.warnings
    assert np.allclose(result.processed, result.dry)
    cached = engine.render(_request(track_path, job_id=9, source=None))
    assert cached.job_id == 9
    assert np.array_equal(cached.processed, result.processed)


def test_prefetch_key_is_stable_and_settings_sensitive(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path)
    first = _request(track_path)
    same = dataclasses.replace(first, job_id=99)
    assert render_request_key(first) == render_request_key(same)
    changed = dataclasses.replace(first, sample_rate=44100)
    assert render_request_key(first) != render_request_key(changed)


def test_reused_dry_master_keeps_identical_output(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path, seconds=0.8)
    fx = AudioFxSettings(reverb_preset="classroom", reverb_mix=0.18)
    first = _request(track_path, audio_fx=fx)
    changed = _request(track_path, job_id=2, audio_fx=fx)
    changed.segments[0].manual_gain_db = 1.5

    cached = RenderEngine()
    cached.render(first)
    cached_second = cached.render(changed)
    fresh_second = RenderEngine().render(changed)
    assert np.allclose(cached_second.processed, fresh_second.processed)
    assert np.allclose(cached_second.dry, fresh_second.dry)
    assert cached_second.reference_lufs == fresh_second.reference_lufs


def test_cancelled_request(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path)
    engine = RenderEngine()
    request = _request(track_path)
    request.should_cancel = lambda: True
    with pytest.raises(RenderCancelled):
        engine.render(request)


def test_pre_fx_cache_reuses_device_result_without_changing_samples(
    tmp_path: Path, monkeypatch
) -> None:
    import merodita.rendering as rendering_module
    from merodita.device_chain import builtin_presets

    track_path = tmp_path / "track.wav"
    _make_track(track_path, seconds=1.0)
    device_chain = builtin_presets()[1].chain
    first_fx = AudioFxSettings(reverb_preset="classroom", reverb_mix=0.18)
    second_fx = AudioFxSettings(
        reverb_preset="classroom", reverb_mix=0.18, crossfeed_preset="standard"
    )
    first = _request(track_path, audio_fx=first_fx, device_chain=device_chain)
    second = _request(
        track_path, job_id=2, audio_fx=second_fx, device_chain=device_chain
    )
    fresh_second = RenderEngine().render(second)
    engine = RenderEngine()
    engine.render(first)

    calls: list[object] = []
    original = rendering_module.apply_device_chain

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(rendering_module, "apply_device_chain", spy)
    cached_second = engine.render(second)
    assert calls == []
    assert np.array_equal(cached_second.processed, fresh_second.processed)
    assert np.array_equal(cached_second.dry, fresh_second.dry)
    assert cached_second.loudness_gain_db == fresh_second.loudness_gain_db
    assert cached_second.reference_lufs == fresh_second.reference_lufs


def test_pre_fx_cache_keeps_the_previous_device_variant_for_toggle_back(
    tmp_path: Path, monkeypatch
) -> None:
    import merodita.rendering as rendering_module
    from merodita.device_chain import builtin_presets

    track_path = tmp_path / "track.wav"
    _make_track(track_path, seconds=1.0)
    active = _request(
        track_path, audio_fx=AudioFxSettings(), device_chain=builtin_presets()[1].chain
    )
    off = _request(
        track_path,
        job_id=2,
        audio_fx=AudioFxSettings(),
        device_chain=dataclasses.replace(builtin_presets()[1].chain, enabled=False),
    )
    engine = RenderEngine()
    first = engine.render(active)
    disabled = engine.render(off)
    assert not np.array_equal(first.processed, disabled.processed)

    calls: list[object] = []
    original = rendering_module.apply_device_chain

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(rendering_module, "apply_device_chain", spy)
    back = engine.render(active)
    assert calls == []
    assert np.array_equal(back.processed, first.processed)
    assert np.array_equal(back.dry, first.dry)


def test_preview_window_matches_the_local_full_fx_response(tmp_path: Path) -> None:
    track_path = tmp_path / "track.wav"
    _make_track(track_path, seconds=2.0)
    engine = RenderEngine()
    baseline = _request(track_path, audio_fx=AudioFxSettings(crossfeed_preset="off"))
    engine.render(baseline)
    changed = _request(
        track_path,
        job_id=2,
        audio_fx=AudioFxSettings(
            crossfeed_preset="standard",
            reverb_preset="classroom",
            reverb_mix=0.2,
        ),
    )
    start, count = 70000, 10000
    preview = engine.render_preview(changed, start, count)
    assert preview is not None
    assert preview.start_frame == start
    assert preview.processed.shape == preview.dry.shape == (count, 2)
    full = RenderEngine().render(changed)
    for key in ("processed", "dry"):
        expected = getattr(full, key)[start : start + count]
        actual = getattr(preview, key)
        # The preview uses the old complete result's loudness/safety gain so
        # it joins without a level step.  Ignore that single scalar and check
        # that the short waveform is the same local DSP response.
        scale = float(
            np.vdot(expected.astype(np.float64), actual.astype(np.float64))
            / np.vdot(expected.astype(np.float64), expected.astype(np.float64))
        )
        assert abs(scale) > 0.5
        error = np.max(np.abs(actual - expected * scale))
        assert error < 2e-4, (key, error)


def test_preview_can_apply_a_new_device_chain_from_the_cached_base(
    tmp_path: Path,
) -> None:
    from merodita.device_chain import builtin_presets

    track_path = tmp_path / "track.wav"
    _make_track(track_path, seconds=2.0)
    engine = RenderEngine()
    baseline = _request(
        track_path, audio_fx=AudioFxSettings(crossfeed_preset="off")
    )
    engine.render(baseline)
    changed = _request(
        track_path,
        job_id=2,
        audio_fx=AudioFxSettings(crossfeed_preset="standard"),
        device_chain=builtin_presets()[1].chain,
    )
    start, count = 70000, 10000
    preview = engine.render_preview(changed, start, count)
    assert preview is not None
    full = RenderEngine().render(changed)
    expected = full.processed[start : start + count]
    actual = preview.processed
    scale = float(
        np.vdot(expected.astype(np.float64), actual.astype(np.float64))
        / np.vdot(expected.astype(np.float64), expected.astype(np.float64))
    )
    assert abs(scale) > 0.5
    assert np.max(np.abs(actual - expected * scale)) < 3e-4


def test_preview_can_open_a_cold_next_track_from_its_first_window(
    tmp_path: Path,
) -> None:
    first_path = tmp_path / "first.wav"
    next_path = tmp_path / "next.wav"
    _make_track(first_path, seconds=2.0)
    _make_track(next_path, seconds=2.0)
    engine = RenderEngine()
    engine.render(_request(first_path, audio_fx=AudioFxSettings()))
    next_request = _request(
        next_path,
        job_id=2,
        track_id=8,
        audio_fx=AudioFxSettings(crossfeed_preset="standard"),
    )
    count = 50000
    preview = engine.render_preview(next_request, 0, count)
    assert preview is not None
    assert preview.track_id == 8 and preview.start_frame == 0
    assert preview.processed.shape == preview.dry.shape == (count, 2)
    full = RenderEngine().render(next_request)
    for key in ("processed", "dry"):
        expected = getattr(full, key)[:count]
        actual = getattr(preview, key)
        scale = float(
            np.vdot(expected.astype(np.float64), actual.astype(np.float64))
            / np.vdot(expected.astype(np.float64), expected.astype(np.float64))
        )
        assert abs(scale) > 0.5
        assert np.max(np.abs(actual - expected * scale)) < 5e-4


def test_cold_start_preview_handles_output_rate_resampling(tmp_path: Path) -> None:
    first_path = tmp_path / "first.wav"
    next_path = tmp_path / "next-48k.wav"
    _make_track(first_path, sample_rate=44100, seconds=1.0)
    _make_track(next_path, sample_rate=48000, seconds=2.0)
    engine = RenderEngine()
    engine.render(
        _request(first_path, sample_rate=44100, audio_fx=AudioFxSettings())
    )
    next_request = _request(
        next_path,
        job_id=2,
        track_id=9,
        sample_rate=44100,
        audio_fx=AudioFxSettings(),
    )
    count = 30000
    preview = engine.render_preview(next_request, 0, count)
    assert preview is not None and preview.sample_rate == 44100
    assert preview.processed.shape == preview.dry.shape == (count, 2)
    full = RenderEngine().render(next_request)
    expected = full.processed[:count]
    actual = preview.processed
    scale = float(
        np.vdot(expected.astype(np.float64), actual.astype(np.float64))
        / np.vdot(expected.astype(np.float64), expected.astype(np.float64))
    )
    assert abs(scale) > 0.5
    assert np.max(np.abs(actual - expected * scale)) < 2e-3
