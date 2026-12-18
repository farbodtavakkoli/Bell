"""Chronological request planning for exclusive, mapped version choices."""
from collections import defaultdict
from datetime import datetime,timedelta
import json

from .behaviors import live,ts
from .behavior_coverage import matches_paths


def stable_identity(value):
    """Order valid public keys without relying on source row order."""
    return type(value).__name__,json.dumps(value,sort_keys=True,default=str)


def build_exclusive_versions(builder,c,data,w,rng):
    """Plan original keyed requests, reserve metadata, then allocate by interval start."""
    requests=[]
    reservations=defaultdict(list)
    required=c.get('require_coverage',False)
    choice_key=builder.key(c['choices'])
    parent_key=builder.key(c['parent'])
    choices=sorted(data[c['choices']],key=lambda row:stable_identity(row[choice_key]))
    preferences=c.get('choice_preferences',[])
    grouped=[]
    for preference in preferences:
        index=defaultdict(list)
        for choice in choices:
            value=builder.path_value(data,c['choices'],choice,preference['choice'])
            if value is not None:index[value].append(choice)
        grouped.append(index)

    # Retain each original parent index and every existing change/random key.
    for i,parent in enumerate(builder.parents(c,data)):
        low=parent['__start'] if c.get('metadata') or c.get('include_history') else max(
            parent['__start'],w.start_ts-timedelta(days=w.lookback_days(c['table'])))
        high=min(parent['__end'] or w.end_ts,w.end_ts)
        if high<low or high==low and parent['__end'] is not None and parent['__end']<=low:
            continue
        current=parent.get(c.get('current_column',''))
        preferred=[index.get(builder.path_value(data,c['parent'],parent,preference['parent']),[])
                   for preference,index in zip(preferences,grouped)]
        filters=[c.get('choice_where',{})]+[rule['choice_where'] for rule in c.get('choice_rules',[])
            if all(builder.path_value(data,c['parent'],parent,path) in values
                   for path,values in rule['where'].items())]
        history=parent.get('__meta',{}).get(c.get('metadata',''),None)
        if history:
            points=[(max(ts(at),low),value) for at,value in history if ts(at)<high]
            before=[(at,val) for at,val in history if ts(at)<=low]
            points=[(low,before[-1][1] if before else current)]+[(at,val) for at,val in points if at>low]
        else:
            step=float(c.get('interval_hours',0))
            changes=(int((high-low).total_seconds()/(step*3600)) if step else
                     int(high>low and rng.uniform(c['table'],i,'change')<c.get('change_share',0)))
            points=[(low+(high-low)*(j/(changes+1)),None) for j in range(changes+1)]
        for j,(at,value) in enumerate(points):
            end=points[j+1][0] if j+1<len(points) else (
                parent['__end'] if parent['__end'] and parent['__end']<=w.end_ts else None)
            requests.append({'parent':parent,'i':i,'j':j,'at':at,'end':end,'value':value,
                'explicit':value is not None,'points':points,'current':current,
                'preferred':preferred,'filters':filters,'allocated':False})

    def order(request):
        return request['at'],stable_identity(request['parent'][parent_key]),request['j']

    def available(value,at,end):
        return not any(at<reserved_end and reserved_start<(end or datetime.max)
                       for reserved_start,reserved_end in reservations[value])

    def compatible(choice,request):
        at,end,parent=request['at'],request['end'],request['parent']
        return (live(choice,at) and (end is None or choice['__end'] is None or choice['__end']>=end)
            and (not required or end is not None or choice['__end'] is None or choice['__end']>w.end_ts)
            and matches_paths(builder,data,c['choices'],choice,c['parent'],parent,c.get('choice_matches',{}))
            and all(builder.path_value(data,c['choices'],choice,key) in values
                    for rule in request['filters'] for key,values in rule.items()))

    def shortage(request,detail):
        terminal=request['end'] if request['end'] is not None else f'open through snapshot {w.end_ts}'
        raise ValueError(f"behavior {c['table']}: required coverage unavailable for parent "
            f"{request['parent'][parent_key]!r} interval [{request['at']}, {terminal}): {detail}")

    # Explicit metadata is authoritative, including reservations later in time.
    # Resolve its conflicts before automatic choices can consume any inventory.
    for request in sorted((r for r in requests if r['explicit']),key=order):
        value,at,end=request['value'],request['at'],request['end']
        if not available(value,at,end):
            raise ValueError(f"behavior {c['table']}: exclusive choice {value!r} has overlapping explicit assignments")
        if required and not any(r[choice_key]==value and compatible(r,request) for r in choices):
            shortage(request,f'preassigned choice {value!r} does not cover the compatible interval')
        reservations[value].append((at,end or datetime.max))
        request['allocated']=True

    for request in sorted((r for r in requests if not r['explicit']),key=order):
        parent,j,at,end=request['parent'],request['j'],request['at'],request['end']
        pools=[choices]
        if request['preferred'] and rng.uniform(c['table'],parent[parent_key],j,'unrestricted')>=c.get('unrestricted_share',0):
            pools=[*request['preferred'],*pools]
        pool=[]
        for candidates in pools:
            pool=[r for r in candidates if compatible(r,request) and available(r[choice_key],at,end)]
            if pool:break
        if not pool:
            if required:
                shortage(request,'no choices supplied in '+c['choices'] if not choices else
                         'no compatible free choice covers this interval')
            continue
        points=request['points']
        previous=points[j-1][1] if j else None
        different=[r for r in pool if r[choice_key]!=previous]
        picked=rng.choice(different or pool,c['table'],parent[parent_key],j)
        current=request['current']
        eligible_current=any(r[choice_key]==current for r in pool)
        value=current if j==len(points)-1 and eligible_current else picked[choice_key]
        points[j]=(at,value)
        reservations[value].append((at,end or datetime.max))
        request.update(value=value,allocated=True)

    # Preserve original output identities/order after scheduling the requests.
    return [builder.skeleton(c,r['parent'],r['at'],
        {'value':r['value'],'start':r['at'],'end':r['end'],'sequence':r['j']+1},
        f"{r['i']}.{r['j']}",r['end']) for r in requests if r['allocated']]
