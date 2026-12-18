"""Additive public checks for explicitly enabled noncash credit posting."""


def compile_credit_checks(spec, binding, table_ref, quote='`'):
    cfg=(binding or {}).get('parameters',{}).get('credit_posting')
    if cfg is None:return []
    tables={table['name']:table for table in spec['tables']}
    concepts=binding['concepts'];s=cfg['source'];a=cfg['adjustment'];l=cfg['ledger']
    account=concepts['billing_account']['table'];invoice=concepts['invoice']['table'];ic=concepts['invoice']['columns']
    key=lambda table:tables[table]['primary_key'][0]
    q=lambda field:quote+field+quote
    money_columns={('s',s['amount']),('a',a['amount']),('a',cfg['account']['credit_balance']),
                   ('b',ic['total']),('z',cfg['line']['amount'])}
    money_columns.update(('b',field) for field in cfg['invoice_outputs'].values())
    def col(alias,field):
        expression=alias+'.'+q(field)
        return f'CAST({expression} AS DECIMAL(38,2))' if (alias,field) in money_columns else expression
    literal=lambda value:"'"+str(value).replace("'","''")+"'"
    checks=[]
    lag_microseconds=round(cfg['posting_lag_hours']*3600000000)
    def add(name,table,sql,description):
        checks.append({'check_id':'credit_posting:'+name,'table':table,'sql':sql,'description':description})
    def path(path, alias='s'):
        table=s['table'];joins=[]
        for index,field in enumerate(path.split('.')):
            if index==len(path.split('.'))-1:return col(alias,field),' '.join(joins)
            fk=next(f for f in tables[table]['foreign_keys'] if f['columns']==[field])
            parent=fk['references_table'];target='p'+str(len(joins))+'_'+path.split('.')[0]
            joins.append(f'LEFT JOIN {table_ref(parent)} {target} ON {col(alias,field)}={col(target,key(parent))}')
            table=parent;alias=target
    owner,owner_joins=path(s['account_path']);product,product_joins=path(s['product_path'])
    # Paths share leading joins, so use only the longer owner path in these checks.
    source_ref=table_ref(s['table']);adjustment_ref=table_ref(a['table']);ledger_ref=table_ref(l['table'])
    add('source_posting',s['table'],f'''SELECT count(*) FROM {source_ref} s {owner_joins}
        LEFT JOIN {adjustment_ref} a ON {col('s',s['adjustment'])}={col('a',key(a['table']))}
        WHERE {col('s',s['posting_status'])} IS NULL OR {col('s',s['posting_status'])} NOT IN ('unposted','posted') OR
        ({col('s',s['posting_status'])}='unposted' AND ({col('s',s['adjustment'])} IS NOT NULL OR {col('s',s['posted_at'])} IS NOT NULL)) OR
        ({col('s',s['posting_status'])}='posted' AND ({col('s',s['status'])}<>{literal(s['priced_value'])} OR
        {col('s',s['amount'])} IS NULL OR {col('s',s['amount'])}<=0 OR {col('s',s['posted_at'])} IS NULL OR {col('a',key(a['table']))} IS NULL OR
        NOT ({col('a',a['account'])}<=>{owner}) OR {col('a',a['kind'])}<>{literal(a['credit_value'])} OR
        NOT ({col('a',a['amount'])}<=>{col('s',s['amount'])}) OR
        NOT ({col('a',a['created'])}<=>{col('s',s['posted_at'])})))''',
        'Every posted calculated credit has its exact owned, dated adjustment; unposted credits have no posting reference')
    add('unique_source',s['table'],f'''SELECT count(*) FROM (SELECT {q(s['adjustment'])} FROM {source_ref}
        WHERE {q(s['adjustment'])} IS NOT NULL GROUP BY {q(s['adjustment'])} HAVING count(*)<>1) v''',
        'A posted adjustment belongs to exactly one calculated credit')
    conditions=[f"{col('s',s['posted_at'])}<timestampadd(MICROSECOND,{lag_microseconds},{col('s',s['window_end'])})"]
    if s['finalize_month']:
        conditions.append(f"{col('s',s['posted_at'])}<timestampadd(MICROSECOND,{lag_microseconds},cast(add_months(trunc({col('s',s['period'])},'MM'),1) AS TIMESTAMP))")
    for index,evidence in enumerate(s['evidence']):
        expression,joins=path(evidence)
        add('evidence_availability_'+str(index),s['table'],f'''SELECT count(*) FROM {source_ref} s {joins}
            WHERE {col('s',s['posting_status'])}='posted' AND {expression} IS NOT NULL AND
            {col('s',s['posted_at'])}<timestampadd(MICROSECOND,{lag_microseconds},{expression})''',
            'Posted credits wait for the public source evidence and configured posting lag')
    add('valuation_close',s['table'],f"SELECT count(*) FROM {source_ref} s WHERE {col('s',s['posting_status'])}='posted' AND ("+' OR '.join(conditions)+')',
        'Posted credits wait for the observation interval and configured month close')
    line=cfg['line'];basis_joins=owner_joins
    add('billed_basis',s['table'],f'''SELECT count(*) FROM {source_ref} s {basis_joins}
        JOIN {adjustment_ref} a ON {col('a',key(a['table']))}={col('s',s['adjustment'])}
        WHERE {col('s',s['posting_status'])}='posted' AND NOT EXISTS (
          SELECT 1 FROM {table_ref(line['table'])} z JOIN {table_ref(invoice)} b
          ON {col('z',line['bill'])}={col('b',key(invoice))}
          WHERE {col('z',line['bill'])}={col('a',a['bill'])} AND {col('b',ic['account'])}={owner}
          AND {col('z',line['account'])}={owner} AND {col('z',line['product'])}={product}
          AND {col('z',line['kind'])}={literal(line['recurring_value'])} AND {col('z',line['amount'])}>0
          AND {col('z',line['start'])}<add_months(trunc({col('s',s['period'])},'MM'),1)
          AND {col('z',line['end'])}>=trunc({col('s',s['period'])},'MM')
          AND {col('s',s['posted_at'])}>=timestampadd(MICROSECOND,{lag_microseconds},cast({col('b',ic['issued'])} AS TIMESTAMP))
          AND {col('s',s['posted_at'])}>=timestampadd(MICROSECOND,{lag_microseconds},cast({col('z',line['charged'])} AS TIMESTAMP)))''',
        'Posted credits retain an owned positive recurring source-bill basis available before posting')
    add('ledger_ownership',l['table'],f'''SELECT count(*) FROM {ledger_ref} e
        LEFT JOIN {adjustment_ref} a ON {col('e',l['adjustment'])}={col('a',key(a['table']))}
        LEFT JOIN {source_ref} s ON {col('s',s['adjustment'])}={col('e',l['adjustment'])} AND {col('s',s['posting_status'])}='posted'
        LEFT JOIN {table_ref(invoice)} b ON {col('e',l['bill'])}={col('b',key(invoice))}
        WHERE {col('e',l['posted'])} IS NULL OR {col('s',key(s['table']))} IS NULL OR NOT ({col('e',l['account'])}<=>{col('a',a['account'])})
        OR {col('e',l['posted'])}<{col('a',a['created'])}
        OR ({col('e',l['bill'])} IS NOT NULL AND (NOT ({col('e',l['account'])}<=>{col('b',ic['account'])}) OR cast({col('b',ic['issued'])} AS TIMESTAMP)>{col('e',l['posted'])}))''',
        'Ledger events belong to an explicitly posted credit and an owned bill already issued at event time')
    add('ledger_shape',l['table'],f'''SELECT count(*) FROM {ledger_ref} WHERE {q(l['amount'])} IS NULL OR {q(l['kind'])} IS NULL OR {q(l['kind'])} NOT IN ('credit','allocation','release','reversal') OR
        ({q(l['kind'])} IN ('credit','release') AND {q(l['amount'])}<=0) OR
        ({q(l['kind'])} IN ('allocation','reversal') AND {q(l['amount'])}>=0) OR
        ({q(l['kind'])} IN ('credit','reversal') AND {q(l['bill'])} IS NOT NULL) OR
        ({q(l['kind'])} IN ('allocation','release') AND {q(l['bill'])} IS NULL)''',
        'Credit events and releases fund the wallet; allocations and reversals consume it')
    add('funding',s['table'],f'''SELECT count(*) FROM {source_ref} s LEFT JOIN (
        SELECT {q(l['adjustment'])} adjustment_id,sum(CASE WHEN {q(l['kind'])}='credit' THEN CAST({q(l['amount'])} AS DECIMAL(38,2)) ELSE 0 END) amount,
        sum(CASE WHEN {q(l['kind'])}='credit' THEN 1 ELSE 0 END) events FROM {ledger_ref} GROUP BY {q(l['adjustment'])}
        ) e ON e.adjustment_id={col('s',s['adjustment'])} WHERE {col('s',s['posting_status'])}='posted'
        AND (NOT (e.amount<=>{col('s',s['amount'])}) OR coalesce(e.events,0)<>1)''',
        'Each exact posted credit funds the noncash wallet once')
    add('wallet',account,f'''SELECT count(*) FROM {table_ref(account)} a LEFT JOIN (
        SELECT {q(l['account'])} holder,sum(CAST({q(l['amount'])} AS DECIMAL(38,2))) balance FROM {ledger_ref} GROUP BY {q(l['account'])}
        ) e ON e.holder={col('a',key(account))} WHERE {col('a',cfg['account']['credit_balance'])}<0 OR NOT ({col('a',cfg['account']['credit_balance'])}<=>coalesce(e.balance,0))''',
        'Available account credit equals the sum of its signed noncash ledger events')
    out=cfg['invoice_outputs']
    add('bill_balance',invoice,f'''SELECT count(*) FROM {table_ref(invoice)} b LEFT JOIN (
        SELECT {q(l['bill'])} bill,-sum(CAST({q(l['amount'])} AS DECIMAL(38,2))) applied FROM {ledger_ref}
        WHERE {q(l['kind'])} IN ('allocation','release') GROUP BY {q(l['bill'])}
        ) e ON e.bill={col('b',key(invoice))} WHERE
        NOT ({col('b',out['applied_credit'])}<=>coalesce(e.applied,0)) OR {col('b',out['cash_received'])} IS NULL OR
        {col('b',out['applied_credit'])}<0 OR {col('b',out['cash_received'])}<0 OR
        {col('b',out['applied_credit'])}>greatest(0,{col('b',ic['total'])}-{col('b',out['cash_received'])}) OR
        NOT ({col('b',out['outstanding'])}<=>greatest(0,{col('b',ic['total'])}-{col('b',out['cash_received'])}-{col('b',out['applied_credit'])}))''',
        'Bill debt reconciles gross charges, actual allocated cash and separate net noncash allocations')
    timeline=binding['parameters']['collection_timeline'];columns=timeline['columns'];closure=cfg['collection_output']
    add('collection_closure',timeline['table'],f'''SELECT count(*) FROM {table_ref(timeline['table'])} WHERE
        ({q(columns['closed'])} IS NULL AND {q(closure)} IS NOT NULL) OR
        ({q(columns['closed'])} IS NOT NULL AND {q(closure)} IS NULL) OR
        ({q(closure)} IN ('credit','mixed') AND {q(columns['outcome'])} IS NOT NULL) OR
        ({q(closure)}='cash' AND NOT ({q(columns['outcome'])}<=>{literal(timeline['states']['paid'])}))''',
        'Credit or mixed collection settlements never claim a cash-paid outcome')
    return checks
