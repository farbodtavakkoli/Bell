"""Optional causal events whose ownership is held in separate association tables."""
from collections import defaultdict
from datetime import timedelta
from math import isfinite


class AssociationEvents:
    def __init__(self, spec, binding, world, rng):
        self.tables={t['name']:t for t in spec['tables']}
        self.world,self.rng=world,rng
        self.configs=(binding or {}).get('association_events',[])
        self.edges,self.expected=[],{}
        if not isinstance(self.configs,list):self.fail('requires a list')
        seen=set()
        for cfg in self.configs:
            if not isinstance(cfg,dict) or set(cfg)!={'source','target','share','after_hours'}:self.fail('requires source, target, share and after_hours')
            if type(cfg['share']) not in {int,float} or not isfinite(cfg['share']) or not 0<=cfg['share']<=1:self.fail('share requires a finite fraction')
            delay=cfg['after_hours']
            if not isinstance(delay,list) or len(delay)!=2 or any(type(x) not in {int,float} or not isfinite(x) or x<0 for x in delay) or delay[1]<delay[0]:self.fail('delay requires ordered nonnegative hours')
            identities=[]
            for side in ['source','target']:
                item=cfg[side]
                if not isinstance(item,dict) or set(item)!={'table','time','links','event','owner','owner_key'}:self.fail('each side requires event, clock and ownership mappings')
                if any(not isinstance(v,str) or not v for v in item.values()) or any(item[k] not in self.tables for k in ['table','links']):self.fail('unknown mapped table')
                event=self.tables[item['table']];links=self.tables[item['links']]
                if len(event.get('primary_key',[]))!=1:self.fail('events require single-column primary keys')
                col=next((c for c in event['columns'] if c['name']==item['time']),{})
                if col.get('type')!='timestamp' or col.get('role') not in {'created_at','start_time'}:self.fail('event clock must be a lifecycle TIMESTAMP')
                ef=self.fk(links,item['event']);of=self.fk(links,item['owner'])
                if ef['references_table']!=item['table'] or ef['references_columns']!=event['primary_key']:self.fail('link must reference its declared event key')
                owner=self.tables[of['references_table']];ok=self.fk(owner,item['owner_key'])
                identities.append((ok['references_table'],ok['references_columns']))
                if len(owner.get('primary_key',[]))!=1 or of['references_columns']!=owner['primary_key']:self.fail('owners require single primary keys')
            source,target=cfg['source'],cfg['target']
            if identities[0]!=identities[1]:self.fail('source and target owners must reference the same identity')
            if len({source['table'],source['links'],target['table'],target['links']})!=4:self.fail('event and association tables must be distinct')
            if target['table'] in seen or target['links'] in seen:self.fail('only one producer per target')
            seen.update([target['table'],target['links']])
            if any(c.get('table')==target['table'] for c in (binding or {}).get('concepts',{}).values()) or any(c.get('table')==target['table'] for c in (binding or {}).get('behaviors',[])):self.fail('target event must retain ordinary root generation')
            tf=self.fk(self.tables[target['links']],target['owner'])['references_table']
            self.edges += [(target['table'],source['table']),(target['table'],source['links']),(target['table'],tf),(target['links'],target['table'])]

    @staticmethod
    def fail(message):raise ValueError('association_events: '+message)

    def fk(self,table,column):
        fks=[f for f in table.get('foreign_keys',[]) if f['columns']==[column] and len(f['references_columns'])==1]
        if len(fks)!=1:self.fail('mapped references require one declared single-column foreign key')
        return fks[0]

    def check_order(self,order):
        positions={n:i for i,n in enumerate(order)}
        if any(positions[c]<=positions[p] for c,p in self.edges):self.fail('dependencies must be settled before event generation')

    def extend(self,name,skeletons,data):
        for index,cfg in enumerate(self.configs):
            src,dst=cfg['source'],cfg['target']
            if name==dst['table']:
                if any(f for f in self.tables[name].get('foreign_keys',[]) if any(not next(c for c in self.tables[name]['columns'] if c['name']==col).get('nullable',True) for col in f['columns'])):self.fail('target events with required references need an explicit causal builder')
                owners=self.fk(self.tables[src['links']],src['owner'])['references_table']
                targets=self.fk(self.tables[dst['links']],dst['owner'])['references_table']
                source_owner={r[self.tables[owners]['primary_key'][0]]:r[src['owner_key']] for r in data[owners]}
                target_owner=defaultdict(list)
                for row in data[targets]:target_owner[row[dst['owner_key']]].append(row)
                assignments=defaultdict(set)
                for row in data[src['links']]:assignments[row[src['event']]].add(source_owner[row[src['owner']]])
                skey=self.tables[src['table']]['primary_key'][0]
                for source in data[src['table']]:
                    identity=source[skey];key=('association-events',index,identity)
                    if self.rng.uniform(*key,'share')>=cfg['share']:continue
                    parties=assignments[identity]
                    if len(parties)!=1:self.fail('each causal source needs one unambiguous owner')
                    party=next(iter(parties));at=source[src['time']]+timedelta(hours=cfg['after_hours'][0]+self.rng.uniform(*key,'delay')*(cfg['after_hours'][1]-cfg['after_hours'][0]))
                    if at>self.world.end_ts:continue
                    candidates=[r for r in target_owner[party] if r['__start']<=at and (r.get('__end') is None or at<r['__end'])]
                    if not candidates:self.fail('causal owner has no effective target wrapper')
                    owner=self.rng.choice(sorted(candidates,key=lambda r:str(r[self.tables[targets]['primary_key'][0]])),*key,'owner')[self.tables[targets]['primary_key'][0]]
                    skeletons.append({'__parent':None,'__start':at,'__end':None,'__i':f'association.{index}.{identity}',
                        '__preset':{dst['time']:at},'__meta':{'association_event':{'config':index,'source':identity,'owner':owner,'party':party,'source_time':source[src['time']],'time':at}}})
            if name==dst['links']:
                for skeleton in skeletons:
                    receipt=(skeleton.get('__parent') or {}).get('__meta',{}).get('association_event')
                    if receipt and receipt['config']==index:skeleton.setdefault('__preset',{})[dst['owner']]=receipt['owner']
        return skeletons

    def capture(self,name,data):
        for cfg in self.configs:
            if name==cfg['target']['table']:
                key=self.tables[name]['primary_key'][0]
                for row in data[name]:
                    receipt=row.get('__meta',{}).get('association_event')
                    if receipt:self.expected[name,row[key]]=dict(receipt)

    def validate(self,data):
        for (name,identity),receipt in self.expected.items():
            cfg=self.configs[receipt['config']];src,dst=cfg['source'],cfg['target'];key=self.tables[name]['primary_key'][0]
            source_key=self.tables[src['table']]['primary_key'][0]
            sources=[r for r in data[src['table']] if r[source_key]==receipt['source']]
            source_links=[r for r in data[src['links']] if r[src['event']]==receipt['source']]
            source_owner_table=self.fk(self.tables[src['links']],src['owner'])['references_table']
            source_owner_key=self.tables[source_owner_table]['primary_key'][0]
            source_owners={r[source_owner_key]:r[src['owner_key']] for r in data[source_owner_table]}
            target_owner_table=self.fk(self.tables[dst['links']],dst['owner'])['references_table']
            target_owner_key=self.tables[target_owner_table]['primary_key'][0]
            target_owners={r[target_owner_key]:r[dst['owner_key']] for r in data[target_owner_table]}
            if (len(sources)!=1 or sources[0][src['time']]!=receipt['source_time']
                    or {source_owners.get(r[src['owner']]) for r in source_links}!={receipt['party']}
                    or target_owners.get(receipt['owner'])!=receipt['party']):self.fail('causal source or shared identity changed')
            rows=[r for r in data[name] if r[key]==identity]
            links=[r for r in data[dst['links']] if r[dst['event']]==identity]
            if len(rows)!=1 or rows[0][dst['time']]!=receipt['time'] or len(links)!=1 or links[0][dst['owner']]!=receipt['owner']:self.fail('causal event time or owner changed')
