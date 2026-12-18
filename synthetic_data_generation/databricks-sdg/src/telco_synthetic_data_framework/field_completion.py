"""Optional joint private completion plans for field tickets, work and attendance.

The ticket's sampled resolution is readiness, not an execution deadline. The
completion owner holds the ticket private until actual work is known. Every
independent reference lifetime remains an execution boundary.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import datetime


FIELDS = {'table', 'reference', 'resolved', 'closed', 'state', 'resolution',
          'values', 'done', 'pending', 'cancelled'}


def configurations(binding):
    return [cfg for cfg in (binding or {}).get('behaviors', [])
            if cfg.get('ticket_completion') is not None]


def validate(tables, cfg):
    from .spec import ABANDONED_WORDS, DONE_WORDS, is_final
    policy = cfg.get('ticket_completion')
    if policy is None:
        return []
    if not isinstance(policy, dict) or set(policy) != FIELDS:
        return ['ticket_completion requires exactly ' + ', '.join(sorted(FIELDS))]
    if any(not isinstance(policy[key], str) or not policy[key] for key in FIELDS - {'values', 'done'}):
        return ['ticket_completion table, columns and mapped statuses must be nonempty strings']
    if cfg.get('kind') != 'visits' or cfg.get('execution') is None:
        return ['ticket_completion requires visits with actual execution']
    ticket, work = tables.get(policy.get('table')), tables.get(cfg.get('parent'))
    if ticket is None or work is None:
        return ['ticket_completion requires declared ticket and work tables']
    errors = []
    if len(ticket.get('primary_key', [])) != 1:
        errors.append('ticket_completion requires one ticket primary key')
    if not any(fk['columns'] == [policy['reference']] and fk['references_table'] == policy['table']
               and fk['references_columns'] == ticket.get('primary_key') for fk in work.get('foreign_keys', [])):
        errors.append('ticket_completion reference must map the work foreign key to its ticket')
    columns = {column['name']: column for column in ticket['columns']}
    for name in ('resolved', 'closed'):
        column = columns.get(policy.get(name), {})
        if column.get('type') != 'timestamp' or column.get('role') != 'end_time' or not column.get('nullable', True):
            errors.append('ticket_completion ' + name + ' requires a nullable TIMESTAMP end_time')
    ends = {column['name'] for column in ticket['columns'] if column.get('role') == 'end_time'}
    if ends != {policy['resolved'], policy['closed']} or policy['resolved'] == policy['closed']:
        errors.append('ticket_completion must own exactly the distinct resolution and closure boundaries')
    for name in ('state', 'resolution'):
        if columns.get(policy.get(name), {}).get('type') != 'string':
            errors.append('ticket_completion ' + name + ' requires a string column')
    if not columns.get(policy.get('resolution'), {}).get('nullable', True):
        errors.append('ticket_completion resolution must be nullable for incomplete work')
    if columns.get(policy.get('state'), {}).get('role') != 'status':
        errors.append('ticket_completion state must map a status column')
    if len({policy[key] for key in ('resolved', 'closed', 'state', 'resolution')}) != 4:
        errors.append('ticket_completion requires distinct output columns')
    for name in ('pending', 'cancelled'):
        if policy.get(name) not in columns.get(policy.get('state'), {}).get('allowed_values', []):
            errors.append('ticket_completion ' + name + ' must be a declared status value')
    if (not isinstance(policy.get('values'), list) or not policy['values'] or
            any(value not in columns.get(policy.get('resolution'), {}).get('allowed_values', []) for value in policy['values'])):
        errors.append('ticket_completion values must select declared resolution values')
    if (not isinstance(policy.get('done'), list) or not policy['done'] or
            any(value not in columns.get(policy.get('state'), {}).get('allowed_values', []) for value in policy['done']) or
            any(not is_final(value, DONE_WORDS, table=ticket) for value in policy['done']) or
            any(policy.get(name) in policy['done'] for name in ('pending', 'cancelled'))):
        errors.append('ticket_completion done must select distinct declared completed states')
    if is_final(policy['pending'], table=ticket) or not is_final(policy['cancelled'], ABANDONED_WORDS, table=ticket):
        errors.append('ticket_completion needs an ongoing pending state and an abandoned cancelled state')
    if ticket.get('expiry'):
        errors.append('ticket_completion cannot share closure ownership with expiry')
    return errors


class FieldCompletion:
    def __init__(self, tables, binding):
        self.tables, self.configs = tables, configurations(binding)
        self.plans, self.expected = {}, {}
        owners = [cfg['ticket_completion']['table'] for cfg in self.configs]
        if len(owners) != len(set(owners)):
            raise ValueError('ticket_completion requires one completion owner per ticket table')
        self.edges = []
        for cfg in self.configs:
            source, boundary = cfg['ticket_completion']['table'], cfg['table']
            self.edges.extend([(cfg['parent'], source), (boundary, cfg['parent'])])
            # Ordinary ticket readers wait for the joint boundary. The work and
            # attendance tables are participants, not downstream readers.
            consumers = {name for name, table in tables.items()
                         if any(fk['references_table'] == source for fk in table.get('foreign_keys', []))}
            consumers.update(effect['to'] for effect in (binding or {}).get('effects', [])
                             if effect.get('type') == 'follow_up' and effect.get('from') == source)
            for name in sorted(consumers - {source, cfg['parent'], boundary}):
                self.edges.append((name, boundary))

    def check_order(self, order):
        positions = {name: index for index, name in enumerate(order)}
        for reader, boundary in self.edges:
            if positions[reader] <= positions[boundary]:
                raise ValueError('ticket_completion reader cannot precede joint completion: ' + reader)

    def prepare(self, name, data, world, catalogs):
        for cfg in self.configs:
            policy = cfg['ticket_completion']
            if name != policy['table']:
                continue
            table = self.tables[name]
            fields = [policy[key] for key in ('resolved', 'closed', 'state', 'resolution')]
            plans = []
            indexes = {}
            for row in data[name]:
                if (row.get(policy['resolution']) not in policy['values'] or row.get(policy['resolved']) is None
                        or row.get(policy['state']) not in policy['done']):
                    continue
                resolved, closed = row[policy['resolved']], row.get(policy['closed'])
                if (not isinstance(resolved, datetime) or resolved < row['__start'] or
                        closed is not None and (not isinstance(closed, datetime) or closed < resolved)):
                    raise ValueError('ticket_completion requires ordered sampled resolution and closure')
                limits = []
                references = []
                for fk in table.get('foreign_keys', []):
                    if len(fk['columns']) != 1:
                        raise ValueError('ticket_completion requires single-column ticket references')
                    target, column = fk['references_table'], fk['columns'][0]
                    if row.get(column) is None:
                        continue
                    reference_key = fk['references_columns'][0]
                    if (target, reference_key) not in indexes:
                        index = defaultdict(list)
                        for parent in data.get(target, []):
                            index[parent.get(reference_key)].append(parent)
                        indexes[target, reference_key] = index
                    linked = indexes[target, reference_key].get(row[column], [])
                    if len(linked) != 1:
                        raise ValueError('ticket_completion reference must be settled before private planning')
                    references.append((column, row[column], target, linked[0],
                                       (linked[0]['__start'], linked[0]['__end'])))
                    if target in catalogs or target in table.get('completion_independent_of', []):
                        continue
                    if linked[0]['__end'] is not None:
                        limits.append(linked[0]['__end'])
                limit = min(limits, default=None)
                if limit is not None and limit < row['__start']:
                    raise ValueError('ticket_completion ticket starts outside independent reference lifetime')
                original = {field: row.get(field) for field in fields}
                original['__end'] = row['__end']
                plans.append({'row': row, 'original': original, 'limit': limit,
                              'references': references, 'resolved': resolved,
                              'lag': (closed - resolved) if closed is not None else None})
                # This is a private reservation boundary, not a published closure.
                row['__end'] = limit
                row[policy['resolved']] = row[policy['closed']] = None
            self.plans[name] = plans

    def finish(self, name, data, world):
        from .generate import apply_conditional_nulls
        for cfg in self.configs:
            if cfg['table'] != name:
                continue
            policy = cfg['ticket_completion']
            key = self.tables[policy['table']]['primary_key'][0]
            grouped = defaultdict(list)
            for job in data.get(cfg['parent'], []):
                grouped[job.get(policy['reference'])].append(job)
            expected = []
            for plan in self.plans.get(policy['table'], []):
                row, original, limit = plan['row'], plan['original'], plan['limit']
                jobs = grouped[row[key]]
                if not jobs:
                    row.update(original)
                else:
                    for job in jobs:
                        if job.get('__meta', {}).get('visit_execution', {}).get('table') != cfg['table']:
                            raise ValueError('ticket_completion linked work has no execution evidence')
                    ends = [job.get(cfg['order_end']) for job in jobs]
                    resolved = max([plan['resolved'], *ends]) if all(end is not None for end in ends) else None
                    closed = resolved + plan['lag'] if resolved is not None and plan['lag'] is not None else None
                    boundary = closed or resolved
                    if (boundary is not None and boundary <= world.end_ts and
                            (limit is None or boundary <= limit)):
                        row.update(original)
                        row[policy['resolved']], row[policy['closed']] = resolved, closed
                        # Preserve ordinary first-end_time child admission even
                        # when public closure follows actual resolution later.
                        row['__end'] = next(row[column['name']] for column in self.tables[policy['table']]['columns']
                                           if column.get('role') == 'end_time' and row.get(column['name']) is not None)
                    else:
                        expired = limit is not None and limit <= world.end_ts
                        row[policy['state']] = policy['cancelled'] if expired else policy['pending']
                        row[policy['resolution']] = row[policy['resolved']] = None
                        row[policy['closed']] = limit if expired else None
                        row['__end'] = limit if expired else None
                    apply_conditional_nulls(self.tables[policy['table']], row)
                expected.append((plan, deepcopy({field: row.get(field) for field in original}),
                                 [(job, job.get(policy['reference']), job.get(cfg['order_end'])) for job in jobs], cfg))
            self.expected[policy['table']] = expected

    def validate_readback(self, data):
        names = set(self.expected)
        for expected in self.expected.values():
            for plan, _, _, cfg in expected:
                names.add(cfg['parent'])
                names.update(reference[2] for reference in plan['references'])
        identities = {name: {id(row) for row in data.get(name, [])} for name in names}
        for name, expected in self.expected.items():
            grouped = defaultdict(set)
            if expected:
                cfg = expected[0][-1]
                for job in data.get(cfg['parent'], []):
                    grouped[job.get(cfg['ticket_completion']['reference'])].add(id(job))
            for plan, signature, participants, cfg in expected:
                row = plan['row']
                if id(row) not in identities.get(name, set()) or any(row.get(field) != value for field, value in signature.items()):
                    raise ValueError('ticket_completion final closure differs from joint execution plan')
                for column, identity, target, parent, interval in plan['references']:
                    if (row.get(column) != identity or id(parent) not in identities.get(target, set())
                            or (parent['__start'], parent['__end']) != interval):
                        raise ValueError('ticket_completion reference changed after private planning')
                if plan['limit'] is not None and row.get('__end') is not None and row['__end'] > plan['limit']:
                    raise ValueError('ticket_completion exceeds independent reference lifetime')
                policy = cfg['ticket_completion']
                for job, identity, end in participants:
                    if (id(job) not in identities.get(cfg['parent'], set()) or job.get(policy['reference']) != identity
                            or job.get(cfg['order_end']) != end):
                        raise ValueError('ticket_completion work evidence changed after joint planning')
                actual = grouped[row[self.tables[name]['primary_key'][0]]]
                if actual != {id(job) for job, _, _ in participants}:
                    raise ValueError('ticket_completion linked work changed after joint planning')
