"""SQL generation receives declared temporal semantics for arbitrary schemas."""
from telco_synthetic_data_framework.evaluate.loop import schema_text


def test_declared_dates_distinguish_actual_closure_from_known_plan():
    spec = {"tables": [{"name": "contracts.records", "columns": [
        {"name": "finish", "type": "date", "role": "end_time"},
        {"name": "forecast", "type": "date", "role": "planned_end"},
        {"name": "state", "type": "string", "role": "status", "allowed_values": ["open", "closed"]},
    ]}]}
    text = schema_text(spec, lambda name: "tenant." + name)
    assert "tenant.contracts.records" in text
    assert "finish date [role=end_time; actual lifecycle closure; not a scheduled expiry or due date]" in text
    assert "forecast date [role=planned_end; planned date known in advance; may be after the snapshot]" in text
    assert "state string [role=status] one of ['open', 'closed']" in text


def test_role_free_schemas_retain_descriptions_without_invented_time_semantics():
    spec = {"tables": [{"name": "operator.events", "columns": [
        {"name": "scheduled_end_date", "type": "date", "description": "Operator-defined reporting value"}
    ], "foreign_keys": [{"columns": ["link"], "references_table": "operator.parent", "references_columns": ["id"]}]}]}
    text = schema_text(spec, lambda name: name)
    assert "scheduled_end_date date - Operator-defined reporting value" in text
    assert "role=" not in text
    assert "not a scheduled" not in text
    assert "link references operator.parent(id)" in text


def test_sql_context_keeps_entity_grain_and_distinct_business_caveats():
    spec = {"tables": [{"name": "estate.interruptions",
        "grain": "One row per cancelled asset",
        "description": "The owner may retain other assets and remain active.",
        "columns": [{"name": "owner_key", "type": "string"}]}]}
    text = schema_text(spec, lambda name: "tenant." + name)
    assert "tenant.estate.interruptions: One row per cancelled asset" in text
    assert "Context: The owner may retain other assets and remain active." in text
    spec['tables'][0]['description'] = spec['tables'][0]['grain']
    assert schema_text(spec, lambda name: name).count("One row per cancelled asset") == 1


def test_entity_and_historical_acquisition_semantics_reach_writer_and_retry(tmp_path):
    """A renamed hierarchy keeps grain caveats and cohort-time rules on both attempts."""
    import json

    from telco_synthetic_data_framework.evaluate.loop import Models, QuestionLoop, default_contract

    spec = {"name": "estate", "tables": [
        {"name": "estate.owners", "grain": "One row per owner relationship", "columns": [
            {"name": "owner_key", "type": "string"},
            {"name": "joined", "type": "date", "role": "start_time"},
            {"name": "departed", "type": "timestamp", "role": "end_time",
             "description": "Actual closure of the whole owner relationship"}]},
        {"name": "estate.interruptions", "grain": "One row per cancelled asset",
         "description": "The owner can remain active after an asset cancellation.",
         "columns": [{"name": "owner_key", "type": "string"}],
         "foreign_keys": [{"columns": ["owner_key"], "references_table": "estate.owners",
                           "references_columns": ["owner_key"]}]},
        {"name": "estate.purchases", "description": "Acquisition and later expansion orders",
         "columns": [{"name": "placed", "type": "timestamp"},
                     {"name": "fulfilled", "type": "timestamp"},
                     {"name": "channel", "type": "string"}]}]}
    captured, executed = [], []
    valid_sql = "SELECT COUNT(*) AS owners FROM estate.owners"
    def writer(messages, **kwargs):
        captured.append(messages)
        return json.dumps({"queries": ["SELECT * FROM forbidden.table" if len(captured) == 1 else valid_sql],
                           "approach": "Whole owner relationship exits for the opening cohort"})
    def unused(*args, **kwargs):
        raise AssertionError("Writing SQL must not invoke question generators or judges")
    def rows(sql):
        executed.append(sql)
        return ["owners"], [[1]]
    contract = default_contract(spec, as_of="2026-03-31", period="2026 Q1")
    models = Models(generator=unused, sql_agent=writer, judges=[("unused", unused)])
    loop = QuestionLoop(spec, contract, rows=rows, table_ref=lambda name: name,
                        dialect="spark", models=models, store=tmp_path)
    result = loop.write_sql({"persona_id": "estate_operator",
        "question": "Which opening-cohort owners left, by opening tenure and acquisition channel?"}, "1")
    assert result['sql_status'] == 'ok' and result['queries'] == [valid_sql]
    assert executed == [valid_sql] and len(captured) == 2
    for messages in captured:
        system, user = (message['content'] for message in messages)
        assert "numerator and denominator" in system and "declared table grain" in system
        assert "child cancellation" in system and "even when counting distinct parent IDs" in system
        assert "parent's own declared lifecycle closure evidence" in system
        assert "membership and tenure at cohort start" in system
        assert "later purchases or expansion orders do not establish initial acquisition" in system
        assert "both order and completion before cohort start" in system
        assert "label it as a proxy" in system and "retain unknowns" in system
        assert "DATE '2026-03-31'" in system and "2026 Q1" in system
        assert "estate.interruptions: One row per cancelled asset" in user
        assert "Context: The owner can remain active after an asset cancellation." in user
        assert "departed timestamp [role=end_time; actual lifecycle closure" in user
        assert "owner_key references estate.owners(owner_key)" in user
        assert "estate.purchases: Acquisition and later expansion orders" in user
    assert "forbidden.table" in captured[1][1]['content']
    assert "Your previous queries had a problem:" in captured[1][1]['content']
