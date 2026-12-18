import pytest
from telco_synthetic_data_framework.controls import run_checks


def checks(n):
    return [{'check_id':str(i),'kind':'required','table':'records','severity':'hard','inferred':False,
             'description':'Required value','sql':str(i)} for i in range(n)]


def test_default_batch_size_and_remainders_are_unchanged(monkeypatch):
    monkeypatch.delenv('TELCO_SYNTHETIC_DATA_CHECK_BATCH_SIZE',raising=False)
    calls=[]
    def many(sql):calls.append(sql);return [0]*len(sql)
    assert len(run_checks(checks(85),lambda sql:0,many))==85
    assert [len(x) for x in calls]==[40,40,5]


def test_explicit_bigger_batch_preserves_results_and_exact_fallback(monkeypatch):
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_CHECK_BATCH_SIZE','3')
    calls=[];singles=[]
    def scalar(sql):
        singles.append(sql)
        if sql=='4':raise ValueError('invalid individual query')
        return int(sql)%2
    def many(sql):
        calls.append(sql)
        if '4' in sql:raise ValueError('batch compilation failed')
        return [int(x)%2 for x in sql]
    results=run_checks(checks(7),scalar,many)
    expected=run_checks(checks(7),scalar)
    assert results==expected
    assert [len(x) for x in calls]==[3,3,1]
    assert singles[:3]==['3','4','5']
    assert results[4]['status']=='ERROR'


@pytest.mark.parametrize('value',['0','-1','bad'])
def test_invalid_batch_size_fails_without_running_sql(monkeypatch,value):
    monkeypatch.setenv('TELCO_SYNTHETIC_DATA_CHECK_BATCH_SIZE',value)
    with pytest.raises(ValueError):run_checks(checks(1),lambda sql:None,lambda sql:None)
