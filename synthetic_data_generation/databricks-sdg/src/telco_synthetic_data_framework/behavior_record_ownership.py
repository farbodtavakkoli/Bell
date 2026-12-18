"""Opt-in physical ownership and preselected reference lifetime policies."""
from datetime import datetime, time, timedelta


def validate_lifecycle_mappings(table, cfg, at):
    """Reject lifecycle clocks outside the explicit owned boundary mappings."""
    fields = cfg.get('fields', {})
    if not isinstance(fields, dict):
        return [f'{at}: owned lifecycle fields must be a mapping']
    errors = []
    for column in table.get('columns', []):
        role = column.get('role')
        boundary = 'start' if role in {'created_at', 'start_time'} else 'end' if role == 'end_time' else None
        if boundary is None:
            continue
        if column.get('type') not in {'date', 'timestamp'} or fields.get(boundary) != column['name']:
            errors.append(f"{at}: owned lifecycle column {column['name']} requires its explicit fields.{boundary} mapping; multiple or unmapped lifecycle clocks are unsupported")
    return errors


def validate_ownership(spec, cfg, at):
    if 'lifetime_ownership' not in cfg:
        return []
    errors=[];policy=cfg['lifetime_ownership']
    if not isinstance(policy,dict) or set(policy)!={'parent','references'} or policy.get('parent')!='residency' or not isinstance(policy.get('references'),dict):
        return [f'{at}: lifetime_ownership requires parent residency and explicit reference policies']
    if cfg.get('kind')!='records' or cfg.get('lifetime')!='inherit':
        errors.append(f'{at}: lifetime_ownership requires inherited records')
    unsupported={'expand_choice','expanded_lifetime','additional_inputs','augment','latest_available','historical_references'} & cfg.keys()
    if unsupported:errors.append(f'{at}: lifetime_ownership does not support {", ".join(sorted(unsupported))}')
    tables={t['name']:t for t in spec['tables']};table=tables.get(cfg.get('table'),{})
    errors.extend(validate_lifecycle_mappings(table, cfg, at))
    fks=[f for f in table.get('foreign_keys',[]) if f['references_table']==cfg.get('parent')]
    anchor=cfg.get('parent_column') or (fks[0]['columns'][0] if len(fks)==1 and len(fks[0]['columns'])==1 else None)
    other=[f for f in table.get('foreign_keys',[]) if f['columns']!=[anchor]]
    if any(len(f['columns'])!=1 for f in other):errors.append(f'{at}: owned references require single-column keys')
    expected={f['columns'][0] for f in other if len(f['columns'])==1}
    references=policy['references']
    if set(references)!=expected:errors.append(f'{at}: owned reference policies must exactly name secondary foreign keys')
    if any(value not in ('admission','residency') for value in references.values()):errors.append(f'{at}: owned reference policies must be admission or residency')
    for column in references:
        if column not in cfg.get('reference_choices',{}) and column not in cfg.get('preset',{}):
            errors.append(f'{at}: owned reference {column} requires explicit preselection')
    return errors


def reference_bounds(builder,data,name,row,choice):
    from .behavior_records import _temporal_preset
    mapping=choice.get('effective_interval')
    if not mapping:return row['__start'],row.get('__end')
    start=builder.path_value(data,name,row,mapping['start']);end=builder.path_value(data,name,row,mapping['end'])
    if start is None:return None,None
    start=_temporal_preset(start,'timestamp')
    if end is not None:
        table=builder.tables[name];parts=mapping['end'].split('.')
        for part in parts[:-1]:
            fk=next(f for f in table['foreign_keys'] if f['columns']==[part]);table=builder.tables[fk['references_table']]
        column=next(c for c in table['columns'] if c['name']==parts[-1])
        end=(datetime.combine(_temporal_preset(end,'date')+timedelta(days=1),time())
             if column['type']=='date' else _temporal_preset(end,'timestamp'))
    return start,end


def overlaps_owner(builder,data,name,row,choice,parent):
    start,end=reference_bounds(builder,data,name,row,choice)
    if start is None:return False
    begin=max(start,parent['__start'])
    stop=min((v for v in (end,parent.get('__end')) if v is not None),default=None)
    return stop is None or begin<stop


def overlaps_selected(builder, cfg, data, output, candidate, parent, preset):
    """Keep a common admission instant across every already selected reference."""
    table = builder.tables[cfg['table']]
    bounds = [(parent['__start'], parent.get('__end'))]
    values = {**preset, output: candidate[builder.key(cfg['reference_choices'][output]['table'])]}
    for column in cfg['lifetime_ownership']['references']:
        value = values.get(column)
        if value is None:
            continue
        fk = next(f for f in table['foreign_keys'] if f['columns'] == [column])
        name = fk['references_table']
        matches = [candidate] if column == output else builder.lookup(data, name, fk['references_columns'][0], value)
        row = matches[0] if len(matches) == 1 else None
        if row is None:
            return False
        start, stop = reference_bounds(builder, data, name, row, cfg.get('reference_choices', {}).get(column, {}))
        if start is None:
            return False
        bounds.append((start, stop))
    start = max(begin for begin, _ in bounds)
    stop = min((end for _, end in bounds if end is not None), default=None)
    return stop is None or start < stop


def _receipt(builder,data,name,row,column,policy,choice):
    start,end=reference_bounds(builder,data,name,row,choice)
    evidence=[]
    for path in choice.get('effective_interval',{}).values():
        current,name_at=row,name
        for part in path.split('.'):
            evidence.append({'table':name_at,'key':builder.key(name_at),'id':current[builder.key(name_at)],'field':part,'value':current.get(part)})
            fk=next((f for f in builder.tables[name_at].get('foreign_keys',[]) if f['columns']==[part]),None)
            if fk:
                name_at=fk['references_table'];current=next(r for r in data[name_at] if r[fk['references_columns'][0]]==current[part])
    return {'column':column,'table':name,'key':builder.key(name),'id':row[builder.key(name)],
            'policy':policy,'start':start,'end':end,'construction_start':row['__start'],
            'construction_end':row.get('__end'),'evidence':evidence}


def plan_ownership(builder,cfg,data,parent,preset):
    table=builder.tables[cfg['table']];parent_column=cfg.get('parent_column') or builder.fk(cfg['table'],cfg['parent'])
    receipts=[_receipt(builder,data,cfg['parent'],parent,parent_column,'residency',{})]
    for column,policy in cfg['lifetime_ownership']['references'].items():
        value=preset.get(column)
        if value is None:
            definition=next(c for c in table['columns'] if c['name']==column)
            if not definition.get('nullable',True):raise ValueError(f"records {cfg['table']}: owned reference {column} is not preselected")
            receipts.append({'column':column,'absent':True})
            continue
        fk=next(f for f in table['foreign_keys'] if f['columns']==[column]);name=fk['references_table']
        row=next((r for r in data[name] if r[fk['references_columns'][0]]==value),None)
        if row is None:raise ValueError(f"records {cfg['table']}: preselected reference {column} is missing")
        receipts.append(_receipt(builder,data,name,row,column,policy,cfg.get('reference_choices',{}).get(column,{})))
    present=[r for r in receipts if not r.get('absent')]
    if any(r['start'] is None for r in present):raise ValueError(f"records {cfg['table']}: owned reference effective start is missing")
    start=max(r['start'] for r in present)
    end=min((r['end'] for r in present if r['policy']=='residency' and r['end'] is not None),default=None)
    if (end is not None and start>=end) or any(r['end'] is not None and start>=r['end'] for r in present if r['policy']=='admission'):
        raise ValueError(f"records {cfg['table']}: owned reference intervals do not overlap")
    return start,end,receipts


def validate_owned_references(data):
    errors=[];indexes={}
    def find(name,key,value):
        signature=(name,key)
        if signature not in indexes:indexes[signature]={r.get(key):r for r in data.get(name,[])}
        return indexes[signature].get(value)
    for name,rows in data.items():
        for row in rows:
            for receipt in row.get('__meta',{}).get('records_owned_references',[]):
                if receipt.get('absent'):
                    if row.get(receipt['column']) is not None:errors.append(f'{name}: absent owned reference changed')
                    continue
                target=find(receipt['table'],receipt['key'],receipt['id'])
                if (row.get(receipt['column'])!=receipt['id'] or target is None or
                    target.get('__start')!=receipt['construction_start'] or target.get('__end')!=receipt['construction_end']):
                    errors.append(f'{name}: inherited owned reference identity or lifetime changed')
                    continue
                if receipt['start']>row['__start'] or (receipt['end'] is not None and (row['__start']>=receipt['end'] or
                    receipt['policy']=='residency' and (row.get('__end') is None or row['__end']>receipt['end']))):
                    errors.append(f'{name}: inherited owned reference no longer covers its record')
                for evidence in receipt['evidence']:
                    actual=find(evidence['table'],evidence['key'],evidence['id'])
                    if actual is None or actual.get(evidence['field'])!=evidence['value']:
                        errors.append(f'{name}: inherited owned reference effective evidence changed')
    return errors
