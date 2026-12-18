"""Declared identities survive aliases and keep separate account models distinct."""
import pytest
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl

from telco_synthetic_data_framework.evaluate import identity_joins as guard

@pytest.fixture
def spec():
 return spec_from_ddl('''
 CREATE TABLE identity.party(id STRING PRIMARY KEY);
 CREATE TABLE identity.person(id STRING PRIMARY KEY REFERENCES identity.party(id));
 CREATE TABLE crm.account(id STRING PRIMARY KEY, party_id STRING REFERENCES identity.party(id));
 CREATE TABLE billing.account(id STRING PRIMARY KEY, party_id STRING REFERENCES identity.party(id));
 CREATE TABLE crm.customer(id STRING PRIMARY KEY, account_id STRING REFERENCES crm.account(id));
 CREATE TABLE billing.bill(id STRING PRIMARY KEY, account_id STRING REFERENCES billing.account(id));
 ''',name='distinct_keys')

@pytest.mark.parametrize('query',[
 'SELECT b.id FROM billing.bill b JOIN crm.customer c ON b.account_id=c.account_id',
 'WITH b AS (SELECT account_id AS owner FROM billing.bill) SELECT c.id FROM crm.customer c JOIN b ON b.owner=c.account_id',
 'WITH c(owner) AS (SELECT account_id FROM crm.customer UNION SELECT id FROM crm.account) SELECT b.id FROM billing.bill b JOIN c ON b.account_id=c.owner',
 'SELECT b.id FROM billing.bill b WHERE EXISTS (SELECT 1 FROM crm.customer c WHERE c.account_id=b.account_id)',
 'SELECT b.id FROM billing.bill b JOIN crm.customer c ON CAST(b.account_id AS STRING)=c.account_id',
])
def test_distinct_declared_identity_joins_are_reported(spec,query):
 problems=guard.identity_join_problems(spec,query,lambda n:n)
 assert len(problems)==1
 assert {problems[0]['left_identity'],problems[0]['right_identity']}=={'crm.account.id','billing.account.id'}

@pytest.mark.parametrize('query',[
 'SELECT b.id FROM billing.bill b JOIN billing.account a ON b.account_id=a.id',
 'SELECT c.id FROM crm.customer c JOIN crm.account ca ON ca.id=c.account_id JOIN billing.account ba ON ba.party_id=ca.party_id JOIN billing.bill b ON b.account_id=ba.id',
 'SELECT ca.id FROM crm.account ca JOIN identity.person p ON p.id=ca.party_id',
 'WITH b AS (SELECT account_id AS owner FROM billing.bill) SELECT a.id FROM billing.account a JOIN b ON b.owner=a.id',
 'SELECT a.id FROM crm.account a JOIN billing.account b ON a.id=b.id',
 'WITH unrelated AS (SELECT id AS account_id FROM crm.account), b AS (SELECT account_id FROM billing.bill) SELECT a.id FROM billing.account a JOIN b ON b.account_id=a.id',
])
def test_valid_bridges_subtypes_and_unproven_columns_are_not_rejected(spec,query):
 assert not guard.identity_join_problems(spec,query,lambda n:n)

def test_quoted_catalog_refs_resolve(spec):
 query='SELECT b.id FROM `demo`.`billing`.`bill` b JOIN `demo`.`crm`.`customer` c ON b.account_id=c.account_id'
 assert guard.identity_join_problem(spec,query,lambda n:'demo.'+n)


@pytest.mark.parametrize('query', [
    'SELECT b.id FROM billing.bill b JOIN crm.customer c ON b.account_id IN (c.account_id)',
    'SELECT b.id FROM billing.bill b JOIN crm.customer c ON b.account_id IN (b.account_id, c.account_id)',
    'WITH c AS (SELECT account_id AS owner FROM crm.customer) SELECT b.id FROM billing.bill b JOIN c ON b.account_id IN (c.owner)',
    'SELECT b.id FROM billing.bill b JOIN crm.customer c ON NOT (b.account_id IN (c.account_id))',
])
def test_membership_comparisons_cannot_mix_distinct_declared_identities(spec, query):
    problems=guard.identity_join_problems(spec,query,lambda n:n)
    assert len(problems)==1
    assert {problems[0]['left_identity'],problems[0]['right_identity']}=={'crm.account.id','billing.account.id'}


@pytest.mark.parametrize('query', [
    "SELECT b.id FROM billing.bill b WHERE b.account_id IN ('a','b')",
    'SELECT b.id FROM billing.bill b JOIN billing.account a ON b.account_id IN (a.id)',
    'SELECT c.id FROM crm.customer c JOIN crm.account a ON c.account_id IN (a.id, c.account_id)',
])
def test_literal_and_same_identity_membership_remain_valid(spec, query):
    assert not guard.identity_join_problems(spec,query,lambda n:n)
