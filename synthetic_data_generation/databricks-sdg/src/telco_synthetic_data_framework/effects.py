"""Cross-table behaviour as settings: the common telco patterns between concepts, without code.

Effects live in ``binding.json`` under ``"effects"``. Three kinds:

``follow_up``: rows of one table cause rows in another (a fault ticket leads to a field visit,
an outage to care contacts from the affected customers, a completed install to an early-life
contact)::

    {"type": "follow_up", "from": "care.ticket", "to": "field.field_visit",
     "where": {"category": ["no_service", "slow_speed"]},
     "share": 0.4, "after_hours": [4, 72], "preset": {"visit_type": "repair"}}

``share`` is the chance per source row, ``after_hours`` the delay from the source row's start
(``"from_time": "end"`` counts from its end and skips rows that have not ended). When the target
table has a foreign key to the source table, the new row is linked to its source and placed while
the source is still open. Otherwise (``"link": false``, or no such key) it goes to the target's
parent rows related to the source: the source's own parent, or every parent under the same
network element, address or account (an outage on a cabinet reaches each household on it, with
``share`` per household). When the target's parent table references the source, the new rows go on
the source's own rows of it (a ported-out product's lines). A new row keeps the source's reference
to any table both reference once (a service problem from an incident's impact keeps the incident).

``scale``: a numeric column grows with a numeric column of a related row::

    {"type": "scale", "table": "usage.daily_usage", "column": "download_gb",
     "by": "product.broadband_plan.download_mbps", "exponent": 0.6}

Each value is multiplied by ``(related value / median related value) ** exponent``, within the
column's minimum and maximum. The related row is found by following foreign keys. With
``"factors": {"business_connectivity": 6.0}`` the related column is a category and each value is
multiplied by its factor; factor scales run as soon as the table is generated, so later tables
(lines, bills) use the new values.

``match``: a row's catalog reference agrees with a related row (a fiber product's service uses a
fiber service specification)::

    {"type": "match", "table": "service.customer_facing_service", "column": "service_specification_id",
     "attribute": "service_type", "by": "product.product_specification.product_line",
     "map": {"mobility": ["mobile_voice", "mobile_data"], "home_internet": ["fiber_broadband", "dsl_broadband"]},
     "among": {"specification_type": ["customer_facing"]}}

For each row, the related ``by`` row is found by following foreign keys; when its value is in
``map``, the row's reference is moved to a referenced row whose ``attribute`` is one of the mapped
values (and that passes ``among``), on sale when the row starts. Without ``attribute``, ``column`` is
a category column of the row itself and takes a mapped value. Values not in ``map`` are left alone.
Optional ``weights`` (``{"fiber_broadband": 0.6, ...}``) set how often each mapped value is chosen;
without them a row already on a mapped value keeps it.

``start_order``: every row of a long-lived table begins with an order (a line is added by an order
placed a little before it starts, with an order item for the line)::

    {"type": "start_order", "from": "product.product", "order": "product.product_order",
     "item": "product.product_order_item", "share": 0.95, "before_hours": [1, 240],
     "preset": {"order_status": "completed"}, "item_preset": {"action": "add", "item_status": "completed"}}

The order goes to the row's owner (its customer) and carries references both tables hold once (the
billing account); the item references the row and carries the same (its offering).

New rows go through the generator like its own rows (other columns filled, keys unique, kept
inside every parent's lifetime), so the compiled checks keep passing.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from math import isfinite
from string import Formatter

from datetime import timedelta
from statistics import median
from typing import Any

from .spec import table_index


def _valid_column_path(tables, table, path):
    if not isinstance(path, str) or table not in tables:
        return False
    first, _, rest = path.partition('.')
    if first not in {c['name'] for c in tables[table]['columns']}:
        return False
    if not rest:
        return True
    fk = next((f for f in tables[table].get('foreign_keys', []) if f['columns'] == [first]), None)
    return bool(fk) and _valid_column_path(tables, fk['references_table'], rest)


def _scalar_match_value(column, value):
    """Keep a mapped scalar in its declared physical type."""
    kind = column['type']
    if kind == 'boolean':
        if str(value).lower() not in {'true', 'false'}:
            raise ValueError('boolean matches require true or false')
        result = str(value).lower() == 'true'
    elif kind in {'int', 'long'}:
        try:
            number = Decimal(str(value))
        except InvalidOperation as error:
            raise ValueError('integer matches require numeric values') from error
        if not number.is_finite():
            raise ValueError('numeric matches require finite values')
        if number != number.to_integral_value():
            raise ValueError('integer matches require integral values')
        bits = 32 if kind == 'int' else 64
        if not -(2 ** (bits - 1)) <= number < 2 ** (bits - 1):
            raise ValueError('integer match is outside physical type bounds')
        result = int(number)
        if result < column.get('minimum', float('-inf')) or result > column.get('maximum', float('inf')):
            raise ValueError('numeric match is outside declared bounds')
    elif kind == 'double' or kind.startswith('decimal'):
        from .generate import _cast
        number = float(value)
        if not isfinite(number):
            raise ValueError('numeric matches require finite values')
        result = _cast(column, number)
        if result < column.get('minimum', float('-inf')) or result > column.get('maximum', float('inf')):
            raise ValueError('numeric match is outside declared bounds')
    else:
        result = str(value)
    if column.get('allowed_values') and result not in column['allowed_values']:
        raise ValueError('scalar match is outside allowed values')
    return result


def validate_effects(spec: dict[str, Any], binding: dict[str, Any] | None) -> list[str]:
    """Problems with the effects in a binding, as messages; empty when they are usable."""
    tables = table_index(spec)
    problems = []
    for i, effect in enumerate((binding or {}).get("effects", [])):
        where = f"effects[{i}]"
        kind = effect.get("type")
        if kind == "follow_up":
            missing = [side for side in ("from", "to") if effect.get(side) not in tables]
            problems += [f"{where}: {side} table {effect.get(side)!r} is not in the spec" for side in missing]
            if missing:
                continue
            if not isinstance(effect.get('preset', {}), dict):
                problems.append(f'{where}: follow-up preset must be an object')
                continue
            columns = {c["name"] for c in tables[effect["from"]]["columns"]}
            problems += [f"{where}: where column {c!r} is not in {effect['from']}" for c in effect.get("where", {}) if not _valid_column_path(tables, effect['from'], c)]
            for path in effect.get("parent_where", {}):
                candidates = [f["references_table"] for f in tables[effect["to"]].get("foreign_keys", [])]
                if not any(_valid_column_path(tables, parent, path) for parent in candidates):
                    problems.append(f"{where}: unknown parent_where path {path!r}")
            if 'parent_where_not' in effect:
                excluded = effect['parent_where_not']
                try:
                    endpoint, _ = _follow_up_path(tables, effect)
                except (KeyError, ValueError):
                    endpoint = None
                    problems.append(f'{where}: parent_where_not requires an explicit valid via path')
                if not isinstance(excluded, dict) or not excluded:
                    problems.append(f'{where}: parent_where_not must be a nonempty object')
                else:
                    for path, values in excluded.items():
                        if endpoint is None or not _valid_column_path(tables, endpoint, path):
                            problems.append(f'{where}: unknown parent_where_not path {path!r}')
                        if not isinstance(values, list) or not values:
                            problems.append(f'{where}: parent_where_not requires nonempty value lists')
            target = {c["name"] for c in tables[effect["to"]]["columns"]}
            problems += [f"{where}: preset column {c!r} is not in {effect['to']}" for c in effect.get("preset", {}) if c not in target]
            if 'numeric_ranges' in effect:
                from .followup_numeric import validate_ranges
                problems.extend(validate_ranges(tables, effect, where))
            share = effect.get("share", 1.0)
            if not 0 <= float(share) <= 1:
                problems.append(f"{where}: share must be between 0 and 1")
            hours = effect.get("after_hours", [0, 24])
            active_hours = effect.get('source_active_hours')
            if 'source_active_hours' in effect and (type(active_hours) not in {int, float} or
                    not __import__('math').isfinite(active_hours) or active_hours < 0):
                problems.append(f'{where}: source_active_hours must be a finite nonnegative number')
            before_ok = effect.get("from_time") == "end"  # contacts before a cancellation: negative hours from the end
            if len(hours) != 2 or float(hours[0]) > float(hours[1]) or (float(hours[0]) < 0 and not before_ok):
                problems.append(f"{where}: after_hours must be [low, high] with low <= high, and low >= 0 unless from_time is end")
            if 'lifetime' in effect or 'fields' in effect:
                from .behavior_record_ownership import validate_lifecycle_mappings
                if (effect.get('lifetime') != 'inherit' or hours != [0, 0]
                        or effect.get('from_time', 'start') != 'start' or 'via' in effect
                        or effect['from'] == effect['to']
                        or _fk(tables[effect['to']], effect['from']) is None):
                    problems.append(f'{where}: inherited follow-up requires a direct source parent and zero delay')
                problems.extend(validate_lifecycle_mappings(tables[effect['to']], effect, where))
                fields = effect.get('fields')
                target_columns = {c['name']: c for c in tables[effect['to']]['columns']}
                if (not isinstance(fields, dict) or set(fields) != {'start', 'end'}
                        or any(fields.get(boundary) not in target_columns or
                               target_columns[fields[boundary]].get('role') not in roles
                               for boundary, roles in [('start', {'start_time', 'created_at'}), ('end', {'end_time'})])):
                    problems.append(f'{where}: inherited follow-up requires explicit lifecycle start and end fields')
                boundaries = set(effect.get('fields', {}).values()) if isinstance(effect.get('fields', {}), dict) else set()
                if boundaries & set(effect.get('preset', {})):
                    problems.append(f'{where}: inherited follow-up boundaries cannot also have presets')
            if "via" in effect:
                try:
                    endpoint, _ = _follow_up_path(tables, effect)
                    parent_fk = _fk(tables[effect["to"]], endpoint)
                    if parent_fk is None:
                        raise ValueError(f"to table must reference path endpoint {endpoint!r}")
                    if set(parent_fk["columns"]) & effect.get("preset", {}).keys():
                        raise ValueError("preset cannot override the path endpoint reference")
                except ValueError as error:
                    problems.append(f"{where}: via {error}")
            if any(key in effect for key in ('numeric_conditions', 'text_templates', 'source_paths', 'parent_paths')):
                problems.extend(_validate_followup_values(tables, effect, where))
            if 'distinct_by' in effect or 'order_by' in effect:
                from .followup_distinct import validate_distinct
                problems.extend(validate_distinct(tables, effect, where))
            if 'latest_available' in effect:
                from .evidence import validate_lookup, validate_outputs
                try:
                    if 'via' not in effect:
                        raise ValueError('latest_available requires an explicit via path')
                    parent, _ = _follow_up_path(tables, effect)
                    problems.extend(validate_lookup(spec, binding, effect['to'], parent, effect['latest_available'], where))
                    problems.extend(validate_outputs(effect, effect['latest_available'], where, tables))
                except ValueError as error:
                    problems.append(f'{where}: {error}')
        elif kind == "scale":
            table, column = effect.get("table"), effect.get("column")
            if effect.get("factors") is not None and not isinstance(effect["factors"], dict):
                problems.append(f"{where}: factors must be {{related value: multiplier}}")
            by_table, _, by_column = str(effect.get("by", "")).rpartition(".")
            if table not in tables or column not in {c["name"] for c in tables[table]["columns"]}:
                problems.append(f"{where}: {table}.{column} is not in the spec")
            if by_table not in tables or by_column not in {c["name"] for c in tables[by_table]["columns"]}:
                problems.append(f"{where}: by {effect.get('by')!r} must be table.column in the spec")
        elif kind == "match":
            table, column = effect.get("table"), effect.get("column")
            by_table, _, by_column = str(effect.get("by", "")).rpartition(".")
            if table not in tables or column not in {c["name"] for c in tables[table]["columns"]}:
                problems.append(f"{where}: {table}.{column} is not in the spec")
                continue
            if by_table not in tables or by_column not in {c["name"] for c in tables[by_table]["columns"]}:
                problems.append(f"{where}: by {effect.get('by')!r} must be table.column in the spec")
            if not effect.get('same_value') and (not isinstance(effect.get("map"), dict) or not effect["map"]):
                problems.append(f"{where}: map must be {{related value: [allowed values]}}")
            if not effect.get('attribute') and isinstance(effect.get('map'), dict):
                output = next(c for c in tables[table]['columns'] if c['name'] == column)
                for values in effect['map'].values():
                    if not isinstance(values, list) or not values:
                        problems.append(f'{where}: scalar match choices must be nonempty lists')
                        continue
                    for value in values:
                        try:
                            _scalar_match_value(output, value)
                        except (TypeError, ValueError, OverflowError) as error:
                            problems.append(f'{where}: {error}')
            if 'fill_absent' in effect and type(effect['fill_absent']) is not bool:
                problems.append(f'{where}: fill_absent must be boolean')
            if effect.get('on_missing', 'preserve') not in ('preserve', 'null', 'error'):
                problems.append(f'{where}: on_missing must be preserve, null or error')
            if ('fill_absent' in effect or 'on_missing' in effect) and not effect.get('attribute'):
                problems.append(f'{where}: fill_absent and on_missing require a foreign-key attribute match')
            if 'history_match' in effect and ('fill_absent' in effect or 'on_missing' in effect):
                problems.append(f'{where}: fill_absent and on_missing cannot combine with history_match')
            if effect.get('on_missing') == 'null' and not next(
                    c for c in tables[table]['columns'] if c['name'] == column).get('nullable', True):
                problems.append(f'{where}: on_missing null requires a nullable output column')
            if effect.get("attribute"):
                fk = next((f for f in tables[table].get("foreign_keys", []) if f["columns"] == [column]), None)
                target = tables.get(fk["references_table"]) if fk else None
                names = {c["name"] for c in target["columns"]} if target else set()
                if target is None:
                    problems.append(f"{where}: {column} must be a foreign key when attribute is set")
                elif not _valid_column_path(tables, fk['references_table'], effect['attribute']):
                    problems.append(f"{where}: attribute {effect['attribute']!r} is not in {fk['references_table']}")
                else:
                    problems += [f"{where}: among column {c!r} is not in {fk['references_table']}" for c in effect.get("among", {}) if c not in names]
            if 'history_match' in effect:
                problems.extend(_validate_history_match(tables, effect, where))
        elif kind == "start_order":
            missing = [side for side in ("from", "order", "item") if effect.get(side) not in tables]
            problems += [f"{where}: {side} table {effect.get(side)!r} is not in the spec" for side in missing]
            if missing:
                continue
            if _fk(tables[effect["item"]], effect["order"]) is None or _fk(tables[effect["item"]], effect["from"]) is None:
                problems.append(f"{where}: item must reference both the order and the from table")
            for side, key in (("order", "preset"), ("item", "item_preset")):
                names = {c["name"] for c in tables[effect[side]]["columns"]}
                problems += [f"{where}: {key} column {c!r} is not in {effect[side]}" for c in effect.get(key, {}) if c not in names]
            from .start_order_routes import validate_route
            problems.extend(validate_route(tables, effect, where))
            hours = effect.get("before_hours", [1, 72])
            if len(hours) != 2 or not 0 <= float(hours[0]) <= float(hours[1]):
                problems.append(f"{where}: before_hours must be [low, high] with 0 <= low <= high")
        else:
            problems.append(f"{where}: type must be follow_up, scale, match or start_order, not {kind!r}")
    return problems


def effect_edges(binding: dict[str, Any] | None) -> list[tuple[str, str]]:
    """A follow-up's target is generated after its source."""
    edges = [(e["to"], e["from"]) for e in (binding or {}).get("effects", []) if e.get("type") == "follow_up"]
    edges += [(e["order"], e["from"]) for e in (binding or {}).get("effects", []) if e.get("type") == "start_order"]
    for effect in (binding or {}).get("effects", []):
        if effect.get('type') == 'match' and 'history_match' in effect:
            edges.append((effect['table'], effect['by'].rpartition('.')[0]))
        if effect.get("type") == "scale" and effect.get("factors"):
            by_table, _, _ = effect["by"].rpartition(".")
            if by_table != effect["table"]:
                edges.append((effect["table"], by_table))
        if effect.get("type") == "follow_up":
            for hop in effect.get("via", []):
                table, _, _ = hop.rpartition(".")
                edges.append((effect["to"], table))
    for effect in (binding or {}).get("effects", []):
        if effect.get("type") == "start_order" and "via" in effect:
            from .start_order_routes import route_dependencies
            edges.extend(route_dependencies(effect))
    path_columns = {hop for effect in (binding or {}).get("effects", [])
                    if effect.get("type") in {"follow_up", "start_order"} for hop in effect.get("via", [])}
    for effect in (binding or {}).get("effects", []):
        if effect.get("type") == "match" and f"{effect['table']}.{effect['column']}" in path_columns:
            by_table, _, _ = effect["by"].rpartition(".")
            edges.append((effect["table"], by_table))
    return edges


def _fk(table: dict[str, Any], target: str) -> dict[str, Any] | None:
    return next((fk for fk in table.get("foreign_keys", []) if fk["references_table"] == target), None)


def _matches(row: dict[str, Any], where: dict[str, Any]) -> bool:
    for column, allowed in where.items():
        values = allowed if isinstance(allowed, list) else [allowed]
        if row.get(column) not in values and str(row.get(column)) not in {str(v) for v in values}:
            return False
    return True


def _follow_up_path(tables: dict[str, Any], effect: dict[str, Any]) -> tuple[str, list[tuple[str, str, str]]]:
    """Resolve an explicit walk over single-column foreign keys in either direction."""
    path = effect["via"]
    if not isinstance(path, list) or not path:
        raise ValueError("must be a non-empty list of foreign keys named table.column")
    current = effect["from"]
    steps = []
    for hop in path:
        if not isinstance(hop, str):
            raise ValueError("steps must be foreign keys named table.column")
        table, _, column = hop.rpartition(".")
        fks = [fk for fk in tables.get(table, {}).get("foreign_keys", []) if fk["columns"] == [column]]
        if len(fks) != 1 or len(fks[0]["references_columns"]) != 1:
            raise ValueError(f"step {hop!r} must identify one single-column foreign key")
        fk = fks[0]
        parent, parent_column = fk["references_table"], fk["references_columns"][0]
        if current == table:
            steps.append((column, parent, parent_column))
            current = parent
        elif current == parent:
            steps.append((parent_column, table, column))
            current = table
        else:
            raise ValueError(f"step {hop!r} is not connected to {current!r}")
        if current == effect["to"] or table == effect["to"]:
            raise ValueError("must traverse existing rows, not the to table being generated")
    return current, steps


def _path_parents(packs, data, effect, parent_table, world):
    """Find distinct endpoints through relationships valid at the source event's time."""
    endpoint, steps = _follow_up_path(packs.tables, effect)
    if endpoint != parent_table:
        raise ValueError(f"follow_up via ends at {endpoint!r}, but target parent is {parent_table!r}; "
                         "set the target volume's per or bound concept parent to the path endpoint")
    pending_matches = [i for i, item in enumerate(packs.binding.get("effects", []))
                       if item.get("type") == "match" and f"{item['table']}.{item['column']}" in effect["via"]
                       and i not in packs.__dict__.get("_matched", set())]
    if pending_matches:
        raise ValueError(f"follow_up via requires match effects {pending_matches} to run first; check for dependency cycles")
    indexed = []
    for source_column, table, target_column in steps:
        if table not in data:
            raise ValueError(f"follow_up via needs {table!r} generated before {effect['to']!r}; check for dependency cycles")
        groups = {}
        for row in data.get(table, []):
            value = row.get(target_column)
            if value is not None:
                groups.setdefault(value, []).append(row)
        indexed.append((source_column, groups))

    volume = (world.volumes or {}).get(effect["to"]) or {}
    from .volume_filters import validate_where_not
    validate_where_not(packs.tables, endpoint, volume)

    def parents(source, at):
        rows = [source]
        for column, groups in indexed:
            found = {}
            for row in rows:
                value = row.get(column)
                for candidate in groups.get(value, []) if value is not None else []:
                    if candidate["__start"] <= at and (candidate["__end"] is None or at < candidate["__end"]):
                        found.setdefault(id(candidate), candidate)
            rows = list(found.values())
            if not rows:
                break
        where, excluded = volume.get('where') or {}, volume.get('where_not') or {}
        return [row for row in rows if all(
            str(_path_value(packs, data, endpoint, row, path)) in {str(v) for v in values}
            for path, values in where.items()) and all(
            str(_path_value(packs, data, endpoint, row, path)) not in {str(v) for v in values}
            for path, values in excluded.items())]
    return parents


def _path_column(tables, table, path):
    for index, name in enumerate(path.split('.')):
        column = next((c for c in tables[table]['columns'] if c['name'] == name), None)
        if column is None:
            return None
        if index == len(path.split('.')) - 1:
            return column
        fk = next((f for f in tables[table].get('foreign_keys', []) if f['columns'] == [name]), None)
        if fk is None:
            return None
        table = fk['references_table']


def _validate_followup_values(tables, effect, where):
    errors = []
    try:
        if 'via' not in effect:
            raise ValueError('follow-up mapped values require an explicit via path')
        parent, _ = _follow_up_path(tables, effect)
    except ValueError as error:
        return [f'{where}: {error}']
    source, target = effect['from'], tables[effect['to']]
    from .followup_values import validate_copies
    errors.extend(validate_copies(tables, effect, parent, where))
    numeric = {'int', 'long', 'bigint', 'double', 'float', 'decimal'}
    conditions = effect.get('numeric_conditions', [])
    if not isinstance(conditions, list):
        errors.append(f'{where}: numeric_conditions must be a list')
        conditions = []
    for condition in conditions:
        if (not isinstance(condition, dict) or not isinstance(condition.get('operator'), str)
                or condition.get('operator') not in {'gte', 'lt'}):
            errors.append(f'{where}: numeric_conditions require source, parent and operator gte or lt')
            continue
        for table, side in [(source, 'source'), (parent, 'parent')]:
            path = condition.get(side)
            col = _path_column(tables, table, path) if isinstance(path, str) else None
            if col is None or col['type'].lower().split('(')[0] not in numeric:
                errors.append(f'{where}: numeric_conditions {side} path must resolve to a numeric column')
    templates = effect.get('text_templates', {})
    if not isinstance(templates, dict):
        errors.append(f'{where}: text_templates must be an object')
        templates = {}
    protected = set(target.get('primary_key', [])) | {c for f in target.get('foreign_keys', []) for c in f['columns']}
    for output, cfg in templates.items():
        column = next((c for c in target['columns'] if c['name'] == output), None)
        if column is None or column['type'] != 'string' or output in protected:
            errors.append(f'{where}: text_templates output must be a non-key string column')
        if not isinstance(cfg, dict) or not isinstance(cfg.get('template'), str) or not cfg['template'].strip():
            errors.append(f'{where}: text_templates require a nonempty template')
            continue
        keys = set()
        for table, side in [(source, 'source_paths'), (parent, 'parent_paths')]:
            paths = cfg.get(side, {})
            if not isinstance(paths, dict):
                errors.append(f'{where}: text_templates {side} must be an object')
                continue
            if keys & paths.keys():
                errors.append(f'{where}: text_templates variable names must be unique')
            keys.update(paths)
            for key, path in paths.items():
                if not isinstance(key, str) or not key.isidentifier() or not isinstance(path, str) or _path_column(tables, table, path) is None:
                    errors.append(f'{where}: invalid text_templates variable or mapped path')
        try:
            parsed = list(Formatter().parse(cfg['template']))
            fields = {field for _, field, _, _ in parsed if field is not None}
            if fields != keys or any(field is not None and (not field.isidentifier() or fmt or conversion)
                                     for _, field, fmt, conversion in parsed):
                raise ValueError('use exactly the mapped variable names without attributes, conversions or formats')
        except ValueError as error:
            errors.append(f'{where}: invalid text_templates template: {error}')
    return errors


def follow_up_skeletons(packs, name: str, data, world, rng) -> list[dict[str, Any]]:
    """Skeletons for every follow_up effect whose target is ``name``."""
    tables = packs.tables
    out: list[dict[str, Any]] = []
    for e_index, effect in enumerate(packs.binding.get("effects", [])):
        if effect.get("type") != "follow_up" or effect.get("to") != name or effect["from"] not in data:
            continue
        source_name, target = effect["from"], tables[name]
        sources = data[source_name]
        distinct = 'distinct_by' in effect
        distinct_candidates = []
        link = _fk(target, source_name) if effect.get("link", True) else None
        parent_table = _anchor(packs, name, world)
        if distinct:
            from .followup_distinct import identity, prevalidate_identities
            prevalidate_identities(tables[source_name], sources)
            prevalidate_identities(tables[parent_table], data[parent_table])
        path_parents = _path_parents(packs, data, effect, parent_table, world) if "via" in effect else None
        low, high = (float(h) for h in effect.get("after_hours", [0, 24]))
        share = float(effect.get("share", 1.0))
        preset_values = dict(effect.get("preset", {}))
        from_end = effect.get("from_time", "start") == "end"
        fan_out = _fan_out(packs, data, source_name, parent_table) if (path_parents is None and link is None and parent_table) else None
        children = _children(packs, data, source_name, name, parent_table, world) if path_parents is None and link is None else None
        carry = _carried(packs, source_name, name, parent_table, link)
        required = {c["name"] for c in target["columns"] if not c.get("nullable", True)}
        for s_index, source in enumerate(sources):
            source_token = identity(tables[source_name], source) if distinct else s_index
            if not all(str(_path_value(packs, data, source_name, source, col)) in {str(v) for v in (values if isinstance(values, list) else [values])}
                       for col, values in effect.get("where", {}).items()):
                continue
            if path_parents is not None and any(child in required and source.get(column) is None for child, column in carry):
                continue  # a missing incident reference cannot become a randomly chosen incident
            base = source["__end"] if from_end else source["__start"]
            if base is None:
                continue
            if effect.get("in_window"):
                base = max(base, world.start_ts)
            # A contact before closure must traverse relationships while they still exist.
            # Use one scheduled time for this source's routed end-relative follow-ups.
            routed_time = (base + timedelta(hours=low + (high - low) * rng.uniform(
                "effect-delay", e_index, source_token, 0))) if path_parents is not None and from_end else None
            if path_parents is not None:
                parents = path_parents(source, routed_time if routed_time is not None else base)
            elif children is not None:
                # The parent table hangs from the source: the source's own rows (a ported-out
                # product's lines), only those the target's volume allows.
                parents = children(source)
            elif fan_out is not None:
                # The source's own owner first (a cancelled line's customer); fan out only when it has
                # none (an outage reaches every household on the element).
                own = packs.owner(data, source, source_name, parent_table, depth=6)
                parents = [own] if own is not None else fan_out(source)
            else:
                parents = [_related_parent(packs, data, source, source_name, parent_table, rng, (e_index, s_index))]
            for p_index, parent in enumerate(parents):
                parent_token = identity(tables[parent_table], parent) if distinct else p_index
                if not all(str(_path_value(packs, data, parent_table, parent, col)) in {str(v) for v in values}
                       for col, values in effect.get("parent_where", {}).items()):
                    continue
                if any(str(_path_value(packs, data, parent_table, parent, col)) in {str(v) for v in values}
                       for col, values in effect.get('parent_where_not', {}).items()):
                    continue
                conditions_met = True
                for condition in effect.get('numeric_conditions', []):
                    left = _path_value(packs, data, source_name, source, condition['source'])
                    right = _path_value(packs, data, parent_table, parent, condition['parent'])
                    if (type(left) not in {int, float, Decimal} or type(right) not in {int, float, Decimal}
                            or not isfinite(left) or not isfinite(right)):
                        conditions_met = False
                        break
                    left, right = Decimal(str(left)), Decimal(str(right))
                    if not (left >= right if condition['operator'] == 'gte' else left < right):
                        conditions_met = False
                        break
                if not conditions_met:
                    continue
                if not distinct and rng.uniform("effect", e_index, s_index, p_index) >= share:
                    continue
                at = routed_time if routed_time is not None else base + timedelta(
                    hours=low + (high - low) * rng.uniform("effect-delay", e_index, source_token, parent_token))
                if 'source_active_hours' in effect:
                    through = at + timedelta(hours=effect['source_active_hours'])
                    if at < source['__start'] or source['__end'] is not None and through >= source['__end']:
                        continue
                if link is not None and source["__end"] is not None and at >= source["__end"]:
                    if path_parents is not None:
                        continue  # preserve the configured delay instead of moving a routed event
                    # A linked follow-up happens while its source is open (a repair visit before
                    # the ticket is resolved).
                    span = (source["__end"] - source["__start"]).total_seconds()
                    at = source["__start"] + timedelta(seconds=span * rng.uniform("effect-inside", e_index, source_token, parent_token))
                if at > world.end_ts:
                    continue
                preset = dict(preset_values)
                if link is not None:
                    for child_col, parent_col in zip(link["columns"], link["references_columns"]):
                        preset[child_col] = source[parent_col]
                for child_col, source_col in carry:
                    if path_parents is not None:
                        preset[child_col] = source.get(source_col)
                    elif source.get(source_col) is not None:
                        preset.setdefault(child_col, source.get(source_col))
                if 'source_paths' in effect or 'parent_paths' in effect:
                    from .followup_values import copy_values
                    if not copy_values(packs, data, effect, parent_table, source, parent, preset, at, world.end_ts):
                        continue
                evidence_receipt = None
                if 'latest_available' in effect:
                    from .evidence import apply_lookup, bind_context
                    diagnostics = packs.__dict__.setdefault('evidence_diagnostics', {})
                    evidence_receipt = apply_lookup(effect['latest_available'], data, at,
                            lambda path: _path_value(packs, data, parent_table, parent, path),
                            preset, diagnostics, f'{name}:effect[{e_index}]', tables,
                            packs.__dict__.setdefault('evidence_indexes', {}), name)
                    if evidence_receipt is None:
                        continue
                    context_fk = _fk(target, parent_table)
                    bind_context(evidence_receipt, effect['latest_available'], parent_table, parent,
                                 zip(context_fk['columns'], context_fk['references_columns']), tables)
                if effect.get('numeric_ranges'):
                    from .followup_numeric import sample_ranges
                    sample_ranges({c['name']: c for c in target['columns']}, effect['numeric_ranges'],
                                  rng, (e_index, source_token, parent_token), preset)
                text_ok = True
                for output, template in effect.get('text_templates', {}).items():
                    values = {key: _path_value(packs, data, source_name, source, path)
                              for key, path in template.get('source_paths', {}).items()}
                    values.update({key: _path_value(packs, data, parent_table, parent, path)
                                   for key, path in template.get('parent_paths', {}).items()})
                    if any(value is None for value in values.values()):
                        text_ok = False
                        break
                    preset[output] = template['template'].format_map(values)
                if not text_ok:
                    continue
                copied = set(effect.get('source_paths', {})) | set(effect.get('parent_paths', {}))
                copied_end = next((preset.get(c['name']) for c in target['columns']
                    if c.get('role') == 'end_time' and c['name'] in copied), None)
                if copied_end is not None:
                    from .behavior_records import _temporal_preset
                    copied_end = _temporal_preset(copied_end, 'timestamp')
                row = {"__parent": parent, "__start": at, "__preset": preset, "__i": f"fx{e_index}.{source_token}.{parent_token}",
                            **({'__end': copied_end} if copied_end is not None else {}),
                            **({'__meta': {'evidence_receipt': evidence_receipt}} if evidence_receipt is not None else {}),
                            **({"__fixed_start": True} if path_parents is not None else {})}
                if effect.get('lifetime') == 'inherit':
                    if parent_table != source_name or parent is not source:
                        raise ValueError('inherited follow-up requires its direct source as the target anchor')
                    from .behavior_records import inherited_lifecycle, _temporal_preset
                    row['__end'] = source.get('__end')
                    for boundary, instant in [('start', at), ('end', row['__end'])]:
                        column = effect['fields'][boundary]
                        kind = next(c['type'] for c in target['columns'] if c['name'] == column)
                        preset[column] = None if instant is None else _temporal_preset(instant, kind)
                    row.setdefault('__meta', {})['records_lifecycle'] = inherited_lifecycle(
                        target, effect, preset, at, row['__end'])
                    row['__meta']['followup_inherited'] = True
                if distinct:
                    distinct_candidates.append((row, source_token, parent_token))
                else:
                    out.append(row)
        if distinct:
            from .followup_distinct import select
            out.extend(select(distinct_candidates, effect, e_index, rng))
    return out


def _single_fks(table: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Single-column references by the table they point at, for tables referenced only once."""
    counts: dict[str, int] = {}
    for fk in table.get("foreign_keys", []):
        counts[fk["references_table"]] = counts.get(fk["references_table"], 0) + 1
    return {fk["references_table"]: fk for fk in table.get("foreign_keys", [])
            if len(fk["columns"]) == 1 and counts[fk["references_table"]] == 1}


def _carried(packs, source_name: str, target_name: str, parent_table: str | None, link) -> list[tuple[str, str]]:
    """Target columns copied from the source: references to a table both point at (a service
    problem raised from an incident's impact keeps that incident). Not the target's parent, which
    is chosen separately, and not the link to the source itself."""
    source_fks = _single_fks(packs.tables[source_name])
    out = []
    for ref, fk in _single_fks(packs.tables[target_name]).items():
        if ref in (parent_table, source_name, target_name) or ref not in source_fks or (link is not None and fk is link):
            continue
        out.append((fk["columns"][0], source_fks[ref]["columns"][0]))
    return out


def _path_value(packs, data, table_name: str, row: dict[str, Any] | None, path: str) -> Any:
    """A column of the row or of a row it references (``service_specification_id.service_type``)."""
    first, _, rest = path.partition(".")
    if row is None or not rest:
        return None if row is None else row.get(first)
    fk = next((f for f in packs.tables[table_name].get("foreign_keys", []) if f["columns"] == [first]), None)
    if fk is None or fk["references_table"] not in data:
        return None
    return _path_value(packs, data, fk["references_table"], packs._row(data, fk["references_table"], row.get(first)), rest)


def _children(packs, data, source_name: str, target_name: str, parent_table: str | None, world):
    """When the target's parent table references the source table, a function giving the source's
    own rows of that table that the target's volume ``where`` allows. None otherwise."""
    if parent_table is None or parent_table == source_name:
        return None
    fk = _fk(packs.tables[parent_table], source_name)
    if fk is None or len(fk["columns"]) != 1:
        return None
    where = ((world.volumes or {}).get(target_name) or {}).get("where") or {}
    groups: dict[Any, list[dict[str, Any]]] = {}
    for row in data.get(parent_table, []):
        if all(str(_path_value(packs, data, parent_table, row, path)) in {str(v) for v in values} for path, values in where.items()):
            groups.setdefault(row.get(fk["columns"][0]), []).append(row)
    key_col = fk["references_columns"][0]
    return lambda source: groups.get(source.get(key_col), [])


def _anchor(packs, name: str, world) -> str | None:
    """The parent table the generator hangs this table's rows from."""
    bound = packs.parent_table(name)
    if bound:
        return bound
    volume = (world.volumes or {}).get(name, {})
    return volume.get("per")


def _related_parent(packs, data, source, source_name, parent_table, rng, key) -> dict[str, Any] | None:
    if parent_table is None:
        return None
    if source_name == parent_table:
        return source
    found = packs.owner(data, source, source_name, parent_table)
    if found is not None:
        return found
    rows = data.get(parent_table, [])
    alive = [r for r in rows if r["__start"] <= source["__start"] and (r["__end"] is None or r["__end"] >= source["__start"])] or rows
    return alive[int(rng.uniform("effect-parent", *key) * len(alive))] if alive else None


def _fan_out(packs, data, source_name, parent_table):
    """When the source does not belong to one parent: every parent that shares an ancestor with
    the source (an outage's cabinet and the households on it). None when there is no such ancestor."""
    source_table = packs.tables[source_name]
    for fk in source_table.get("foreign_keys", []):
        ancestor = fk["references_table"]
        if ancestor == parent_table:
            return None  # the source has one parent of that table; no fan-out
        groups: dict[Any, list[dict[str, Any]]] = {}
        key_col = fk["references_columns"][0]
        for parent in data.get(parent_table, []):
            owner = packs.owner(data, parent, parent_table, ancestor)
            if owner is not None:
                groups.setdefault(owner[key_col], []).append(parent)
        if not groups:
            # Through a table that references both (a customer is on a beam through the service
            # that runs on it).
            for link_name, rows in data.items():
                if link_name in (source_name, parent_table) or link_name not in packs.tables or _fk(packs.tables[link_name], ancestor) is None:
                    continue
                seen: set[tuple[Any, int]] = set()
                for row in rows:
                    owner = packs.owner(data, row, link_name, ancestor)
                    parent = packs.owner(data, row, link_name, parent_table)
                    if owner is not None and parent is not None and (owner[key_col], id(parent)) not in seen:
                        seen.add((owner[key_col], id(parent)))
                        groups.setdefault(owner[key_col], []).append(parent)
                if groups:
                    break
        if groups:
            column = fk["columns"][0]
            return lambda source, groups=groups, column=column: [
                p for p in groups.get(source.get(column), [])
                if p["__start"] <= source["__start"] and (p["__end"] is None or p["__end"] >= source["__start"])]
    return None


def _history_match_paths(tables, effect):
    cfg, source = effect['history_match'], effect['table']
    history, _, value = effect['by'].rpartition('.')
    target = next(f['references_table'] for f in tables[source]['foreign_keys']
                  if f['columns'] == [effect['column']])
    return [(source, cfg.get('source')), (source, cfg.get('time_column')),
            (history, cfg.get('entity')), (history, value),
            (history, cfg.get('start')), (history, cfg.get('end')),
            (target, effect['attribute']),
            *[(target, path) for path in cfg.get('target_interval', {}).values()],
            *[(target, column) for column in effect.get('among', {})]]


def _mapped_columns(tables, table, path):
    """Every column read along a validated single-reference path."""
    if not _valid_column_path(tables, table, path):
        return []
    result = []
    parts = path.split('.')
    for index, column in enumerate(parts):
        result.append((table, column))
        if index < len(parts) - 1:
            table = next(f['references_table'] for f in tables[table]['foreign_keys']
                         if f['columns'] == [column])
    return result


def history_match_references(packs):
    """Historical context references that ordinary reconciliation must preserve."""
    protected = set()
    for index, effect in enumerate(packs.binding.get('effects', [])):
        if (effect.get('type') != 'match' or 'history_match' not in effect or
                index not in packs.__dict__.get('_matched', set())):
            continue
        for table, path in _history_match_paths(packs.tables, effect):
            for name, column in _mapped_columns(packs.tables, table, path):
                if any(f['columns'] == [column] for f in packs.tables[name].get('foreign_keys', [])):
                    protected.add((name, column))
    return protected


def _validate_history_match(tables, effect, where):
    """Validate public interval mappings for an optional historical catalog match."""
    cfg, errors = effect['history_match'], []
    here = f'{where}: history_match'
    if not isinstance(cfg, dict):
        return [f'{here} must be an object']
    required = {'source', 'entity', 'start', 'end', 'time_column', 'target_interval'}
    if required - cfg.keys() or cfg.keys() - required - {'allow_null_attribute', 'unmatched'}:
        errors.append(f'{here} requires {sorted(required)} and only documented options')
    source = effect['table']
    if not tables[source].get('primary_key'):
        errors.append(f'{here}: event table {source} requires a nonempty public primary_key')
    history, _, value = str(effect.get('by', '')).rpartition('.')
    fk = next((f for f in tables[source].get('foreign_keys', [])
               if f['columns'] == [effect['column']] and len(f['references_columns']) == 1), None)
    if not effect.get('same_value') or not effect.get('attribute') or fk is None:
        return errors + [f'{here} requires same_value and a single-column foreign-key attribute match']
    if 'map' in effect or 'weights' in effect:
        errors.append(f'{here} uses exact history values and does not accept map or weights')
    target = fk['references_table']

    def field(table, path):
        if not _valid_column_path(tables, table, path):
            errors.append(f'{here}: unknown mapped path {table}.{path}')
            return None
        first, _, rest = path.partition('.')
        if rest:
            link = next(f for f in tables[table]['foreign_keys'] if f['columns'] == [first])
            target_key = tables[link['references_table']].get('primary_key', [])
            if len(target_key) != 1 or link.get('references_columns') != target_key:
                errors.append(f'{here}: mapped path {table}.{path} must traverse a reference to '
                              f"{link['references_table']}'s single-column primary key")
                return None
            return field(link['references_table'], rest)
        return next(c for c in tables[table]['columns'] if c['name'] == first)

    left, right = field(history, cfg.get('entity')), field(source, cfg.get('source'))
    if left and right and left['type'] != right['type']:
        errors.append(f'{here}: entity and source must have equal types')
    left, right = field(history, value), field(target, effect['attribute'])
    if left and right and left['type'] != right['type']:
        errors.append(f'{here}: history value and target attribute must have equal types')
    clock = field(source, cfg.get('time_column'))
    interval = cfg.get('target_interval')
    if not isinstance(interval, dict) or set(interval) != {'start', 'end'}:
        errors.append(f'{here}: target_interval requires start and end paths')
        interval = {}
    for table, path in [(history, cfg.get('start')), (history, cfg.get('end')),
                        *[(target, path) for path in interval.values()]]:
        column = field(table, path)
        if column and column['type'] not in {'date', 'timestamp'}:
            errors.append(f'{here}: interval paths must be date or timestamp')
    if clock and clock['type'] not in {'date', 'timestamp'}:
        errors.append(f'{here}: time_column must be date or timestamp')
    if not isinstance(cfg.get('allow_null_attribute', False), bool):
        errors.append(f'{here}: allow_null_attribute must be a boolean')
    if cfg.get('unmatched', 'error') not in ('error', 'null'):
        errors.append(f'{here}: unmatched must be error or null')
    output = field(source, effect['column'])
    if cfg.get('unmatched') == 'null' and output and not output.get('nullable', True):
        errors.append(f'{here}: unmatched null requires a nullable output')
    if not errors:
        context = {column for table, path in _history_match_paths(tables, effect)
                   for column in _mapped_columns(tables, table, path)}
        if (source, effect['column']) in context:
            errors.append(f'{here}: historical context cannot read the matched output reference')
    return errors


def _history_match_candidates(packs, data, effect):
    """Resolve public historical eligibility without changing rows."""
    from collections import defaultdict
    from datetime import date, datetime
    from .reference_eligibility import _time

    cfg, table = effect['history_match'], effect['table']
    history, _, value = effect['by'].rpartition('.')
    fk = next(f for f in packs.tables[table]['foreign_keys'] if f['columns'] == [effect['column']])
    target, key = fk['references_table'], fk['references_columns'][0]

    def interval(table, row, start_path, end_path):
        start = _time(_path_value(packs, data, table, row, start_path))
        raw_end = _path_value(packs, data, table, row, end_path)
        end = _time(raw_end)
        if ((isinstance(raw_end, date) and not isinstance(raw_end, datetime)) or
                isinstance(raw_end, str) and len(raw_end) == 10):
            end += timedelta(days=1)
        if start is None or end is not None and end <= start:
            raise ValueError(f'history_match {table}: missing or invalid public interval')
        return start, end

    versions = defaultdict(list)
    for row in data[history]:
        start, end = interval(history, row, cfg['start'], cfg['end'])
        versions[_path_value(packs, data, history, row, cfg['entity'])].append((start, end, row))
    choices = []
    for row in data[target]:
        if not _matches(row, effect.get('among', {})):
            continue
        start, end = interval(target, row, cfg['target_interval']['start'], cfg['target_interval']['end'])
        choices.append((start, end, row, _path_value(packs, data, target, row, effect['attribute'])))
    for row in data[table]:
        at = _time(_path_value(packs, data, table, row, cfg['time_column']))
        if at is None:
            raise ValueError(f'history_match {table}: missing public event time')
        entity = _path_value(packs, data, table, row, cfg['source'])
        if entity is None:
            raise ValueError(f'history_match {table}: source identity is missing')
        active = [version for start, end, version in versions.get(entity, [])
                  if start <= at and (end is None or at < end)]
        if len(active) != 1:
            raise ValueError(f'history_match {table}: expected one effective history for {entity!r}, found {len(active)}')
        wanted = _path_value(packs, data, history, active[0], value)
        if wanted is None:
            raise ValueError(f'history_match {table}: effective history value is missing')
        pool = [candidate for start, end, candidate, attribute in choices
                if start <= at and (end is None or at < end) and
                (attribute == wanted or attribute is None and cfg.get('allow_null_attribute', False))]
        yield row, entity, at, pool, key


def _apply_history_match(packs, data, rng, effect, index):
    """Choose a reference from public event-time context without moving the event."""
    cfg, table = effect['history_match'], effect['table']
    keys = packs.tables[table].get('primary_key', [])
    if not keys:
        raise ValueError(f'history_match {table}: event table requires a nonempty public primary_key')
    identities, seen = {}, set()
    for row in data[table]:
        identity = tuple(row.get(column) for column in keys)
        if any(value is None for value in identity):
            raise ValueError(f'history_match {table}: event primary key contains null')
        if identity in seen:
            raise ValueError(f'history_match {table}: duplicate event primary key {identity!r}')
        seen.add(identity)
        identities[id(row)] = identity
    context = {}
    for row, entity, at, pool, key in _history_match_candidates(packs, data, effect):
        identity = identities[id(row)]
        context[identity] = (entity, at)
        protected_planners = [planner for planner in (
            getattr(packs, 'commercial_promotions', None),
            getattr(packs, 'commercial_funnel', None),
            getattr(packs, 'subscriber_resources', None))
            if planner and planner.protects(table, effect['column'], row)]
        if protected_planners:
            if (any(candidate[key] == row.get(effect['column']) for candidate in pool)
                    or not pool and row.get(effect['column']) is None and cfg.get('unmatched', 'error') == 'null'):
                continue
            protected_planners[0].fail('history_match conflicts with planned field ' + table + '.' + effect['column'])
        if not pool:
            if cfg.get('unmatched', 'error') != 'null':
                raise ValueError(f'history_match {table}: no eligible reference for {entity!r} at {at}')
            row[effect['column']] = None
        elif not any(candidate[key] == row.get(effect['column']) for candidate in pool):
            row[effect['column']] = rng.choice(sorted(pool, key=lambda candidate: str(candidate[key])),
                                             'history-match', index, identity)[key]
    packs.__dict__.setdefault('_history_match_event_context', {})[index] = context


def validate_history_match_readback(packs, data):
    """Reject invalid final historical references without selecting or repairing them."""
    for index, effect in enumerate(packs.binding.get('effects', [])):
        if effect.get('type') != 'match' or 'history_match' not in effect:
            continue
        table, column = effect['table'], effect['column']
        if index not in packs.__dict__.get('_matched', set()):
            raise ValueError(f'history_match {table}: match did not execute')
        cfg = effect['history_match']
        context = packs.__dict__.get('_history_match_event_context', {}).get(index)
        if context is None:
            raise ValueError(f'history_match {table}: saved event context is missing')
        seen = set()
        packs._index.clear()  # Resolve nested paths from final rows, including replaced row objects.
        for row, entity, at, pool, key in _history_match_candidates(packs, data, effect):
            identity = tuple(row.get(key) for key in packs.tables[table]['primary_key'])
            if identity in seen or identity not in context:
                raise ValueError(f'history_match {table}: final event keys changed')
            seen.add(identity)
            if context[identity] != (entity, at):
                raise ValueError(f'history_match {table}: final event source or time changed')
            selected = row.get(column)
            if (any(candidate[key] == selected for candidate in pool) or
                    not pool and selected is None and cfg.get('unmatched', 'error') == 'null'):
                continue
            raise ValueError(f'history_match {table}: final reference is not eligible for {entity!r} at {at}')
        if seen != context.keys():
            raise ValueError(f'history_match {table}: final event keys changed')


def apply_matches(packs, data, rng, table: str | None = None) -> None:
    """Match effects. With ``table``, the ones on that table whose related rows already exist, right
    after it is generated, so later tables see the matched values (SLAs only on business agreements);
    without it, every one not applied yet, after all tables exist and before scales."""
    done = packs.__dict__.setdefault("_matched", set())
    for i, effect in enumerate(packs.binding.get("effects", [])):
        if effect.get("type") != "match" or effect["table"] not in data or i in done:
            continue
        if table is not None and effect["table"] != table:
            continue
        table_name, column = effect["table"], effect["column"]
        by_table, _, by_column = effect["by"].rpartition(".")
        if by_table not in data:
            continue
        ref = next((f["references_table"] for f in packs.tables[table_name].get("foreign_keys", []) if f["columns"] == [column]), None)
        if effect.get("attribute") and ref not in data:
            continue
        done.add(i)
        if 'history_match' in effect:
            _apply_history_match(packs, data, rng, effect, i)
            continue
        allowed = {str(k): [str(v) for v in vs] for k, vs in effect.get("map", {}).items()}
        attribute = effect.get("attribute")
        weights = {str(k): v for k, v in (effect.get("weights") or {}).items()}
        fk = next((f for f in packs.tables[table_name].get("foreign_keys", []) if f["columns"] == [column]), None) if attribute else None
        if attribute and (fk is None or fk["references_table"] not in data):
            continue
        candidates: dict[str, list[dict[str, Any]]] = {}
        if fk is not None:
            for r in data[fk["references_table"]]:
                if all(str(r.get(c)) in {str(v) for v in (vs if isinstance(vs, list) else [vs])} for c, vs in effect.get("among", {}).items()):
                    candidates.setdefault(str(_path_value(packs, data, fk['references_table'], r, attribute)), []).append(r)
            current = {r.get(fk["references_columns"][0]): r for r in data[fk["references_table"]]}
        timeless = not any(c["type"] in {"date", "timestamp"} for c in packs.tables[table_name]["columns"])
        for r_index, row in enumerate(data[table_name]):
            planner = getattr(packs, 'commercial_promotions', None)
            resource_planner = getattr(packs, 'subscriber_resources', None)
            protected = bool(resource_planner and resource_planner.protects(table_name, column, row))
            funnel = getattr(packs, 'commercial_funnel', None)
            if funnel and funnel.protects(table_name, column, row):
                continue
            if planner and planner.protects(table_name, column, row) and not protected:
                continue
            related = row if by_table == table_name else packs.owner(data, row, table_name, by_table)
            wanted = ([str(related.get(by_column))] if effect.get('same_value') else
                      allowed.get(str(related.get(by_column)))) if related and related.get(by_column) is not None else None
            if effect.get('same_value') and row.get(column) is None and not effect.get('fill_absent', False):
                continue  # an absent optional link stays absent
            if not wanted:
                _missing_subscriber_match(resource_planner, protected, effect, row, column, table_name)
                continue
            if fk is None:
                if str(row.get(column)) not in wanted:
                    if protected:
                        resource_planner.fail('match conflicts with planned field ' + table_name + '.' + column)
                    output = next(c for c in packs.tables[table_name]['columns'] if c['name'] == column)
                    row[column] = _scalar_match_value(output, rng.choice(wanted, "match", i, r_index))
                continue
            parent = current.get(row.get(column))
            start = row.get("__start")

            def on_sale(c):
                return start is None or ((c.get("__start") is None or c["__start"] <= start) and (c.get("__end") is None or c["__end"] >= start))

            if (not weights and parent is not None
                    and any(parent is c for w in wanted for c in candidates.get(w, []))
                    and (effect.get('on_missing', 'preserve') == 'preserve' or on_sale(parent))):
                continue
            values = [w for w in wanted if any(on_sale(c) for c in candidates.get(w, []))]
            if not values and timeless:
                # A table with no times (a sales channel, a technician) is not checked against
                # its reference's lifetime: any row of the wanted kind will do.
                values, start = [w for w in wanted if candidates.get(w)], None
            if not values:
                _missing_subscriber_match(resource_planner, protected, effect, row, column, table_name)
                continue
            if protected:
                if any(candidate[fk['references_columns'][0]] == row.get(column)
                       for value in values for candidate in candidates.get(value, []) if on_sale(candidate)):
                    continue
                resource_planner.fail('match conflicts with planned field ' + table_name + '.' + column)
            if weights:
                # Which value first (fiber for most home internet), then a referenced row with it.
                value = rng.choice(values, "match-value", i, r_index, weights=[float(weights.get(v, 0.0)) or 1e-9 for v in values])
                values = [value]
            pool = [c for w in values for c in candidates.get(w, []) if on_sale(c)]
            row[column] = rng.choice(pool, "match", i, r_index)[fk["references_columns"][0]]


def _missing_subscriber_match(planner, protected, effect, row, column, table):
    """Keep explicit missing-reference constraints on coordinator-owned values."""
    if protected and effect.get('on_missing', 'preserve') == 'null' and row.get(column) is not None:
        planner.fail('match missing-reference policy conflicts with planned field ' + table + '.' + column)
    _missing_match(effect, row, column, table)


def _missing_match(effect, row, column, table):
    """Apply an explicitly configured missing-reference outcome."""
    outcome = effect.get('on_missing', 'preserve')
    if outcome == 'null':
        row[column] = None
    elif outcome == 'error':
        raise ValueError(f'{table}.{column}: no compatible reference for declared match')


def apply_factor_scales(packs, data, name: str) -> None:
    """Scale effects with ``factors`` on ``name``, right after it is generated, so later tables use
    the new values (prices by product line before lines and bills are priced)."""
    for effect in packs.binding.get("effects", []):
        if effect.get("type") != "scale" or effect.get("table") != name or not effect.get("factors"):
            continue
        column = effect["column"]
        by_table, _, by_column = effect["by"].rpartition(".")
        factors = {str(k): float(v) for k, v in effect["factors"].items()}
        spec_column = next(c for c in packs.tables[name]["columns"] if c["name"] == column)
        # A scaled list price is printed like one again (4.99, not 4.31).
        catalog_price = name == packs.table("offering_rate") and column == packs.col("offering_rate", "amount")
        among = effect.get("among", {})
        belongs = _belonging(packs, data, name, by_table, among) if by_table != name and by_table in data else None
        for row in data[name]:
            value = row.get(column)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            related = row if by_table == name else packs.owner(data, row, name, by_table)
            if related is None and belongs is not None:
                related = belongs(row)
            if related is not None and not _matches(related, among):
                continue
            factor = factors.get(str(related.get(by_column))) if related else None
            if factor is None:
                continue
            scaled = value * factor
            if "minimum" in spec_column:
                scaled = max(scaled, float(spec_column["minimum"]))
            if "maximum" in spec_column:
                scaled = min(scaled, float(spec_column["maximum"]))
            if catalog_price:
                from .packs import _nice_price
                scaled = max(_nice_price(scaled), float(spec_column.get("minimum", 0) or 0))
            row[column] = int(round(scaled)) if isinstance(value, int) else round(scaled, 2)


def _belonging(packs, data, table_name: str, by_table: str, among: dict[str, Any]):
    """When ``by_table`` is not above the row but hangs from a row that is (a plan's price row), a
    function giving the latest such row for a row of ``table_name``. None when there is no such link."""
    for fk in packs.tables[by_table].get("foreign_keys", []):
        holder = fk["references_table"]
        if len(fk["columns"]) != 1 or holder == by_table or holder not in data:
            continue
        latest: dict[Any, dict[str, Any]] = {}
        for r in data[by_table]:
            if not _matches(r, among):
                continue
            key = r.get(fk["columns"][0])
            if key is not None and (key not in latest or r["__start"] >= latest[key]["__start"]):
                latest[key] = r
        key_col = fk["references_columns"][0]

        def find(row, holder=holder, latest=latest, key_col=key_col):
            if holder == packs.table('offering') and packs.table('subscription') in data and row.get('__start'):
                sub = packs.owner(data, row, table_name, packs.table('subscription'), depth=4)
                if sub is not None:
                    offering = packs.offering_at(sub, row['__start'], packs.col('subscription', 'offering'))
                    return latest.get(offering)
            owner = packs.owner(data, row, table_name, holder, depth=4)
            return latest.get(owner[key_col]) if owner is not None else None
        return find
    return None


def apply_scales(packs, data) -> None:
    """Every scale effect, after all tables exist."""
    for effect in packs.binding.get("effects", []):
        if effect.get("type") != "scale" or effect["table"] not in data or effect.get("factors"):
            continue
        table_name, column = effect["table"], effect["column"]
        by_table, _, by_column = effect["by"].rpartition(".")
        if by_table not in data:
            continue
        exponent = float(effect.get("exponent", 1.0))
        spec_column = next(c for c in packs.tables[table_name]["columns"] if c["name"] == column)
        among = effect.get("among", {})
        related_values = [float(r[by_column]) for r in data[by_table]
                          if isinstance(r.get(by_column), (int, float)) and r[by_column] > 0 and _matches(r, among)]
        if not related_values:
            continue
        centre = median(related_values)
        belongs = _belonging(packs, data, table_name, by_table, among)
        for row in data[table_name]:
            value = row.get(column)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            related = row if by_table == table_name else packs.owner(data, row, table_name, by_table)
            if related is None and belongs is not None:
                related = belongs(row)
            size = related.get(by_column) if related else None
            if not isinstance(size, (int, float)) or size <= 0:
                continue
            scaled = value * (float(size) / centre) ** exponent
            if "minimum" in spec_column:
                scaled = max(scaled, float(spec_column["minimum"]))
            if "maximum" in spec_column:
                scaled = min(scaled, float(spec_column["maximum"]))
            row[column] = int(round(scaled)) if isinstance(value, int) else round(scaled, 4)


__all__ = ["validate_effects", "effect_edges", "follow_up_skeletons", "apply_matches", "apply_factor_scales", "apply_scales"]


def start_order_skeletons(packs, name: str, data, world, rng) -> list[dict[str, Any]]:
    """Orders and order items for every start_order effect whose order or item table is ``name``."""
    tables = packs.tables
    out: list[dict[str, Any]] = []
    for e_index, effect in enumerate(packs.binding.get("effects", [])):
        if effect.get("type") != "start_order" or name not in (effect.get("order"), effect.get("item")):
            continue
        source_name = effect["from"]
        if source_name not in data:
            continue
        key_col = tables[source_name]["primary_key"][0]
        if name == effect["order"]:
            parent_table = _anchor(packs, name, world)
            carry = _carried(packs, source_name, name, parent_table, None)
            route = (_path_parents(packs, data, {**effect, "to": name}, parent_table, world)
                     if "via" in effect else None)
            low, high = (float(h) for h in effect.get("before_hours", [1, 72]))
            share = float(effect.get("share", 1.0))
            for s_index, source in enumerate(data[source_name]):
                planner = getattr(packs, 'commercial_promotions', None)
                funnel = getattr(packs, 'commercial_funnel', None)
                if (planner and planner.skips_start_order(effect, source, data)
                        or funnel and funnel.skips_start_order(effect, source, data)):
                    continue
                if not all(_path_value(packs, data, source_name, source, path) in values
                           for path, values in effect.get("where", {}).items()):
                    continue
                if source.get("__start") is None or rng.uniform("start-order", e_index, s_index) >= share:
                    continue
                at = source["__start"] - timedelta(hours=low + (high - low) * rng.uniform("start-order-at", e_index, s_index))
                if at > world.end_ts:
                    continue
                if route is not None:
                    candidates = route(source, at)
                    if len(candidates) != 1:
                        continue
                    parent = candidates[0]
                else:
                    parent = packs.owner(data, source, source_name, parent_table) if parent_table else None
                preset = dict(effect.get("preset", {}))
                for child_col, source_col in carry:
                    if source.get(source_col) is not None:
                        preset.setdefault(child_col, source[source_col])
                extra = {}
                if route is not None or 'source_paths' in effect or 'parent_paths' in effect:
                    from .start_order_routes import prepare_order
                    extra = prepare_order(packs, data, effect, source, parent, parent_table, at, preset, world.end_ts)
                    if extra is None:
                        continue
                    extra['__fixed_start'] = True
                copied = {column: preset[column] for option in ('source_paths', 'parent_paths')
                          for column in effect.get(option, {})}
                out.append({"__parent": parent, "__start": at, "__preset": preset, "__i": f"so{e_index}.{s_index}",
                            "__meta": {"start_order_of": source[key_col], "start_order_effect": e_index,
                                       "start_order_copies": copied}, **extra})
        else:
            sources = {r[key_col]: r for r in data[source_name]}
            order_fk, source_fk = _fk(tables[name], effect["order"]), _fk(tables[name], source_name)
            carry = _carried(packs, source_name, name, effect["order"], source_fk)
            for o_index, order in enumerate(data.get(effect["order"], [])):
                if order.get("__meta", {}).get("start_order_effect") != e_index:
                    continue
                source = sources.get((order.get("__meta") or {}).get("start_order_of"))
                if source is None:
                    continue
                preset = dict(effect.get("item_preset", {}))
                for child_col, parent_col in zip(source_fk["columns"], source_fk["references_columns"]):
                    preset[child_col] = source[parent_col]
                for child_col, parent_col in zip(order_fk["columns"], order_fk["references_columns"]):
                    preset[child_col] = order[parent_col]
                for child_col, source_col in carry:
                    if source.get(source_col) is not None:
                        preset.setdefault(child_col, source[source_col])
                # The item starts with its line, which the order has not finished by (before_hours is
                # below the order's shortest duration).
                out.append({"__parent": order, "__start": max(order["__start"], source["__start"]), "__preset": preset,
                            "__i": f"si{e_index}.{o_index}",
                            **({"__meta": {"records_ownership_admission": {
                                "start": max(order["__start"], source["__start"]),
                                "end": order.get("__end")}}} if any(
                                    option in effect for option in ("via", "source_paths", "parent_paths")) else {})})
    return out
