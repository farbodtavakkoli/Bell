"""Radio load responds to traffic, capacity and effective observation days."""
from datetime import datetime, timedelta
from test_network_realism import load_fixture, load


def loads(cells, usage):
    # Exercise the public model on equal daily slices of a period's mapped traffic.
    spec,cfg,data,world=load_fixture()
    world.end=world.end.replace(day=31)
    cfg['background_demand'].update(median_mbps=0.,bounds_mbps=[0.,0.])
    starts={identity:datetime.fromisoformat(since) if since else datetime(2026,1,1)
            for identity,capacity,since in cells}
    data['n.resource']=[dict(id=identity,capacity=capacity,technology='old',__start=starts[identity],__end=None)
                        for identity,capacity,since in cells]
    data['n.usage']=[]
    for identity,gb,minutes in usage:
        days=(world.end-starts[identity].date()).days+1
        for day in range(days):
            data['n.usage'].append(dict(id=f'{identity}.{day}',resource=identity,
                at=starts[identity]+timedelta(days=day,hours=12),
                mb=gb*1000./days,seconds=minutes*60./days,kind='voice'))
    rows=load(spec,cfg,data,world)
    return {identity:sum(r['util'] for r in rows if r['resource']==identity)
                     /sum(r['resource']==identity for r in rows) for identity,_,_ in cells}


def test_equal_traffic_uses_less_of_a_higher_capacity_cell():
    result = loads([('a_small', 100, None), ('z_large', 1000, None)],
                   [('a_small', 20, 0), ('z_large', 20, 0)])
    assert result['a_small'] > result['z_large']


def test_more_traffic_increases_load_at_equal_capacity():
    result = loads([('quiet', 100, None), ('busy', 100, None)],
                   [('quiet', 10, 0), ('busy', 20, 0)])
    assert result['busy'] > result['quiet']


def test_new_cells_use_their_active_observation_days():
    result = loads([('old', 100, None), ('new', 100, '2026-01-31')],
                   [('old', 200, 0), ('new', 10, 0)])
    assert result['new'] > result['old']


def test_voice_traffic_contributes_to_load_without_data_sessions():
    result = loads([('quiet', 100, None), ('busy', 100, None)],
                   [('quiet', 0, 10), ('busy', 0, 200)])
    assert result['busy'] > result['quiet']


def test_load_proxy_is_independent_of_input_order():
    cells = [('one', 100, None), ('two', 1000, None), ('three', 100, '2026-01-31')]
    usage = [('one', 20, 0), ('two', 20, 0), ('three', 10, 0)]
    assert loads(cells, usage) == loads(list(reversed(cells)), list(reversed(usage)))
