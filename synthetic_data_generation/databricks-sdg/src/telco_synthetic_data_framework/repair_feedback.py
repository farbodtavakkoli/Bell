"""Optional post-resolution CSAT from finalized native care events."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import hashlib
from math import floor, isfinite


def config(binding):
    return (binding or {}).get('repair_feedback')


def managed(binding):
    cfg=config(binding)
    return {(cfg['response']['table'],cfg['response']['ticket'])} if cfg else set()


def validate(spec,binding):
    cfg=config(binding)
    if cfg is None:return []
    if not isinstance(cfg,dict):return ['repair_feedback must be an object']
    errors=[];tables={table['name']:table for table in spec['tables']}
    sections={
      'response':{'ticket':'string','customer':'string','contact':'string','kind':'string','score':'int','time':'timestamp'},
      'ticket':{'customer':'string','service':'string','created':'timestamp','completed':'timestamp','status':'string','resolution':'string'},
      'work':{'ticket':'string','service':'string','kind':'string','status':'string','completed':'timestamp'},
      'attendance':{'work':'string','arrived':'timestamp'},
      'customer':{},
    }
    for section,fields in sections.items():
        item=cfg.get(section,{})
        if not isinstance(item,dict) or item.get('table') not in tables:
            errors.append(f'repair_feedback {section} must name a table');continue
        table=tables[item['table']];columns={column['name']:column for column in table['columns']}
        if len(table.get('primary_key',[]))!=1 or next((c['type'] for c in table['columns']if c['name']==table['primary_key'][0]),None)!='string':
            errors.append(f'repair_feedback {section} needs one string primary key')
        for field,kind in fields.items():
            if not isinstance(item.get(field),str) or columns.get(item.get(field),{}).get('type')!=kind:
                errors.append(f'repair_feedback {section}.{field} must map a {kind} column')
    if errors:return errors
    r,t,w,a,c=(cfg[key]for key in ('response','ticket','work','attendance','customer'))
    def fk(section,column,target):
        table=tables[section['table']]
        return any(f['columns']==[section[column]] and f['references_table']==target['table']
                   and f['references_columns']==tables[target['table']]['primary_key']for f in table.get('foreign_keys',[]))
    for section,column,target in [(r,'ticket',t),(r,'customer',c),(t,'customer',c),(w,'ticket',t),(a,'work',w)]:
        if not fk(section,column,target):errors.append(f'repair_feedback invalid mapped foreign key {section["table"]}.{column}')
    columns={column['name']:column for column in tables[r['table']]['columns']}
    if not columns[r['ticket']].get('nullable',True) or not columns[r['contact']].get('nullable',True):
        errors.append('repair_feedback ticket and contact references must be nullable')
    outputs={r[name]for name in sections['response']}
    if outputs|set(tables[r['table']]['primary_key'])!={column['name']for column in tables[r['table']]['columns']}:
        errors.append('repair_feedback response schema must contain only its mapped outputs and key')
    for item,key in [(t,'done'),(t,'dispatch_values'),(w,'done'),(w,'repair_values')]:
        if not isinstance(item.get(key),list)or not item[key]or any(not isinstance(v,str)for v in item[key]):
            errors.append(f'repair_feedback {key} must contain nonempty string values')
    weights=cfg.get('score_weights')
    if not isinstance(weights,list)or len(weights)!=5 or any(type(v)not in {int,float}or not isfinite(v)or v<=0 for v in weights):
        errors.append('repair_feedback score_weights requires five finite positive weights')
    delay=cfg.get('delay_hours')
    if not isinstance(delay,list)or len(delay)!=2 or any(type(v)not in {int,float}or not isfinite(v)for v in delay)or not 0<delay[0]<=delay[1]:
        errors.append('repair_feedback delay_hours requires positive ordered bounds')
    for key in ('response_share','wait_penalty_per_day','repeat_penalty'):
        value=cfg.get(key)
        if type(value)not in {int,float}or not isfinite(value)or value<0 or key=='response_share'and value>1:
            errors.append(f'repair_feedback invalid {key}')
    if any((item['table'],item[column])in {(rule['table'],rule['column'])for rule in (binding or {}).get('reference_eligibility',[])}
           for item,column in [(r,'ticket')]):errors.append('repair_feedback reference already has an eligibility policy')
    return errors


def compile_contracts(spec,binding,table_ref,quote='`'):
    cfg=config(binding)
    if not cfg:return []
    errors=validate(spec,binding)
    if errors:raise ValueError('; '.join(errors))
    tables={table['name']:table for table in spec['tables']};r,t,w,a=(cfg[key]for key in ('response','ticket','work','attendance'))
    q=lambda value:quote+value.replace(quote,quote*2)+quote
    lit=lambda value:"'"+value.replace("'","''")+"'"
    key=tables[t['table']]['primary_key'][0]
    col=lambda alias,item,name:alias+'.'+q(item[name])
    linked=col('c',r,'ticket')+' IS NOT NULL'
    predicates=[col('p',t,'created')+' IS NULL',col('p',t,'completed')+' IS NULL',
      col('p',t,'completed')+' < '+col('p',t,'created'),col('p',t,'resolution')+' IS NULL',
      col('c',r,'time')+' IS NULL',col('c',r,'time')+' <= '+col('p',t,'completed'),
      col('c',r,'customer')+' <> '+col('p',t,'customer'),col('p',t,'customer')+' IS NULL',
      col('c',r,'customer')+' IS NULL',col('p',t,'status')+' IS NULL',
      col('c',r,'contact')+' IS NOT NULL',col('c',r,'kind')+" <> 'csat'",
      col('c',r,'kind')+' IS NULL',col('c',r,'score')+' IS NULL',col('c',r,'score')+' NOT BETWEEN 1 AND 5',
      col('p',t,'status')+' NOT IN ('+', '.join(map(lit,t['done']))+')']
    base=f'SELECT count(*) AS violations FROM {table_ref(r["table"])} c JOIN {table_ref(t["table"])} p ON p.{q(key)} = {col("c",r,"ticket")} WHERE {linked} AND '
    contracts=[{'check_id':'repair_feedback:post_completion:'+r['table'],'table':r['table'],
      'sql':base+'('+' OR '.join(predicates)+')','description':'Ticket-linked CSAT follows known resolution, matches customer ownership and excludes contact linkage.'}]
    wk=tables[w['table']]['primary_key'][0]
    jobs=f'FROM {table_ref(w["table"])} w WHERE {col("w",w,"ticket")} = p.{q(key)} AND {col("w",w,"kind")} IN ('+', '.join(map(lit,w['repair_values']))+')'
    complete=' AND '+col('w',w,'service')+' = '+col('p',t,'service')+' AND '+col('w',w,'completed')+' <= '+col('p',t,'completed')+' AND '+col('w',w,'status')+' IN ('+', '.join(map(lit,w['done']))+') AND '+col('w',w,'completed')+' IS NOT NULL AND '+col('w',w,'completed')+' < '+col('c',r,'time')
    dispatch=col('p',t,'resolution')+' IN ('+', '.join(map(lit,t['dispatch_values']))+')'
    # One correlated scope is supported by both local Spark and Spark Connect.
    # The joined existential is equivalent to a matching work item with attendance.
    attended_jobs = (f'FROM {table_ref(w["table"])} w JOIN {table_ref(a["table"])} a '
                     f'ON {col("a",a,"work")} = w.{q(wk)} WHERE '
                     + jobs.split(' WHERE ', 1)[1] + complete
                     + ' AND ' + col('a',a,'arrived') + ' IS NOT NULL'
                     + ' AND ' + col('a',a,'arrived') + ' <= ' + col('w',w,'completed')
                     + ' AND ' + col('a',a,'arrived') + ' < ' + col('c',r,'time'))
    contracts.append({'check_id':'repair_feedback:repair_evidence:'+r['table'],'table':r['table'],
      'sql':base+dispatch+' AND NOT EXISTS (SELECT 1 '+attended_jobs+')',
      'description':'Dispatched repair feedback requires a completed native repair and observed attendance before response.'})
    return contracts


def _index(data,table,key):
    rows=data.get(table,[]);result={row.get(key):row for row in rows}
    if None in result or len(result)!=len(rows):raise ValueError('repair_feedback requires unique nonnull native identities: '+table)
    return result


def _plan(spec,binding,data,world,rng):
    cfg=config(binding)
    if not cfg:return [],Counter()
    tables={table['name']:table for table in spec['tables']};r,t,w,a,c=(cfg[name]for name in ('response','ticket','work','attendance','customer'))
    key=lambda item:tables[item['table']]['primary_key'][0]
    tickets=_index(data,t['table'],key(t));customers=_index(data,c['table'],key(c))
    jobs=_index(data,w['table'],key(w));attendances=_index(data,a['table'],key(a))
    work_by_ticket=defaultdict(list);arrivals=defaultdict(list)
    for job in jobs.values():
        if job.get(w['kind'])in w['repair_values']:work_by_ticket[job.get(w['ticket'])].append(job)
    for event in attendances.values():
        if event.get(a['arrived'])is not None:arrivals[event.get(a['work'])].append(event)
    rows=[];counts=Counter()
    for identity,ticket in sorted(tickets.items(),key=lambda pair:str(pair[0])):
        counts['tickets']+=1
        created,completed=ticket.get(t['created']),ticket.get(t['completed'])
        if (ticket.get(t['status'])not in t['done']or ticket.get(t['resolution'])is None or not isinstance(created,datetime)
                or not isinstance(completed,datetime)or completed<created):counts['unresolved_or_unknown']+=1;continue
        customer=customers.get(ticket.get(t['customer']))
        if customer is None:counts['unknown_owner']+=1;continue
        evidence=[('ticket_created',created,created),('ticket_completed',completed,completed),
                  ('resolution',ticket.get(t['resolution']),completed),
                  ('owner',ticket.get(t['customer']),created),
                  ('service',ticket.get(t['service']),completed)]
        repair_jobs=work_by_ticket.get(identity,[]);attendance_count=0;valid=True
        dispatched=ticket.get(t['resolution'])in t['dispatch_values']
        if dispatched and not repair_jobs:counts['missing_repair']+=1;continue
        for job in sorted(repair_jobs,key=lambda row:str(row[key(w)])):
            finish=job.get(w['completed']);events=arrivals.get(job[key(w)],[])
            if (job.get(w['status'])not in w['done']or not isinstance(finish,datetime)or finish>completed
                    or job.get(w['service'])is None or job.get(w['service'])!=ticket.get(t['service'])
                    or not events or any(not isinstance(event.get(a['arrived']),datetime)or event[a['arrived']]>finish for event in events)):
                valid=False;break
            evidence.append(('work:'+str(job[key(w)]),(finish,job.get(w['status']),job.get(w['service'])),finish))
            for event in sorted(events,key=lambda row:str(row[key(a)])):
                evidence.append(('attendance:'+str(event[key(a)]),event[a['arrived']],event[a['arrived']]))
                attendance_count+=1
        if not valid:counts['unavailable_repair_evidence']+=1;continue
        if rng.uniform('repair-feedback',identity,'respond')>=cfg['response_share']:counts['not_responding']+=1;continue
        low,high=cfg['delay_hours'];responded=completed+timedelta(hours=low+(high-low)*rng.uniform('repair-feedback',identity,'delay'))
        if responded>world.end_ts:counts['after_snapshot']+=1;continue
        if (customer['__start']>responded or customer.get('__end')is not None and responded>customer['__end']):counts['owner_not_active']+=1;continue
        if any(available>=responded for _,_,available in evidence):counts['future_evidence']+=1;continue
        draw=rng.uniform('repair-feedback',identity,'score')*sum(cfg['score_weights']);score=5
        for value,weight in enumerate(cfg['score_weights'],1):
            draw-=weight
            if draw<0:score=value;break
        wait_days=(completed-created).total_seconds()/86400
        expected=max(1.,score-min(1.5,wait_days*cfg['wait_penalty_per_day'])-min(1.,max(0,attendance_count-1)*cfg['repeat_penalty']))
        score=min(5,floor(expected)+(rng.uniform('repair-feedback',identity,'round')<expected-floor(expected)))
        public={column['name']:None for column in tables[r['table']]['columns']}
        public.update({key(r):'RF-'+hashlib.sha256((r['table']+'\0'+str(identity)).encode()).hexdigest()[:24],
                       r['ticket']:identity,r['customer']:ticket[t['customer']],r['contact']:None,
                       r['kind']:'csat',r['score']:score,r['time']:responded})
        public.update(__start=responded,__end=None,__meta={'repair_feedback':{'ticket':identity,'evidence':evidence}})
        rows.append(public);counts['responses']+=1
    return rows,counts


def append_feedback(spec,binding,data,world,rng,diagnostics=None):
    cfg=config(binding)
    if not cfg:return
    rows,counts=_plan(spec,binding,data,world,rng)
    r=cfg['response'];existing=data[r['table']]
    if any(row.get(r['ticket'])is not None for row in existing):raise ValueError('repair_feedback ordinary rows must leave ticket reference null')
    key=next(table['primary_key'][0]for table in spec['tables']if table['name']==r['table'])
    if {row[key]for row in existing}&{row[key]for row in rows}:raise ValueError('repair_feedback response identity collision')
    existing.extend(rows)
    if diagnostics is not None:diagnostics['repair_feedback']=dict(counts)


def validate_readback(spec,binding,data,world,rng):
    cfg=config(binding)
    if not cfg:return
    r=cfg['response'];actual=[row for row in data[r['table']]if row.get('__meta',{}).get('repair_feedback')is not None]
    expected,_=_plan(spec,binding,data,world,rng)
    if actual!=expected:raise ValueError('repair_feedback native evidence or response changed after generation')
    actual_ids={id(row)for row in actual}
    if any(row.get(r['ticket'])is not None for row in data[r['table']]if id(row)not in actual_ids):
        raise ValueError('repair_feedback unexpected ticket-linked response')
