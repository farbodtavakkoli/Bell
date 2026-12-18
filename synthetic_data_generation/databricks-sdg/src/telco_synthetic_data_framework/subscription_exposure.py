"""Optional active-time scaling for native subscription cancellation plans."""
from datetime import datetime, time, timedelta


def admitted_cancellation(packs, skeleton, start, parent_end, world, rng):
    """Keep inherited closures, and scale independent risk by admitted exposure.

    The ordinary builder supplies its unchanged rate and keyed draw. Using that
    same draw thins the full-window selection for shorter actual exposure. No
    tenure, channel, target rate or telecom table name enters this calculation.
    """
    metadata=skeleton.get('__meta',{})
    plan=metadata.get('cancellation_exposure')
    if plan is None:return skeleton.get('__end')
    original=skeleton.get('__end')
    # A different producer may own this end after pack planning. Its explicit
    # lifecycle is authoritative and is not a cancellation draw to resample.
    if original!=plan['legacy_end']:return original
    low=max(start,world.start_ts)
    window_end=datetime.combine(world.end+timedelta(days=1),time())
    high=min(window_end,parent_end or datetime.max)
    days=max(0,(high-low).total_seconds()/86400)
    probability=min(1.0,max(0.0,plan['rate_90_days']*days/90))
    selected=days>0 and rng.uniform('sub-ends',*plan['key'])<probability
    if selected:
        # Keep full-window outcomes exactly. A routed or later activation uses
        # an event inside its actual admitted risk interval.
        if low==world.start_ts and high==window_end:
            ended=original
        else:
            point=rng.uniform('subscription-admitted-end',*plan['key'])
            ended=min(world.end_ts,low+(high-low)*point)
            if ended<low:ended=None
    else:ended=None
    metadata['cancellation_exposure_days']=days
    metadata['cancellation_probability']=probability
    if ended!=original:
        status=packs.col('subscription','status')
        if status:
            want=(('terminat','cancel','ceas','disconnect','closed','inactive') if ended is not None
                  else ('suspend','barred','blocked') if metadata.get('suspended')
                  else ('active','live','in_service','in_use','connected'))
            value=packs._pick(packs._allowed('subscription','status'),want)
            if value is not None:skeleton.setdefault('__preset',{})[status]=value
            else:skeleton.get('__preset',{}).pop(status,None)
    return ended
