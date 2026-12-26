"""Contract and compatibility tests for the standalone amplifier selector."""

import json
from pathlib import Path

import pytest

from merodita.amp_options import OUTPUT_HELP, amp_tuning, options_for, resolve_amp


ASSETS = Path(__file__).resolve().parents[1] / 'merodita' / 'assets' / 'devices'
FLAT = (0., 0., 0., 1., 1.)
REFERENCE = ('reference', 'reference', 'default', 'default', 'amp_reference')


def read_data(name):
    return json.loads((ASSETS / name).read_text(encoding='utf-8-sig'))


def test_all_legacy_ids_are_preserved_without_double_tuning():
    manifest = read_data('manifest.json')['items']
    profiles = read_data('profiles.json')['items']
    for entry in manifest:
        if entry['group'] not in ('amp', 'opamp', 'tube'):
            continue
        item = entry['id']
        resolved = resolve_amp(item)
        mode, family, part, output, mapped = resolved
        assert mapped == item
        assert resolve_amp(item, mode, family, part, output) == resolved
        assert resolve_amp('', mode, family, part, output) == resolved
        assert amp_tuning(mode, family, part, output) == FLAT
        profile = profiles[item]
        if 'amp_class' in profile:
            assert mode in profile['amp_class'].lower().split('/')
        if 'amp_device' in profile:
            assert family == profile['amp_device'].lower()


def test_every_offered_path_is_stable_and_compatible():
    profiles = read_data('profiles.json')
    valid_ids = set(profiles['items'])
    for mode in options_for()[0]:
        families = options_for(mode)[1]
        if mode != 'reference':
            key = 'G/H' if mode in ('g', 'h') else mode.upper()
            assert set(families) == {s.lower() for s in profiles['amp_compatibility'][key]}
        for family in families:
            for part in options_for(mode, family)[2]:
                choices = options_for(mode, family, part)
                assert len(choices) == 4 and all(choices)
                for output in choices[3]:
                    path = (mode, family, part, output)
                    resolved = resolve_amp('amp_reference', *path)
                    assert resolved[:4] == path
                    assert resolved[4] in valid_ids
                    assert resolve_amp(resolved[4], *path) == resolved
                    assert all(isinstance(v, str) and v for v in resolved)
                    low, mid, high, h2, h3 = amp_tuning(*path)
                    assert all(abs(v) < 1. for v in (low, mid, high))
                    assert all(.5 < v < 1.6 for v in (h2, h3))


def test_opamp_and_explicit_parent_override():
    assert resolve_amp('tube_300b') == ('a', 'tube', '300b', 'default', 'tube_300b')
    selection = resolve_amp('tube_300b', 'ab', 'opamp', 'opa1622', 'otl_ocl')
    assert selection == ('ab', 'opamp', 'opa1622', 'otl_ocl', 'opamp_opa1622')
    assert amp_tuning(*selection[:4]) != FLAT
    assert resolve_amp('opamp_opa1622', 'ab', 'bjt', 'opa1622')[:3] == ('ab', 'bjt', 'default')
    assert resolve_amp('opamp_opa1622', 'reference', 'opamp', 'opa1622', 'btl') == REFERENCE
    assert resolve_amp('tube_300b', 'd', 'tube', '300b', 'transformer') == (
        'd', 'mosfet', 'default', 'default', 'amp_class_d'
    )


@pytest.mark.parametrize('bad', ['', None, 123, 'missing', [], {}])
def test_invalid_input_and_mutable_ui_maps(bad):
    assert resolve_amp(bad, bad, bad, bad, bad) == REFERENCE
    assert amp_tuning(bad, bad, bad, bad) == FLAT
    options_for()[0].clear()
    assert 'ab' in options_for()[0]


def test_parts_and_output_schemes():
    assert 'BD139 / BD140' in options_for('ab', 'bjt')[2].values()
    assert 'IRFP240 / IRFP9240' in options_for('a', 'mosfet')[2].values()
    assert 'irfp240_irfp9240' not in options_for('d', 'mosfet')[2]
    assert '300b' not in options_for('ab', 'tube')[2]
    assert 'opamp' not in options_for('b')[1]
    assert '不互斥' in OUTPUT_HELP
    assert set(options_for('a', 'tube', '300b')[3]) == {'default', 'transformer'}
    outputs = options_for('ab', 'opamp', 'opa1622')[3]
    assert {'otl_cap', 'otl_ocl'} <= outputs.keys()
    assert 'transformer' not in outputs
    assert amp_tuning('ab', 'bjt', 'bd139_bd140', 'default') != FLAT
    assert amp_tuning('h', 'mosfet', 'default', 'default') != amp_tuning('g', 'bjt', 'default', 'default')
