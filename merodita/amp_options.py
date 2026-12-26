"""Cascading amplifier choices. Voicing offsets are creative, not circuit models.

The first three keys select exactly one existing artwork/profile. Output is a
modifier, never a second amplifier. Legacy choices use unmodified profiles.
"""

from __future__ import annotations

OUTPUT_HELP = (
    "OTL 表示无输出变压器，OCL 表示无输出耦合电容，两者不互斥。"
    "电容耦合 OTL 仍有输出电容；直耦 OTL + OCL 两者都没有。"
    "BTL 描述桥接驱动，不表示有无变压器或电容。选项是调音风格，不是接线说明。"
)

_MODES = {
    'reference': '原声 / 透明参考', 'a': 'A 类 · 甲类', 'ab': 'AB 类 · 甲乙类',
    'b': 'B 类 · 乙类', 'd': 'D 类 · 开关放大', 'g': 'G 类 · 分级供电',
    'h': 'H 类 · 跟踪供电',
}
_FAMILIES = {
    'reference': '原声', 'bjt': '分立 BJT', 'mosfet': '分立 MOSFET',
    'jfet': 'JFET 输入 + 分立缓冲', 'opamp': '运放', 'tube': '电子管',
    'hybrid': '胆石混合',
}
_LINEAR = ('bjt', 'mosfet', 'jfet', 'opamp', 'tube', 'hybrid')
_ALLOWED = {
    'reference': ('reference',), 'a': _LINEAR, 'ab': _LINEAR,
    'b': ('bjt', 'mosfet', 'jfet'), 'd': ('mosfet',),
    'g': ('bjt', 'mosfet'), 'h': ('bjt', 'mosfet'),
}
_OUTPUTS = {
    'default': '默认 · 不附加调音', 'otl_cap': '电容耦合 · OTL',
    'otl_ocl': '直耦 · OTL + OCL', 'transformer': '输出变压器耦合',
    'btl': '桥接直耦 · BTL', 'lc_btl': '桥接 + LC 滤波',
    'lc_half': '半桥 + LC 滤波 · 电容耦合',
}

# low / mid / high dB, second / third harmonic multipliers.
_Tone = tuple[float, float, float, float, float]
_FLAT: _Tone = (0., 0., 0., 1., 1.)
_OUTPUT_TONE = {
    'default': _FLAT,
    'otl_cap': (-.35, .15, -.12, 1.10, .96),
    'otl_ocl': (.18, -.08, .20, .95, .96),
    'transformer': (.30, .24, -.40, 1.16, 1.04),
    'btl': (.20, -.10, .14, .92, 1.10),
    'lc_btl': (.32, -.08, -.16, .96, 1.04),
    'lc_half': (-.16, .12, -.30, 1.04, 1.08),
}

# Preserve a unique path for every legacy item, including generic models.
# A power class here describes the output stage, not a small-signal tube,
# JFET input pair or the internals of an off-the-shelf op-amp.
_LEGACY = {
    'amp_reference': ('reference', 'reference', 'default'),
    'amp_class_a': ('a', 'bjt', 'default'),
    'amp_class_ab': ('ab', 'bjt', 'default'),
    'amp_class_b': ('b', 'bjt', 'default'),
    'amp_class_d': ('d', 'mosfet', 'default'),
    'amp_class_gh': ('g', 'bjt', 'default'),
    'amp_a_discrete': ('a', 'bjt', 'a_discrete'),
    'amp_b_discrete': ('b', 'bjt', 'b_discrete'),
    'amp_ab_opamp': ('ab', 'opamp', 'default'),
    'amp_mosfet_a': ('a', 'mosfet', 'default'),
    'amp_bjt': ('ab', 'bjt', 'bjt'),
    'amp_discrete': ('ab', 'bjt', 'discrete'),
    'amp_mosfet': ('ab', 'mosfet', 'default'),
    'amp_jfet': ('ab', 'jfet', 'default'),
    'amp_opamp': ('ab', 'opamp', 'generic'),
    'tube_hybrid': ('ab', 'hybrid', 'default'),
    'tube_valve': ('a', 'tube', 'default'),
    'tube_single_ended': ('a', 'tube', 'single_ended'),
}
_OPAMPS = ('NE5532', 'OPA2134', 'OPA1612', 'OPA1622', 'OPA627', 'AD797', 'MUSES01', 'MUSES02')
_TUBES = {
    '12ax7': ('a', '12AX7 · 前级'), '12au7': ('ab', '12AU7 · 驱动级'),
    '6n3': ('a', '6N3 · 前级'), '6sn7': ('a', '6SN7 · 驱动级'),
    'el84': ('a', 'EL84'), 'el34': ('ab', 'EL34'), 'kt88': ('ab', 'KT88'),
    '300b': ('a', '300B · 单端'), '2a3': ('a', '2A3 · 单端'),
}
for _name in _OPAMPS:
    _LEGACY['opamp_' + _name.lower()] = ('ab', 'opamp', _name.lower())
for _key, (_mode, _name) in _TUBES.items():
    _LEGACY['tube_' + _key] = (_mode, 'tube', _key)
_BY_PATH = {path: item for item, path in _LEGACY.items()}

# Each device has a stable id and a small voicing offset relative to the
# selected class/family's base profile. D uses switches, not linear pairs.
_PARTS: dict[str, dict[str, tuple[str, _Tone]]] = {
    'bjt': {
        'bd139_bd140': ('BD139 / BD140', (.24, .15, -.12, 1.08, .97)),
        '2sc4793_2sa1837': ('2SC4793 / 2SA1837', (.10, -.10, .25, .98, 1.06)),
        '2sc5200_2sa1943': ('2SC5200 / 2SA1943', (.38, .08, -.18, 1.06, 1.04)),
        'mje15032_mje15033': ('MJE15032 / MJE15033', (.18, -.12, .16, .94, 1.12)),
    },
    'mosfet': {
        'irf510_irf9510': ('IRF510 / IRF9510', (.26, .16, -.22, 1.10, .97)),
        'irf610_irf9610': ('IRF610 / IRF9610', (.14, .24, -.08, 1.12, 1.02)),
        'irfp240_irfp9240': ('IRFP240 / IRFP9240', (.40, -.08, .10, 1.04, 1.08)),
        '2sk1058_2sj162': ('2SK1058 / 2SJ162', (.18, .12, .25, .97, .94)),
    },
    'jfet': {
        '2sk170_2sj74': ('2SK170 / 2SJ74 · 输入对管', (.12, .20, -.24, 1.12, .94)),
        'lsk170_lsj74': ('LSK170 / LSJ74 · 输入对管', (-.08, .16, .25, 1.04, .93)),
    },
    'switch': {
        'irfb4019': ('IRFB4019 · N 沟道开关管', (.27, -.10, .16, .96, 1.08)),
        'irfb4227': ('IRFB4227 · N 沟道开关管', (.12, -.15, .33, .92, .94)),
    },
    'hybrid': {
        '12au7_mosfet': ('12AU7 + MOSFET', (.30, .18, -.20, 1.14, .98)),
        '6sn7_bjt': ('6SN7 + BJT', (.15, .30, -.10, 1.08, 1.05)),
        '6n3_opamp': ('6N3 + 运放缓冲', (-.12, .20, .26, 1.04, .94)),
    },
}


def _parts(mode: str, family: str) -> dict[str, str]:
    result = {'default': '默认'}
    if family == 'opamp':
        if mode == 'ab':
            result['generic'] = '通用运放'
        result.update({name.lower(): name for name in _OPAMPS})
    elif family == 'tube':
        if mode == 'a':
            result['single_ended'] = '单端电子管'
        result.update({key: label for key, (m, label) in _TUBES.items() if m == mode})
    elif family == 'bjt':
        if mode in ('a', 'b'):
            result[mode + '_discrete'] = '分立推挽'
        if mode == 'ab':
            result.update(bjt='通用 BJT', discrete='通用分立')
    table = _PARTS.get('switch' if mode == 'd' else family, {})
    result.update({key: label for key, (label, _) in table.items()})
    return result


def _outputs(mode: str, family: str, part: str) -> dict[str, str]:
    if mode == 'reference':
        return {'default': '原声'}
    if mode == 'd':
        keys = ('lc_btl', 'lc_half')
    elif family == 'tube':
        keys = ('transformer',)
        if part in ('default', '12ax7', '12au7', '6sn7', '6n3'):
            keys += ('otl_cap', 'otl_ocl')
    else:
        keys = ('otl_cap', 'otl_ocl', 'btl')
    return {key: _OUTPUTS[key] for key in ('default', *keys)}


def _choose(value: str, choices: dict[str, str], fallback: str = '') -> str:
    if isinstance(value, str) and value in choices:
        return value
    return fallback if fallback in choices else next(iter(choices))


def options_for(mode: str = '', family: str = '', part: str = '') -> tuple[dict[str, str], ...]:
    """Return fresh ordered dropdown maps for the given upstream selections."""
    mode = _choose(mode, _MODES)
    families = {key: _FAMILIES[key] for key in _ALLOWED[mode]}
    if mode == 'd':
        families['mosfet'] = '开关功率级 · MOSFET'
    if mode == 'a':
        families['opamp'] = '运放 + 甲类缓冲'
    family = _choose(family, families)
    parts = _parts(mode, family)
    return _MODES.copy(), families, parts, _outputs(mode, family, _choose(part, parts))


def _profile(mode: str, family: str, part: str) -> str:
    exact = _BY_PATH.get((mode, family, part))
    if exact:
        return exact
    if family == 'opamp' and part != 'default':
        return 'opamp_' + part
    if mode in ('g', 'h'):
        return 'amp_class_gh'
    if family == 'hybrid':
        return 'tube_hybrid'
    if family == 'tube':
        return 'tube_valve'
    return _BY_PATH.get((mode, family, 'default'), 'amp_' + family)


def resolve_amp(item_id: str, mode: str = '', family: str = '', part: str = '',
                output: str = '') -> tuple[str, str, str, str, str]:
    """Migrate a legacy id or normalize a selection, validating top down.

    An explicit change discards legacy defaults below it, not legal explicit
    children. Unknown ids without a valid mode stay on the reference path.
    """
    old = _LEGACY.get(item_id if isinstance(item_id, str) else '', _LEGACY['amp_reference'])
    mode = _choose(mode, _MODES, old[0])
    families = {key: _FAMILIES[key] for key in _ALLOWED[mode]}
    family = _choose(family, families, old[1] if mode == old[0] else '')
    part = _choose(part, _parts(mode, family), old[2] if (mode, family) == old[:2] else '')
    output = _choose(output, _outputs(mode, family, part))
    return mode, family, part, output, _profile(mode, family, part)


_MODE_TONE = {
    'a': (.18, .14, -.15, 1.10, .94), 'ab': (.05, -.08, .14, .96, 1.03),
    'b': (-.12, -.08, .25, .92, 1.15), 'h': (.20, -.08, .12, .97, 1.06),
}


def amp_tuning(mode: str, family: str, part: str, output: str) -> _Tone:
    """Return extra EQ dB and H2/H3 factors, never the base profile twice."""
    mode, family, part, output, item = resolve_amp('', mode, family, part, output)
    low, mid, high, h2, h3 = _OUTPUT_TONE[output]
    base_mode, base_family, _ = _LEGACY[item]
    offsets = []
    if mode != base_mode:
        offsets.append(_MODE_TONE[mode])
    if family != base_family:  # G/H uses the same class asset for both families.
        offsets.append((.16, .12, -.20, 1.08, .96))
    parts = _PARTS.get('switch' if mode == 'd' else family, {})
    if part in parts:
        offsets.append(parts[part][1])
    for lo, mi, hi, second, third in offsets:
        low += lo
        mid += mi
        high += hi
        h2 *= second
        h3 *= third
    return low, mid, high, h2, h3
