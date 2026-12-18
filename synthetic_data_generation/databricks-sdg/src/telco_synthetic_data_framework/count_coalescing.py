"""Conservative execution planning for independent single-table violation counts."""

from collections import defaultdict
from dataclasses import dataclass

import sqlglot
from sqlglot import exp


@dataclass(frozen=True)
class CountGroup:
    indices: tuple[int, ...]
    sql: str


def _simple_count(sql):
    if len(sql) > 65_536:
        return None
    try:
        statements = sqlglot.parse(sql, read='spark')
        if len(statements) != 1:
            return None
        query = statements[0]
        if not isinstance(query, exp.Select) or len(query.expressions) != 1:
            return None
        if any(value for key, value in query.args.items() if key not in {'expressions', 'from_', 'where'}):
            return None
        value = query.expressions[0]
        value = value.this if isinstance(value, exp.Alias) else value
        if not isinstance(value, exp.Count) or not isinstance(value.this, exp.Star):
            return None
        if any(value.this.args.values()) or any(v for k, v in value.args.items() if k not in {'this', 'big_int'}):
            return None
        source = query.args.get('from_')
        if not isinstance(source, exp.From) or not isinstance(source.this, exp.Table):
            return None
        table = source.this
        if not isinstance(table.this, exp.Identifier):
            return None
        if any(v for k, v in table.args.items() if k not in {'this', 'db', 'catalog', 'alias'}):
            return None
        if table.args.get('alias') and table.args['alias'].args.get('columns'):
            return None
        condition = query.args['where'].this if query.args.get('where') else exp.true()
        for node in condition.walk():
            if isinstance(node, (exp.Select, exp.Subquery, exp.Join, exp.Window)):
                return None
            if isinstance(node, exp.Func) and not isinstance(node, (exp.Cast, exp.And, exp.Or)):
                return None
        return source, condition, sum(1 for _ in query.walk())
    except (ValueError, TypeError, sqlglot.errors.SqlglotError):
        return None


def plan_counts(sqls, *, max_columns=16, max_nodes=4096):
    """Return bounded coalesced groups and untouched original-query indices.

    COUNT(CASE WHEN predicate THEN 1 END) preserves WHERE's three-valued
    membership and returns zero for empty input. Complex or uncertain shapes
    remain untouched. Grouping changes execution only, never the input SQL.
    """
    if isinstance(max_columns, bool) or not isinstance(max_columns, int) or not 2 <= max_columns <= 32:
        raise ValueError('count coalescing columns must be an integer between 2 and 32')
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or max_nodes < 16:
        raise ValueError('count coalescing AST budget must be an integer of at least 16')
    buckets = defaultdict(list)
    remaining = []
    for index, sql in enumerate(sqls):
        simple = _simple_count(sql)
        if simple is None or simple[2] + 8 > max_nodes:
            remaining.append(index)
        else:
            source, predicate, nodes = simple
            buckets[source.sql(dialect='spark')].append((index, source, predicate, nodes))
    groups = []

    def emit(items):
        if len(items) < 2:
            remaining.extend(item[0] for item in items)
            return
        projections = [exp.alias_(exp.Count(this=exp.Case(ifs=[
            exp.If(this=predicate.copy(), true=exp.Literal.number(1))])), 'c' + str(i))
            for i, (_, _, predicate, _) in enumerate(items)]
        statement = exp.Select(expressions=projections, from_=items[0][1].copy())
        if sum(1 for _ in statement.walk()) > max_nodes:
            remaining.extend(item[0] for item in items)
            return
        groups.append(CountGroup(tuple(item[0] for item in items), statement.sql(dialect='spark')))

    for bucket in buckets.values():
        current, nodes = [], 8
        for item in bucket:
            if current and (len(current) >= max_columns or nodes + item[3] > max_nodes):
                emit(current)
                current, nodes = [], 8
            current.append(item)
            nodes += item[3]
        emit(current)
    return sorted(groups, key=lambda group: group.indices[0]), sorted(remaining)
