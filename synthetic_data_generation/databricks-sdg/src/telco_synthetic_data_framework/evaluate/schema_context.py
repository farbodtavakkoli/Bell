"""Deterministic SQL context selection for schemas larger than a model prompt."""
from collections import Counter, deque
import math
import re


def tokens(text):
    return [word.rstrip('s') for word in re.findall(r'[a-z][a-z0-9]+', text.lower().replace('_', ' '))
            if word not in {'the', 'and', 'for', 'with', 'from', 'which', 'how', 'are', 'per', 'show', 'that'}]


def select_tables(spec, question, limit):
    tables = {table['name']: table for table in spec['tables']}
    if len(tables) <= limit:
        return list(tables)
    text = question.get('question', '') + ' ' + question.get('expectation', '')
    query = Counter(tokens(text))
    # Common business terms differ from physical schema names.
    for words in [('bill', 'invoice', 'billing'), ('customer', 'subscriber'), ('plan', 'offering', 'tariff'),
                  ('ticket', 'care', 'trouble', 'contact', 'interaction'),
                  ('usage', 'traffic', 'rating'), ('outage', 'alarm', 'problem')]:
        if any(word in query for word in words):
            for word in words:
                query[word] = max(query[word], 1)
    documents = {name: Counter(tokens(name.split('.')[-1] + ' ' + table.get('description', '') + ' ' +
                                      ' '.join(c['name'] for c in table['columns']))) for name, table in tables.items()}
    frequency = Counter(word for document in documents.values() for word in document)
    domains = set(question.get('domains', []))
    scores = {}
    for name, document in documents.items():
        score = sum((1 + math.log(1 + len(tables) / frequency[word])) * min(document[word], 2)
                    for word in query if document[word]) / (1 + math.log(1 + sum(document.values())))
        short = name.split('.')[-1]
        if short.replace('_', ' ') in question.get('question', '').lower():
            score += 4
        if name.split('.')[0] in domains:
            score += .2
        scores[name] = score
    short_names = Counter(name.split('.')[-1].lower() for name in tables)
    mentioned = set()
    for name in tables:
        short = name.split('.')[-1]
        names = [name] + ([short] if short_names[short.lower()] == 1 else [])
        if any(re.search(r'(?<![a-z0-9_])' + re.escape(candidate) + r'(?![a-z0-9_])',
                         text, flags=re.I) for candidate in names):
            mentioned.add(name)
    ranked = sorted(tables, key=lambda name: (-scores[name], len(name), name))
    graph = {name: set() for name in tables}
    for name, table in tables.items():
        for fk in table.get('foreign_keys', []):
            target = fk['references_table']
            if target in tables and target != name:
                graph[name].add(target)
                graph[target].add(name)
    # Keep join bridges between the strongest independent matches. Associative
    # tables often contain none of the analyst's business vocabulary.
    # Named definitions requested after a partial-context miss must be included,
    # even when generic vocabulary ranks many association tables above them.
    seeds = list(dict.fromkeys([*[name for name in ranked if name in mentioned],
                                *ranked[:min(12, max(2, limit // 5))]]))[:limit]
    chosen = set(seeds)
    for index, source in enumerate(seeds):
        paths = {source: [source]}
        pending = deque([source])
        while pending:
            current = pending.popleft()
            if len(paths[current]) >= 6:
                continue
            for target in sorted(graph[current]):
                if target not in paths:
                    paths[target] = paths[current] + [target]
                    pending.append(target)
        for target in seeds[index + 1:]:
            path = paths.get(target, [])
            if len(chosen | set(path)) <= limit:
                chosen.update(path)
    for name in ranked[:max(1, limit // 2)]:
        if len(chosen) < limit:
            chosen.add(name)
    for name in ranked:
        if name in chosen:
            for neighbor in sorted(graph[name], key=lambda n: (-scores[n], n)):
                if len(chosen) < limit:
                    chosen.add(neighbor)
    for name in ranked:
        if len(chosen) >= limit:
            break
        chosen.add(name)
    return [name for name in tables if name in chosen]


def context_spec(spec, question, limit):
    selected = set(select_tables(spec, question, limit))
    return {**spec, 'tables': [t for t in spec['tables'] if t['name'] in selected]}
