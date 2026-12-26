"""Layered amp choices must leave old profiles untouched unless explicitly set."""

from dataclasses import replace

import numpy as np
import pytest

from merodita.amp_options import amp_tuning
from merodita.device_catalog import load_device_catalog
from merodita.device_chain import (
    DeviceSlotSettings,
    DeviceStateStore,
    builtin_presets,
    chain_from_dict,
    chain_to_dict,
    default_chain,
)
from merodita.device_dsp import (
    apply_device_chain,
    device_chain_curve_db,
    measure_harmonics_percent,
    slot_curve_db,
)


CHOICE = dict(amp_mode="ab", amp_family="opamp", amp_part="opa1622", amp_output="otl_ocl")


def _chain(**kwargs):
    slot = DeviceSlotSettings("opamp_opa1622", **kwargs)
    return default_chain(enabled=True).with_slot("amp", slot)


def test_layered_presets_and_cache(tmp_path):
    path = tmp_path / "state.json"
    store = DeviceStateStore(path)
    chain = _chain(**CHOICE)
    preset = store.add_custom("耳放分层", chain)
    store.set_applied(chain, preset.id)
    loaded = DeviceStateStore(path)
    assert loaded.applied_chain == loaded.preset(preset.id).chain == chain
    encoded = chain_to_dict(loaded.applied_chain)["slots"]
    assert {k: encoded["amp"][k] for k in CHOICE} == CHOICE
    assert all(not CHOICE.keys() & row.keys() for k, row in encoded.items() if k != "amp")
    assert chain.slot("amp").cache_key()[-4:] == tuple(CHOICE.values())
    basic = _chain(**{**CHOICE, "amp_output": "default"})
    assert len({v.cache_key() for v in (chain, basic, _chain())}) == 3


def test_legacy_presets_never_infer_or_serialize_new_options():
    for preset in builtin_presets():
        payload = chain_to_dict(preset.chain)
        assert not payload["slots"]["amp"].keys() & CHOICE.keys()
        assert chain_from_dict(payload, load_device_catalog()) == preset.chain
        assert len(preset.chain.slot("amp").cache_key()) == 6


@pytest.mark.parametrize("invalid", [
    {"amp_mode": "unknown"}, {"amp_family": "tube"}, {"amp_part": "300b"},
    {"amp_output": ""}, {"amp_output": []}, {"amp_part": 7}, {"amp_mode": None},
])
def test_bad_choice_keeps_legacy_tone_and_manual_trims(invalid):
    old = _chain(mid_trim_db=0.5, intensity=0.65)
    raw = chain_to_dict(old)
    raw["slots"]["amp"].update({**CHOICE, **invalid})
    raw["slots"]["dac"].update(CHOICE)
    assert chain_from_dict(raw, load_device_catalog()) == old
    assert replace(old.slot("amp"), **{**CHOICE, **invalid}) == old.slot("amp")


@pytest.mark.parametrize("rate", [44100, 48000, 96000])
def test_layered_curve_matches_actual_linear_stage_and_bypass(rate):
    # Use the same filters without the nonlinear stage to isolate the graph.
    catalog = load_device_catalog()
    catalog = replace(catalog, items=tuple(
        replace(item, h2_percent=0.0, h3_percent=0.0) if item.slot == "amp" else item
        for item in catalog.items
    ))
    chain = replace(_chain(**CHOICE, intensity=0.6, high_trim_db=0.25), global_strength=1.2)
    probe = np.zeros(rate, dtype=np.float32)
    probe[rate // 4] = 1.0
    freqs = np.asarray([90, 900, 2000, 8000, 16000])
    curve = device_chain_curve_db(chain, rate, freqs, catalog)
    plain = replace(_chain(intensity=0.6, high_trim_db=0.25), global_strength=1.2)
    assert not np.allclose(curve, device_chain_curve_db(plain, rate, freqs, catalog))
    np.testing.assert_array_equal(curve, slot_curve_db("amp", chain, rate, freqs, catalog))
    spectrum = np.fft.rfft(apply_device_chain(probe, rate, chain, catalog))
    np.testing.assert_allclose(20 * np.log10(abs(spectrum[freqs])), curve, atol=0.002)
    for disabled in (_chain(**CHOICE, bypassed=True), _chain(**CHOICE, intensity=0.0),
                     replace(chain, global_strength=0.0), replace(chain, enabled=False)):
        assert apply_device_chain(probe, rate, disabled) is probe
        assert not device_chain_curve_db(disabled, rate, freqs).any()


def test_layered_harmonics_use_adjusted_targets_once():
    rate = 48000
    probe = (10 ** (-12 / 20) * np.sin(2 * np.pi * 1000 * np.arange(rate) / rate)).astype(np.float32)
    chain = _chain(**CHOICE)
    item = load_device_catalog().get(chain.slot("amp").item_id)
    *_, h2, h3 = amp_tuning(*CHOICE.values())
    assert (h2, h3) != (1.0, 1.0)
    output = apply_device_chain(probe, rate, chain)
    targets = item.h2_percent * h2, item.h3_percent * h3
    np.testing.assert_allclose(measure_harmonics_percent(output, rate), targets, rtol=0.04, atol=0.0002)
