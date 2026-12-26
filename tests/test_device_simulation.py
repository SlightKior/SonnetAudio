from __future__ import annotations

import dataclasses
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from merodita.audio_fx import AudioFxSettings
from merodita.device_catalog import (
    DEVICE_SLOTS,
    SLOT_LABELS,
    load_device_catalog,
)
from merodita.device_chain import (
    DEVICE_ALGORITHM_VERSION,
    DEVICE_SCHEMA_VERSION,
    DeviceChainSettings,
    DeviceSlotSettings,
    DeviceState,
    DeviceStateStore,
    builtin_presets,
    chain_to_dict,
    default_chain,
    load_device_state,
    save_device_state,
)
from merodita.device_dsp import (
    apply_device_chain,
    calibrated_shaper_coefficients,
    device_chain_curve_db,
    device_chain_has_effect,
    measure_harmonics_percent,
    slot_curve_db,
)
from merodita.db import Repository
from merodita.library import LibraryService
from merodita.device_dsp import (
    _oversampled_shape,
    _oversampled_shape_chunked,
    _reference_sine,
    _shape_core,
)
from merodita.loudness import integrated_loudness
from merodita.manual_eq import default_manual_eq
from merodita.models import SegmentDraft
from merodita.paths import AppPaths, package_asset
from merodita.rendering import CurveRef, RenderEngine, RenderRequest, render_request_key
from merodita.rendering import RenderCancelled
from merodita.ui.device_page import DeviceSimulationPage
from merodita.ui.device_page import CUSTOM_PRESET_ID
from merodita.ui.device_artwork import (
    ARTWORK_HEIGHT,
    ARTWORK_WIDTH,
    artwork_cache_info,
    artwork_pixmap,
    clear_artwork_cache,
)
from merodita.ui.theme import STYLE_OPTIONS, THEME_OPTIONS, build_style_sheet
from merodita.ui import main_window as ui

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _sine(sample_rate: int = 48000, frequency: float = 1000.0, db: float = -12.0, seconds: float = 1.0) -> np.ndarray:
    count = int(round(sample_rate * seconds))
    t = np.arange(count, dtype=np.float64) / sample_rate
    amplitude = 10.0 ** (db / 20.0)
    return (amplitude * np.sin(2.0 * np.pi * frequency * t)).astype(np.float32)


def _amp_chain(item_id: str, *, intensity: float = 1.0, sample_rate: int = 48000) -> DeviceChainSettings:
    return default_chain(enabled=True).with_slot(
        "amp", DeviceSlotSettings(item_id=item_id, intensity=intensity)
    )


def _make_track(path: Path, sample_rate: int = 48000, seconds: float = 2.0) -> None:
    frames = int(sample_rate * seconds)
    axis = np.arange(frames) / sample_rate
    left = 0.08 * np.sin(2 * np.pi * 180 * axis) + 0.03 * np.sin(2 * np.pi * 1200 * axis)
    right = 0.08 * np.sin(2 * np.pi * 220 * axis) + 0.03 * np.sin(2 * np.pi * 900 * axis)
    sf.write(str(path), np.stack([left, right], axis=1).astype(np.float32), sample_rate)


def _request(track_path: Path, device_chain: DeviceChainSettings | None = None) -> RenderRequest:
    return RenderRequest(
        job_id=1,
        track_id=7,
        track_path=str(track_path),
        duration_ms=2000,
        sample_rate=48000,
        source=CurveRef(2, "Source", str(FIXTURES / "Sennheiser HD 480 Pro L.csv")),
        targets={1: CurveRef(1, "Target", str(FIXTURES / "Sennheiser HD 660S2.csv"))},
        segments=[SegmentDraft(0, 2000, 1)],
        crossfade_ms=30,
        manual_eq=default_manual_eq(),
        audio_fx=AudioFxSettings(reverb_preset="off", crossfeed_preset="off"),
        device_chain=device_chain,
    )


REMOVED_CABLE_IDS = {
    "interconnect_vintage",
    "interconnect_silk",
    "interconnect_warm",
    "interconnect_bright",
    "headphone_vintage",
    "headphone_silk",
    "headphone_warm",
    "headphone_bright",
}


def test_catalog_covers_all_88_assets_with_removed_cables_excluded() -> None:
    catalog = load_device_catalog()
    assert catalog.count == 88
    assert {slot: len(catalog.options(slot)) for slot in DEVICE_SLOTS} == {
        "source": 10,
        "digital": 7,
        "dac": 19,
        "interconnect": 9,
        "amp": 35,
        "headphone": 8,
    }
    assert sum(len(catalog.options(slot)) for slot in DEVICE_SLOTS) == 88
    assert not (set(item.id for item in catalog.items) & REMOVED_CABLE_IDS)
    for slot in ("interconnect", "headphone"):
        names = {item.name for item in catalog.options(slot)}
        assert not ({"柔丝", "暖铜", "亮银", "复古铜线"} & names)
    # All opamp and tube illustrations are entries in the fifth (amp) slot,
    # not extra signal stages.
    amp_groups = {item.group for item in catalog.options("amp")}
    assert {"amp", "opamp", "tube"} <= amp_groups
    valid_devices = {"BJT", "MOSFET", "JFET", "opamp", "tube", "hybrid", "reference"}
    for item in catalog.options("amp"):
        if item.amp_device is not None:
            assert item.amp_device in valid_devices
        if item.amp_class in catalog.amp_compatibility:
            if item.amp_device is not None:
                assert item.amp_device in catalog.amp_compatibility[item.amp_class]
    for item in catalog.items:
        assert item.description
        assert all(math.isfinite(value) for value in item.tone_db)
        assert item.asset_path.is_file()
        assert item.asset_path.suffix == ".svg"
        assert item.h2_percent >= 0 and item.h3_percent >= 0
    assert catalog.disclaimer == "风格化调音，非实物测量或 1:1 复刻。参数是创意目标，不是厂家实测。"
    # These are creative starting points, not measurements of real devices.
    assert catalog.get("source_vinyl").name == "黑胶唱机"
    assert catalog.get("source_digital").tone_db == (0.0, 0.0, 0.0)
    assert catalog.get("dac_reference").h2_percent == 0.0
    assert catalog.get("amp_reference").h2_percent == 0.0
    assert catalog.get("digital_direct").creative_micro_eq is False
    assert catalog.get("digital_usb_silver").creative_micro_eq is True
    # Both TDA1541 variants intentionally share the same creative target.
    assert catalog.get("dac_tda1541a").tone_db == catalog.get("dac_tda1541").tone_db


def test_all_supplied_svgs_are_local_192x128_and_qt_loadable() -> None:
    app = _app()
    catalog = load_device_catalog()
    devices_root = package_asset("devices")
    assert not (devices_root / "gallery-light.png").exists()
    assert not (devices_root / "gallery-dark.png").exists()
    assert not (devices_root / "README.md").exists()

    external = re.compile(r"(?:href\s*=\s*[\"'](?!#)|<image\b|<script\b|@font-face|url\(\s*['\"]?(?!#))", re.I)
    for item in catalog.items:
        raw = item.asset_path.read_text(encoding="utf-8")
        assert not external.search(raw), item.id
        assert 'width="192"' in raw and 'height="128"' in raw and 'viewBox="0 0 192 128"' in raw
        renderer = QSvgRenderer(str(item.asset_path))
        assert renderer.isValid(), item.id
        assert renderer.defaultSize().width() == 192
        assert renderer.defaultSize().height() == 128
        image = QImage(192, 128, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            renderer.render(painter, QRectF(0, 0, 192, 128))
        finally:
            painter.end()
        assert any(
            image.pixelColor(x, y).alpha() > 0
            for x in range(4, 192, 11)
            for y in range(4, 128, 9)
        ), item.id
    app.processEvents()


def test_artwork_cache_is_transparent_three_by_two_and_dpr_specific() -> None:
    _app()
    clear_artwork_cache()
    path = package_asset("devices/source/cd.svg")
    first = artwork_pixmap(path, ARTWORK_WIDTH, ARTWORK_HEIGHT, 1.0)
    same = artwork_pixmap(path, ARTWORK_WIDTH, ARTWORK_HEIGHT, 1.0)
    hidpi = artwork_pixmap(path, ARTWORK_WIDTH, ARTWORK_HEIGHT, 2.0)
    assert first is same
    assert hidpi is not first
    assert (first.width(), first.height()) == (120, 80)
    assert (hidpi.width(), hidpi.height()) == (240, 160)
    assert abs(hidpi.devicePixelRatio() - 2.0) < 1e-6
    assert artwork_cache_info()["pixmaps"] == 2
    assert artwork_pixmap(package_asset("devices/source/not-there.svg")) is None
    # A fresh DPR gets its own cache entry; no resampling of an old pixmap.
    artwork_pixmap(path, ARTWORK_WIDTH, ARTWORK_HEIGHT, 1.5)
    assert artwork_cache_info()["pixmaps"] == 3


def test_device_state_roundtrip_and_corrupt_or_future_fallback(tmp_path: Path) -> None:
    catalog = load_device_catalog()
    path = tmp_path / "device_chain.json"
    default = load_device_state(path, catalog)
    assert default.applied_chain == default_chain(enabled=False)
    assert default.applied_chain.enabled is False
    assert default.active_preset_id == "full_bypass"

    path.write_text("{ this is not json", encoding="utf-8")
    assert load_device_state(path, catalog).applied_chain == default_chain(enabled=False)
    path.write_text(json.dumps({"schema_version": DEVICE_SCHEMA_VERSION + 1}), encoding="utf-8")
    assert load_device_state(path, catalog).applied_chain == default_chain(enabled=False)

    raw = {
        "schema_version": DEVICE_SCHEMA_VERSION,
        "applied_chain": {
            "enabled": True,
            "global_strength": 99,
            "slots": {
                "source": {"item_id": "not-a-device", "intensity": float("nan")},
                "digital": {"item_id": "source_cd", "intensity": 4, "bypassed": "true"},
                "amp": {"item_id": "amp_a_discrete", "intensity": -5, "low_trim_db": 100},
            },
        },
        "active_preset_id": "not-a-preset",
        "custom_presets": [
            {"id": "dup", "name": "琥珀人声", "chain": chain_to_dict(default_chain(enabled=True))},
            {"id": "custom-ok", "name": "我的自建", "chain": chain_to_dict(default_chain(enabled=True))},
        ],
    }
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = load_device_state(path, catalog)
    assert loaded.applied_chain.global_strength == 1.5
    assert loaded.applied_chain.slot("source").item_id == "source_digital"
    assert loaded.applied_chain.slot("digital").item_id == "digital_direct"
    assert loaded.applied_chain.slot("amp").item_id == "amp_a_discrete"
    assert loaded.applied_chain.slot("amp").intensity == 0.0
    assert loaded.applied_chain.slot("amp").low_trim_db == 6.0
    assert loaded.active_preset_id is None
    # A custom name colliding with a builtin is discarded, not allowed to
    # shadow the read-only preset.
    assert [preset.name for preset in loaded.custom_presets] == ["我的自建"]
    assert loaded.custom_presets[0].chain.enabled is True


def test_custom_preset_crud_persists_and_builtins_are_readonly(tmp_path: Path) -> None:
    catalog = load_device_catalog()
    path = tmp_path / "device_chain.json"
    store = DeviceStateStore(path, catalog)
    assert len(store.builtin) == 8
    assert store.preset("full_bypass").chain.enabled is False
    for preset in store.builtin:
        assert preset.builtin and preset.name
    with pytest.raises(ValueError):
        store.rename_custom("amber_voice", "不能改")
    with pytest.raises(ValueError):
        store.delete_custom("amber_voice")
    with pytest.raises(ValueError):
        store.add_custom("琥珀人声", default_chain(enabled=True))

    source = store.builtin[1].chain
    created = store.add_custom("我的人声", source)
    assert not created.builtin and created.chain == source
    store.set_applied(source, created.id)
    renamed = store.rename_custom(created.id, "我的人声 2")
    assert renamed.name == "我的人声 2"
    loaded = DeviceStateStore(path, catalog)
    assert loaded.applied_chain == source
    assert loaded.active_preset_id == created.id
    assert [p.name for p in loaded.custom_presets] == ["我的人声 2"]
    assert all(p.name != "我的人声 2" for p in loaded.builtin)
    with pytest.raises(ValueError):
        loaded.add_custom("我的人声 2", source)
    loaded.delete_custom(created.id)
    assert not loaded.custom_presets and loaded.active_preset_id is None
    assert DeviceStateStore(path, catalog).applied_chain == source
    assert not list(tmp_path.glob(".device-state-*.tmp"))


def test_builtin_presets_match_the_supplied_flavour_table() -> None:
    by_id = {preset.id: preset for preset in builtin_presets()}
    catalog = load_device_catalog()
    assert [p.name for p in builtin_presets()] == [
        "全链直通",
        "琥珀人声",
        "黑胶夜场",
        "晴空弦乐",
        "深潜低频",
        "磁带黄昏",
        "午夜爵士",
        "无",
    ]
    expected = {
        "amber_voice": {
            "source": ("source_cd", 45),
            "dac": ("dac_tda1541a", 60),
                "interconnect": ("interconnect_ofc", 25),
                "amp": ("tube_single_ended", 65),
                "headphone": ("headphone_ofc", 20),
        },
        "vinyl_night": {
            "source": ("source_vinyl", 75),
            "amp": ("amp_a_discrete", 55),
                "headphone": ("headphone_silver", 30),
        },
        "clear_strings": {
            "dac": ("dac_cs43198", 75),
            "interconnect": ("interconnect_silver", 20),
            "amp": ("amp_ab_opamp", 40),
        },
        "deep_bass": {
            "source": ("source_cd", 40),
            "dac": ("dac_es9038pro", 45),
            "amp": ("amp_class_d", 85),
            "headphone": ("headphone_occ", 35),
        },
        "tape_dusk": {
            "source": ("source_reel", 60),
            "dac": ("dac_r2r_nos", 45),
                "interconnect": ("interconnect_silver", 30),
            "amp": ("amp_ab_opamp", 50),
        },
        "midnight_jazz": {
            "source": ("source_vinyl", 60),
            "dac": ("dac_pcm1704", 45),
            "interconnect": ("interconnect_ofc", 20),
            "amp": ("tube_300b", 55),
            "headphone": ("headphone_spc", 30),
        },
    }
    for preset_id, values in expected.items():
        chain = by_id[preset_id].chain
        assert chain.enabled and chain.global_strength == 1.0
        for slot_name, (item_id, percent) in values.items():
            slot = chain.slot(slot_name)
            assert slot.item_id == item_id
            assert catalog.get(item_id) is not None
            assert abs(slot.intensity - percent / 100.0) < 1e-9
            assert slot.bypassed is False
        # Every builtin uses a truly transparent digital line.
        assert chain.slot("digital").item_id == "digital_direct"
    assert by_id["full_bypass"].chain.enabled is False
    assert not device_chain_has_effect(by_id["full_bypass"].chain)


def test_none_preset_disables_the_chain_and_reports_inactive(
    tmp_path: Path,
) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
    page.apply_draft()
    assert page.applied_chain.enabled is True
    assert page.card_status()[1] is True

    page.preset_combo.setCurrentIndex(page.preset_combo.findData("none"))
    app.processEvents()
    assert page.preset_combo.currentText() == "内置：无"
    assert page.selected_preset_id == "none"
    assert page.draft_chain.enabled is False
    page.apply_draft()
    assert page.store.active_preset_id == "none"
    assert page.applied_chain.enabled is False
    assert page.card_status() == ("未启用", False)
    reloaded = DeviceSimulationPage(tmp_path / "device_chain.json")
    assert reloaded.selected_preset_id == "none"
    assert reloaded.preset_combo.currentText() == "内置：无"
    assert reloaded.card_status() == ("未启用", False)
    reloaded.deleteLater()
    page.deleteLater()
    app.processEvents()


def test_packaged_resource_path_resolves_inside_meipass(monkeypatch, tmp_path: Path) -> None:
    fake = tmp_path / "bundle"
    directory = fake / "merodita" / "assets" / "devices"
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(fake), raising=False)
    assert package_asset("devices/manifest.json") == directory / "manifest.json"


def test_cache_key_changes_for_all_output_affecting_fields() -> None:
    chain = builtin_presets()[1].chain
    key = chain.cache_key()
    assert DEVICE_ALGORITHM_VERSION in key
    variants = [
        dataclasses.replace(chain, enabled=False),
        dataclasses.replace(chain, global_strength=0.5),
        chain.with_slot("source", dataclasses.replace(chain.slot("source"), item_id="source_reel")),
        chain.with_slot("source", dataclasses.replace(chain.slot("source"), intensity=0.4)),
        chain.with_slot("source", dataclasses.replace(chain.slot("source"), bypassed=True)),
        chain.with_slot(
            "amp",
            dataclasses.replace(chain.slot("amp"), low_trim_db=0.2, mid_trim_db=-0.2, high_trim_db=0.1),
        ),
    ]
    assert all(variant.cache_key() != key for variant in variants)
    assert len({variant.cache_key() for variant in variants}) == len(variants)


def test_inactive_bypassed_zero_global_and_neutral_paths_are_object_identical() -> None:
    fs = 48000
    audio = np.random.default_rng(1).normal(0, 0.05, (4096, 2)).astype(np.float32)
    neutral = default_chain(enabled=True)
    active = builtin_presets()[1].chain
    all_bypassed = dataclasses.replace(
        active,
        slots=tuple(dataclasses.replace(slot, bypassed=True) for slot in active.slots),
    )
    zero_intensity = dataclasses.replace(
        active,
        slots=tuple(dataclasses.replace(slot, intensity=0.0) for slot in active.slots),
    )
    for chain in (
        None,
        default_chain(enabled=False),
        builtin_presets()[0].chain,
        neutral,
        dataclasses.replace(active, enabled=False),
        dataclasses.replace(active, global_strength=0.0),
        all_bypassed,
        zero_intensity,
    ):
        assert not device_chain_has_effect(chain)
        assert apply_device_chain(audio, fs, chain) is audio


def test_every_slot_bypass_equals_zero_intensity_and_never_changes_other_slots() -> None:
    fs = 48000
    audio = _sine(fs, 440.0, -18.0, 0.25).astype(np.float32)[:, None] * np.array([0.7, 0.4], dtype=np.float32)
    chain = builtin_presets()[1].chain
    freqs = np.asarray([90.0, 900.0, 8000.0])
    for slot_name in DEVICE_SLOTS:
        slot = chain.slot(slot_name)
        assert device_chain_has_effect(chain)
        bypassed = chain.with_slot(slot_name, dataclasses.replace(slot, bypassed=True))
        zeroed = chain.with_slot(slot_name, dataclasses.replace(slot, intensity=0.0))
        assert np.array_equal(
            apply_device_chain(audio, fs, bypassed),
            apply_device_chain(audio, fs, zeroed),
        )
        # Bypassing this slot must not alter the computed curve of another.
        for other in DEVICE_SLOTS:
            if other != slot_name:
                assert np.array_equal(
                    slot_curve_db(other, chain, fs, freqs),
                    slot_curve_db(other, bypassed, fs, freqs),
                )


@pytest.mark.parametrize("sample_rate", [44100, 48000, 96000, 192000])
def test_computed_curve_matches_actual_linear_filter_response(sample_rate: int) -> None:
    catalog = load_device_catalog()
    chain = (
        default_chain(enabled=True)
        .with_slot("source", DeviceSlotSettings("source_cd", 0.7))
        .with_slot("dac", DeviceSlotSettings("dac_pcm1704", 0.8))
        .with_slot("headphone", DeviceSlotSettings("headphone_ofc", 0.5))
    )
    frequencies = np.asarray([20.0, 90.0, 900.0, 2000.0, 8000.0, 16000.0, 20000.0])
    calculated = device_chain_curve_db(chain, sample_rate, frequencies, catalog)
    frames = sample_rate * 2
    impulse = np.zeros(frames, dtype=np.float32)
    impulse[frames // 2] = 1.0
    measured = np.fft.rfft(apply_device_chain(impulse, sample_rate, chain, catalog).astype(np.float64))
    bins = np.rint(frequencies * frames / sample_rate).astype(int)
    levels = 20.0 * np.log10(np.maximum(np.abs(measured[bins]), 1e-20))
    assert np.max(np.abs(levels - calculated)) < 0.002
    assert np.max(abs(slot_curve_db("source", chain, sample_rate, frequencies, catalog))) > 0.05
    disabled = dataclasses.replace(chain, enabled=False)
    assert np.allclose(device_chain_curve_db(disabled, sample_rate, frequencies, catalog), 0.0)
    assert np.allclose(slot_curve_db("source", disabled, sample_rate, frequencies, catalog), 0.0)


@pytest.mark.parametrize("sample_rate", [44100, 48000, 96000, 192000])
def test_amp_harmonic_calibration_matches_measured_output(sample_rate: int) -> None:
    catalog = load_device_catalog()
    probe = _sine(sample_rate, 1000.0, -12.0, 0.5)
    for item_id, target2, target3 in (
        ("amp_a_discrete", 0.30, 0.08),
        ("amp_ab_opamp", 0.08, 0.10),
        ("amp_b_discrete", 0.05, 0.30),
        ("amp_class_d", 0.04, 0.12),
        ("tube_single_ended", 1.20, 0.20),
        ("tube_300b", 1.50, 0.15),
    ):
        output = apply_device_chain(probe, sample_rate, _amp_chain(item_id), catalog)
        h2, h3 = measure_harmonics_percent(output, sample_rate)
        assert abs(h2 - target2) <= max(0.004, target2 * 0.04), (sample_rate, item_id, h2)
        assert abs(h3 - target3) <= max(0.004, target3 * 0.04), (sample_rate, item_id, h3)
    # The three-way H2/H3 ratios are genuinely different primitives.
    assert catalog.get("amp_a_discrete").h2_percent > catalog.get("amp_b_discrete").h2_percent
    assert catalog.get("amp_b_discrete").h3_percent > catalog.get("amp_a_discrete").h3_percent


def test_tape_vinyl_saturation_is_adjustable_and_zero_is_linear() -> None:
    catalog = load_device_catalog()
    fs = 48000
    probe = _sine(fs, 1000.0, -12.0, 0.6)
    for item_id in ("source_vinyl", "source_reel"):
        results = []
        for intensity in (0.0, 0.3, 0.65, 1.0):
            chain = default_chain(enabled=True).with_slot(
                "source", DeviceSlotSettings(item_id, intensity)
            )
            h2, h3 = measure_harmonics_percent(apply_device_chain(probe, fs, chain, catalog), fs)
            results.append((h2, h3))
        assert results[0][0] < 0.005 and results[0][1] < 0.005
        assert results[-1][0] > results[1][0] > results[0][0]
        assert results[-1][1] > results[1][1] > results[0][1]
    assert catalog.get("source_vinyl").h2_percent > 0.0
    assert catalog.get("source_reel").h3_percent > 0.0


def test_four_x_oversampling_suppresses_high_frequency_aliases() -> None:
    fs = 44100
    t = np.arange(fs) / fs
    high = (0.5 * np.sin(2 * np.pi * 19000.0 * t)).astype(np.float32)
    c2, c3 = calibrated_shaper_coefficients(1.5, 0.15)
    direct = _shape_core(high, c2, c3)
    oversampled = _oversampled_shape(high, c2, c3)
    assert len(oversampled) == len(high)
    window = np.hanning(len(high))
    def amplitude(signal, frequency):
        spectrum = np.abs(np.fft.rfft(signal * window))
        index = int(round(frequency / (fs / len(signal))))
        return float(spectrum[index])
    for alias in (6100.0, 12900.0):
        assert amplitude(oversampled, alias) < amplitude(direct, alias) * 0.2
    # The shape is not accidentally a no-op.
    assert amplitude(oversampled, 19000.0) > 0.05


def test_chunked_oversampling_is_continuous_and_matches_whole_buffer() -> None:
    fs = 48000
    rng = np.random.default_rng(17)
    signal = (0.1 * rng.normal(size=fs * 3)).astype(np.float32)
    c2, c3 = calibrated_shaper_coefficients(1.2, 0.2)
    whole = _oversampled_shape(signal, c2, c3)
    for chunk_size, margin in ((50000, 512), (131072, 4096)):
        chunked = _oversampled_shape_chunked(
            signal, c2, c3, chunk_size=chunk_size, margin=margin
        )
        assert len(chunked) == len(signal)
        assert np.array_equal(chunked, whole)


def test_device_chain_honours_cooperative_cancellation() -> None:
    fs = 48000
    calls = []
    chain = default_chain(enabled=True).with_slot("dac", DeviceSlotSettings("dac_es9038pro", 1.0))
    signal = _sine(fs, 700.0, -18.0, 0.2)

    def should_cancel() -> bool:
        calls.append(1)
        return len(calls) >= 2

    with pytest.raises(RenderCancelled):
        apply_device_chain(signal, fs, chain, should_cancel=should_cancel)
    assert len(calls) >= 2


def test_device_chain_handles_empty_short_silent_mono_stereo_and_extremes() -> None:
    fs = 48000
    chain = _amp_chain("tube_300b")
    empty = np.zeros((0, 2), dtype=np.float32)
    assert apply_device_chain(empty, fs, chain).shape == (0, 2)
    for length in (1, 2, 3, 8, 65, 257):
        mono = np.linspace(-0.01, 0.01, length, dtype=np.float32)
        stereo = np.stack((mono, -mono), axis=1)
        for audio in (mono, stereo):
            out = apply_device_chain(audio, fs, chain)
            assert out.shape == audio.shape
            assert out.dtype == np.float32
            assert np.isfinite(out).all()
    silence = np.zeros((fs, 2), dtype=np.float32)
    assert np.max(np.abs(apply_device_chain(silence, fs, chain))) < 1e-8
    extreme = np.random.default_rng(8).uniform(-8.0, 8.0, (fs, 2)).astype(np.float32)
    assert np.isfinite(apply_device_chain(extreme, fs, chain)).all()
    invalid = np.zeros((16, 2), dtype=np.float32)
    invalid[1, 0] = np.nan
    with pytest.raises(ValueError):
        apply_device_chain(invalid, fs, chain)


def test_rendered_device_chain_preserves_dry_reference_loudness_and_cache(tmp_path: Path) -> None:
    path = tmp_path / "track.wav"
    _make_track(path)
    baseline = _request(path, default_chain(enabled=False))
    active = _request(path, builtin_presets()[1].chain)
    assert render_request_key(active) != render_request_key(baseline)
    base = RenderEngine().render(baseline)
    result = RenderEngine().render(active)
    assert base.processed_changed and not base.bypass_all
    assert not result.bypass_all
    assert result.processed_changed and result.device_applied
    assert np.array_equal(result.dry, base.dry)
    assert not np.array_equal(result.processed, base.processed)
    assert result.reference_lufs == base.reference_lufs
    assert result.normalized_lufs is not None and base.normalized_lufs is not None
    assert abs(result.normalized_lufs - base.normalized_lufs) < 0.01
    assert abs(result.normalized_lufs - result.reference_lufs) < 0.05
    assert np.max(np.abs(result.processed)) <= 0.9801
    assert np.max(np.abs(result.dry)) <= 0.9801
    assert integrated_loudness(result.processed, result.sample_rate) > -40.0
    # All disabled device references share the ordinary render path exactly.
    assert np.array_equal(base.processed, RenderEngine().render(baseline).processed)


def test_device_only_playback_is_processed_even_without_headphone_target(tmp_path: Path) -> None:
    path = tmp_path / "track.wav"
    _make_track(path)
    request = _request(path, builtin_presets()[1].chain)
    request.source = None
    request.targets = {}
    request.segments = [SegmentDraft(0, 2000, None)]
    result = RenderEngine().render(request)
    assert result.bypass_all
    assert result.processed_changed and result.device_applied
    assert not np.array_equal(result.processed, result.dry)
    assert result.loudness_matched


def test_device_page_preset_apply_draft_and_render_state(tmp_path: Path) -> None:
    app = _app()
    path = tmp_path / "device_chain.json"
    page = DeviceSimulationPage(path)
    applied: list[DeviceChainSettings] = []
    compares: list[tuple[str, object]] = []
    page.apply_requested.connect(applied.append)
    page.compare_changed.connect(lambda mode, slot: compares.append((mode, slot)))
    assert page.applied_chain.enabled is False
    assert page.card_status() == ("未启用", False)
    assert page.selected_slot == "source"
    assert page.preset_combo.count() == 9
    assert page.preset_combo.itemText(page.preset_combo.findData(CUSTOM_PRESET_ID)) == "自定义"
    assert page.apply_button.isEnabled() is False

    page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
    app.processEvents()
    assert page.draft_chain.enabled is True
    assert page.dirty and page.apply_button.isEnabled()
    assert page.cards["amp"]._item.id == "tube_single_ended"
    assert not applied
    page.apply_draft()
    app.processEvents()
    assert len(applied) == 1
    assert not page.dirty and not page.apply_button.isEnabled()
    assert page.applied_chain == page.draft_chain
    assert page.card_status()[0] == "已启用：琥珀人声"
    assert path.exists()
    assert page.compare_chain_button.isEnabled()

    page.compare_chain_button.click()
    assert page.compare_mode == "chain"
    assert compares[-1] == ("chain", None)
    assert page.effective_chain_for_render().enabled is False
    page.compare_chain_button.click()
    assert page.compare_mode == "off" and compares[-1] == ("off", None)
    assert page.effective_chain_for_render().enabled is True

    page._on_card_selected("dac")
    page.compare_stage_button.click()
    assert page.compare_mode == "stage" and page.compare_slot == "dac"
    assert page.effective_chain_for_render().slot("dac").bypassed is True
    assert page.effective_chain_for_render().slot("amp").bypassed is False
    # Selecting another stage while in stage-compare mode re-renders that
    # stage only; it does not persist any draft.
    page._on_card_selected("amp")
    assert page.compare_slot == "amp" and compares[-1] == ("stage", "amp")
    page.stop_compare()
    assert page.compare_mode == "off" and page.effective_chain_for_render() == page.applied_chain
    page.deleteLater()
    app.processEvents()


def test_device_cards_are_keyboard_selectable(tmp_path: Path) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.show()
    app.processEvents()
    assert page.selected_slot == "source"
    page.cards["digital"].setFocus()
    QTest.keyClick(page.cards["digital"], Qt.Key.Key_Return)
    app.processEvents()
    assert page.selected_slot == "digital"
    assert page.slot_heading.text().endswith("数字线")
    page.cards["headphone"].setFocus()
    QTest.keyClick(page.cards["headphone"], Qt.Key.Key_Space)
    app.processEvents()
    assert page.selected_slot == "headphone"
    page.close()
    page.deleteLater()
    app.processEvents()


def test_device_real_double_click_and_keyboard_choose(tmp_path: Path) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.resize(1152, 842)
    page.show()
    app.processEvents()
    popups = []
    page.selector_combo.showPopup = lambda: popups.append(page.selected_slot)
    page.amp_combos[0].showPopup = lambda: popups.append("amp")
    for slot in DEVICE_SLOTS:
        QTest.mouseDClick(page.cards[slot].artwork, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert page.selected_slot == slot
        assert page._armed_slot is None
    assert popups == list(DEVICE_SLOTS)
    QTest.mouseClick(page.cards["amp"].artwork, Qt.MouseButton.LeftButton)
    QTest.mouseDClick(page.cards["amp"].artwork, Qt.MouseButton.LeftButton)
    assert popups == [*DEVICE_SLOTS, "amp"]
    QTest.keyClick(page.cards["dac"], Qt.Key.Key_Return)
    assert page.selected_slot == "dac" and popups[-1] == "amp"
    QTest.keyClick(page.cards["dac"], Qt.Key.Key_Space)
    assert popups == [*DEVICE_SLOTS, "amp", "dac"]
    assert not page.dirty
    page.close()
    page.deleteLater()
    app.processEvents()


def test_device_icon_needs_one_click_for_settings_and_a_second_to_choose(
    tmp_path: Path,
) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.show()
    app.processEvents()
    popups: list[str] = []
    page.selector_combo.showPopup = lambda: popups.append(page.selected_slot)

    # The initial selection does not count as a click.  The first click on
    # any artwork activates its settings; the next click on that same
    # artwork opens the device chooser.
    QTest.mouseClick(page.cards["digital"].artwork, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert page.selected_slot == "digital"
    assert page.slot_heading.text().endswith("数字线")
    assert not popups
    QTest.mouseClick(page.cards["digital"].artwork, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert popups == ["digital"]

    QTest.mouseClick(page.cards["source"].artwork, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert page.selected_slot == "source"
    assert popups == ["digital"]
    QTest.mouseClick(page.cards["source"].artwork, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert popups == ["digital", "source"]
    assert "再次单击选择设备" in page.cards["source"].artwork.toolTip()
    page.close()
    page.deleteLater()
    app.processEvents()


def test_explicit_custom_choice_is_always_available_and_keeps_the_draft(
    tmp_path: Path,
) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    custom_index = page.preset_combo.findData(CUSTOM_PRESET_ID)
    assert custom_index >= 0
    assert page.preset_combo.itemText(custom_index) == "自定义"

    page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
    app.processEvents()
    draft = page.draft_chain
    assert page.selected_preset_id == "amber_voice"
    page.preset_combo.setCurrentIndex(custom_index)
    app.processEvents()
    assert page.selected_preset_id is None
    assert page.draft_chain == draft
    assert page.preset_combo.currentData() == CUSTOM_PRESET_ID
    assert not page.rename_button.isEnabled()
    assert not page.delete_button.isEnabled()
    assert not page.revert_preset_button.isEnabled()
    assert page.save_state_label.text() == "自定义搭配，另存后保留"

    page.new_draft()
    assert page.preset_combo.currentData() == CUSTOM_PRESET_ID
    assert page.draft_chain == default_chain(enabled=False)
    page.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(
    "change",
    ["intensity", "bypass", "device", "trim", "global", "amp"],
)
def test_any_manual_gear_change_switches_a_selected_preset_to_custom(
    tmp_path: Path, change: str
) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
    app.processEvents()
    original = page.store.preset("amber_voice").chain
    assert page.selected_preset_id == "amber_voice"
    assert page.draft_chain == original

    if change == "intensity":
        page.cards["source"].slider.setValue(17)
    elif change == "bypass":
        page.cards["source"].bypass_check.setChecked(True)
    elif change == "device":
        page._on_card_selected("source")
        page.selector_combo.setCurrentIndex(page.selector_combo.findData("source_reel"))
    elif change == "trim":
        page.trim_spins[0].setValue(0.5)
    elif change == "global":
        page.global_slider.setValue(80)
    else:
        page._on_card_selected("amp")
        mode, family, part, output = page.amp_combos
        for combo, value in ((mode, "ab"), (family, "opamp"), (part, "opa1622"), (output, "otl_ocl")):
            combo.setCurrentIndex(combo.findData(value))
            app.processEvents()
    app.processEvents()

    assert page.draft_chain != original
    assert page.selected_preset_id is None
    assert page.preset_combo.currentData() == CUSTOM_PRESET_ID
    assert page.preset_combo.currentText() == "自定义"
    assert page._preset_origin_id == "amber_voice"
    assert not page.rename_button.isEnabled()
    assert not page.delete_button.isEnabled()
    assert page.revert_preset_button.isEnabled()
    assert page.save_state_label.text() == "自定义搭配，另存后保留"

    # "还原" still knows the preset that was being edited before the draft
    # became custom, and restores both the values and the combo identity.
    page.revert_to_preset()
    assert page.selected_preset_id == "amber_voice"
    assert page._preset_origin_id == "amber_voice"
    assert page.preset_combo.currentData() == "amber_voice"
    assert page.draft_chain == original
    assert not page.revert_preset_button.isEnabled()
    page.deleteLater()
    app.processEvents()


def test_modified_preset_saved_by_an_older_version_loads_as_custom(tmp_path: Path) -> None:
    app = _app()
    path = tmp_path / "device_chain.json"
    page = DeviceSimulationPage(path)
    page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
    page.cards["source"].slider.setValue(17)
    app.processEvents()
    assert page.selected_preset_id is None
    # Simulate 3.4.0, which kept active_preset_id after a manual edit.
    page.store.set_applied(page.draft_chain, "amber_voice")
    restored = DeviceSimulationPage(path)
    assert restored.draft_chain == page.draft_chain
    assert restored.selected_preset_id is None
    assert restored.preset_combo.currentData() == CUSTOM_PRESET_ID
    assert restored._preset_origin_id == "amber_voice"
    assert restored.revert_preset_button.isEnabled()
    restored.revert_to_preset()
    assert restored.selected_preset_id == "amber_voice"
    assert restored.draft_chain == restored.store.preset("amber_voice").chain
    restored.deleteLater()
    page.deleteLater()
    app.processEvents()


def test_removed_cable_ids_from_an_older_saved_chain_fall_back_safely(
    tmp_path: Path,
) -> None:
    catalog = load_device_catalog()
    path = tmp_path / "device_chain.json"
    raw = {
        "schema_version": DEVICE_SCHEMA_VERSION,
        "applied_chain": {
            "enabled": True,
            "slots": {
                "interconnect": {"item_id": "interconnect_warm", "intensity": 0.4},
                "headphone": {"item_id": "headphone_bright", "intensity": 0.3},
            },
        },
        "custom_presets": [
            {
                "id": "custom-old-cables",
                "name": "旧搭配",
                "chain": {
                    "enabled": True,
                    "slots": {
                        "interconnect": {"item_id": "interconnect_silk"},
                        "headphone": {"item_id": "headphone_vintage"},
                    },
                },
            }
        ],
    }
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = load_device_state(path, catalog)
    assert loaded.applied_chain.slot("interconnect").item_id == "interconnect_direct"
    assert loaded.applied_chain.slot("headphone").item_id == "headphone_direct"
    assert loaded.custom_presets[0].chain.slot("interconnect").item_id == "interconnect_direct"
    assert loaded.custom_presets[0].chain.slot("headphone").item_id == "headphone_direct"


def test_device_page_custom_presets_are_readonly_safe_and_draft_is_not_persisted(tmp_path: Path) -> None:
    app = _app()
    path = tmp_path / "device_chain.json"
    page = DeviceSimulationPage(path)
    # Builtin selection cannot be renamed/deleted.
    page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
    assert page.rename_button.isEnabled() is False
    assert page.delete_button.isEnabled() is False
    assert not page.preset_readonly.isHidden()
    # Editing only changes the draft and the curve; no file and no render cue.
    changed: list[DeviceChainSettings] = []
    page.apply_requested.connect(changed.append)
    page.cards["source"].slider.setValue(17)
    app.processEvents()
    assert page.draft_chain.slot("source").intensity == 0.17
    assert page.selected_preset_id is None
    assert page.preset_combo.currentData() == CUSTOM_PRESET_ID
    assert page.dirty and not changed
    assert not path.exists()
    assert page.draft_chain != page.store.applied_chain
    # Save-as does not apply; it creates a custom preset.
    page.save_as("我的声音")
    assert page.selected_preset_id != "amber_voice"
    assert page.store.custom_presets[0].name == "我的声音"
    assert page.rename_button.isEnabled() and page.delete_button.isEnabled()
    assert not changed
    page.rename_selected("我的声音 2")
    assert page.store.custom_presets[0].name == "我的声音 2"
    assert page.dirty  # still unapplied
    page.apply_draft()
    assert changed and not page.dirty
    assert page.store.active_preset_id == page.selected_preset_id
    # New / restore / revert do not alter saved applied state until Apply.
    old_applied = page.store.applied_chain
    page.new_draft()
    assert page.selected_preset_id is None and page.draft_chain.enabled is False
    assert page.store.applied_chain == old_applied
    page.restore_applied()
    assert page.draft_chain == old_applied
    page.revert_to_preset()
    assert page.draft_chain == page.store.preset(page.selected_preset_id).chain
    page.delete_selected()
    assert page.store.custom_presets == ()
    assert page.selected_preset_id is None
    assert page.store.applied_chain == old_applied
    page.deleteLater()
    app.processEvents()


def test_device_page_has_all_options_and_cascading_amp_controls(tmp_path: Path) -> None:
    app = _app()
    page = DeviceSimulationPage(tmp_path / "device_chain.json")
    counts = {"source": 10, "digital": 7, "dac": 19, "interconnect": 9, "amp": 35, "headphone": 8}
    for slot_name, count in counts.items():
        page._on_card_selected(slot_name)
        app.processEvents()
        if slot_name == "amp":
            assert len(page.catalog.options(slot_name)) == count
            assert page.selector_combo.isHidden()
        else:
            assert page.selector_combo.count() == count
        assert page.slot_heading.text().endswith(SLOT_LABELS[slot_name])
        assert page.curve_graph._selected is not None and page.curve_graph._full is not None
    page._on_card_selected("amp")
    initial = page.applied_chain
    mode, family, part, output = page.amp_combos
    def select(combo, value):
        index = combo.findData(value)
        assert index >= 0
        combo.setCurrentIndex(index)
        app.processEvents()
        assert combo.currentData() == value

    select(mode, "ab")
    select(family, "opamp")
    select(part, "opa1622")
    select(output, "otl_ocl")
    assert page.draft_chain.slot("amp").item_id == "opamp_opa1622"
    assert page.applied_chain == initial
    page.cards["amp"].slider.setValue(61)
    page._on_card_selected("dac")
    page._on_card_selected("amp")
    assert part.currentData() == "opa1622" and output.currentData() == "otl_ocl"
    select(family, "bjt")
    assert part.findData("opa1622") == -1 and part.count() > 2
    select(mode, "a")
    select(family, "tube")
    select(part, "300b")
    select(output, "transformer")
    assert page.draft_chain.slot("amp").intensity == 0.61
    assert page.draft_chain.slot("amp").item_id == "tube_300b"
    page.apply_draft()
    restored = DeviceSimulationPage(tmp_path / "device_chain.json")
    restored._on_card_selected("amp")
    assert [w.currentData() for w in restored.amp_combos] == ["a", "tube", "300b", "transformer"]
    restored.deleteLater()
    assert len(DEVICE_SLOTS) == 6
    page.deleteLater()
    app.processEvents()


def test_main_window_routes_device_state_and_temporary_compare_to_the_render_request(
    tmp_path: Path,
) -> None:
    app = _app()
    paths = AppPaths(tmp_path / "profile")
    paths.ensure()
    repo = Repository(paths.db_path)
    win = ui.MainWindow(paths, repo, LibraryService(repo, paths))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    win.show()
    try:
        win.top_plugins_button.click()
        app.processEvents()
        page = win.plugin_workspace.device_page
        assert win._device_chain_for_render().enabled is False
        assert win.plugin_workspace._cards[2].status_label.text() == "未启用"
        page.preset_combo.setCurrentIndex(page.preset_combo.findData("amber_voice"))
        page.apply_button.click()
        app.processEvents()
        assert win._device_chain_for_render().enabled is True
        assert win.plugin_workspace._cards[2].status_label.text() == "已启用：琥珀人声"
        assert "器材模拟：" in win.top_plugins_button.toolTip()
        # No real user data or audio device is touched in this isolated window.
        page._on_card_selected("dac")
        page.compare_stage_button.click()
        app.processEvents()
        compare_chain = win._device_chain_for_render()
        assert compare_chain.slot("dac").bypassed is True
        assert compare_chain.slot("amp").bypassed is False
        that_status = page.card_status()[0]
        assert that_status.startswith("对比当前段")
        win.top_plugins_button.click()
        app.processEvents()
        assert page.compare_mode == "off"
        assert win._device_chain_for_render().enabled is True
        assert win._device_chain_for_render().slot("dac").bypassed is False
        # The explicit "无" preset is a real disabled state, and the plugin
        # rail follows the applied chain rather than showing an enabled label.
        page.preset_combo.setCurrentIndex(page.preset_combo.findData("none"))
        page.apply_button.click()
        app.processEvents()
        assert page.store.active_preset_id == "none"
        assert win._device_chain_for_render().enabled is False
        assert win.plugin_workspace._cards[2].status_label.text() == "未启用"
    finally:
        win._shutdown_resources()
        win.close()
        repo.close()
        app.processEvents()


def test_device_styles_are_theme_tokens_not_a_fixed_dark_sheet() -> None:
    for style, _style_label in STYLE_OPTIONS:
        for theme, _theme_label in THEME_OPTIONS:
            sheet = build_style_sheet("Microsoft YaHei UI", 13, theme, style)
            assert "QFrame#DeviceCard" in sheet
            assert "QLabel#DeviceDisclaimer" in sheet
            assert "QFrame#DeviceCard[selected=\"true\"]" in sheet
