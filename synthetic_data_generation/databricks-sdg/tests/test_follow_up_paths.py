from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path

import pytest

from telco_synthetic_data_framework.effects import follow_up_skeletons, validate_effects
from telco_synthetic_data_framework.generate import KeyedRandom, World, draft_volumes, generate, public_rows
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.packs import Packs, binding_edges, draft_binding
from telco_synthetic_data_framework.spec import dependency_order


def _fixture(prefix="network"):
    aliases = dict(zip(("node", "bearer", "assignment", "line", "dependency", "fault", "impact"),
                       ("equipment", "tunnel", "placement", "contract", "composition", "notification", "consequence")))
    names = {key: f"{prefix}.{key if prefix == 'network' else alias}" for key, alias in aliases.items()}
    spec = spec_from_ddl(f"""
        CREATE TABLE {names['node']} (node_id STRING PRIMARY KEY);
        CREATE TABLE {names['bearer']} (bearer_id STRING PRIMARY KEY);
        CREATE TABLE {names['line']} (line_id STRING PRIMARY KEY);
        CREATE TABLE {names['assignment']} (
            assignment_id STRING PRIMARY KEY, node_id STRING NOT NULL, bearer_id STRING NOT NULL,
            assigned_at TIMESTAMP NOT NULL, released_at TIMESTAMP,
            FOREIGN KEY (node_id) REFERENCES {names['node']}(node_id),
            FOREIGN KEY (bearer_id) REFERENCES {names['bearer']}(bearer_id));
        CREATE TABLE {names['dependency']} (
            dependency_id STRING PRIMARY KEY, line_id STRING NOT NULL, bearer_id STRING NOT NULL,
            valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP,
            FOREIGN KEY (line_id) REFERENCES {names['line']}(line_id),
            FOREIGN KEY (bearer_id) REFERENCES {names['bearer']}(bearer_id));
        CREATE TABLE {names['fault']} (
            fault_id STRING PRIMARY KEY, node_id STRING, raised_at TIMESTAMP NOT NULL, cleared_at TIMESTAMP,
            FOREIGN KEY (node_id) REFERENCES {names['node']}(node_id));
        CREATE TABLE {names['impact']} (
            impact_id STRING PRIMARY KEY, line_id STRING NOT NULL, fault_id STRING NOT NULL,
            started_at TIMESTAMP NOT NULL, ended_at TIMESTAMP,
            FOREIGN KEY (line_id) REFERENCES {names['line']}(line_id),
            FOREIGN KEY (fault_id) REFERENCES {names['fault']}(fault_id));
    """, name="relationship_paths")
    effect = {"type": "follow_up", "from": names["fault"], "to": names["impact"], "share": 1.0,
              "after_hours": [0, 0], "via": [
                  f"{names['fault']}.node_id", f"{names['assignment']}.node_id",
                  f"{names['assignment']}.bearer_id", f"{names['dependency']}.bearer_id",
                  f"{names['dependency']}.line_id"]}
    binding = {"concepts": {}, "effects": [effect]}
    world = World(seed=7, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=10,
                  volumes={names["impact"]: {"per": names["line"], "mean": 0}})
    return names, spec, binding, world


def _row(start="2026-01-01", end=None, **values):
    return {"__start": datetime.fromisoformat(start), "__end": datetime.fromisoformat(end) if end else None, **values}


@pytest.mark.parametrize('reserve,delay,expected', [(0, 0, 3), (.1, 0, 2), (.1, 1, 1)])
def test_proactive_followups_require_source_open_through_configured_reserve(reserve, delay, expected):
    names, spec, binding, world = _fixture()
    binding['effects'][0].update(source_active_hours=reserve, after_hours=[delay, delay])
    data = {
        names['node']: [_row(node_id='N1')], names['bearer']: [_row(bearer_id='B1')],
        names['line']: [_row(line_id='L1')],
        names['assignment']: [_row(node_id='N1', bearer_id='B1')],
        names['dependency']: [_row(bearer_id='B1', line_id='L1')],
        names['fault']: [
            _row(start='2026-01-10', end='2026-01-10', fault_id='zero', node_id='N1'),
            _row(start='2026-01-10', end='2026-01-10T00:06:00', fault_id='boundary', node_id='N1'),
            _row(start='2026-01-10', end='2026-01-10T00:06:00.000001', fault_id='live', node_id='N1'),
            _row(start='2026-01-10', fault_id='open', node_id='N1')],
    }
    assert not validate_effects(spec, binding)
    rows = follow_up_skeletons(Packs(binding, spec), names['impact'], data, world, KeyedRandom(7))
    assert len(rows) == expected
    assert all(r['__preset']['fault_id'] != 'zero' for r in rows)


@pytest.mark.parametrize('reserve', [-1, float('nan'), float('inf'), True, 'six minutes', None])
def test_source_active_reserve_must_be_finite_nonnegative_hours(reserve):
    _, spec, binding, _ = _fixture()
    binding['effects'][0]['source_active_hours'] = reserve
    assert any('source_active_hours' in p for p in validate_effects(spec, binding))


@pytest.mark.parametrize("prefix", ["network", "other_operator"])
def test_outage_reaches_only_distinct_services_with_active_dependencies(prefix):
    names, spec, binding, world = _fixture(prefix)
    data = {
        names["node"]: [_row(node_id="N1"), _row(node_id="N2")],
        names["bearer"]: [_row(bearer_id="B1"), _row(bearer_id="old"), _row(bearer_id="future")],
        names["line"]: [_row(line_id="live"), _row(line_id="unrelated"), _row(line_id="old"),
                        _row(line_id="future"), _row(end="2026-01-09", line_id="closed")],
        names["assignment"]: [
            _row(node_id="N1", bearer_id="B1"), _row(node_id="N1", bearer_id="B1"),
            _row(end="2026-01-10", node_id="N1", bearer_id="old"),
            _row(start="2026-01-11", node_id="N1", bearer_id="future")],
        names["dependency"]: [
            _row(start="2026-01-10", bearer_id="B1", line_id="live"),
            _row(bearer_id="B1", line_id="live"), _row(bearer_id="old", line_id="old"),
            _row(bearer_id="future", line_id="future"), _row(bearer_id="B1", line_id="closed"),
            _row(end="2026-01-10", bearer_id="B1", line_id="old"),
            _row(start="2026-01-11", bearer_id="B1", line_id="future")],
        names["fault"]: [
            _row(start="2026-01-10", end="2026-01-12", fault_id="F1", node_id="N1"),
            _row(start="2026-01-10", fault_id="F2", node_id="N2"),
            _row(start="2026-01-10", fault_id="F3", node_id=None)],
    }
    packs = Packs(binding, spec)
    rows = follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(world.seed))
    assert [(r["__parent"]["line_id"], r["__preset"]["fault_id"]) for r in rows] == [("live", "F1")]
    assert rows[0]["__start"] == datetime(2026, 1, 10)
    assert rows == follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(world.seed))


@pytest.mark.parametrize("via, message", [
    ([], "non-empty list"), ("network.fault.node_id", "non-empty list"),
    ([None], "table.column"), (["network.fault.fault_id"], "foreign key"),
    (["network.dependency.line_id"], "not connected"),
    (["network.fault.node_id"], "to table must reference"),
    (["network.impact.fault_id"], "to table being generated"),
])
def test_invalid_paths_are_rejected_before_generation(via, message):
    _, spec, binding, world = _fixture()
    binding["effects"][0]["via"] = via
    assert any(message in p for p in validate_effects(spec, binding))
    with pytest.raises(ValueError, match=message):
        generate(spec, world, binding)


def test_path_endpoint_must_be_the_target_anchor():
    names, spec, binding, world = _fixture()
    world.volumes[names["impact"]]["per"] = names["fault"]
    with pytest.raises(ValueError, match="target parent"):
        follow_up_skeletons(Packs(binding, spec), names["impact"], {names["fault"]: []}, world, KeyedRandom(7))


def test_before_closure_routes_at_the_contact_time_instead_of_the_exclusive_end():
    names, spec, binding, world = _fixture()
    binding['effects'][0].update(from_time='end', after_hours=[-24, -24])
    data = {names['node']: [_row(node_id='N1')], names['bearer']: [_row(bearer_id='B1')],
            names['line']: [_row(end='2026-01-12', line_id='L1')],
            names['assignment']: [_row(end='2026-01-12', node_id='N1', bearer_id='B1')],
            names['dependency']: [_row(end='2026-01-12', bearer_id='B1', line_id='L1')],
            names['fault']: [_row(start='2026-01-10', end='2026-01-12', fault_id='F1', node_id='N1')]}
    rows = follow_up_skeletons(Packs(binding, spec), names['impact'], data, world, KeyedRandom(7))
    assert len(rows) == 1 and rows[0]['__start'] == datetime(2026, 1, 11)
    assert rows[0]['__parent']['line_id'] == 'L1'
    data[names['dependency']][0]['__end'] = datetime(2026, 1, 11)
    assert follow_up_skeletons(Packs(binding, spec), names['impact'], data, world, KeyedRandom(7)) == []


def test_presets_cannot_replace_the_affected_parent():
    _, spec, binding, _ = _fixture()
    binding["effects"][0]["preset"] = {"line_id": "unrelated"}
    assert any("preset cannot override" in p for p in validate_effects(spec, binding))


def test_missing_required_shared_reference_does_not_pick_an_unrelated_case():
    names, spec, binding, world = _fixture()
    spec["tables"] += spec_from_ddl("CREATE TABLE ops.case_record (case_id STRING PRIMARY KEY)", name="case")["tables"]
    for name, nullable in ((names["fault"], True), (names["impact"], False)):
        table = next(t for t in spec["tables"] if t["name"] == name)
        table["columns"].append({"name": "case_id", "type": "string", "nullable": nullable, "role": "foreign_key"})
        table["foreign_keys"].append({"columns": ["case_id"], "references_table": "ops.case_record", "references_columns": ["case_id"]})
    data = {names["node"]: [_row(node_id="N1")], names["bearer"]: [_row(bearer_id="B1")],
            names["line"]: [_row(line_id="L1")], names["assignment"]: [_row(node_id="N1", bearer_id="B1")],
            names["dependency"]: [_row(bearer_id="B1", line_id="L1")],
            names["fault"]: [_row(start="2026-01-10", fault_id="F1", node_id="N1", case_id=None)],
            "ops.case_record": [_row(case_id="C1"), _row(case_id="C2")]}
    packs = Packs(binding, spec)
    assert follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(7)) == []
    data[names["fault"]][0]["case_id"] = "C1"
    binding["effects"][0]["preset"] = {"case_id": "C2"}
    rows = follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(7))
    assert len(rows) == 1 and rows[0]["__preset"]["case_id"] == "C1"


def test_path_tables_are_generated_before_the_follow_up():
    names, spec, binding, _ = _fixture()
    spec["tables"].reverse()
    order = dependency_order(spec, binding_edges(binding))
    assert all(order.index(names[key]) < order.index(names["impact"])
               for key in ("node", "bearer", "assignment", "line", "dependency", "fault"))


def test_routed_follow_ups_respect_parent_filters_and_configured_delays():
    names, spec, binding, world = _fixture()
    data = {names["node"]: [_row(node_id="N1")], names["bearer"]: [_row(bearer_id="B1")],
            names["line"]: [_row(line_id="L1")], names["assignment"]: [_row(node_id="N1", bearer_id="B1")],
            names["dependency"]: [_row(bearer_id="B1", line_id="L1")],
            names["fault"]: [_row(start="2026-01-10", end="2026-01-12", fault_id="F1", node_id="N1")]}
    packs = Packs(binding, spec)
    assert len(follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(7))) == 1
    world.volumes[names["impact"]]["where"] = {"line_id": ["other"]}
    assert follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(7)) == []
    world.volumes[names["impact"]].pop("where")
    binding["effects"][0]["after_hours"] = [48, 49]
    assert follow_up_skeletons(packs, names["impact"], data, world, KeyedRandom(7)) == []


def test_unfinished_matching_cannot_change_a_dependency_after_routing():
    names, spec, binding, world = _fixture()
    binding["effects"].append({"type": "match", "table": names["assignment"], "column": "node_id",
                               "by": f"{names['line']}.line_id", "map": {"L1": ["N1"]}})
    with pytest.raises(ValueError, match="match effects.*run first"):
        follow_up_skeletons(Packs(binding, spec), names["impact"], {names["fault"]: []}, world, KeyedRandom(7))


@pytest.fixture(scope="module")
def sid_operational_world():
    root = Path(__file__).resolve().parents[1]
    from sid_primitive import primitive_spec
    spec = primitive_spec()  # Isolate routing from the full reference generation recipe.
    # This path exercises fixed access. The convergent example also enables mobile alarms.
    alarm_table = next(t for t in spec["tables"] if t["name"] == "operations.alarm")
    alarm_table["one_of"] = [{"columns": ["radio_cell_id", "access_node_id"], "weights": [0, 1]}]
    binding = draft_binding(spec)
    binding["effects"] = [{
        "type": "follow_up", "from": "operations.alarm", "to": "operations.incident_impact",
        "share": 1.0, "after_hours": [0, 0], "preset": {"impact_type": "outage"},
        "via": ["operations.alarm.access_node_id", "service.service_resource_assignment.access_node_id",
                "service.service_resource_assignment.resource_facing_service_id",
                "service.cfs_rfs_relationship.resource_facing_service_id",
                "service.cfs_rfs_relationship.customer_facing_service_id"]},
        {"type": "follow_up", "from": "operations.incident_impact", "to": "service.service_problem",
         "share": 1.0, "after_hours": [0, 0], "preset": {"problem_category": "no_service"},
         "via": ["operations.incident_impact.customer_facing_service_id"]},
        {"type": "follow_up", "from": "service.service_problem", "to": "operations.trouble_ticket",
         "share": 1.0, "after_hours": [1, 2],
         "preset": {"ticket_type": "technical", "resolution_code": "technician_dispatched", "customer_interaction_id": None},
         "via": ["service.service_problem.customer_facing_service_id", "service.customer_facing_service.product_id",
                 "commercial.product.customer_id"]},
        {"type": "follow_up", "from": "operations.trouble_ticket", "to": "operations.work_order",
         "share": 1.0, "after_hours": [2, 4],
         "preset": {"work_order_type": "repair", "service_order_id": None, "cell_site_id": None},
         "via": ["operations.trouble_ticket.customer_facing_service_id", "service.customer_facing_service.service_address_id"]},
        {"type": "follow_up", "from": "operations.work_order", "to": "operations.appointment",
         "share": 1.0, "after_hours": [2, 4], "preset": {"appointment_status": "completed"}}]
    binding["parameters"] = {"tickets_per_customer_month": 0, "plan_change_share_per_quarter": 0}
    volumes = draft_volumes(spec, 20)
    volumes["operations.incident_impact"] = {"per": "service.customer_facing_service", "mean": 0}
    volumes["service.service_problem"] = {"per": "service.customer_facing_service", "mean": 0}
    volumes["operations.trouble_ticket"] = {"per": "commercial.customer", "mean": 0}
    volumes["operations.work_order"] = {"per": "reference.geographic_address", "mean": 0}
    volumes["operations.appointment"] = {"per": "operations.work_order", "mean": 0}
    # A small shared fixed network makes affected and unaffected services observable in this fixture.
    volumes["network.access_node"] = {"rows": 2}
    # Alarms require live incidents in the test month. Generic sparse events otherwise
    # spread across three years after the reference recipe has been removed.
    volumes["operations.incident"] = {"per": "reference.geographic_area", "via": ["geographic_area_id"], "mean": 1.2, "in_window": True}
    volumes["operations.alarm"] = {"per": "operations.incident", "mean": 4, "in_window": True}
    world = World(seed=5, start=date(2026, 1, 1), end=date(2026, 1, 31), customers=20, churn_share=0, volumes=volumes)
    assert validate_effects(spec, binding) == []
    data = generate(spec, world, binding)
    return spec, binding, world, data


def test_sid_alarm_impacts_care_and_field_work_follow_the_service_dependency_chain(sid_operational_world):
    spec, binding, world, data = sid_operational_world
    impacts = public_rows(data["operations.incident_impact"])
    assert impacts
    alarms = data["operations.alarm"]

    def live(row, at):
        return row["__start"] <= at and (row["__end"] is None or at < row["__end"])

    # Independently enumerate the expected relationship chain from the generated records.
    for impact in impacts:
        matching = [alarm for alarm in alarms if alarm["network_incident_id"] == impact["network_incident_id"]
                    and alarm["__start"] == impact["impact_start"]]
        assert matching, {"impact": impact, "alarms": [a for a in alarms if a["network_incident_id"] == impact["network_incident_id"]]}
        for alarm in matching:
            at = alarm["__start"]
            rfss = {a["resource_facing_service_id"] for a in data["service.service_resource_assignment"]
                    if a["access_node_id"] == alarm["access_node_id"] and live(a, at)}
            if any(link["customer_facing_service_id"] == impact["customer_facing_service_id"]
                   and link["resource_facing_service_id"] in rfss and live(link, at)
                   for link in data["service.cfs_rfs_relationship"]):
                break
        else:
            pytest.fail("incident impact reached a service without an active resource dependency")

    services = {r["customer_facing_service_id"]: r for r in data["service.customer_facing_service"]}
    products = {r["product_id"]: r for r in data["commercial.product"]}
    problems = {r["service_problem_id"]: r for r in data["service.service_problem"]}
    tickets = {r["trouble_ticket_id"]: r for r in data["operations.trouble_ticket"]}
    affected_tickets = [ticket for ticket in tickets.values() if ticket["service_problem_id"] in problems]
    assert problems and affected_tickets
    for ticket in affected_tickets:
        problem = problems[ticket["service_problem_id"]]
        assert ticket["customer_facing_service_id"] == problem["customer_facing_service_id"]
        service = services[ticket["customer_facing_service_id"]]
        assert products[service["product_id"]]["customer_id"] == ticket["customer_id"]
        assert problem["detected_at"] <= ticket["created_at"]

    jobs = {r["work_order_id"]: r for r in data["operations.work_order"]}
    assert jobs and data["operations.appointment"]
    for job in jobs.values():
        ticket = tickets[job["trouble_ticket_id"]]
        assert job["geographic_address_id"] == services[ticket["customer_facing_service_id"]]["service_address_id"]
        assert job["work_order_type"] == "repair" and job["created_at"] >= ticket["created_at"]
    for visit in data["operations.appointment"]:
        assert visit["work_order_id"] in jobs
        assert visit["appointment_status"] == "completed" and visit["arrived_at"] is not None
    again = generate(spec, world, binding)
    for name in ("operations.incident_impact", "service.service_problem", "operations.trouble_ticket",
                 "operations.work_order", "operations.appointment"):
        assert public_rows(data[name]) == public_rows(again[name])


def test_routed_sid_world_passes_all_compiled_checks(sid_operational_world, new_engine):
    from telco_synthetic_data_framework.benchmarks import compile_concept_checks
    from telco_synthetic_data_framework.controls import compile_checks, run_checks

    spec, binding, _, data = sid_operational_world
    engine = new_engine()
    engine.write(spec, data)
    checks = compile_checks(spec, engine.table_ref) + compile_concept_checks(spec, binding, engine.table_ref)
    failures = [(r["check_id"], r["violations"], r["error"]) for r in run_checks(checks, engine.scalar, engine.scalars)
                if r["status"] != "PASS"]
    assert failures == []
