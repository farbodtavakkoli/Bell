"""Mapped reference preferences from identities reached through owner associations."""
from collections import defaultdict
from math import isfinite


class AssociatedReferenceWeights:
    def __init__(self,spec,binding,world,rng):
        self.tables={t['name']:t for t in spec['tables']};self.rng=rng
        self.configs=(binding or {}).get('associated_reference_weights',[])
        self.edges,self.expected,self.contexts=[],[],{}
        if not isinstance(self.configs,list):self.fail('requires a list')
        seen=set()
        for cfg in self.configs:
            if not isinstance(cfg,dict) or set(cfg)!={'table','column','value','context','groups','weights'}:self.fail('requires table, column, value, context, groups and weights')
            table=self.tables.get(cfg['table']);context=cfg['context']
            if table is None or cfg['table'] in seen or len(table.get('primary_key',[]))!=1:self.fail('unknown or duplicate output')
            seen.add(cfg['table'])
            output=self.fk(cfg['table'],cfg['column'])
            if cfg['column'] in table.get('primary_key',[]) or any(cfg['column'] in k for k in table.get('unique_keys',[])):self.fail('output cannot be a primary or alternate key')
            if not isinstance(context,dict) or set(context)!={'column','association','owner','identity'}:self.fail('invalid association context')
            own=self.fk(cfg['table'],context['column']);association=context['association']
            linked=self.fk(association,context['owner'])
            volume=world.volumes.get(cfg['table'],{})
            if volume.get('per')!=own['references_table'] or volume.get('via')!=[context['column']]:self.fail('target volume must explicitly anchor on its context reference')
            if (own['references_table'],own['references_columns'])!=(linked['references_table'],linked['references_columns']):self.fail('context owner keys differ')
            current=association
            for column in context['identity'].split('.'):
                current=self.fk(current,column)['references_table']
            if not isinstance(cfg['groups'],dict) or not cfg['groups']:self.fail('requires identity subtype groups')
            for label,name in cfg['groups'].items():
                subtype=self.tables.get(name,{})
                if len(subtype.get('primary_key',[]))!=1:self.fail('groups require subtype keys')
                reference=self.fk(name,subtype['primary_key'][0])
                if reference['references_table']!=current or reference['references_columns']!=self.tables[current].get('primary_key'):self.fail('group must reference the context identity')
            if set(cfg['weights'])!=set(cfg['groups'])|{'mixed','unknown'}:self.fail('requires weights for every group, mixed and unknown')
            for weights in cfg['weights'].values():
                if not isinstance(weights,dict) or not weights or any(not isinstance(k,str) or type(v) not in {int,float} or not isfinite(v) or v<0 for k,v in weights.items()) or sum(weights.values())<=0:self.fail('weights require nonnegative finite values and a positive total')
            target=self.tables[output['references_table']]
            if len(target.get('primary_key',[]))!=1 or not any(c['name']==cfg['value'] and c['type']=='string' for c in target['columns']):self.fail('target requires a single key and string value label')
            if context['column']==cfg['column']:self.fail('context and output references must differ')
            self.edges += [(cfg['table'],association),*[(cfg['table'],n) for n in cfg['groups'].values()]]

    @staticmethod
    def fail(message):raise ValueError('associated_reference_weights: '+message)

    def fk(self,name,column):
        fs=[f for f in self.tables.get(name,{}).get('foreign_keys',[]) if f['columns']==[column] and len(f['references_columns'])==1]
        if len(fs)!=1 or fs[0]['references_columns']!=self.tables.get(fs[0]['references_table'],{}).get('primary_key'):self.fail('paths require declared single-column primary-key references')
        return fs[0]

    def check_order(self,order):
        positions={name:i for i,name in enumerate(order)}
        if any(positions[c]<=positions[p] for c,p in self.edges):self.fail('context must precede reference selection')

    def profiles(self,cfg,data):
        context=cfg['context'];lookup={}
        for name,rows in data.items():
            key=self.tables[name].get('primary_key',[])
            if len(key)==1:lookup[name]={r[key[0]]:r for r in rows}
        groups={label:{r[self.tables[name]['primary_key'][0]] for r in data[name]} for label,name in cfg['groups'].items()}
        owners=defaultdict(set)
        for source in data[context['association']]:
            row=source;current=context['association'];identity=None
            for column in context['identity'].split('.'):
                fk=self.fk(current,column);identity=row.get(column)
                current=fk['references_table'];row=lookup[current].get(identity,{})
            for label,members in groups.items():
                if identity in members:owners[source[context['owner']]].add(label)
        return {owner:next(iter(labels)) if len(labels)==1 else 'mixed' for owner,labels in owners.items()}

    def extend(self,name,skeletons,data):
        for index,cfg in enumerate(self.configs):
            if name!=cfg['table']:continue
            context=cfg['context'];profiles=self.profiles(cfg,data)
            owner=self.fk(name,context['column']);owner_table=owner['references_table'];owner_key=owner['references_columns'][0]
            output=self.fk(name,cfg['column']);target=output['references_table'];target_key=self.tables[target]['primary_key'][0]
            for skeleton in skeletons:
                parent=skeleton.get('__parent')
                if parent is None or owner_key not in parent:self.fail('target volume must be anchored on its context owner')
                identity=parent[owner_key];profile=profiles.get(identity,'unknown');weights=cfg['weights'][profile]
                candidates=[r for r in data[target] if weights.get(r[cfg['value']],0)>0 and r['__start']<=skeleton['__start'] and (r.get('__end') is None or skeleton.get('__end') is not None and r['__end']>=skeleton['__end'])]
                if not candidates:self.fail('profile has no lifetime-compatible reference supply')
                candidates.sort(key=lambda r:str(r[target_key]));chosen=self.rng.choice(candidates,'associated-reference',index,skeleton['__i'],weights=[weights[r[cfg['value']]] for r in candidates])
                skeleton.setdefault('__preset',{})[cfg['column']]=chosen[target_key]
                skeleton.setdefault('__meta',{})['associated_reference_weight']={'config':index,'owner':identity,'profile':profile,'reference':chosen[target_key]}
        return skeletons

    def capture(self,name,data):
        if not any(c['table']==name for c in self.configs):return
        key=self.tables[name]['primary_key'][0]
        for row in data[name]:
            receipt=row.get('__meta',{}).get('associated_reference_weight')
            if receipt:self.expected.append((name,row[key],dict(receipt)))

    def validate(self,data):
        indexes={};profiles={}
        for name,identity,receipt in self.expected:
            cfg=self.configs[receipt['config']]
            if name not in indexes:indexes[name]={r[self.tables[name]['primary_key'][0]]:r for r in data[name]}
            if receipt['config'] not in profiles:profiles[receipt['config']]=self.profiles(cfg,data)
            row=indexes[name].get(identity,{})
            if row.get(cfg['context']['column'])!=receipt['owner'] or row.get(cfg['column'])!=receipt['reference'] or profiles[receipt['config']].get(receipt['owner'],'unknown')!=receipt['profile']:self.fail('selected context or reference changed')
