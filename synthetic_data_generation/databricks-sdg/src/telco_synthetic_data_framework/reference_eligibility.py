"""Conditional public-date reference selection without moving source events."""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone


def rules(binding):
    return (binding or {}).get('reference_eligibility', [])


def validate(spec, binding):
    tables = {table['name']: table for table in spec['tables']}
    errors, managed = [], set()
    configured = rules(binding)
    if not isinstance(configured, list):
        return ['reference_eligibility must be a list']
    outputs = {(cfg.get('table'), cfg.get('column')) for cfg in configured if isinstance(cfg, dict)
               and isinstance(cfg.get('table'), str) and isinstance(cfg.get('column'), str)}

    def source_path(table, path, at):
        if isinstance(path, str) and (table, path.split('.')[0]) in outputs:
            errors.append(f'{at}: source paths cannot depend on an eligibility-managed output')
        return path_column(table, path, at)

    def path_column(table, path, at):
        if not isinstance(path, str) or not path:
            errors.append(f'{at}: path must be a nonempty string')
            return None
        for index, part in enumerate(path.split('.')):
            column = next((c for c in tables.get(table, {}).get('columns', []) if c['name'] == part), None)
            if column is None:
                errors.append(f'{at}: unknown mapped path {table}.{path}')
                return None
            if index == len(path.split('.')) - 1:
                return column
            fk = next((f for f in tables[table].get('foreign_keys', []) if f['columns'] == [part]
                       and len(f['references_columns']) == 1), None)
            if fk is None:
                errors.append(f'{at}: path must follow single-column foreign keys: {path}')
                return None
            table = fk['references_table']

    def mapping(value, source, target, at):
        if not isinstance(value, dict):
            errors.append(f'{at}: match paths must be an object')
            return
        for left, right in value.items():
            a, b = path_column(target, left, at), source_path(source, right, at)
            if a and b and a['type'] != b['type']:
                errors.append(f'{at}: match paths must have equal types')

    for index, cfg in enumerate(configured):
        at = f'reference_eligibility[{index}]'
        if not isinstance(cfg, dict):
            errors.append(f'{at}: rule must be an object')
            continue
        unknown = set(cfg) - {'table', 'column', 'time_column', 'match', 'source_reference', 'cases'}
        if unknown:
            errors.append(f'{at}: unknown options {sorted(unknown)}')
        table, column = cfg.get('table'), cfg.get('column')
        if table not in tables:
            errors.append(f'{at}: unknown source table')
            continue
        key = table, column
        if key in managed:
            errors.append(f'{at}: duplicate managed reference')
        managed.add(key)
        fk = next((f for f in tables[table].get('foreign_keys', []) if f['columns'] == [column]
                   and len(f['references_columns']) == 1), None)
        field = next((c for c in tables[table]['columns'] if c['name'] == column), None)
        if not fk or not field or not field.get('nullable', True):
            errors.append(f'{at}: managed output must be a nullable single-column foreign key')
            continue
        target = fk['references_table']
        if target == table or tables[target].get('primary_key') != fk['references_columns']:
            errors.append(f'{at}: reference must target another table with a single primary key')
        if any(f.get('type') == 'match' and (f.get('table'), f.get('column')) == key
               for f in (binding or {}).get('effects', [])):
            errors.append(f'{at}: a match effect cannot also manage this reference')
        clock = source_path(table, cfg.get('time_column'), at)
        if clock and clock['type'] not in {'date', 'timestamp'}:
            errors.append(f'{at}: event time must be date or timestamp')
        mapping(cfg.get('match', {}), table, target, at)
        if cfg.get('source_reference'):
            source = source_path(table, cfg['source_reference'], at)
            if source and source['type'] != field['type']:
                errors.append(f'{at}: source reference must have the output key type')
        cases = cfg.get('cases')
        if not isinstance(cases, list) or not cases:
            errors.append(f'{at}: cases must be a nonempty list')
            continue
        for ci, case in enumerate(cases):
            here = f'{at}.cases[{ci}]'
            if not isinstance(case, dict):
                errors.append(f'{here}: case must be an object')
                continue
            unknown = set(case) - {'when', 'required', 'mode', 'effective_interval', 'match', 'match_when_present'}
            if unknown:
                errors.append(f'{here}: unknown options {sorted(unknown)}')
            if not isinstance(case.get('required'), bool):
                errors.append(f'{here}: required must be explicit boolean')
            if case.get('mode') not in {'effective', 'closed_before', 'none'}:
                errors.append(f'{here}: mode must be effective, closed_before or none')
            if case.get('mode') == 'none' and case.get('required'):
                errors.append(f'{here}: an absent reference cannot be required')
            when = case.get('when')
            if not isinstance(when, dict):
                errors.append(f'{here}: when must be an object')
            else:
                for path, values in when.items():
                    source_path(table, path, here)
                    if not isinstance(values, list) or not values:
                        errors.append(f'{here}: when values must be nonempty lists')
            for name in ('match', 'match_when_present'):
                mapping(case.get(name, {}), table, target, here)
            if case.get('mode') != 'none':
                interval = case.get('effective_interval')
                if not isinstance(interval, dict) or set(interval) != {'start', 'end'}:
                    errors.append(f'{here}: effective_interval needs start and end paths')
                else:
                    for path in interval.values():
                        field = path_column(target, path, here)
                        if field and field['type'] not in {'date', 'timestamp'}:
                            errors.append(f'{here}: interval paths must be date or timestamp')
    return errors


def _time(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time())
    else:
        parsed = datetime.fromisoformat(str(value))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


class ReferenceEligibility:
    def __init__(self, spec, binding, diagnostics=None):
        self.tables = {t['name']: t for t in spec['tables']}
        self.by_table = defaultdict(list)
        for cfg in rules(binding):
            self.by_table[cfg['table']].append(cfg)
        self.diagnostics = diagnostics if diagnostics is not None else {}
        self.indexes = {}
        from .repair_feedback import managed
        self.post_completion = managed(binding)

    def managed(self, table, column):
        return (table, column) in self.post_completion or any(cfg['column'] == column for cfg in self.by_table.get(table, []))

    def _path(self, data, table, row, path):
        first, _, rest = path.partition('.')
        if row is None:
            return None
        if not rest:
            return row.get(first)
        fk = next(f for f in self.tables[table].get('foreign_keys', []) if f['columns'] == [first])
        target, key = fk['references_table'], fk['references_columns'][0]
        signature = target, key, id(data[target])
        if signature not in self.indexes:
            result = {}
            for candidate in data[target]:
                identifier = candidate.get(key)
                if identifier in result:
                    raise ValueError(f'reference eligibility: duplicate identity {target}.{key}')
                result[identifier] = candidate
            self.indexes[signature] = result
        return self._path(data, target, self.indexes[signature].get(row.get(first)), rest)

    def _covers(self, data, target, candidate, case, at):
        interval = case['effective_interval']
        start = _time(self._path(data, target, candidate, interval['start']))
        raw_end = self._path(data, target, candidate, interval['end'])
        end = _time(raw_end)
        date_end = ((isinstance(raw_end, date) and not isinstance(raw_end, datetime)) or
                    (isinstance(raw_end, str) and len(raw_end) == 10))
        if date_end:
            end += timedelta(days=1)
        if start is None or end is not None and end < start:
            return False
        if case['mode'] == 'closed_before':
            return end is not None and start <= at and (end <= at if date_end else end < at)
        return start <= at and (end is None or at < end)

    def apply(self, table, data, rng):
        if table not in self.by_table:
            return
        self.indexes.clear()
        for cfg in self.by_table[table]:
            fk = next(f for f in self.tables[table]['foreign_keys'] if f['columns'] == [cfg['column']])
            target, key = fk['references_table'], fk['references_columns'][0]
            if target not in data:
                raise ValueError(f'reference eligibility {table}: target dependencies are not ready')
            identities = [row.get(key) for row in data[target]]
            if any(value is None for value in identities) or len(set(identities)) != len(identities):
                raise ValueError(f'reference eligibility {table}: target public identities must be present and unique')
        original = list(data[table])
        retained = []
        stats = Counter(input_rows=len(original))
        for row in original:
            keep = True
            for ri, cfg in enumerate(self.by_table[table]):
                cases = [case for case in cfg['cases'] if all(
                    self._path(data, table, row, path) in values for path, values in case['when'].items())]
                if len(cases) != 1:
                    raise ValueError(f'reference eligibility {table}.{cfg["column"]}: exactly one case must apply')
                case = cases[0]
                at = _time(self._path(data, table, row, cfg['time_column']))
                if at is None:
                    raise ValueError(f'reference eligibility {table}: missing event time')
                row[cfg['column']] = None
                if case['mode'] == 'none':
                    stats['explicit_null_references'] += 1
                    continue
                fk = next(f for f in self.tables[table]['foreign_keys'] if f['columns'] == [cfg['column']])
                target, key = fk['references_table'], fk['references_columns'][0]
                if target not in data:
                    raise ValueError(f'reference eligibility {table}: target dependencies are not ready')
                required_matches = {**cfg.get('match', {}), **case.get('match', {})}
                preferred = self._path(data, table, row, cfg['source_reference']) if cfg.get('source_reference') else None
                candidates = []
                for candidate in data[target]:
                    if preferred is not None and candidate.get(key) != preferred:
                        continue
                    if any(self._path(data, table, row, right) is None or
                           self._path(data, target, candidate, left) != self._path(data, table, row, right)
                           for left, right in required_matches.items()):
                        continue
                    if any(self._path(data, table, row, right) is not None and
                           self._path(data, target, candidate, left) != self._path(data, table, row, right)
                           for left, right in case.get('match_when_present', {}).items()):
                        continue
                    if self._covers(data, target, candidate, case, at):
                        candidates.append(candidate)
                if not candidates:
                    stats['missing_' + case['mode']] += 1
                    if case['required'] or preferred is not None:
                        keep = False
                        stats['suppressed_' + case['mode']] += 1
                        break
                    stats['optional_null_references'] += 1
                else:
                    identity = tuple(row.get(column) for column in self.tables[table]['primary_key'])
                    selected = rng.choice(sorted(candidates, key=lambda candidate: str(candidate[key])),
                                          'reference-eligibility', table, cfg['column'], identity)
                    row[cfg['column']] = selected[key]
                    stats['selected_' + case['mode']] += 1
            if keep:
                retained.append(row)
        data[table] = retained
        stats['output_rows'] = len(retained)
        stats['suppressed_rows'] = len(original) - len(retained)
        self.diagnostics.setdefault('reference_eligibility', {})[table] = dict(stats)


def compile_contracts(spec, binding, table_ref, quote='`'):
    """Explicit SQL predicates for each managed FK; ordinary FK checks still apply."""
    tables = {t['name']: t for t in spec['tables']}
    checks = []
    q = lambda value: quote + value.replace(quote, quote * 2) + quote

    def literal(value):
        if value is None:
            return 'NULL'
        if isinstance(value, bool):
            return 'TRUE' if value else 'FALSE'
        return "'" + value.replace("'", "''") + "'" if isinstance(value, str) else str(value)

    for cfg in rules(binding):
        table = cfg['table']
        fk = next(f for f in tables[table]['foreign_keys'] if f['columns'] == [cfg['column']])
        target = fk['references_table']
        key = fk['references_columns'][0]
        joins, aliases = [], {}

        def path(name, alias, value):
            prefix = []
            root = alias
            parts = value.split('.')
            for part in parts[:-1]:
                prefix.append(part)
                signature = root, tuple(prefix)
                link = next(f for f in tables[name]['foreign_keys'] if f['columns'] == [part])
                next_name = link['references_table']
                if signature not in aliases:
                    next_alias = 'j' + str(len(aliases))
                    aliases[signature] = next_alias
                    joins.append(f' LEFT JOIN {table_ref(next_name)} {next_alias} ON '
                                 f'{next_alias}.{q(link["references_columns"][0])} = {alias}.{q(part)}')
                alias, name = aliases[signature], next_name
            column = next(c for c in tables[name]['columns'] if c['name'] == parts[-1])
            return alias + '.' + q(parts[-1]), column['type']

        def expression(name, alias, value):
            return path(name, alias, value)[0]

        def timestamp(name, alias, value, *, end=False):
            sql, kind = path(name, alias, value)
            if kind == 'date':
                sql = 'CAST(' + sql + ' AS TIMESTAMP)'
                if end:
                    sql = '(' + sql + ' + INTERVAL 1 DAY)'
            return sql, kind

        at, _ = timestamp(table, 'c', cfg['time_column'])
        column = 'c.' + q(cfg['column'])
        guards, pending = [], []
        for index, case in enumerate(cfg['cases']):
            conditions = []
            for name, values in case['when'].items():
                sql = expression(table, 'c', name)
                allowed = [value for value in values if value is not None]
                terms = ([sql + ' IN (' + ', '.join(map(literal, allowed)) + ')'] if allowed else [])
                if None in values:
                    terms.append(sql + ' IS NULL')
                conditions.append('COALESCE((' + ' OR '.join(terms) + '), FALSE)')
            guard = '(' + ' AND '.join(conditions or ['TRUE']) + ')'
            guards.append(guard)
            violations = []
            if case['required']:
                violations.append(column + ' IS NULL')
            if case['mode'] == 'none':
                violations.append(column + ' IS NOT NULL')
            else:
                linked = [at + ' IS NULL']
                start, _ = timestamp(target, 'p', case['effective_interval']['start'])
                stop, stop_kind = timestamp(target, 'p', case['effective_interval']['end'], end=True)
                linked.extend([start + ' IS NULL', at + ' < ' + start,
                               '(' + stop + ' IS NOT NULL AND ' + stop + ' < ' + start + ')'])
                if case['mode'] == 'effective':
                    linked.append('(' + stop + ' IS NOT NULL AND ' + at + ' >= ' + stop + ')')
                else:
                    linked.extend([stop + ' IS NULL', at + (' < ' if stop_kind == 'date' else ' <= ') + stop])
                for left, right in {**cfg.get('match', {}), **case.get('match', {})}.items():
                    a, b = expression(target, 'p', left), expression(table, 'c', right)
                    linked.append(f'({a} IS NULL OR {b} IS NULL OR {a} <> {b})')
                for left, right in case.get('match_when_present', {}).items():
                    a, b = expression(target, 'p', left), expression(table, 'c', right)
                    linked.append(f'({b} IS NOT NULL AND ({a} IS NULL OR {a} <> {b}))')
                if cfg.get('source_reference'):
                    source = expression(table, 'c', cfg['source_reference'])
                    violations.append(f'({source} IS NOT NULL AND {column} IS NULL)')
                    linked.append(f'({source} IS NOT NULL AND {column} <> {source})')
                violations.append('(' + column + ' IS NOT NULL AND (' + ' OR '.join(linked) + '))')
            pending.append((index, case['mode'], guard + ' AND (' + ' OR '.join(violations) + ')'))
        base = (f'SELECT count(*) AS violations FROM {table_ref(table)} c '
                f'LEFT JOIN {table_ref(target)} p ON p.{q(key)} = {column}' + ''.join(joins) + ' WHERE ')
        label = table + '.' + cfg['column']
        for index, mode, predicate in pending:
            checks.append({'check_id': f'reference_eligibility:{label}:case{index}', 'table': table,
                           'sql': base + predicate,
                           'description': f'{label}: case {index} requires {mode} public relationship eligibility'})
        applicable = ' + '.join('CASE WHEN ' + guard + ' THEN 1 ELSE 0 END' for guard in guards)
        checks.append({'check_id': f'reference_eligibility:{label}:case_coverage', 'table': table,
                       'sql': base + '(' + applicable + ') <> 1',
                       'description': f'{label}: exactly one reference eligibility case applies'})
    return checks
