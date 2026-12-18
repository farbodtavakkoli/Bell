"""Compile hard consistency checks from a schema spec, and run them on any SQL engine.

Each check is one SQL query returning a single number: the count of violating rows. The SQL
is Spark SQL with table names resolved by the caller, so the same checks run on Databricks and
on open-source Spark.

Checks come from five places:
- the schema itself: unique keys, required columns, allowed values, ranges, foreign keys;
- ordering inside a row (opened before resolved, issued before due);
- lifecycle across tables, from foreign keys: a child row cannot happen before its parent
  existed or after its parent ended (no usage after a subscription ends, no payment before
  the bill);
- status against end: a completed order has its completion time, and a live row's end is not
  in the past (a warning only);
- approved plain-English rules that an agent compiled to SQL.
"""

from __future__ import annotations

from typing import Any, Callable

from .spec import FINAL_WORDS, end_group, is_final, table_index


TIME_TYPES = {"date", "timestamp"}
PARENT_START_ROLES = ("created_at", "start_time")
PARENT_END_ROLES = ("end_time",)
CHILD_TIME_ROLES = ("created_at", "start_time", "event_time")
# End columns that hold a plan (a requested completion, a quote's expiry), set while the row is live.
PLANNED_END_WORDS = ("requested", "planned", "expected", "scheduled", "target", "due", "valid", "promised", "estimated", "window", "slot")


IDENTIFIER_QUOTES = {"spark": "`", "databricks": "`"}


def _check(check_id: str, kind: str, table: str, sql: str, *, severity: str = "hard", inferred: bool = False,
           description: str, sample_sql: str | None = None) -> dict[str, Any]:
    return {"check_id": check_id, "kind": kind, "table": table, "severity": severity, "inferred": inferred,
            "description": description, "sql": sql, "sample_sql": sample_sql}


def _sql_values(values: list[Any]) -> str:
    return ", ".join(("'" + str(v).replace("'", "''") + "'") if isinstance(v, str) else str(v) for v in values)


def _first_column(table: dict[str, Any], roles: tuple[str, ...]) -> dict[str, Any] | None:
    for role in roles:
        for column in table["columns"]:
            if column.get("role") == role and column["type"] in TIME_TYPES:
                return column
    return None


def compile_checks(
    spec: dict[str, Any], table_ref: Callable[[str], str], *, dialect: str = "spark",
    binding: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """All checks for a completed spec.

    ``table_ref`` turns 'schema.table' into a SQL name; ``dialect`` picks identifier quoting.
    """
    quote = IDENTIFIER_QUOTES[dialect]

    def _q(name: str) -> str:
        return f"{quote}{name}{quote}"

    def _cmp_bare(column: dict[str, Any], other: dict[str, Any]) -> str:
        expression = _q(column["name"])
        return f"CAST({expression} AS DATE)" if "date" in (column["type"], other["type"]) else expression

    def _cmp(alias: str, column: dict[str, Any], other: dict[str, Any]) -> str:
        """Compare by day when either side is a date, so same-day events are not 'after' a date."""
        expression = f"{alias}.{_q(column['name'])}"
        return f"CAST({expression} AS DATE)" if "date" in (column["type"], other["type"]) else expression

    tables = table_index(spec)
    from .reporting_intervals import validate as validate_reporting, compile_contracts as compile_reporting
    reporting_errors = validate_reporting(spec)
    if reporting_errors:
        raise ValueError('reporting intervals: ' + '; '.join(reporting_errors))
    from .contract_terms import validate as validate_terms, compile_contracts as compile_terms
    term_errors = validate_terms(spec, binding if binding is not None else spec.get('generation', {}).get('binding', {}))
    if term_errors:
        raise ValueError('contract terms: ' + '; '.join(term_errors))
    disabled = set(spec.get("disabled_checks", []))
    checks: list[dict[str, Any]] = []
    from .subtype_partitions import compile_contracts as compile_subtype_partitions
    checks.extend(compile_subtype_partitions(spec, binding if binding is not None else
                                            spec.get('generation', {}).get('binding', {}), table_ref))
    from .reference_eligibility import rules as eligibility_rules, validate as validate_eligibility, compile_contracts
    eligibility_binding = binding if binding is not None else spec.get('generation', {}).get('binding', {})
    eligibility_errors = validate_eligibility(spec, eligibility_binding)
    if eligibility_errors:
        raise ValueError('reference eligibility: ' + '; '.join(eligibility_errors))
    from .repair_feedback import validate as validate_feedback, managed as feedback_managed, compile_contracts as compile_feedback
    feedback_errors = validate_feedback(spec, eligibility_binding)
    if feedback_errors:
        raise ValueError('repair feedback: ' + '; '.join(feedback_errors))
    managed_references = {(cfg['table'], cfg['column']) for cfg in eligibility_rules(eligibility_binding)}
    managed_references |= feedback_managed(eligibility_binding)

    for name, table in tables.items():
        ref = table_ref(name)
        pk = table.get("primary_key", [])
        if pk:
            keys = ", ".join(_q(c) for c in pk)
            nulls = " OR ".join(f"{_q(c)} IS NULL" for c in pk)
            checks.append(_check(
                f"pk_unique:{name}", "primary_key", name,
                f"SELECT (SELECT count(*) FROM (SELECT {keys} FROM {ref} GROUP BY {keys} HAVING count(*) > 1) d)"
                f" + (SELECT count(*) FROM {ref} WHERE {nulls}) AS violations",
                description=f"{name}: {', '.join(pk)} is present and unique",
                sample_sql=f"SELECT {keys}, count(*) AS copies FROM {ref} GROUP BY {keys} HAVING count(*) > 1 LIMIT 5",
            ))
        for key in table.get("unique_keys", []):
            keys = ", ".join(_q(column) for column in key)
            present = " AND ".join(f"{_q(column)} IS NOT NULL" for column in key)
            checks.append(_check(
                f"unique:{name}.{'+'.join(key)}", "unique_key", name,
                f"SELECT count(*) AS violations FROM (SELECT {keys} FROM {ref}"
                f" WHERE {present} GROUP BY {keys} HAVING count(*) > 1) d",
                description=f"{name}: {', '.join(key)} is unique when every component is present",
                sample_sql=f"SELECT {keys}, count(*) AS copies FROM {ref} WHERE {present}"
                           f" GROUP BY {keys} HAVING count(*) > 1 LIMIT 5",
            ))
        for column in table["columns"]:
            col = _q(column["name"])
            label = f"{name}.{column['name']}"
            if not column.get("nullable", True) and column["name"] not in pk:
                checks.append(_check(
                    f"not_null:{label}", "required", name,
                    f"SELECT count(*) AS violations FROM {ref} WHERE {col} IS NULL",
                    description=f"{label} is always filled",
                ))
            if column.get("allowed_values"):
                values = ", ".join(
                    ("'" + str(v).replace("'", "''") + "'") if isinstance(v, str) else str(v).lower() if isinstance(v, bool) else str(v)
                    for v in column["allowed_values"]
                )
                checks.append(_check(
                    f"allowed_values:{label}", "allowed_values", name,
                    f"SELECT count(*) AS violations FROM {ref} WHERE {col} IS NOT NULL AND {col} NOT IN ({values})",
                    description=f"{label} is one of {column['allowed_values']}",
                    sample_sql=f"SELECT DISTINCT {col} FROM {ref} WHERE {col} IS NOT NULL AND {col} NOT IN ({values}) LIMIT 5",
                ))
            bounds = []
            if "minimum" in column:
                bounds.append(f"{col} < {column['minimum']}")
            if "maximum" in column:
                bounds.append(f"{col} > {column['maximum']}")
            if bounds:
                checks.append(_check(
                    f"range:{label}", "range", name,
                    f"SELECT count(*) AS violations FROM {ref} WHERE {' OR '.join(bounds)}",
                    description=f"{label} stays within {column.get('minimum', '-inf')}..{column.get('maximum', 'inf')}",
                ))

        for fk in table.get("foreign_keys", []):
            target = tables.get(fk["references_table"])
            if target is None:
                continue
            target_ref = table_ref(fk["references_table"])
            join = " AND ".join(f"p.{_q(pc)} = c.{_q(cc)}" for cc, pc in zip(fk["columns"], fk["references_columns"]))
            present = " AND ".join(f"c.{_q(cc)} IS NOT NULL" for cc in fk["columns"])
            label = f"{name}.{'+'.join(fk['columns'])}"
            checks.append(_check(
                f"fk:{label}->{fk['references_table']}", "foreign_key", name,
                f"SELECT count(*) AS violations FROM {ref} c WHERE {present} AND NOT EXISTS (SELECT 1 FROM {target_ref} p WHERE {join})",
                inferred=bool(fk.get("inferred")),
                description=f"every {label} exists in {fk['references_table']}",
                sample_sql=f"SELECT {', '.join('c.' + _q(cc) for cc in fk['columns'])} FROM {ref} c WHERE {present} AND NOT EXISTS (SELECT 1 FROM {target_ref} p WHERE {join}) LIMIT 5",
            ))

            # Lifecycle: the child happens while the parent exists.
            child_time = _first_column(table, CHILD_TIME_ROLES)
            parent_start = _first_column(target, PARENT_START_ROLES)
            parent_end = _first_column(target, PARENT_END_ROLES)
            if child_time and parent_start:
                checks.append(_check(
                    f"after_parent:{name}.{child_time['name']}>={fk['references_table']}.{parent_start['name']}",
                    "lifecycle", name,
                    f"SELECT count(*) AS violations FROM {ref} c JOIN {target_ref} p ON {join}"
                    f" WHERE {_cmp('c', child_time, parent_start)} < {_cmp('p', parent_start, child_time)}",
                    inferred=True,
                    description=f"{name}.{child_time['name']} is not before its {fk['references_table']}.{parent_start['name']}",
                ))
            if child_time and parent_end and not any((name, column) in managed_references for column in fk['columns']):
                checks.append(_check(
                    f"before_parent_end:{name}.{child_time['name']}<={fk['references_table']}.{parent_end['name']}",
                    "lifecycle", name,
                    f"SELECT count(*) AS violations FROM {ref} c JOIN {target_ref} p ON {join}"
                    f" WHERE p.{_q(parent_end['name'])} IS NOT NULL AND {_cmp('c', child_time, parent_end)} > {_cmp('p', parent_end, child_time)}",
                    inferred=True,
                    description=f"no {name} after its {fk['references_table']}.{parent_end['name']}",
                ))

        # Status against end: a row in a final status has its end; a live row's end is not past.
        # An end named for one outcome (completed_at) is only needed by that outcome's statuses.
        start = _first_column(table, PARENT_START_ROLES + ("event_time",))
        for status in (c for c in table["columns"] if c.get("role") == "status" and c.get("allowed_values")):
            for end in (c for c in table["columns"] if c.get("role") == "end_time" and c["type"] in TIME_TYPES
                        and not any(w in c["name"].lower() for w in PLANNED_END_WORDS)):
                group = end_group(end["name"]) or FINAL_WORDS
                final = [v for v in status["allowed_values"] if is_final(v, group, table=table)]
                live = [v for v in status["allowed_values"] if not is_final(v, table=table)]
                label = f"{name}.{status['name']}"
                if final:
                    checks.append(_check(
                        f"final_has_end:{label}->{end['name']}", "status_end", name,
                        f"SELECT count(*) AS violations FROM {ref} WHERE {_q(status['name'])} IN ({_sql_values(final)})"
                        f" AND {_q(end['name'])} IS NULL",
                        description=f"{name} rows with a final {status['name']} ({', '.join(map(str, final))}) have {end['name']}",
                        sample_sql=f"SELECT {_q(status['name'])}, count(*) AS n FROM {ref} WHERE {_q(status['name'])} IN "
                                   f"({_sql_values(final)}) AND {_q(end['name'])} IS NULL GROUP BY 1",
                    ))
                if live and start:
                    checks.append(_check(
                        f"live_not_ended:{label}->{end['name']}", "status_end", name,
                        f"SELECT count(*) AS violations FROM {ref} WHERE {_q(status['name'])} IN ({_sql_values(live)})"
                        f" AND {_cmp_bare(end, start)} < (SELECT max({_cmp_bare(start, end)}) FROM {ref})",
                        severity="soft",
                        description=f"{name} rows with a live {status['name']} have no {end['name']} before the latest {start['name']}",
                    ))

        types = {c["name"]: c for c in table["columns"]}
        for earlier, later in table.get("temporal_order", []):
            left = _cmp_bare(types[earlier], types[later])
            right = _cmp_bare(types[later], types[earlier])
            checks.append(_check(
                f"order:{name}.{earlier}<={later}", "ordering", name,
                f"SELECT count(*) AS violations FROM {ref} WHERE {_q(earlier)} IS NOT NULL AND {_q(later)} IS NOT NULL AND {left} > {right}",
                description=f"{name}.{earlier} is not after {later}",
            ))

    for rule in spec.get("rules", []):
        if not rule.get("sql") or not rule.get("approved"):
            continue
        sql = rule["sql"]
        for name in tables:
            sql = sql.replace(f"{{table:{name}}}", table_ref(name))
        checks.append(_check(
            f"rule:{rule['rule_id']}", "business_rule", "", f"SELECT count(*) AS violations FROM ({sql}) v",
            severity=rule.get("severity", "hard"), description=rule["description"],
        ))

    # A check can allow rows that are realistic for this business (collections after a
    # disconnect), each with a written reason. The condition names the checked table's columns
    # as c.<column> for reference and lifecycle checks, or bare column names otherwise.
    exceptions = {e["check_id"]: e for e in spec.get("check_exceptions", [])}
    for check in checks:
        exception = exceptions.get(check["check_id"])
        if exception and " WHERE " in check["sql"]:
            check["sql"] = f"{check['sql']} AND NOT ({exception['where']})"
            check["description"] += f" (except: {exception['reason']})"
    for contract in compile_contracts(spec, eligibility_binding, table_ref, quote):
        checks.append(_check(contract['check_id'], 'reference_eligibility', contract['table'],
                             contract['sql'], description=contract['description']))
    for contract in compile_feedback(spec, eligibility_binding, table_ref, quote):
        checks.append(_check(contract['check_id'], 'repair_feedback', contract['table'], contract['sql'],
                             description=contract['description']))
    for contract in compile_reporting(spec, table_ref, quote):
        checks.append(_check(contract['check_id'], 'reporting_interval', contract['table'], contract['sql'],
                             description=contract['description']))
    for contract in compile_terms(spec, table_ref, quote):
        checks.append(_check(contract['check_id'], 'contract_terms', contract['table'], contract['sql'],
                             description=contract['description']))
    from .credit_checks import compile_credit_checks
    for contract in compile_credit_checks(spec, eligibility_binding, table_ref, quote):
        checks.append(_check(contract['check_id'], 'credit_posting', contract['table'], contract['sql'],
                             description=contract['description']))
    return [c for c in checks if c["check_id"] not in disabled]


def run_checks(checks: list[dict[str, Any]], run_scalar: Callable[[str], Any],
               run_many: Callable[[list[str]], list[Any]] | None = None) -> list[dict[str, Any]]:
    """Run each check with ``run_scalar(sql) -> number``; a SQL error is itself a failure.

    ``run_many(sqls) -> numbers`` evaluates many checks per query (much faster on Spark); a batch
    that fails is retried one check at a time so each error is reported against its check.
    """
    values: dict[int, Any] = {}
    if run_many:
        import os
        batch = int(os.environ.get('TELCO_SYNTHETIC_DATA_CHECK_BATCH_SIZE', '40'))
        if batch < 1:
            raise ValueError('check batch size must be a positive integer')
        for start in range(0, len(checks), batch):
            group = list(range(start, min(start + batch, len(checks))))
            try:
                for index, value in zip(group, run_many([checks[i]["sql"] for i in group])):
                    values[index] = value
            except Exception:  # noqa: BLE001 - fall back to one check at a time below
                pass
    results = []
    for index, check in enumerate(checks):
        try:
            violations = int((values[index] if index in values else run_scalar(check["sql"])) or 0)
            error = None
        except Exception as failure:  # noqa: BLE001 - a check that cannot run must not pass
            violations, error = None, str(failure)[:500]
        results.append({
            **{k: check[k] for k in ("check_id", "kind", "table", "severity", "inferred", "description")},
            "violations": violations,
            "status": "ERROR" if error else ("PASS" if violations == 0 else "FAIL"),
            "error": error,
        })
    return results


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    hard = [r for r in results if r["severity"] == "hard"]
    return {
        "checks": len(results),
        "passed": sum(r["status"] == "PASS" for r in results),
        "failed": sum(r["status"] == "FAIL" for r in results),
        "errors": sum(r["status"] == "ERROR" for r in results),
        "hard_failures": sum(r["status"] != "PASS" for r in hard),
        "release_passed": all(r["status"] == "PASS" for r in hard),
    }
