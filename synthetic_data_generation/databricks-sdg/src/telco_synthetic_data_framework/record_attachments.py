"""Owned inventory components generated from actual existing records."""
from copy import deepcopy
from datetime import timedelta
from math import isfinite


class RecordAttachments:
    def __init__(self, spec, binding, world, rng):
        self.tables = {t['name']: t for t in spec['tables']}
        self.configs = deepcopy((binding or {}).get('record_attachments', []))
        self.world, self.rng = world, rng
        self.edges, self.expected = [], {}
        if not isinstance(self.configs, list):
            self.fail('requires a list')
        outputs = set()
        for cfg in self.configs:
            if not isinstance(cfg, dict) or set(cfg) != {'table','owner','time','end','bridge','rules'}:
                self.fail('requires table, owner, time, end, bridge and rules')
            name = cfg['table']; table = self.tables.get(name, {})
            if len(table.get('primary_key', [])) != 1 or name in outputs:
                self.fail('requires a single-key table and one mapping per table')
            if self.column(name,cfg['time']).get('type') != 'timestamp' or self.column(name,cfg['time']).get('role') != 'start_time':
                self.fail('time requires a public start TIMESTAMP')
            if self.column(name,cfg['end']).get('type') != 'timestamp' or self.column(name,cfg['end']).get('role') != 'end_time':
                self.fail('end requires a public end TIMESTAMP')
            self.fk(name,cfg['owner'])
            bridge = cfg['bridge']
            if not isinstance(bridge, dict) or set(bridge) != {'table','parent','child'}:
                self.fail('bridge requires table, parent and child')
            bt = self.tables.get(bridge['table'], {})
            if (bridge['table'] == name or bridge['table'] in outputs
                    or {c['name'] for c in bt.get('columns', [])} != {bridge['parent'],bridge['child']}
                    or set(bt.get('primary_key', [])) != {bridge['parent'],bridge['child']}
                    or any(self.fk(bridge['table'],c) != (name,self.key(name)) for c in [bridge['parent'],bridge['child']])):
                self.fail('bridge requires exactly its two inventory references as its primary key')
            for value in (binding or {}).get('behaviors', []) + list((binding or {}).get('concepts', {}).values()):
                if value.get('table') in {name,bridge['table']}:
                    self.fail('cannot share behavior or concept outputs')
            if bridge['table'] in (binding or {}).get('derived', {}):
                self.fail('cannot share a derived bridge')
            if not isinstance(cfg['rules'], list) or not cfg['rules']:
                self.fail('requires nonempty attachment rules')
            for rule in cfg['rules']:
                if not isinstance(rule, dict) or set(rule) != {'where','share','after_hours','preset'}:
                    self.fail('rules require where, share, after_hours and preset')
                if (type(rule['share']) not in {int,float} or not isfinite(rule['share'])
                        or not 0 <= rule['share'] <= 1):
                    self.fail('share requires a finite fraction')
                hours = rule['after_hours']
                if (not isinstance(hours,list) or len(hours) != 2
                        or any(type(v) not in {int,float} or not isfinite(v) or v < 0 for v in hours)
                        or hours[1] < hours[0]):
                    self.fail('after_hours requires ordered nonnegative bounds')
                if not isinstance(rule['where'],dict) or not rule['where']:
                    self.fail('where requires explicit source categories')
                for column, values in rule['where'].items():
                    self.column(name,column)
                    if not isinstance(values,list) or not values or any(type(v) not in {str,int,bool} for v in values):
                        self.fail('where requires nonempty literal lists')
                if not isinstance(rule['preset'],dict) or not rule['preset']:
                    self.fail('preset requires explicit component fields')
                for column,value in rule['preset'].items():
                    c = self.column(name,column)
                    if (column in table['primary_key'] or column == cfg['owner']
                            or c.get('type') in {'date','timestamp'}
                            or value is None and not c.get('nullable',True)
                            or c.get('allowed_values') and value not in c['allowed_values']):
                        self.fail('preset cannot replace identity, owner, lifetime or declared values')
                    from .generate import _cast
                    rule['preset'][column] = _cast(c,value) if value is not None else None
                    if c.get('role') == 'foreign_key':
                        target,_ = self.fk(name,column)
                        self.edges.append((name,target))
            outputs.update([name,bridge['table']])
            self.edges.append((bridge['table'],name))

    @staticmethod
    def fail(message):
        raise ValueError('record_attachments: ' + message)

    def key(self,name):
        return self.tables[name]['primary_key'][0]

    def column(self,name,column):
        found = [c for c in self.tables.get(name,{}).get('columns',[]) if c['name'] == column]
        if len(found) != 1:
            self.fail('unknown mapped column')
        return found[0]

    def fk(self,name,column):
        found = [f for f in self.tables.get(name,{}).get('foreign_keys',[]) if f['columns'] == [column]]
        if len(found) != 1 or found[0]['references_columns'] != self.tables.get(found[0]['references_table'],{}).get('primary_key') or len(found[0]['references_columns']) != 1:
            self.fail('requires exact single-column primary-key references')
        return found[0]['references_table'],found[0]['references_columns'][0]

    def skeletons(self,name,data):
        for index,cfg in enumerate(self.configs):
            bridge = cfg['bridge']
            if name == bridge['table']:
                if self.world.volumes.get(name,{}).get('rows',0) != 0:
                    self.fail('bridge volume must be zero outside attachment generation')
                return [{'__parent':None,'__start':receipt['start'],'__end':receipt['end'],
                         '__i':'attachment.'+str(identity),
                         '__preset':{bridge['parent']:receipt['parent'],bridge['child']:identity}}
                        for (i,identity),receipt in self.expected.items() if i == index]
        return None

    def extend(self,name,rows,data):
        from .generate import _key_value, _cast
        for index,cfg in enumerate(self.configs):
            if name != cfg['table']:
                continue
            original = list(rows); key_column = self.key(name)
            for source in original:
                matches = [(i,r) for i,r in enumerate(cfg['rules'])
                           if all(source.get(c) in values for c,values in r['where'].items())]
                if len(matches) > 1:
                    self.fail('a source cannot match multiple attachment rules')
                if not matches:
                    continue
                ri,rule = matches[0]; token = ('record-attachment',index,ri,str(source[key_column]))
                if self.rng.uniform(*token,'share') >= rule['share']:
                    continue
                start,end = source.get(cfg['time']),source.get(cfg['end'])
                if start is None:
                    self.fail('source requires its actual public activation')
                delay = timedelta(hours=rule['after_hours'][0]+(rule['after_hours'][1]-rule['after_hours'][0])*self.rng.uniform(*token,'delay'))
                at = start+delay
                ends = [v for v in [end,source.get('__end')] if v is not None]
                if at > self.world.end_ts or ends and at >= min(ends):
                    continue
                row = deepcopy(source)
                row.pop('__meta',None)
                row[key_column] = _key_value(self.column(name,key_column),self.rng,*token,'key')
                for c in self.tables[name]['columns']:
                    value = row.get(c['name'])
                    if c['type'] in {'date','timestamp'} and value is not None and c.get('role') != 'end_time':
                        shifted = value+delay
                        if c.get('role') == 'ingested_at':
                            shifted = min(shifted,self.world.end_ts)
                        row[c['name']] = _cast(c,shifted)
                row.update(rule['preset'])
                row['__start'] = source['__start']+delay
                for fk in self.tables[name].get('foreign_keys',[]):
                    if len(fk['columns']) != 1:
                        self.fail('composite component references are unsupported')
                    column = fk['columns'][0]; value = row.get(column)
                    if value is None:
                        continue
                    target,pk = self.fk(name,column)
                    candidates = [r for r in data[target] if r[pk] == value]
                    if (len(candidates) != 1 or candidates[0]['__start'] > row['__start']
                            or candidates[0].get('__end') is not None and
                            (row.get('__end') is None or row['__end'] > candidates[0]['__end'])):
                        self.fail('component requires effective original owner and references')
                fields = {c['name']:deepcopy(row.get(c['name'])) for c in self.tables[name]['columns']}
                receipt = {'parent':source[key_column],'start':row['__start'],'end':row.get('__end'),
                           'fields':fields,'owner':source[cfg['owner']]}
                self.expected[index,row[key_column]] = receipt
                rows.append(row)
        return rows

    def validate(self,data):
        for index,cfg in enumerate(self.configs):
            rows = {r[self.key(cfg['table'])]:r for r in data[cfg['table']]}
            wanted = []
            for (i,identity),receipt in self.expected.items():
                if i != index:
                    continue
                source,row = rows.get(receipt['parent'],{}),rows.get(identity,{})
                if (not source or source.get(cfg['owner']) != receipt['owner']
                        or row.get(cfg['owner']) != receipt['owner']
                        or any(row.get(c) != v for c,v in receipt['fields'].items())
                        or source[cfg['time']] > row[cfg['time']]
                        or source.get(cfg['end']) is not None and
                        (row.get(cfg['end']) is None or row[cfg['end']] > source[cfg['end']])):
                    self.fail('original component ownership, fields or lifetime changed')
                wanted.append((receipt['parent'],identity))
            bridge = cfg['bridge']
            actual = [(r[bridge['parent']],r[bridge['child']]) for r in data[bridge['table']]]
            if len(actual) != len(wanted) or set(actual) != set(wanted):
                self.fail('bridge must retain exactly the original component links')
