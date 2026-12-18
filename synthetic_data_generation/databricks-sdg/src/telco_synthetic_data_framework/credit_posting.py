"""Mapped post-derived credit posting with unchanged gross charges and cash."""
from collections import defaultdict
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import math

from .account_credit import cents, event_id, plan, settlement_ledger, opening_balances
from .generate import KeyedRandom, World


def timestamp(value):
    if isinstance(value, datetime):return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):return datetime.combine(value,time())
    if isinstance(value, str):return timestamp(datetime.fromisoformat(value))
    return None


class CreditPosting:
    def __init__(self, spec, binding, world):
        self.spec, self.binding = spec, binding
        self.cfg = (binding or {}).get('parameters',{}).get('credit_posting')
        self.enabled = self.cfg is not None
        self.tables = {t['name']:t for t in spec['tables']}
        self.world = World.from_dict(world) if isinstance(world,dict) else world
        self.rng = KeyedRandom(self.world.seed)
        self.required = set()
        if self.enabled:self.validate_configuration()

    def fail(self, message):raise ValueError('credit_posting: '+message)

    def column(self, table, name):
        result=next((c for c in self.tables.get(table,{}).get('columns',[]) if c['name']==name),None)
        if result is None:self.fail('unavailable column '+str(table)+'.'+str(name))
        return result

    def key(self, table):
        keys=self.tables.get(table,{}).get('primary_key',[])
        if len(keys)!=1:self.fail('requires one public primary key on '+str(table))
        return keys[0]

    def resolve(self, table, row, path, data=None):
        if not isinstance(path,str) or not path:self.fail('requires explicit public relationship paths')
        self.required.add(table)
        for index,part in enumerate(path.split('.')):
            self.column(table,part)
            if index==len(path.split('.'))-1:return row.get(part) if row is not None else None
            fks=[f for f in self.tables[table].get('foreign_keys',[]) if f['columns']==[part]]
            if len(fks)!=1 or fks[0]['references_columns']!=[self.key(fks[0]['references_table'])]:
                self.fail('relationship paths require an unambiguous public primary-key reference')
            parent=fks[0]['references_table'];self.required.add(parent)
            if data is not None and row is not None:
                if parent not in self._path_indexes:
                    self._path_indexes[parent]={r[self.key(parent)]:r for r in data[parent]}
                row=self._path_indexes[parent].get(row.get(part))
            else:row=None
            table=parent

    def validate_configuration(self):
        c=self.cfg
        required={'source','account','adjustment','line','ledger','invoice_outputs','collection_output',
                  'cash_allocation_time','posting_lag_hours','posting_probability'}
        if not isinstance(c,dict) or set(c)!=required:self.fail('requires exact source, financial, ledger and posting-policy mappings')
        concepts=self.binding.get('concepts',{})
        for name,fields in {'billing_account':[],'invoice':['account','issued','due','total','previous_balance','status'],
                            'payment':['account','amount','paid_at','status'],
                            'payment_allocation':['payment','invoice','amount']}.items():
            entry=concepts.get(name,{})
            if entry.get('table') not in self.tables or any(k not in entry.get('columns',{}) for k in fields):
                self.fail('requires explicit '+name+' concept mappings')
            self.key(entry['table']);self.required.add(entry['table'])
            for field in fields:self.column(entry['table'],entry['columns'][field])
        self.concepts=concepts
        self.account=concepts['billing_account']['table'];self.invoice=concepts['invoice']['table']
        if set(c['account'])!={'opened','closed','credit_balance'}:self.fail('account requires opened, closed and credit_balance')
        for field in c['account'].values():self.column(self.account,field)
        if set(c['invoice_outputs'])!={'applied_credit','cash_received','outstanding'}:self.fail('invoice_outputs requires separate credit, cash and outstanding columns')
        owned=set(concepts['invoice']['columns'].values())
        for field in c['invoice_outputs'].values():
            column=self.column(self.invoice,field)
            if field in owned or not column.get('nullable',True):self.fail('invoice outputs must be additive nullable fields, separate from gross financial facts')
        source=c['source']
        if set(source)!={'table','amount','status','priced_value','period','window_end','adjustment','posted_at','posting_status','account_path','product_path','evidence','finalize_month'}:
            self.fail('source requires explicit valuation, ownership, availability and posting fields')
        for field in ['amount','status','period','window_end','adjustment','posted_at','posting_status']:self.column(source['table'],source[field])
        self.key(source['table']);self.required.add(source['table'])
        self.resolve(source['table'],None,source['account_path']);self.resolve(source['table'],None,source['product_path'])
        if type(source['finalize_month']) is not bool:self.fail('finalize_month must be boolean')
        if not isinstance(source['evidence'],list) or not source['evidence']:self.fail('source evidence requires mapped available-at paths')
        for path in source['evidence']:self.resolve(source['table'],None,path)
        for section,fields in {'adjustment':{'table','account','bill','kind','credit_value','amount','created','preset'},
                               'line':{'table','bill','account','product','kind','recurring_value','amount','start','end','charged'},
                               'ledger':{'table','account','adjustment','bill','kind','amount','posted'}}.items():
            mapping=c[section]
            if not isinstance(mapping,dict) or set(mapping)!=fields:self.fail('invalid '+section+' mapping')
            self.key(mapping['table']);self.required.add(mapping['table'])
            for key,field in mapping.items():
                if key not in {'table','credit_value','recurring_value','preset'}:self.column(mapping['table'],field)
        if not isinstance(c['adjustment']['preset'],dict):self.fail('adjustment preset requires an object')
        for field in c['adjustment']['preset']:self.column(c['adjustment']['table'],field)
        for section in ['adjustment','ledger']:
            mapping=c[section]
            for field,parent in [('account',self.account),('bill',self.invoice)]:
                if not any(f['columns']==[mapping[field]] and f['references_table']==parent and f['references_columns']==[self.key(parent)] for f in self.tables[mapping['table']].get('foreign_keys',[])):
                    self.fail(section+'.'+field+' requires its exact public primary-key foreign key')
        posting_columns={source['adjustment'],source['posted_at'],source['posting_status']}
        if posting_columns & {self.key(source['table']), source['amount'], source['status'], source['period'], source['window_end']}:
            self.fail('posting outputs must be separate from immutable source facts')
        if len(posting_columns)!=3 or any(not self.column(source['table'],field).get('nullable',True) for field in posting_columns):
            self.fail('source posting outputs must be distinct nullable fields')
        self.column(concepts['payment_allocation']['table'],c['cash_allocation_time'])
        timeline=self.binding['parameters'].get('collection_timeline')
        if timeline is None or self.binding['parameters'].get('financial_timeline') is None:self.fail('requires financial and collection timelines')
        self.collection=timeline['table'];self.required.add(self.collection)
        self.column(self.collection,c['collection_output'])
        if c['collection_output'] in timeline['columns'].values():self.fail('collection closure output must be separate from existing case fields')
        if not self.column(self.collection,timeline['columns']['outcome']).get('nullable',True):
            self.fail('credit-closed cases require a nullable cash-paid outcome')
        for field in ['posting_probability','posting_lag_hours']:
            value=c[field]
            if type(value) not in {int,float} or not math.isfinite(value) or value<0:self.fail(field+' must be finite and nonnegative')
        if c['posting_probability']>1 or c['posting_lag_hours']>8760:self.fail('posting policy is outside supported bounds')
        if len(set(c['invoice_outputs'].values()))!=3:self.fail('invoice outputs require distinct columns')
        numeric=lambda column:column['type'] in {'int','long','bigint','float','double'} or column['type'].startswith('decimal(')
        for table,fields in [(self.invoice,list(c['invoice_outputs'].values())),
                             (self.account,[c['account']['credit_balance']]),
                             (source['table'],[source['amount']]),
                             (c['adjustment']['table'],[c['adjustment']['amount']]),
                             (c['ledger']['table'],[c['ledger']['amount']])]:
            if any(not numeric(self.column(table,field)) for field in fields):self.fail('financial amount mappings require numeric columns')
        for table,fields in [(self.account,[c['account']['opened'],c['account']['closed']]),
                             (source['table'],[source['posted_at'],source['window_end'],source['period']]),
                             (c['ledger']['table'],[c['ledger']['posted']])]:
            if any(self.column(table,field)['type'] not in {'date','timestamp'} for field in fields):self.fail('availability mappings require public date or timestamp columns')
        if any(not self.column(table,field).get('nullable',True) for table,field in [
            (self.account,c['account']['credit_balance']),(self.collection,c['collection_output'])]):
            self.fail('additive account and collection outputs must be nullable')
        ledger=c['ledger'];adjustment=c['adjustment']
        for table in [ledger['table'],adjustment['table']]:
            if self.column(table,self.key(table))['type']!='string':self.fail('generated adjustment and ledger keys require string columns')
        if self.column(source['table'],source['posted_at'])['type']!='timestamp':self.fail('source posting time requires a timestamp output')
        if not any(f['columns']==[ledger['adjustment']] and f['references_table']==adjustment['table'] and f['references_columns']==[self.key(adjustment['table'])]
                   for f in self.tables[ledger['table']].get('foreign_keys',[])):
            self.fail('ledger.adjustment requires its exact public credit foreign key')
        if len({self.account,self.invoice,source['table'],adjustment['table'],ledger['table'],self.collection})!=6:
            self.fail('credit sources, adjustments, ledger and financial output tables must be distinct')

        if c['ledger']['table'] in self.binding.get('derived',{}):
            self.fail('credit ledger cannot also have a derived producer')
        if any(item.get('table')==c['ledger']['table'] for item in self.binding.get('behaviors',[])):
            self.fail('credit ledger cannot also have a behavior producer')

    def cash(self, data):
        p=self.concepts['payment'];a=self.concepts['payment_allocation'];i=self.concepts['invoice']
        pc,ac,ic=p['columns'],a['columns'],i['columns'];bills={r[self.key(i['table'])]:r for r in data[i['table']]}
        payments={r[self.key(p['table'])]:r for r in data[p['table']]};allocations=defaultdict(list)
        for row in data[a['table']]:allocations[row.get(ac['payment'])].append(row)
        output=[]
        for identity,row in payments.items():
            state=str(row.get(pc['status']) or '').lower()
            if any(word in state for word in ['fail','declin','return','bounc','reject','revers','cancel','pending','scheduled','processing','initiated','authoriz','authoris']):continue
            posted=timestamp(row.get(pc['paid_at']))
            if posted is None:self.fail('successful cash needs a public posting timestamp')
            total=cents(row.get(pc['amount']));used=0
            for allocation in allocations.get(identity,[]):
                bill=bills.get(allocation.get(ac['invoice']));amount=cents(allocation.get(ac['amount']))
                if bill is None or bill[ic['account']]!=row[pc['account']] or amount<0:self.fail('cash allocation crosses ownership or references a missing bill')
                available=timestamp(allocation.get(self.cfg['cash_allocation_time']))
                if available is None:self.fail('cash allocation needs its public availability timestamp')
                used+=amount
                output.append({'id':str(allocation[self.key(a['table'])]),'account':row[pc['account']],
                               'bill':allocation[ac['invoice']],'amount':amount,'time':max(posted,available)})
            if used>total:self.fail('cash allocations exceed the actual cash payment')
        return output

    def process(self, source_data):
        data={name:deepcopy(source_data.get(name,[])) for name in self.required}
        self._path_indexes={}
        c,s,a,l=self.cfg,self.cfg['source'],self.cfg['adjustment'],self.cfg['line']
        ac,ic=c['account'],self.concepts['invoice']['columns']
        accounts={r[self.key(self.account)]:r for r in data[self.account]}
        bills={r[self.key(self.invoice)]:r for r in data[self.invoice]}
        source=data[s['table']]
        identities=[r[self.key(s['table'])] for r in source]
        if len(identities)!=len(set(identities)):self.fail('source credit identities must be unique')
        info={};availability=defaultdict(list);recurring=defaultdict(list);basis_cache={}
        for line in data[l['table']]:
            if line.get(l['kind'])==l['recurring_value'] and cents(line.get(l['amount']))>0:
                recurring[(line.get(l['account']),line.get(l['product']))].append(line)
        for row in source:
            identity=row[self.key(s['table'])];owner=self.resolve(s['table'],row,s['account_path'],data)
            product=self.resolve(s['table'],row,s['product_path'],data)
            month=timestamp(row.get(s['period']));end=timestamp(row.get(s['window_end']))
            observed=[timestamp(self.resolve(s['table'],row,path,data)) for path in s['evidence']]
            observed=[value for value in observed if value is not None]
            if month is None or end is None or not observed:self.fail('credit source lacks public period and observation availability')
            month=month.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
            stop=(month.replace(day=28)+timedelta(days=4)).replace(day=1)
            group=(owner,product,month)
            if group not in basis_cache:
                basis=[]
                for line in recurring[(owner,product)]:
                    bill=bills.get(line.get(l['bill']));start=timestamp(line.get(l['start']));finish=timestamp(line.get(l['end']))
                    charged=timestamp(line.get(l['charged']))
                    if bill is None or bill.get(ic['account'])!=owner or start is None or finish is None or charged is None:continue
                    issued=timestamp(bill.get(ic['issued']))
                    if issued is not None and start<stop and finish>=month and issued<=self.world.end_ts and charged<=self.world.end_ts:
                        basis.append((issued,str(bill[self.key(self.invoice)]),bill,charged))
                basis_cache[group]=basis
            basis=basis_cache[group]
            available=max([end,*observed,*([stop] if s['finalize_month'] else []),*[max(item[0],item[3]) for item in basis]])
            availability[(owner,product,month)].append(available)
            info[identity]={'owner':owner,'product':product,'month':month,'basis':basis,'available':available}
        credit_events=[];generated={}
        for row in sorted(source,key=lambda r:str(r[self.key(s['table'])])):
            identity=row[self.key(s['table'])];facts=info[identity]
            row[s['adjustment']]=None;row[s['posted_at']]=None;row[s['posting_status']]='unposted'
            amount=cents(row.get(s['amount']))
            if row.get(s['status'])!=s['priced_value'] or amount<=0 or not facts['basis']:continue
            owner=accounts.get(facts['owner'])
            if owner is None:self.fail('credit source account is unavailable')
            available=max(availability[(facts['owner'],facts['product'],facts['month'])])
            posted=available+timedelta(hours=c['posting_lag_hours'])
            if (posted>self.world.end_ts or posted<timestamp(owner[ac['opened']]) or
                owner.get(ac['closed']) is not None and posted>timestamp(owner[ac['closed']]) or
                self.rng.uniform('credit-posting',identity)>=c['posting_probability']):continue
            bill=sorted(facts['basis'],key=lambda item:(item[0],item[1]))[0][2]
            adjustment_id=event_id('posted-credit',s['table'],identity)
            fields={col['name']:None for col in self.tables[a['table']]['columns']}
            fields.update(a['preset']);fields.update({self.key(a['table']):adjustment_id,a['account']:facts['owner'],
                a['bill']:bill[self.key(self.invoice)],a['kind']:a['credit_value'],a['amount']:Decimal(amount)/100,a['created']:posted})
            generated[adjustment_id]=fields
            row[s['adjustment']]=adjustment_id;row[s['posted_at']]=posted;row[s['posting_status']]='posted'
            credit_events.append({'id':adjustment_id,'account':facts['owner'],'time':posted,'available':available,
                                  'amount':amount,'bill':bill[self.key(self.invoice)]})
        existing={r[self.key(a['table'])]:r for r in data[a['table']]}
        for identity,fields in generated.items():
            if identity in existing and any(existing[identity].get(k)!=v for k,v in fields.items()):self.fail('posted adjustment identity collides with another source')
        data[a['table']]=[r for r in data[a['table']] if r[self.key(a['table'])] not in generated]+list(generated.values())
        public_accounts=[{'id':key,'opened':timestamp(row[ac['opened']]),'closed':timestamp(row.get(ac['closed']))} for key,row in accounts.items()]
        public_bills=[{'id':key,'account':row[ic['account']],'issued':timestamp(row[ic['issued']]),'amount':cents(row[ic['total']])} for key,row in bills.items()]
        cash=self.cash(data);result=plan(public_accounts,public_bills,cash,credit_events,self.world.end_ts)
        ledger=c['ledger'];data[ledger['table']]=[{self.key(ledger['table']):entry['id'],ledger['account']:entry['account'],
            ledger['adjustment']:entry['credit'],ledger['bill']:entry['bill'],ledger['kind']:entry['kind'],
            ledger['amount']:Decimal(entry['amount'])/100,ledger['posted']:entry['time']} for entry in result['entries']]
        history=settlement_ledger(result,cash);opening=opening_balances(public_bills,history)
        status_col=self.column(self.invoice,ic['status']);values=status_col.get('allowed_values',[])
        for key,row in bills.items():
            row[ic['previous_balance']]=opening[key]/100
            row[c['invoice_outputs']['applied_credit']]=result['applied_credit'][key]/100
            row[c['invoice_outputs']['cash_received']]=result['cash'].get(key,0)/100
            row[c['invoice_outputs']['outstanding']]=result['outstanding'][key]/100
            words=(('settled','closed') if result['applied_credit'][key] else ('settled','paid','closed')) if result['outstanding'][key]==0 else ('partially_paid','partial','sent','open') if result['applied_credit'][key]+result['cash'].get(key,0)>0 else ('sent','open','issued','unpaid')
            choice=next((v for word in words for v in values if str(v).lower()==word),None)
            if choice is not None and result['applied_credit'][key]>0:row[ic['status']]=choice
        for key,row in accounts.items():row[ac['credit_balance']]=result['account_credit'][key]/100
        self.collections(data,history,public_bills)
        return {'data':data,'changed':{s['table'],a['table'],ledger['table'],self.invoice,self.account,self.collection},
                'posted_credits':len(credit_events),'ledger_entries':len(result['entries'])}

    def collections(self, data, history, bills):
        from .packs import Packs
        packs=Packs(self.binding,self.spec);packs._world=self.world
        # Hydrate only internal lifetime information needed by the existing planner.
        ac=self.cfg['account'];account_key=self.key(self.account)
        for row in data[self.account]:
            row['__start']=timestamp(row[ac['opened']]);row['__end']=timestamp(row.get(ac['closed']))
        packs._payment_ledger=lambda _: {key:[(when,amount) for when,amount,_ in entries] for key,entries in history.items()}
        planned=packs.collection_timeline.plan(data,self.world)
        output=[];timeline=self.binding['parameters']['collection_timeline'];columns=timeline['columns']
        amounts={bill['id']:bill['amount'] for bill in bills}
        for episode in planned:
            row=packs.collection_timeline._public(episode);method=None
            if episode['closed'] is not None:
                cash_paid=sum(min(amounts[key],sum(amount for when,amount,kind in history.get(key,[]) if when<=episode['closed'] and kind=='cash')) for key in episode['invoice_ids'])
                gross=sum(amounts[key] for key in episode['invoice_ids'])
                method='cash' if cash_paid>=gross else 'mixed' if cash_paid>0 else 'credit'
                if method!='cash':row[columns['outcome']]=None
            row[self.cfg['collection_output']]=method
            output.append(row)
        data[self.collection]=output
        packs.collection_timeline.update_account_states(data,self.world)
