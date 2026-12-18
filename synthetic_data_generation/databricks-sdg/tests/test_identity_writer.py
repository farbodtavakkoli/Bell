import json
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.evaluate.loop import QuestionLoop, Models, default_contract


def test_sql_writer_retries_incompatible_keys_before_execution(tmp_path):
    spec=spec_from_ddl('''CREATE TABLE crm.account(id STRING PRIMARY KEY);
    CREATE TABLE billing.account(id STRING PRIMARY KEY);
    CREATE TABLE billing.bill(id STRING PRIMARY KEY, account_id STRING REFERENCES billing.account(id));
    CREATE TABLE crm.customer(id STRING PRIMARY KEY, account_id STRING REFERENCES crm.account(id));''',name='accounts')
    bad='SELECT count(*) FROM billing.bill b JOIN crm.customer c ON b.account_id=c.account_id'
    good='SELECT count(*) FROM billing.bill b JOIN billing.account a ON b.account_id=a.id'
    calls=[];executed=[]
    def writer(messages,**kwargs):
        calls.append(messages)
        return json.dumps({'queries':[bad if len(calls)==1 else good]})
    def rows(sql): executed.append(sql);return ['count'],[[3]]
    loop=QuestionLoop(spec,default_contract(spec),rows=rows,table_ref=lambda n:n,dialect='spark',
                     models=Models(generator=writer,sql_agent=writer,judges=[]),store=tmp_path)
    result=loop.write_sql({'question_id':'BQ-1','question':'How many bills?','persona_id':'billing_ops'},'1')
    assert result['sql_status']=='ok' and result['queries']==[good]
    assert executed==[good]
    assert 'incompatible entity keys' in calls[1][-1]['content']
    assert 'preserve its ambiguity' in calls[0][0]['content']
