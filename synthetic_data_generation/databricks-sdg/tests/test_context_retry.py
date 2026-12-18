import json
from copy import deepcopy
import pytest
from telco_synthetic_data_framework.evaluate.loop import QuestionLoop, Models, default_contract
from telco_synthetic_data_framework.evaluate.schema_context import select_tables
from telco_synthetic_data_framework.evaluate.query_revisions import request_context_retry, request_sql_revision, query_hash


def spec():
 return {'name':'wide','tables':[{'name':f'lab.table_{i}','columns':[{'name':'id','type':'int','nullable':False}],'primary_key':['id']} for i in range(150)]}


def test_explicit_missing_definition_is_included_before_generic_matches():
 s=spec();q={'question':'Compare plans. Missing definition: lab.table_149.'}
 result=select_tables(s,q,10)
 assert 'lab.table_149' in result and len(result)<=10
 assert result==select_tables(s,q,10)


def test_large_context_retries_no_sql_with_named_definition(tmp_path):
 s=spec();contract=default_contract(s);contract['batch']['schema_context_tables']=8
 calls=[]
 def writer(messages,**options):
  calls.append(messages[-1]['content'])
  return json.dumps({'queries':[],'approach':'Missing definition: lab.table_149.'} if len(calls)==1 else {'queries':['SELECT count(*) FROM lab.table_149'],'approach':'Count the declared rows.'})
 loop=QuestionLoop(s,contract,rows=lambda sql:(['n'],[[4]]),table_ref=lambda n:n,dialect='spark',models=Models(generator=writer,sql_agent=writer,judges=[]),store=tmp_path)
 result=loop.write_sql({'question_id':'q','persona_id':'cfo','question':'How many records?'},'1')
 assert result['sql_status']=='ok' and len(calls)==2
 assert 'lab.table_149\n  id int' in calls[1] and 'partial' not in result.get('approach','')


def test_complete_small_context_keeps_no_sql_decision(tmp_path):
 s=spec();s['tables']=s['tables'][:2];calls=[]
 def writer(*args,**kwargs):calls.append(1);return json.dumps({'queries':[],'approach':'No required fact.'})
 loop=QuestionLoop(s,default_contract(s),rows=lambda sql:([],[]),table_ref=lambda n:n,dialect='spark',models=Models(generator=writer,sql_agent=writer,judges=[]),store=tmp_path)
 assert loop.write_sql({'question_id':'q','persona_id':'cfo','question':'How much unavailable volume?'},'1')['sql_status']=='unanswerable'
 assert len(calls)==1


def test_persistent_large_schema_absence_is_bounded(tmp_path):
 s=spec();contract=default_contract(s);contract['batch']['schema_context_tables']=8;calls=[]
 def writer(*args,**kwargs):calls.append(1);return json.dumps({'queries':[],'approach':'The fact is absent.'})
 loop=QuestionLoop(s,contract,rows=lambda sql:([],[]),table_ref=lambda n:n,dialect='spark',models=Models(generator=writer,sql_agent=writer,judges=[]),store=tmp_path)
 result=loop.write_sql({'question_id':'q','persona_id':'cfo','question':'Where is the missing fact?'},'1')
 assert result['sql_status']=='unanswerable' and len(calls)==contract['batch']['max_sql_attempts']


def question():return {'question_id':'q','persona_id':'cfo','question':'A business question','expectation':'Independent expectation','holdout':False,'sql_status':'unanswerable','queries':[],'sql':None,'approach':'The table definition was missing.','sql_round':'1'}


def test_explicit_context_retry_preserves_original_decision_and_question(tmp_path):
 q=question();(tmp_path/'bank.json').write_text(json.dumps([q]));reason='Named source definition was excluded from the earlier SQL context.'
 receipt=request_context_retry(tmp_path,'q',reason=reason,expected_query_hash=query_hash(q))
 changed=json.loads((tmp_path/'bank.json').read_text())[0]
 assert receipt['original']['sql_status']=='unanswerable' and receipt['original']['queries']==[]
 assert changed['question']==q['question'] and changed['expectation']==q['expectation'] and changed['holdout'] is False
 assert changed['sql_status']=='pending' and receipt['status']=='pending'


@pytest.mark.parametrize('update',[{'holdout':True},{'holdout':None},{'sql_status':'ok','queries':['SELECT 1']},{'sql_status':'failed'},{'queries':['SELECT 1']}])
def test_context_retry_rejects_holdouts_and_other_statuses(tmp_path,update):
 q={**question(),**update};text=json.dumps([q]);(tmp_path/'bank.json').write_text(text)
 with pytest.raises(ValueError):request_context_retry(tmp_path,'q',reason='Missing context',expected_query_hash=query_hash(q))
 assert (tmp_path/'bank.json').read_text()==text


def test_executable_revision_api_still_rejects_no_sql(tmp_path):
 q=question();(tmp_path/'bank.json').write_text(json.dumps([q]))
 with pytest.raises(ValueError,match='executable'):request_sql_revision(tmp_path,'q',reason='Missing context',expected_query_hash=query_hash(q))
