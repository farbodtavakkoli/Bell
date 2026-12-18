"""Offering withdrawals keep their declared lifecycle without changing other state."""
from copy import deepcopy
from datetime import date, datetime

import pytest

from telco_synthetic_data_framework.generate import KeyedRandom, World, generate
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs
from telco_synthetic_data_framework.spec import complete_spec


def catalog(*, lifecycle=True, values=None, duplicate=False):
    spec = complete_spec(spec_from_ddl('''
        CREATE TABLE market.menu (
            code STRING NOT NULL PRIMARY KEY, label STRING NOT NULL,
            capacity INT NOT NULL, published TIMESTAMP NOT NULL,
            unavailable DATE, catalogue_state STRING NOT NULL,
            review_state STRING NOT NULL);
    ''', name='offering-lifecycle'))
    table = spec['tables'][0]
    table['end_share'] = 0
    columns = {column['name']: column for column in table['columns']}
    columns['published']['role'] = 'start_time'
    columns['unavailable']['role'] = 'end_time'
    columns['capacity'].update(role='measure', minimum=1, maximum=100)
    columns['catalogue_state'].update(role='status', allowed_values=values or ['active', 'launched', 'retired', 'obsolete'])
    columns['review_state'].update(role='status', allowed_values=['pending', 'approved', 'rejected'])
    if not lifecycle:
        table['columns'].remove(columns['catalogue_state'])
    if duplicate:
        table['columns'].append(dict(name='other_lifecycle', type='string', role='status', nullable=False,
                                     allowed_values=['active', 'retired']))
    binding = dict(concepts=dict(offering=dict(table=table['name'], columns=dict(
        id='code', name='label', allowance='capacity', end='unavailable'))),
        parameters=dict(retired_offering_share=1, newest_offerings=0, successor_offerings=False))
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 1, 3), customers=1,
                  volumes={table['name']: dict(rows=20, age_days=[2500, 3500])})
    return spec, binding, world


@pytest.mark.parametrize('values,expected', [
    (['active', 'launched', 'retired', 'obsolete'], {'retired'}),
    (['active', 'withdrawn', 'obsolete'], {'withdrawn'}),
    (['active', 'withdrawn_from_sale'], {'withdrawn_from_sale'}),
    (['active', 'obsolete'], {'obsolete'}),
])
def test_native_withdrawal_uses_declared_off_sale_status_and_preserves_other_values(values, expected):
    spec, binding, world = catalog(values=values)
    ordinary = deepcopy(binding)
    ordinary['parameters']['retired_offering_share'] = 0
    before = generate(spec, world, ordinary)['market.menu']
    after = generate(spec, world, binding)['market.menu']
    assert len(before) == len(after) == 20
    assert all(row['__end'] is None for row in before)
    assert all(row['__end'] is not None and row['unavailable'] == row['__end'].date() for row in after)
    assert {row['catalogue_state'] for row in after} <= expected
    changed = {'catalogue_state', 'unavailable', '__end'}
    assert [{k: v for k, v in row.items() if k not in changed} for row in before] == [
        {k: v for k, v in row.items() if k not in changed} for row in after]
    assert after == generate(spec, world, binding)['market.menu']


@pytest.mark.parametrize('change', ['absent', 'ambiguous', 'unrecognized'])
def test_native_retirement_does_not_invent_or_guess_a_lifecycle(change):
    spec, binding, world = catalog(lifecycle=change != 'absent', duplicate=change == 'ambiguous',
                                    values=['active', 'pending'] if change == 'unrecognized' else None)
    ordinary = deepcopy(binding)
    ordinary['parameters']['retired_offering_share'] = 0
    before = generate(spec, world, ordinary)['market.menu']
    after = generate(spec, world, binding)['market.menu']
    assert all(row['__end'] is not None for row in after)
    statuses = [column['name'] for column in spec['tables'][0]['columns'] if column.get('role') == 'status']
    assert [[row[key] for key in statuses] for row in after] == [[row[key] for key in statuses] for row in before]
    if change == 'absent':
        assert all('catalogue_state' not in row for row in after)


def test_successor_retires_its_predecessor_without_altering_other_status():
    spec, binding, world = catalog()
    binding['parameters']['successor_offerings'] = True
    packs = Packs(binding, spec)
    packs._world = world
    old_start, old_end, launched = datetime(2019, 1, 1), datetime(2024, 1, 1), datetime(2025, 8, 1)
    rows = [dict(code='old', capacity=5, label='Old', published=old_start, unavailable=old_end.date(),
                 catalogue_state='active', review_state='approved', __start=old_start, __end=old_end),
            dict(code='new', capacity=20, label='New', published=launched, unavailable=None,
                 catalogue_state='launched', review_state='pending', __start=launched, __end=None)]
    packs._succeed_offerings(rows, {1}, KeyedRandom(5))
    assert rows[0]['__start'] == old_start
    assert rows[0]['__end'] == launched and rows[0]['unavailable'] == launched.date()
    assert rows[0]['catalogue_state'] == 'retired' and rows[0]['review_state'] == 'approved'
    assert rows[1]['__end'] is None and rows[1]['catalogue_state'] == 'launched'
    assert rows[1]['review_state'] == 'pending'


def test_existing_terminal_state_and_ongoing_rows_are_preserved():
    spec, binding, world = catalog()
    packs = Packs(binding, spec)
    packs._world = world
    started = datetime(2019, 1, 1)
    rows = [dict(code='old', capacity=5, label='Old', published=started, unavailable=None,
                 catalogue_state='obsolete', review_state='approved', __start=started, __end=None)]
    packs._shape_offerings(rows, KeyedRandom(5))
    assert rows[0]['__end'] is not None and rows[0]['catalogue_state'] == 'obsolete'
    binding['parameters']['retired_offering_share'] = 0
    data = generate(spec, world, binding)['market.menu']
    assert all(row['__end'] is None and row['catalogue_state'] in {'active', 'launched'} for row in data)


def test_pack_bound_offering_literal_entries_are_rejected_before_shaping():
    spec, binding, world = catalog()
    world.volumes['market.menu']['catalog_entries'] = [dict(code='literal', label='Literal', capacity=5,
                                                          catalogue_state='active', review_state='approved')]
    with pytest.raises(ValueError, match='generic root outside pack'):
        generate(spec, world, binding)
