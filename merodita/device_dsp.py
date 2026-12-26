"""White-listed DSP primitives for the six-slot device flavour chain.

The chain is inserted after the headphone correction and manual EQ and before
the master audio-FX stage.  Its linear part is three broad parametric bands per
stage plus optional small extra peaks.  Selected tape/vinyl sources and amplifier
stages add a calibrated smooth waveshaper with local 4x oversampling.

This is deliberately *style* DSP, not a measurement or a hardware simulator.
Only numeric profile data and built-in amp tuning are consumed.  There is no
plugin-code loading path here.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Callable

import numpy as np
from scipy.signal import resample_poly, sosfilt

from .amp_options import amp_tuning
from .device_catalog import DEVICE_SLOTS, DeviceCatalog, DeviceItem, load_device_catalog
from .device_chain import (
    MAX_GLOBAL_STRENGTH,
    DeviceChainSettings,
    DeviceSlotSettings,
)

logger = logging.getLogger(__name__)

HARMONIC_REFERENCE_DBFS = -12.0
HARMONIC_REFERENCE_HZ = 1000.0
OVERSAMPLE_FACTOR = 4
TRIM_EPSILON_DB = 1e-7


@dataclass(frozen=True)
class FilterBand:
    frequency_hz: float
    gain_db: float
    q: float


def _finite_gain(value: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def slot_effective_gain(chain: DeviceChainSettings, slot: DeviceSlotSettings) -> float:
    """Strength factor used exactly once for both linear and nonlinear stages."""

    if not chain.enabled or slot.bypassed:
        return 0.0
    global_strength = max(0.0, min(MAX_GLOBAL_STRENGTH, float(chain.global_strength)))
    return max(0.0, min(1.0, float(slot.intensity))) * global_strength


def _tuned_profile(item: DeviceItem, slot: DeviceSlotSettings) -> DeviceItem:
    """Fold the selected layers into one profile before trims and strength."""
    if item.slot != "amp" or not slot.amp_options:
        return item
    low, mid, high, h2, h3 = amp_tuning(*slot.amp_options)
    return replace(
        item,
        tone_db=tuple(base + delta for base, delta in zip(item.tone_db, (low, mid, high))),
        h2_percent=item.h2_percent * h2,
        h3_percent=item.h3_percent * h3,
    )


def slot_filter_bands(
    item: DeviceItem,
    slot: DeviceSlotSettings,
    chain: DeviceChainSettings,
    catalog: DeviceCatalog,
) -> tuple[FilterBand, ...]:
    factor = slot_effective_gain(chain, slot)
    if factor <= 0.0:
        return ()
    item = _tuned_profile(item, slot)
    trims = (slot.low_trim_db, slot.mid_trim_db, slot.high_trim_db)
    bands: list[FilterBand] = []
    for name, trim in zip(("low", "mid", "high"), trims):
        design = _finite_gain(item.tone_db[("low", "mid", "high").index(name)]) + _finite_gain(trim)
        gain = design * factor
        if abs(gain) <= TRIM_EPSILON_DB:
            continue
        eq = catalog.eq[name]
        bands.append(FilterBand(float(eq["frequency_hz"]), gain, float(eq["q"])))
    for frequency, gain, q in item.extra_peaks:
        scaled = _finite_gain(gain) * factor
        if abs(scaled) > TRIM_EPSILON_DB:
            bands.append(FilterBand(float(frequency), scaled, float(q)))
    return tuple(bands)


def slot_has_nonlinearity(item: DeviceItem, slot: DeviceSlotSettings, chain: DeviceChainSettings) -> bool:
    factor = slot_effective_gain(chain, slot)
    item = _tuned_profile(item, slot)
    return factor > 0.0 and (
        abs(item.h2_percent) > 1e-8 or abs(item.h3_percent) > 1e-8
    )


def device_chain_has_effect(
    chain: DeviceChainSettings | None,
    catalog: DeviceCatalog | None = None,
) -> bool:
    """True only when at least one stage has a real linear or nonlinear effect."""

    if chain is None or not chain.enabled or chain.global_strength <= 0.0:
        return False
    catalog = catalog or load_device_catalog()
    for slot_name, slot in zip(DEVICE_SLOTS, chain.slots):
        if slot_effective_gain(chain, slot) <= 0.0:
            continue
        item = catalog.get(slot.item_id)
        if item is None or item.slot != slot_name:
            continue
        if slot_filter_bands(item, slot, chain, catalog):
            return True
        if slot_has_nonlinearity(item, slot, chain):
            return True
    return False


def peaking_coefficients(
    sample_rate: int, frequency_hz: float, gain_db: float, q: float
) -> tuple[float, float, float, float, float, float] | None:
    """RBJ peaking biquad, normalized so a0 is 1."""

    if abs(gain_db) < 1e-10:
        return None
    sr = float(sample_rate)
    frequency_hz = max(10.0, min(float(frequency_hz), sr * 0.47))
    q = max(0.1, min(10.0, float(q)))
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * math.pi * frequency_hz / sr
    alpha = math.sin(omega) / (2.0 * q)
    cosine = math.cos(omega)
    b0 = 1.0 + alpha * amplitude
    b1 = -2.0 * cosine
    b2 = 1.0 - alpha * amplitude
    a0 = 1.0 + alpha / amplitude
    a1 = -2.0 * cosine
    a2 = 1.0 - alpha / amplitude
    return (
        b0 / a0,
        b1 / a0,
        b2 / a0,
        a1 / a0,
        a2 / a0,
        frequency_hz,
    )


def _band_sos(
    sample_rate: int, frequency_hz: float, gain_db: float, q: float
) -> np.ndarray | None:
    coeff = peaking_coefficients(sample_rate, frequency_hz, gain_db, q)
    if coeff is None:
        return None
    b0, b1, b2, a1, a2, _ = coeff
    return np.asarray([[b0, b1, b2, 1.0, a1, a2]], dtype=np.float64)


def _response_for_band(freqs: np.ndarray, sample_rate: int, band: FilterBand) -> np.ndarray:
    coeff = peaking_coefficients(sample_rate, band.frequency_hz, band.gain_db, band.q)
    if coeff is None:
        return np.zeros(len(freqs), dtype=np.float64)
    b0, b1, b2, a1, a2, _ = coeff
    omega = 2.0 * np.pi * freqs / float(sample_rate)
    z = np.exp(-1j * omega)
    z2 = z * z
    response = (b0 + b1 * z + b2 * z2) / (1.0 + a1 * z + a2 * z2)
    return 20.0 * np.log10(np.maximum(np.abs(response), 1e-15))


def slot_curve_db(
    slot_name: str,
    chain: DeviceChainSettings,
    sample_rate: int,
    freqs: np.ndarray,
    catalog: DeviceCatalog | None = None,
) -> np.ndarray:
    """Linear contribution of one slot from its actual biquad coefficients."""

    freqs = np.asarray(freqs, dtype=np.float64)
    result = np.zeros(len(freqs), dtype=np.float64)
    if not chain.enabled or chain.global_strength <= 0.0:
        return result
    catalog = catalog or load_device_catalog()
    slot = chain.slot(slot_name)
    item = catalog.get(slot.item_id)
    if item is None or item.slot != slot_name:
        return result
    bands = slot_filter_bands(item, slot, chain, catalog)
    if not bands:
        return result
    nyquist = sample_rate * 0.5
    valid = freqs < nyquist
    for band in bands:
        result[valid] += _response_for_band(freqs[valid], sample_rate, band)
    return result


def device_chain_curve_db(
    chain: DeviceChainSettings | None,
    sample_rate: int,
    freqs: np.ndarray,
    catalog: DeviceCatalog | None = None,
) -> np.ndarray:
    """G(f) = sum of 20*log10(|Hi(f)|) for the active linear filters.

    Nonlinear harmonic generation and any dynamics are intentionally excluded.
    """

    freqs = np.asarray(freqs, dtype=np.float64)
    result = np.zeros(len(freqs), dtype=np.float64)
    if chain is None:
        return result
    catalog = catalog or load_device_catalog()
    for slot_name in DEVICE_SLOTS:
        result += slot_curve_db(slot_name, chain, sample_rate, freqs, catalog)
    return result


def maximum_linear_lift_db(
    curve_db: np.ndarray | None,
) -> float:
    if curve_db is None or not len(curve_db):
        return 0.0
    finite = np.asarray(curve_db, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if not finite.size:
        return 0.0
    return max(0.0, float(np.max(finite)))


def _shape_core(x: np.ndarray, c2: float, c3: float) -> np.ndarray:
    """Smooth asymmetric/odd waveshaper with unity small-signal term.

    ``c2 * tanh(x)^2`` is the even term (H2), and
    ``c3 * (x - tanh(x))`` is the odd saturation term (H3).  The input x is
    already the 4x oversampled signal.  This is memoryless; the small DC term
    from the even term is removed once after downsampling in the caller.
    """

    if c2 == 0.0 and c3 == 0.0:
        return x
    t = np.tanh(x)
    y = x.copy()
    if c2 != 0.0:
        y = y + np.float32(c2) * (t * t)
    if c3 != 0.0:
        y = y + np.float32(c3) * (x - t)
    return y


def _oversampled_shape(
    x: np.ndarray,
    c2: float,
    c3: float,
    factor: int = OVERSAMPLE_FACTOR,
    *,
    remove_dc: bool = True,
) -> np.ndarray:
    if x.size == 0 or (c2 == 0.0 and c3 == 0.0):
        return x.astype(np.float32, copy=True)
    original = np.asarray(x, dtype=np.float32)
    pad = min(max(8, factor * 16), max(0, len(original) - 1))
    if pad:
        style = "reflect" if len(original) > 1 else "edge"
        padded = np.pad(original, (pad, pad), mode=style)
    else:
        padded = original
    try:
        up = resample_poly(padded, factor, 1).astype(np.float32, copy=False)
        shaped = _shape_core(up, c2, c3).astype(np.float32, copy=False)
        down = resample_poly(shaped, 1, factor).astype(np.float32, copy=False)
    except Exception:
        # Scipy's polyphase filter requires a non-empty input; any unexpected
        # edge case falls back to a direct curve rather than corrupting audio.
        return original
    start = pad
    stop = start + len(original)
    if len(down) < stop:
        down = np.pad(down, (0, stop - len(down)), mode="constant")
    out = np.asarray(down[start:stop], dtype=np.float32).copy()
    if remove_dc and c2 != 0.0 and out.size:
        # Remove only the DC introduced by the even term; do not discard an
        # intentional DC component already present in the input.
        out -= np.float32(np.mean(out - original, dtype=np.float64))
    return out


def _oversampled_shape_chunked(
    x: np.ndarray,
    c2: float,
    c3: float,
    factor: int = OVERSAMPLE_FACTOR,
    *,
    chunk_size: int = 1 << 19,
    margin: int = 4096,
) -> np.ndarray:
    """Run the 4x path in bounded blocks with overlap-save continuity.

    FIR resampling is linear and the waveshaper is memoryless.  Retaining a
    4096-sample context on both sides and returning only each block's core
    avoids per-block edge transients.  DC introduced by the even term is
    removed once over the whole channel, so chunk means cannot create steps.
    """

    original = np.asarray(x, dtype=np.float32)
    if original.size <= chunk_size or original.size == 0:
        return _oversampled_shape(original, c2, c3, factor)
    out = np.empty_like(original, dtype=np.float32)
    total = len(original)
    for start in range(0, total, chunk_size):
        end = min(total, start + chunk_size)
        context_start = max(0, start - margin)
        context_end = min(total, end + margin)
        piece = _oversampled_shape(
            original[context_start:context_end], c2, c3, factor, remove_dc=False
        )
        offset = start - context_start
        out[start:end] = piece[offset : offset + (end - start)]
    if c2 != 0.0:
        out -= np.float32(np.mean(out - original, dtype=np.float64))
    return out


def _reference_sine(sample_rate: int = 48000, seconds: float = 0.5) -> np.ndarray:
    count = max(256, int(round(sample_rate * seconds)))
    t = np.arange(count, dtype=np.float64) / sample_rate
    amplitude = 10.0 ** (HARMONIC_REFERENCE_DBFS / 20.0)
    return (amplitude * np.sin(2.0 * np.pi * HARMONIC_REFERENCE_HZ * t)).astype(np.float32)


def measure_harmonics_percent(
    signal: np.ndarray, sample_rate: int, fundamental_hz: float = HARMONIC_REFERENCE_HZ
) -> tuple[float, float]:
    """Measure H2/H3 amplitude relative to the fundamental (percent)."""

    values = np.asarray(signal, dtype=np.float64).reshape(-1)
    if values.size < 16:
        return 0.0, 0.0
    values = values - float(np.mean(values))
    window = np.hanning(values.size)
    spectrum = np.fft.rfft(values * window)
    scale = float(sample_rate) / values.size
    def bin_at(frequency: float) -> int:
        return max(1, min(len(spectrum) - 1, int(round(frequency / scale))))
    fundamental = abs(spectrum[bin_at(fundamental_hz)])
    if fundamental <= 1e-20:
        return 0.0, 0.0
    return (
        abs(spectrum[bin_at(2.0 * fundamental_hz)]) / fundamental * 100.0,
        abs(spectrum[bin_at(3.0 * fundamental_hz)]) / fundamental * 100.0,
    )


@lru_cache(maxsize=128)
def calibrated_shaper_coefficients(h2_percent: float, h3_percent: float) -> tuple[float, float]:
    """Calibrate c2/c3 at 1 kHz, -12 dBFS, full intensity.

    The result is cached so the small fitting cost is paid once per unique
    profile pair.  The fit uses the same 4x oversampled path as playback.
    """

    target2 = max(0.0, float(h2_percent))
    target3 = max(0.0, float(h3_percent))
    amplitude = 10.0 ** (HARMONIC_REFERENCE_DBFS / 20.0)
    c2 = 2.0 * (target2 / 100.0) / amplitude if target2 > 0.0 else 0.0
    c3 = 12.0 * (target3 / 100.0) / (amplitude * amplitude) if target3 > 0.0 else 0.0
    if target2 <= 0.0 and target3 <= 0.0:
        return 0.0, 0.0
    reference = _reference_sine(48000)
    for _ in range(5):
        shaped = _oversampled_shape(reference, c2, c3)
        measured2, measured3 = measure_harmonics_percent(shaped, 48000)
        if target2 > 0.0 and measured2 > 1e-12:
            c2 *= target2 / measured2
        if target3 > 0.0 and measured3 > 1e-12:
            c3 *= target3 / measured3
        if target2 <= 0.0:
            c2 = 0.0
        if target3 <= 0.0:
            c3 = 0.0
    return c2, c3


def _apply_nonlinear_stage(
    audio: np.ndarray,
    sample_rate: int,
    item: DeviceItem,
    slot: DeviceSlotSettings,
    chain: DeviceChainSettings,
    should_cancel: Callable[[], bool] | None = None,
) -> np.ndarray:
    factor = slot_effective_gain(chain, slot)
    item = _tuned_profile(item, slot)
    if factor <= 0.0 or (item.h2_percent <= 0.0 and item.h3_percent <= 0.0):
        return audio
    # The stated H2/H3 targets describe the output of a full-intensity stage.
    # The linear EQ runs before the waveshaper, so the sine reaching it already
    # has the stage's gain at 1 kHz.  Convert the post-EQ percentage targets
    # into raw shaper targets at -12 dBFS; generated harmonics are not filtered
    # again, so the second/third harmonic frequencies do not re-enter this
    # conversion.
    catalog = load_device_catalog()
    gain_1k_db = _profile_linear_gain_db(item, catalog, sample_rate, HARMONIC_REFERENCE_HZ)
    gain_1k = 10.0 ** (gain_1k_db / 20.0)
    shape_h2 = item.h2_percent / gain_1k if gain_1k > 0.0 else item.h2_percent
    shape_h3 = item.h3_percent / (gain_1k * gain_1k) if gain_1k > 0.0 else item.h3_percent
    c2, c3 = calibrated_shaper_coefficients(shape_h2, shape_h3)
    c2 *= factor
    c3 *= factor
    if audio.ndim == 1:
        if should_cancel and should_cancel():
            from .rendering import RenderCancelled

            raise RenderCancelled()
        return _oversampled_shape_chunked(audio, c2, c3)
    out = np.empty_like(audio, dtype=np.float32)
    for channel in range(audio.shape[1]):
        if should_cancel and should_cancel():
            from .rendering import RenderCancelled

            raise RenderCancelled()
        out[:, channel] = _oversampled_shape_chunked(audio[:, channel], c2, c3)
    return out


def _profile_linear_gain_db(
    item: DeviceItem, catalog: DeviceCatalog, sample_rate: int, frequency_hz: float
) -> float:
    """Small-signal gain of an item's own linear EQ at one frequency."""

    value = 0.0
    for index, name in enumerate(("low", "mid", "high")):
        gain = _finite_gain(item.tone_db[index])
        if abs(gain) > TRIM_EPSILON_DB:
            eq = catalog.eq[name]
            band = FilterBand(float(eq["frequency_hz"]), gain, float(eq["q"]))
            value += float(_response_for_band(np.asarray([frequency_hz]), sample_rate, band)[0])
    for frequency, gain, q in item.extra_peaks:
        if abs(gain) > TRIM_EPSILON_DB:
            band = FilterBand(float(frequency), float(gain), float(q))
            value += float(_response_for_band(np.asarray([frequency_hz]), sample_rate, band)[0])
    return value


def apply_device_chain(
    audio: np.ndarray,
    sample_rate: int,
    chain: DeviceChainSettings | None,
    catalog: DeviceCatalog | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> np.ndarray:
    """Apply the ordered six-stage device chain to one audio buffer.

    The caller must pass only the processed branch.  Never pass the A/B dry
    reference buffer here.  Inactive / fully bypassed / all-neutral / global
    zero settings return the original array object without copying or filtering.
    """

    if not device_chain_has_effect(chain, catalog):
        return audio
    assert chain is not None
    catalog = catalog or load_device_catalog()
    if audio.ndim not in (1, 2):
        raise ValueError("audio must be mono or stereo")
    if audio.size == 0:
        return audio
    if not np.all(np.isfinite(audio)):
        raise ValueError("audio contains non-finite samples")

    # Track whether any stage actually ran.  If a settings object somehow
    # names only missing items, return the original object bit-for-bit.
    out = np.array(audio, dtype=np.float32, copy=True)
    applied = False
    for slot_name in DEVICE_SLOTS:
        slot = chain.slot(slot_name)
        factor = slot_effective_gain(chain, slot)
        if factor <= 0.0:
            continue
        item = catalog.get(slot.item_id)
        if item is None or item.slot != slot_name:
            logger.warning("器材槽 %s 的 ID %r 无效，已跳过", slot_name, slot.item_id)
            continue
        bands = slot_filter_bands(item, slot, chain, catalog)
        if bands:
            if should_cancel and should_cancel():
                from .rendering import RenderCancelled

                raise RenderCancelled()
            sections = []
            for band in bands:
                sos = _band_sos(sample_rate, band.frequency_hz, band.gain_db, band.q)
                if sos is not None:
                    sections.append(sos)
            if sections:
                out = sosfilt(np.vstack(sections), out, axis=0).astype(np.float32, copy=False)
                applied = True
        if slot_has_nonlinearity(item, slot, chain):
            out = _apply_nonlinear_stage(out, sample_rate, item, slot, chain, should_cancel)
            applied = True
        if should_cancel and should_cancel():
            from .rendering import RenderCancelled

            raise RenderCancelled()
    if not applied:
        return audio
    return np.ascontiguousarray(out, dtype=np.float32)
