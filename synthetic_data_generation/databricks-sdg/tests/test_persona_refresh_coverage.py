"""Question refreshes fill persona deficits without rewriting accepted questions."""
from copy import deepcopy
import json
import re

import pytest

from telco_synthetic_data_framework.evaluate.loop import Models, QuestionLoop, default_contract
from telco_synthetic_data_framework.evaluate.questions import question_id

OLD = ['Existing revenue cohort', 'Historical balance exposure', 'Prior invoice cohort', 'Earlier margin breakdown']
CFO = ['How much do seasonal taxes affect collection totals?', 'Which promotion produces the largest refund?',
       'What fraction of wholesale invoices need currency conversion?']
FIELD = ['Which technician skills reduce repeat dispatches?', 'How do travel distances affect installation schedules?',
         'Where are spare equipment shortages delaying repairs?', 'When do customers miss confirmed arrival windows?']
ALL_TEXT = OLD + CFO + FIELD


def vector(text):
    return [float(i == ALL_TEXT.index(text)) for i in range(len(ALL_TEXT))]


def record(text, persona, embedded):
    row = dict(question_id=question_id(text),question=text,persona_id=persona,question_type='comparison',
        domains=['demo'],holdout=False,queries=['SELECT 1 AS frozen'],sql='SELECT 1 AS frozen',sql_status='ok')
    if embedded: row['embedding'] = vector(text)
    return row


def fixture(tmp_path, embedded, *, field_error=False):
    contract = default_contract({'name':'persona-fixture','tables':[]})
    contract['personas'] = [dict(persona_id='cfo',title='Finance lead',cares_about='invoices'),
        dict(persona_id='field_ops',title='Field operations manager',cares_about='technicians')]
    contract['domains']=['demo'];contract['release_criteria']['min_questions_per_persona']=4
    requests = {}
    def generator(messages):
        prompt=messages[-1]['content'];field='You are writing for: Field operations manager' in prompt
        requests['field_ops' if field else 'cfo']=int(re.search(r'Write (\d+) new questions',prompt).group(1))
        if field and field_error: raise ValueError('unavailable writer')
        # A duplicate from another persona must not count toward coverage.
        texts=[OLD[0],*FIELD] if field else CFO
        return json.dumps([dict(question=t,question_type='comparison',domains=['demo'],expectation='plausible') for t in texts])
    def unused(*args,**kwargs): raise AssertionError('No SQL or judging is needed for selection')
    models=Models(generator=generator,sql_agent=unused,judges=[('unused',unused)],
        embed=(lambda texts:[vector(text) for text in texts]) if embedded else None)
    loop=QuestionLoop({'name':'persona-fixture','tables':[]},contract,rows=unused,table_ref=lambda x:x,
        dialect='spark',models=models,store=tmp_path)
    bank=[record(text,'cfo',embedded) for text in OLD]
    return loop,bank,requests


@pytest.mark.parametrize('embedded',[False,True])
def test_refresh_budget_prioritizes_missing_persona_after_duplicate_filtering(tmp_path,embedded):
    loop,bank,requests=fixture(tmp_path,embedded);before=deepcopy(bank)
    fresh=loop.new_questions(bank,4,'round4')
    assert requests['field_ops'] == 4
    assert len(fresh)==4
    assert {q['persona_id'] for q in fresh}=={'field_ops'}
    assert {q['question'] for q in fresh}==set(FIELD)
    assert all(q['sql'] is None and q['sql_status']=='pending' for q in fresh)
    assert bank==before


@pytest.mark.parametrize('embedded',[False,True])
def test_initial_generation_keeps_existing_interleaving(tmp_path,embedded):
    loop,_,requests=fixture(tmp_path,embedded)
    fresh=loop.new_questions([],4,'round1')
    assert requests['field_ops']==3
    assert [q['persona_id'] for q in fresh]==['cfo','field_ops','cfo','field_ops']


@pytest.mark.parametrize('embedded',[False,True])
def test_full_coverage_keeps_existing_refresh_interleaving(tmp_path,embedded):
    loop,bank,_=fixture(tmp_path,embedded)
    # Coverage counts, rather than question text, determine who needs priority.
    bank=bank[:2]+[dict(bank[2],persona_id='field_ops'),dict(bank[3],persona_id='field_ops')]
    loop.contract['release_criteria']['min_questions_per_persona']=2
    fresh=loop.new_questions(bank,4,'round4')
    # The first field candidate duplicates an existing question and is rejected.
    assert [q['persona_id'] for q in fresh]==['cfo','cfo','field_ops','cfo']


def test_unavailable_persona_does_not_fabricate_questions_to_fill_quota(tmp_path):
    loop,bank,_=fixture(tmp_path,False,field_error=True)
    fresh=loop.new_questions(bank,4,'round4')
    assert fresh and all(q['persona_id']=='cfo' for q in fresh)
    assert len(fresh)==len(CFO)
