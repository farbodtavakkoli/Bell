"""Event evidence and contextual links remain distinct for arbitrary schemas."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from telco_synthetic_data_framework.controls import compile_checks
from telco_synthetic_data_framework.evaluate.loop import Models,QuestionLoop,default_contract,schema_text
from telco_synthetic_data_framework.generate import World,generate
from telco_synthetic_data_framework.spec import complete_spec,validate_spec
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl

ROOT=Path(__file__).resolve().parents[1]


def specimen():
    spec=complete_spec(spec_from_ddl('''
        CREATE TABLE habitat.incident (id STRING PRIMARY KEY);
        CREATE TABLE habitat.conversation (id STRING PRIMARY KEY);
        CREATE TABLE habitat.observation (id STRING PRIMARY KEY,
            event_key STRING REFERENCES habitat.incident(id),
            context_key STRING REFERENCES habitat.conversation(id));
    ''',name='relationship-meaning'))
    table=next(t for t in spec['tables'] if t['name']=='habitat.observation')
    table['foreign_keys'][0]['description']='Direct completed-event feedback. Its optional conversation link may be empty.'
    table['foreign_keys'][1]['description']='Conversation experience before the incident was resolved, a different stage.'
    return spec


def test_relationship_meaning_is_validated_and_does_not_change_data_or_checks():
    spec=specimen();plain=deepcopy(spec)
    for t in plain['tables']:
        for fk in t.get('foreign_keys',[]):fk.pop('description',None)
    assert validate_spec(spec)==[]
    assert compile_checks(spec,lambda n:n)==compile_checks(plain,lambda n:n)
    world=World.from_dict({'seed':8,'start':'2026-01-01','end':'2026-01-10','customers':5})
    observed=generate(spec,world)
    assert all(observed.values())
    assert observed==generate(plain,world)
    assert 'Relationship meaning:' not in schema_text(plain,lambda n:n)


@pytest.mark.parametrize('bad',['',1,False,None,[]])
def test_invalid_relationship_meaning_is_rejected(bad):
    spec=specimen();spec['tables'][-1]['foreign_keys'][0]['description']=bad
    assert validate_spec(spec)


def test_relationship_meaning_is_not_truncated_and_uses_rendered_names():
    spec=specimen();note='X'*320+' The direct event link is authoritative.'
    spec['tables'][-1]['foreign_keys'][0]['description']=note
    text=schema_text(spec,lambda n:'tenant.'+n)
    assert 'event_key references tenant.habitat.incident(id)' in text
    assert 'Relationship meaning: '+note in text


def test_event_semantics_reach_initial_and_retry_writer_without_judge_calls(tmp_path):
    spec=specimen();captured=[];executed=[]
    correct='SELECT COUNT(*) AS outcomes FROM habitat.observation o JOIN habitat.incident i ON o.event_key=i.id'
    def writer(messages,**kwargs):
        captured.append(messages)
        return json.dumps({'queries':['SELECT * FROM forbidden.events' if len(captured)==1 else correct],
                           'approach':'Direct completed-event observations'})
    def unused(*args,**kwargs):raise AssertionError('SQL writing must not invoke generator or judges')
    def rows(sql):executed.append(sql);return ['outcomes'],[[2]]
    loop=QuestionLoop(spec,default_contract(spec),rows=rows,table_ref=lambda n:n,dialect='spark',
        models=Models(generator=unused,sql_agent=writer,judges=[('unused',unused)]),store=tmp_path)
    answer=loop.write_sql({'persona_id':'habitat_operator','question':'How satisfied are people after an incident is resolved?'},'1')
    assert answer['sql_status']=='ok' and answer['queries']==[correct]
    assert executed==[correct] and len(captured)==2
    for messages in captured:
        system,user=(x['content']for x in messages)
        assert 'event or follow-up relationship' in system
        assert 'shared contact or account is not a substitute' in system
        assert 'Do not require optional contextual links' in system
        assert 'different stages' in system
        assert 'Do not add an unrelated score family' in system
        assert 'Preserve unknown or unavailable measurements' in system
        assert 'Direct completed-event feedback' in user
        assert 'Conversation experience before the incident was resolved' in user
    assert 'forbidden.events' in captured[1][1]['content']


def test_sid_relationship_metadata_rebuild_is_idempotent_and_recipe_preserves_it():
    example=ROOT/'examples/sid_telco_template';build=example/'source/build.py'
    original=json.loads((example/'schema_spec.json').read_text())
    subprocess.run([sys.executable,str(build)],check=True,capture_output=True,text=True)
    first=(example/'schema_spec.json').read_bytes()
    subprocess.run([sys.executable,str(build)],check=True,capture_output=True,text=True)
    assert (example/'schema_spec.json').read_bytes()==first
    rebuilt=json.loads(first);assert validate_spec(rebuilt)==[]
    table=next(t for t in rebuilt['tables'] if t['name']=='operations.nps_survey')
    meanings={fk['columns'][0]:fk.get('description')for fk in table['foreign_keys']}
    assert 'post-resolution CSAT' in meanings['trouble_ticket_id']
    assert 'Contact experience' in meanings['customer_interaction_id']
    strip=lambda s:[{**t,'foreign_keys':[{k:v for k,v in fk.items()if k!='description'}for fk in t.get('foreign_keys',[])]}for t in s['tables']]
    assert strip(original)==strip(rebuilt)
    assert compile_checks(original,lambda n:n)==compile_checks(rebuilt,lambda n:n)
    sys.path.insert(0,str(example/'source'))
    try:
        recipe=runpy.run_path(str(example/'source/reference_recipe.py'))
        prepared,binding,world=recipe['prepare'](customers=2)
        after=next(t for t in prepared['tables']if t['name']==table['name'])
        assert after['foreign_keys']==table['foreign_keys']
        plain=deepcopy(rebuilt)
        for t in plain['tables']:
            for fk in t.get('foreign_keys',[]):fk.pop('description',None)
        plain_spec,plain_binding,plain_world=recipe['prepare'](plain,customers=2)
        assert plain_binding==binding and plain_world==world
        assert compile_checks(plain_spec,lambda n:n,binding=binding)==compile_checks(prepared,lambda n:n,binding=binding)
    finally:sys.path.pop(0)
