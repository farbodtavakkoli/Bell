"""Deterministic noncash credit events, allocations and releases in integer cents."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import hashlib
import json


def cents(value):
    amount = Decimal(str(value or 0))
    if not amount.is_finite() or amount * 100 != (amount * 100).to_integral_value():
        raise ValueError('account_credit: amounts must be finite exact cents')
    return int(amount * 100)


def event_id(*parts):
    return 'CR-' + hashlib.sha256(json.dumps(parts, separators=(',', ':'), default=str).encode()).hexdigest()[:28]


def _plan_account(accounts, bills, cash, credits, snapshot):
    """Return an append-only credit ledger from owned, dated financial facts.

    Input amounts are integer cents. Cash is already allocated to exact bills.
    Credits can reverse an earlier credit by setting reversal_of to its ID.
    """
    def fail(message):
        raise ValueError('account_credit: ' + message)
    account_map = {row['id']: row for row in accounts}
    bill_map = {row['id']: row for row in bills}
    if len(account_map) != len(accounts) or len(bill_map) != len(bills):
        fail('account and bill identities must be unique')
    credit_map = {row['id']: row for row in credits}
    if len(credit_map) != len(credits):
        fail('credit event identities must be unique')
    by_time = defaultdict(list)
    for bill in bills:
        if bill['account'] not in account_map or type(bill['amount']) is not int or bill['amount'] < 0:
            fail('bills require an owned nonnegative integer amount')
        if bill['issued'] <= snapshot:
            by_time[bill['issued']].append(('bill', bill))
    for receipt in cash:
        bill = bill_map.get(receipt['bill'])
        if (bill is None or receipt['account'] != bill['account'] or receipt['time'] < bill['issued'] or
                type(receipt['amount']) is not int or receipt['amount'] < 0):
            fail('cash must reference its own issued bill with a nonnegative integer amount')
        if receipt['time'] <= snapshot:
            by_time[receipt['time']].append(('cash', receipt))
    for credit in credits:
        account = account_map.get(credit['account'])
        when = credit['time']
        if (account is None or not isinstance(when, datetime) or when < credit['available'] or
                when < account['opened'] or account.get('closed') is not None and when > account['closed'] or
                type(credit['amount']) is not int or credit['amount'] <= 0):
            fail('credits require positive integer cents and available evidence within account lifetime')
        if credit.get('bill') is not None and (credit['bill'] not in bill_map or bill_map[credit['bill']]['account'] != credit['account'] or
                                              bill_map[credit['bill']]['issued'] > when):
            fail('credit source bill must already exist on the same account')
        reversal = credit.get('reversal_of')
        if reversal is not None:
            original = credit_map.get(reversal)
            if (original is None or original.get('reversal_of') is not None or original['account'] != credit['account'] or original['time'] > when):
                fail('reversal must identify an earlier original credit on the same account')
        if when <= snapshot:
            by_time[when].append(('reversal' if reversal else 'credit', credit))
    known, received, applied, wallet, reversed_cents, ledger = set(), defaultdict(int), defaultdict(lambda: defaultdict(int)), {}, defaultdict(int), []

    def emit(kind, source, bill, amount, when):
        ledger.append({'id':event_id(kind,source,bill,when.isoformat(),len(ledger)),
            'account':credit_map[source]['account'], 'credit':source, 'bill':bill,
            'kind':kind,'amount':amount,'time':when})

    def release(source, bill, amount, when):
        if amount <= 0:
            return
        applied[source][bill] -= amount
        wallet[source] += amount
        emit('release',source,bill,amount,when)

    for when in sorted(by_time):
        events = by_time[when]
        for kind, row in sorted(events, key=lambda event:(event[0],str(event[1].get('id',event[1].get('bill'))))):
            if kind == 'bill':known.add(row['id'])
            elif kind == 'cash':received[row['bill']] += row['amount']
        # Later cash can displace a previously allocated noncash credit.
        for bill in sorted(known, key=str):
            capacity = max(0,bill_map[bill]['amount']-received[bill])
            allocated = sum(by_bill[bill] for by_bill in applied.values())
            excess = max(0,allocated-capacity)
            for source in sorted(wallet, key=lambda key:(credit_map[key]['time'],str(key)), reverse=True):
                returned = min(excess,applied[source][bill])
                release(source,bill,returned,when)
                excess -= returned
                if not excess:break
        for kind, row in sorted(events,key=lambda event:(event[0],str(event[1].get('id',event[1].get('bill'))))):
            if kind == 'credit':
                wallet[row['id']] = row['amount']
                emit('credit',row['id'],None,row['amount'],when)
        for kind, row in sorted(events,key=lambda event:str(event[1].get('id',event[1].get('bill')))):
            if kind != 'reversal':continue
            source = row['reversal_of']
            reversed_cents[source] += row['amount']
            if reversed_cents[source] > credit_map[source]['amount']:
                fail('reversals exceed the original credit')
            needed = max(0,row['amount']-wallet[source])
            for bill in sorted(applied[source],key=lambda key:(bill_map[key]['issued'],str(key)),reverse=True):
                returned = min(needed,applied[source][bill])
                release(source,bill,returned,when)
                needed -= returned
                if not needed:break
            if needed:fail('reversal does not reconcile with its credit wallet')
            wallet[source] -= row['amount']
            emit('reversal',source,None,-row['amount'],when)
        # Apply available account credit to exact issued bills, source bill first.
        for source in sorted(wallet,key=lambda key:(credit_map[key]['time'],str(key))):
            credit = credit_map[source]
            candidates = [key for key in known if bill_map[key]['account']==credit['account']]
            candidates.sort(key=lambda key:(key!=credit.get('bill'),bill_map[key]['issued'],str(key)))
            for bill in candidates:
                already = sum(by_bill[bill] for by_bill in applied.values())
                outstanding = max(0,bill_map[bill]['amount']-received[bill]-already)
                amount = min(wallet[source],outstanding)
                if amount:
                    wallet[source] -= amount;applied[source][bill] += amount
                    emit('allocation',source,bill,-amount,when)
    balances = {key:sum(value for source,value in wallet.items() if credit_map[source]['account']==key) for key in account_map}
    allocated = {key:sum(by_bill[key] for by_bill in applied.values()) for key in bill_map}
    if any(value < 0 for value in balances.values()) or any(value < 0 for value in allocated.values()):
        fail('negative final credit wallet or allocation')
    return {'entries':ledger,'account_credit':balances,'applied_credit':allocated,
            'cash':dict(received),'outstanding':{key:max(0,bill['amount']-received[key]-allocated[key]) for key,bill in bill_map.items()}}


def plan(accounts, bills, cash, credits, snapshot):
    """Plan independent owned wallets without scanning other accounts' history."""
    account_map={row['id']:row for row in accounts}
    bill_map={row['id']:row for row in bills}
    credit_map={row['id']:row for row in credits}
    if len(account_map)!=len(accounts) or len(bill_map)!=len(bills):
        raise ValueError('account_credit: account and bill identities must be unique')
    if len(credit_map)!=len(credits):
        raise ValueError('account_credit: credit event identities must be unique')
    owned_bills=defaultdict(list);owned_cash=defaultdict(list);owned_credits=defaultdict(list)
    for bill in bills:
        if bill['account'] not in account_map:
            raise ValueError('account_credit: bills require an owned nonnegative integer amount')
        owned_bills[bill['account']].append(bill)
    for receipt in cash:
        bill=bill_map.get(receipt['bill'])
        if bill is None or receipt['account']!=bill['account']:
            raise ValueError('account_credit: cash must reference its own issued bill with a nonnegative integer amount')
        owned_cash[receipt['account']].append(receipt)
    for credit in credits:
        if credit['account'] not in account_map:
            raise ValueError('account_credit: credits require positive integer cents and available evidence within account lifetime')
        owned_credits[credit['account']].append(credit)
    output={'entries':[], 'account_credit':{}, 'applied_credit':{}, 'cash':{}, 'outstanding':{}}
    for identity in sorted(account_map,key=str):
        result=_plan_account([account_map[identity]],owned_bills[identity],owned_cash[identity],owned_credits[identity],snapshot)
        output['entries'].extend(result['entries'])
        for name in ['account_credit','applied_credit','cash','outstanding']:output[name].update(result[name])
    # Stable sort preserves each account's funding/allocation order at one time.
    output['entries'].sort(key=lambda entry:entry['time'])
    return output


def settlement_ledger(result, cash):
    """Cash and noncash settlement history for debt calculations, with signed releases."""
    history = defaultdict(list)
    for receipt in cash:history[receipt['bill']].append((receipt['time'],receipt['amount'],'cash'))
    for entry in result['entries']:
        if entry['kind'] in {'allocation','release'}:
            history[entry['bill']].append((entry['time'],-entry['amount'],'credit'))
    return history


def opening_balances(bills, history):
    """Only settlements known when each subsequent statement is issued reduce debt."""
    by_account = defaultdict(list)
    for bill in bills:by_account[bill['account']].append(bill)
    output = {}
    for rows in by_account.values():
        for bill in rows:
            output[bill['id']] = sum(max(0,prior['amount']-sum(amount for when,amount,_ in history.get(prior['id'],[]) if when<=bill['issued']))
                                    for prior in rows if prior['issued']<bill['issued'])
    return output
