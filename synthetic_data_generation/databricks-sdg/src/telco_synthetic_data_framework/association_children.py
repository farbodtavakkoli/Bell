"""Generate owned components when ownership exists only in an association table."""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
from math import isfinite


class AssociationChildren:
    def __init__(self, spec, binding, world, rng):
        self.tables = {t['name']: t for t in spec['tables']}
        self.configs = deepcopy((binding or {}).get('association_children', []))
        self.world, self.rng = world, rng
        self.edges, self.outputs, self.plans, self.expected = [], set(), {}, {}
        if not isinstance(self.configs, list):
            self.fail('requires a list')
        for cfg in self.configs:
            keys = {'parent','table','association','parent_column','child_column','after_hours','where','preset','references'}
            if not isinstance(cfg, dict) or set(cfg) != keys:
                self.fail('invalid mapping fields')
            for key in ['parent','table','association']:
                if not isinstance(cfg[key], str) or cfg[key] not in self.tables:
                    self.fail('unknown mapped table')
            parent, child, links = cfg['parent'], cfg['table'], cfg['association']
            if len({parent,child,links}) != 3 or self.outputs & {child,links}:
                self.fail('requires distinct tables and one producer per output')
            if any(len(self.tables[n].get('primary_key',[])) != 1 for n in [parent,child]):
                self.fail('parent and child require single-column keys')
            if {c['name'] for c in self.tables[links]['columns']} != {cfg['parent_column'],cfg['child_column']}:
                self.fail('association supports exactly its two reference columns')
            if set(self.tables[links].get('primary_key',[])) != {cfg['parent_column'],cfg['child_column']}:
                self.fail('association requires the exact two reference keys')
            if self.target(links,cfg['parent_column']) != (parent,self.key(parent)) or self.target(links,cfg['child_column']) != (child,self.key(child)):
                self.fail('association must retain declared parent and child identities')
            self.filters(parent,cfg['where'])
            delay = cfg['after_hours']
            if not isinstance(delay,list) or len(delay)!=2 or any(type(v) not in {int,float} or not isfinite(v) or v<0 for v in delay) or delay[1]<delay[0]:
                self.fail('after_hours requires finite ordered nonnegative bounds')
            columns = {c['name']:c for c in self.tables[child]['columns']}
            if not isinstance(cfg['preset'],dict) or not isinstance(cfg['references'],dict):
                self.fail('preset and references require objects')
            if set(cfg['preset']) & set(cfg['references']) or self.key(child) in set(cfg['preset']) | set(cfg['references']):
                self.fail('cannot assign a key or competing field')
            for name,value in cfg['preset'].items():
                column = columns.get(name)
                if column is None or value is None and not column.get('nullable',True):
                    self.fail('unknown or required-null preset')
                if value is not None:
                    if column.get('allowed_values') and value not in column['allowed_values']:
                        self.fail('preset outside allowed values')
                    from .generate import _cast
                    cfg['preset'][name] = _cast(column,value)
            required = set(cfg['references']) | {k for k,v in cfg['preset'].items() if v is not None}
            for fk in self.tables[child].get('foreign_keys',[]):
                if not set(fk['columns']) <= required and any(not columns[c].get('nullable',True) for c in fk['columns']):
                    self.fail('map every required child reference')
            for column,reference in cfg['references'].items():
                if not isinstance(reference,dict) or set(reference)!={'table','where','distinct'} or type(reference['distinct']) is not bool:
                    self.fail('references require table, where and distinct')
                target=reference['table']
                if not isinstance(target, str) or target not in self.tables or len(self.tables[target].get('primary_key',[])) != 1:
                    self.fail('reference requires a known single-key table')
                if self.target(child,column)!=(target,self.key(target)):
                    self.fail('reference must retain its declared identity')
                self.filters(target,reference['where'])
                self.edges.append((child,target))
            for table in [child,links]:
                if any(c.get('table')==table for c in (binding or {}).get('concepts',{}).values()) or any(c.get('table')==table for c in (binding or {}).get('behaviors',[])) or table in (binding or {}).get('derived',{}):
                    self.fail('cannot share an output producer')
            if (binding or {}).get('row_calculations',{}).get(child) or (binding or {}).get('row_calculations',{}).get(links):
                self.fail('output calculations require a separate derived table')
            self.outputs.update([child,links])
            self.edges.extend([(child,parent),(links,child),(links,parent)])

    @staticmethod
    def fail(message):
        raise ValueError('association_children: '+message)

    def key(self,name):
        return self.tables[name]['primary_key'][0]

    def target(self,name,column):
        fks=[f for f in self.tables[name].get('foreign_keys',[]) if f['columns']==[column] and len(f['references_columns'])==1]
        if len(fks)!=1:
            self.fail('requires one declared single-column reference')
        return fks[0]['references_table'],fks[0]['references_columns'][0]

    def filters(self,name,where):
        columns={c['name'] for c in self.tables[name]['columns']}
        if not isinstance(where,dict) or any(c not in columns or not isinstance(v,list) or not v or any(x is not None and type(x) not in {str,int,float,bool} or isinstance(x,float) and not isfinite(x) for x in v) for c,v in where.items()):
            self.fail('where requires direct columns and nonempty literal lists')

    @staticmethod
    def matches(row,where):
        return all(row.get(c) in values for c,values in where.items())

    def check_order(self,order):
        positions={name:i for i,name in enumerate(order)}
        if any(positions[c]<=positions[p] for c,p in self.edges):
            self.fail('parent and references must precede component generation')

    def skeletons(self,name,data):
        if name not in self.outputs:
            return None
        out=[]
        for index,cfg in enumerate(self.configs):
            child,links,parent=cfg['table'],cfg['association'],cfg['parent']
            if name==child:
                used={column:set() for column in cfg['references']}
                for source in data[parent]:
                    if not self.matches(source,cfg['where']):
                        continue
                    identity=source[self.key(parent)];key=('association-child',index,str(identity))
                    at=source['__start']+timedelta(hours=cfg['after_hours'][0]+self.rng.uniform(*key,'delay')*(cfg['after_hours'][1]-cfg['after_hours'][0]))
                    if at>self.world.end_ts or source.get('__end') is not None and at>=source['__end']:
                        continue
                    preset={c:None for f in self.tables[child].get('foreign_keys',[]) for c in f['columns'] if next(col for col in self.tables[child]['columns'] if col['name']==c).get('nullable',True)}
                    preset.update(cfg['preset'])
                    for column,reference in cfg['references'].items():
                        target=reference['table'];pk=self.key(target)
                        candidates=[r for r in data[target] if self.matches(r,reference['where']) and r['__start']<=at and (r.get('__end') is None or at<r['__end']) and (not reference['distinct'] or r[pk] not in used[column])]
                        if not candidates:
                            self.fail('no eligible reference for '+child+'.'+column)
                        chosen=self.rng.choice(sorted(candidates,key=lambda r:str(r[pk])),*key,column)
                        preset[column]=chosen[pk];used[column].add(chosen[pk])
                    receipt={'config':index,'parent':identity,'time':at,'preset':dict(preset)}
                    self.plans[index,identity]=deepcopy(receipt)
                    out.append({'__parent':source,'__start':at,'__end':source.get('__end'),'__i':str(identity),
                                '__preset':preset,'__meta':{'association_child':receipt}})
            elif name==links:
                parents={r[self.key(parent)]:r for r in data[parent]}
                for row in data[child]:
                    receipt=row.get('__meta',{}).get('association_child')
                    if receipt is None or receipt['config']!=index:
                        self.fail('component has no original ownership receipt')
                    out.append({'__parent':parents[receipt['parent']],'__start':receipt['time'],'__end':row.get('__end'),
                                '__i':str(receipt['parent']),
                                '__preset':{cfg['parent_column']:receipt['parent'],cfg['child_column']:row[self.key(child)]}})
        return out

    def capture(self,name,data):
        for index,cfg in enumerate(self.configs):
            if name!=cfg['table']:
                continue
            expected={}
            for row in data[name]:
                receipt=row.get('__meta',{}).get('association_child')
                if receipt is None or receipt!=self.plans.get((index,receipt['parent'])) or any(row.get(k)!=v for k,v in receipt['preset'].items()):
                    self.fail('component differs from its original ownership plan')
                identity = row[self.key(name)]
                if identity in expected:
                    self.fail('duplicate component identity')
                expected[identity]=deepcopy(receipt)
            if Counter(r['parent'] for r in expected.values()) != Counter(p for i,p in self.plans if i == index):
                self.fail('each eligible parent requires exactly one generated component')
            self.expected[index]=expected

    def validate(self,data):
        for index,cfg in enumerate(self.configs):
            child,links,parent=cfg['table'],cfg['association'],cfg['parent']
            expected=self.expected.get(index,{})
            rows={r[self.key(child)]:r for r in data[child]}
            if len(rows) != len(data[child]) or set(rows)!=set(expected):
                self.fail('component identities changed')
            actual=Counter((r[cfg['parent_column']],r[cfg['child_column']]) for r in data[links])
            wanted=Counter((receipt['parent'],identity) for identity,receipt in expected.items())
            if actual!=wanted:
                self.fail('public association differs from component ownership')
            parents={r[self.key(parent)]:r for r in data[parent]}
            for identity,receipt in expected.items():
                source=parents.get(receipt['parent'],{})
                row=rows[identity]
                if not source or not self.matches(source,cfg['where']) or source['__start']>receipt['time'] or source.get('__end') is not None and receipt['time']>=source['__end'] or (any(c.get('role') in {'created_at','start_time'} and c['type'] in {'date','timestamp'} for c in self.tables[child]['columns']) and row['__start']!=receipt['time']) or any(row.get(k)!=v for k,v in receipt['preset'].items()):
                    self.fail('final component or parent changed')
                for column,reference in cfg['references'].items():
                    targets=[r for r in data[reference['table']] if r[self.key(reference['table'])]==row[column]]
                    if len(targets)!=1 or not self.matches(targets[0],reference['where']) or targets[0]['__start']>receipt['time'] or targets[0].get('__end') is not None and receipt['time']>=targets[0]['__end']:
                        self.fail('final selected reference changed')
