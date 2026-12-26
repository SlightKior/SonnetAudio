"""Device flavour state, presets and versioned persistence.

All device settings are data.  No external plugin code is loaded or executed.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from .amp_options import resolve_amp
from .device_catalog import DEVICE_SLOTS, DeviceCatalog, load_device_catalog

logger = logging.getLogger(__name__)

DEVICE_SCHEMA_VERSION = 1
DEVICE_ALGORITHM_VERSION = 1
# 3.3.0 removed eight cable flavours from the catalog.  Bump the profile
# version so render caches created with the old flavour table cannot be
# reused after the built-in presets are updated.
DEVICE_PROFILE_VERSION = 2
MAX_GLOBAL_STRENGTH = 1.5
MAX_TRIM_DB = 6.0
MAX_PRESET_NAME = 48
AMP_FIELDS = ("amp_mode", "amp_family", "amp_part", "amp_output")

DEFAULT_ITEM_IDS = {
    "source": "source_digital",
    "digital": "digital_direct",
    "dac": "dac_reference",
    "interconnect": "interconnect_direct",
    "amp": "amp_reference",
    "headphone": "headphone_direct",
}


def _finite_number(value, fallback: float, low: float, high: float) -> float:
    if isinstance(value, bool):
        return fallback
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(number):
        return fallback
    return max(low, min(high, number))


@dataclass(frozen=True)
class DeviceSlotSettings:
    item_id: str
    intensity: float = 1.0
    bypassed: bool = False
    low_trim_db: float = 0.0
    mid_trim_db: float = 0.0
    high_trim_db: float = 0.0
    amp_mode: str = ""
    amp_family: str = ""
    amp_part: str = ""
    amp_output: str = ""

    def __post_init__(self) -> None:
        # Old presets are intentionally *not* upgraded to the UI defaults:
        # even a plausible inferred choice would change their sound.
        options = self.amp_options
        if not options:
            return
        if (
            all(isinstance(value, str) and value for value in options)
            and resolve_amp(self.item_id, *options) == (*options, self.item_id)
        ):
            return
        # Reject a stale/inconsistent tuple as a unit, retaining the base item.
        for name in AMP_FIELDS:
            object.__setattr__(self, name, "")

    @property
    def amp_options(self) -> tuple[str, ...]:
        values = (self.amp_mode, self.amp_family, self.amp_part, self.amp_output)
        return () if values == ("", "", "", "") else values

    def cache_key(self) -> tuple:
        return (
            self.item_id,
            round(float(self.intensity), 4),
            bool(self.bypassed),
            round(float(self.low_trim_db), 3),
            round(float(self.mid_trim_db), 3),
            round(float(self.high_trim_db), 3),
            *self.amp_options,
        )


@dataclass(frozen=True)
class DeviceChainSettings:
    enabled: bool = False
    global_strength: float = 1.0
    slots: tuple[DeviceSlotSettings, ...] = field(
        default_factory=lambda: tuple(neutral_slot(slot) for slot in DEVICE_SLOTS)
    )

    def __post_init__(self) -> None:
        if len(self.slots) != len(DEVICE_SLOTS):
            raise ValueError("device chain must contain six slots")

    def slot(self, slot: str) -> DeviceSlotSettings:
        return self.slots[DEVICE_SLOTS.index(slot)]

    def with_slot(self, slot: str, value: DeviceSlotSettings) -> "DeviceChainSettings":
        values = list(self.slots)
        values[DEVICE_SLOTS.index(slot)] = value
        return replace(self, slots=tuple(values))

    def cache_key(self) -> tuple:
        return (
            "device-chain",
            DEVICE_ALGORITHM_VERSION,
            DEVICE_PROFILE_VERSION,
            bool(self.enabled),
            round(float(self.global_strength), 4),
            tuple(slot.cache_key() for slot in self.slots),
        )


def neutral_slot(slot: str) -> DeviceSlotSettings:
    return DeviceSlotSettings(item_id=DEFAULT_ITEM_IDS[slot], intensity=1.0)


def default_chain(*, enabled: bool = False) -> DeviceChainSettings:
    return DeviceChainSettings(
        enabled=enabled,
        global_strength=1.0,
        slots=tuple(neutral_slot(slot) for slot in DEVICE_SLOTS),
    )


def chain_from_values(
    values: dict[str, tuple[str, float]], *, enabled: bool = True
) -> DeviceChainSettings:
    slots = []
    for slot in DEVICE_SLOTS:
        if slot in values:
            item_id, intensity = values[slot]
            slots.append(DeviceSlotSettings(item_id=item_id, intensity=float(intensity)))
        else:
            slots.append(neutral_slot(slot))
    return DeviceChainSettings(enabled=enabled, global_strength=1.0, slots=tuple(slots))


def _builtin_specs() -> tuple[dict, ...]:
    return (
        {
            "id": "full_bypass",
            "name": "全链直通",
            "enabled": False,
            "values": {},
        },
        {
            "id": "amber_voice",
            "name": "琥珀人声",
            "values": {
                "source": ("source_cd", 0.45),
                "dac": ("dac_tda1541a", 0.60),
                "interconnect": ("interconnect_ofc", 0.25),
                "amp": ("tube_single_ended", 0.65),
                "headphone": ("headphone_ofc", 0.20),
            },
        },
        {
            "id": "vinyl_night",
            "name": "黑胶夜场",
            "values": {
                "source": ("source_vinyl", 0.75),
                "amp": ("amp_a_discrete", 0.55),
                "headphone": ("headphone_silver", 0.30),
            },
        },
        {
            "id": "clear_strings",
            "name": "晴空弦乐",
            "values": {
                "dac": ("dac_cs43198", 0.75),
                "interconnect": ("interconnect_silver", 0.20),
                "amp": ("amp_ab_opamp", 0.40),
            },
        },
        {
            "id": "deep_bass",
            "name": "深潜低频",
            "values": {
                "source": ("source_cd", 0.40),
                "dac": ("dac_es9038pro", 0.45),
                "amp": ("amp_class_d", 0.85),
                "headphone": ("headphone_occ", 0.35),
            },
        },
        {
            "id": "tape_dusk",
            "name": "磁带黄昏",
            "values": {
                "source": ("source_reel", 0.60),
                "dac": ("dac_r2r_nos", 0.45),
                "interconnect": ("interconnect_silver", 0.30),
                "amp": ("amp_ab_opamp", 0.50),
            },
        },
        {
            "id": "midnight_jazz",
            "name": "午夜爵士",
            "values": {
                "source": ("source_vinyl", 0.60),
                "dac": ("dac_pcm1704", 0.45),
                "interconnect": ("interconnect_ofc", 0.20),
                "amp": ("tube_300b", 0.55),
                "headphone": ("headphone_spc", 0.30),
            },
        },
        {
            # Explicit off state.  ``full_bypass`` also renders silence-free
            # passthrough, but "无" is the unambiguous "device simulation
            # disabled" choice and keeps the sidebar card in its inactive
            # state after Apply.
            "id": "none",
            "name": "无",
            "enabled": False,
            "values": {},
        },
    )


def builtin_presets() -> tuple["DevicePreset", ...]:
    presets = []
    for spec in _builtin_specs():
        chain = chain_from_values(spec["values"], enabled=bool(spec.get("enabled", True)))
        presets.append(
            DevicePreset(
                id=spec["id"],
                name=spec["name"],
                chain=chain,
                builtin=True,
            )
        )
    return tuple(presets)


@dataclass(frozen=True)
class DevicePreset:
    id: str
    name: str
    chain: DeviceChainSettings
    builtin: bool = False


@dataclass(frozen=True)
class DeviceState:
    applied_chain: DeviceChainSettings
    active_preset_id: str | None = None
    custom_presets: tuple[DevicePreset, ...] = ()


def _bool_value(value, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off"}:
            return False
    return fallback


def _clean_name(value, fallback: str) -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    return text[:MAX_PRESET_NAME]


def _valid_item_id(catalog: DeviceCatalog, slot: str, item_id: object) -> str:
    text = str(item_id or "")
    item = catalog.get(text)
    if item is not None and item.slot == slot:
        return item.id
    logger.warning("器材配置未知 ID %r（%s），回退默认项", text, slot)
    return catalog.default_item(slot).id


def chain_to_dict(chain: DeviceChainSettings) -> dict:
    return {
        "enabled": bool(chain.enabled),
        "global_strength": round(float(chain.global_strength), 4),
        "slots": {
            slot: {
                "item_id": slot_settings.item_id,
                "intensity": round(float(slot_settings.intensity), 4),
                "bypassed": bool(slot_settings.bypassed),
                "low_trim_db": round(float(slot_settings.low_trim_db), 3),
                "mid_trim_db": round(float(slot_settings.mid_trim_db), 3),
                "high_trim_db": round(float(slot_settings.high_trim_db), 3),
                **dict(zip(AMP_FIELDS, slot_settings.amp_options)),
            }
            for slot, slot_settings in zip(DEVICE_SLOTS, chain.slots)
        },
    }


def chain_from_dict(raw: object, catalog: DeviceCatalog) -> DeviceChainSettings:
    """Decode a saved chain, replacing invalid values with safe defaults."""

    if not isinstance(raw, dict):
        return default_chain()
    raw_slots = raw.get("slots")
    if not isinstance(raw_slots, dict):
        raw_slots = {}
    slots: list[DeviceSlotSettings] = []
    for slot in DEVICE_SLOTS:
        default = neutral_slot(slot)
        row = raw_slots.get(slot)
        if not isinstance(row, dict):
            slots.append(default)
            continue
        item_id = _valid_item_id(catalog, slot, row.get("item_id"))
        if item_id != str(row.get("item_id", "")):
            # An item from another slot is not a valid fallback target.
            slots.append(DeviceSlotSettings(item_id=item_id, intensity=1.0))
            continue
        slots.append(
            DeviceSlotSettings(
                item_id=item_id,
                intensity=_finite_number(row.get("intensity"), 1.0, 0.0, 1.0),
                bypassed=_bool_value(row.get("bypassed"), False),
                low_trim_db=_finite_number(row.get("low_trim_db"), 0.0, -MAX_TRIM_DB, MAX_TRIM_DB),
                mid_trim_db=_finite_number(row.get("mid_trim_db"), 0.0, -MAX_TRIM_DB, MAX_TRIM_DB),
                high_trim_db=_finite_number(row.get("high_trim_db"), 0.0, -MAX_TRIM_DB, MAX_TRIM_DB),
                **{name: row.get(name, "") for name in AMP_FIELDS if slot == "amp"},
            )
        )
    return DeviceChainSettings(
        enabled=_bool_value(raw.get("enabled"), False),
        global_strength=_finite_number(raw.get("global_strength"), 1.0, 0.0, MAX_GLOBAL_STRENGTH),
        slots=tuple(slots),
    )


def _state_to_dict(state: DeviceState) -> dict:
    return {
        "schema_version": DEVICE_SCHEMA_VERSION,
        "algorithm_version": DEVICE_ALGORITHM_VERSION,
        "profile_version": DEVICE_PROFILE_VERSION,
        "applied_chain": chain_to_dict(state.applied_chain),
        "active_preset_id": state.active_preset_id,
        "custom_presets": [
            {
                "id": preset.id,
                "name": preset.name,
                "chain": chain_to_dict(preset.chain),
            }
            for preset in state.custom_presets
        ],
    }


def _state_from_dict(raw: object, catalog: DeviceCatalog) -> DeviceState:
    if not isinstance(raw, dict):
        raise ValueError("root is not an object")
    version = raw.get("schema_version", raw.get("version", 1))
    if isinstance(version, bool) or not isinstance(version, int) or version > DEVICE_SCHEMA_VERSION:
        raise ValueError("unsupported schema version")
    applied = chain_from_dict(raw.get("applied_chain"), catalog)
    active = raw.get("active_preset_id")
    active_id = str(active) if active else None
    custom: list[DevicePreset] = []
    used_ids = {preset.id for preset in builtin_presets()}
    used_names = {preset.name.casefold() for preset in builtin_presets()}
    raw_custom = raw.get("custom_presets", [])
    if not isinstance(raw_custom, list):
        raw_custom = []
    for entry in raw_custom:
        if not isinstance(entry, dict):
            continue
        preset_id = str(entry.get("id") or "").strip()
        if not preset_id or preset_id in used_ids:
            continue
        name = _clean_name(entry.get("name"), "")
        if not name or name.casefold() in used_names:
            continue
        used_ids.add(preset_id)
        used_names.add(name.casefold())
        custom.append(
            DevicePreset(
                id=preset_id,
                name=name,
                chain=chain_from_dict(entry.get("chain"), catalog),
                builtin=False,
            )
        )
    available = {preset.id for preset in builtin_presets()} | {p.id for p in custom}
    if active_id not in available:
        active_id = None
    return DeviceState(applied_chain=applied, active_preset_id=active_id, custom_presets=tuple(custom))


def load_device_state(path: Path | str | None, catalog: DeviceCatalog | None = None) -> DeviceState:
    """Load state; missing or damaged files fall back to the neutral disabled chain."""

    catalog = catalog or load_device_catalog()
    if path is None:
        return DeviceState(default_chain(), "full_bypass", ())
    target = Path(path)
    if not target.exists():
        return DeviceState(default_chain(), "full_bypass", ())
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return _state_from_dict(raw, catalog)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        logger.warning("器材配置读取失败，已安全回退：%s", exc)
        return DeviceState(default_chain(), "full_bypass", ())


def save_device_state(path: Path | str, state: DeviceState) -> None:
    """Atomically replace the device state file (same-directory temp file)."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(_state_to_dict(state), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, temp_name = tempfile.mkstemp(prefix=".device-state-", suffix=".tmp", dir=str(target.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _new_custom_id(existing: set[str]) -> str:
    while True:
        candidate = "custom-" + uuid.uuid4().hex[:12]
        if candidate not in existing:
            return candidate


class DeviceStateStore:
    """Mutable UI-facing store around the immutable state dataclasses."""

    def __init__(self, path: Path | str | None, catalog: DeviceCatalog | None = None) -> None:
        self.catalog = catalog or load_device_catalog()
        self.path = Path(path) if path is not None else None
        self.state = load_device_state(self.path, self.catalog)
        self._builtin = builtin_presets()

    @property
    def builtin(self) -> tuple[DevicePreset, ...]:
        return self._builtin

    @property
    def applied_chain(self) -> DeviceChainSettings:
        return self.state.applied_chain

    @property
    def active_preset_id(self) -> str | None:
        return self.state.active_preset_id

    @property
    def custom_presets(self) -> tuple[DevicePreset, ...]:
        return self.state.custom_presets

    def presets(self) -> tuple[DevicePreset, ...]:
        return self._builtin + self.state.custom_presets

    def preset(self, preset_id: str | None) -> DevicePreset | None:
        for preset in self.presets():
            if preset.id == preset_id:
                return preset
        return None

    def save(self) -> None:
        if self.path is not None:
            save_device_state(self.path, self.state)

    def set_applied(self, chain: DeviceChainSettings, active_preset_id: str | None) -> None:
        self.state = replace(self.state, applied_chain=chain, active_preset_id=active_preset_id)
        self.save()

    def add_custom(self, name: str, chain: DeviceChainSettings) -> DevicePreset:
        clean = _clean_name(name, "")
        if not clean:
            raise ValueError("搭配名称不能为空")
        used_names = {preset.name.casefold() for preset in self.presets()}
        if clean.casefold() in used_names:
            raise ValueError("已有同名搭配，请换一个名称")
        used_ids = {preset.id for preset in self.presets()}
        preset = DevicePreset(id=_new_custom_id(used_ids), name=clean, chain=chain, builtin=False)
        self.state = replace(self.state, custom_presets=self.state.custom_presets + (preset,))
        self.save()
        return preset

    def rename_custom(self, preset_id: str, name: str) -> DevicePreset:
        preset = self.preset(preset_id)
        if preset is None or preset.builtin:
            raise ValueError("内置搭配只读")
        clean = _clean_name(name, "")
        if not clean:
            raise ValueError("搭配名称不能为空")
        used_names = {item.name.casefold() for item in self.presets() if item.id != preset_id}
        if clean.casefold() in used_names:
            raise ValueError("已有同名搭配，请换一个名称")
        updated = replace(preset, name=clean)
        self.state = replace(
            self.state,
            custom_presets=tuple(updated if item.id == preset_id else item for item in self.custom_presets),
        )
        self.save()
        return updated

    def delete_custom(self, preset_id: str) -> None:
        preset = self.preset(preset_id)
        if preset is None or preset.builtin:
            raise ValueError("只能删除自建搭配")
        active = self.state.active_preset_id if self.state.active_preset_id != preset_id else None
        self.state = replace(
            self.state,
            custom_presets=tuple(item for item in self.custom_presets if item.id != preset_id),
            active_preset_id=active,
        )
        self.save()

    def suggest_custom_name(self) -> str:
        names = {preset.name.casefold() for preset in self.presets()}
        for index in range(1, 1000):
            candidate = f"我的搭配 {index}"
            if candidate.casefold() not in names:
                return candidate
        return "我的搭配"
