"""Detect equality comparisons between incompatible declared entity keys."""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, traverse_scope


def identity_join_problems(spec, sql, table_ref, *, dialect='spark'):
    """Inspect direct key equality, including simple CTE and subquery projections.

    Unknown provenance is left unclassified. At least one side must carry an explicit
    foreign-key declaration. Matching names or scalar types do not establish identity.
    """
    tables={t['name']:t for t in spec['tables']}
    refs={table_ref(name).replace('`','').replace('"','').lower():name for name in tables}
    tree=sqlglot.parse_one(sql,read=dialect)

    def table_name(source):
        return refs.get('.'.join(p for p in (source.catalog,source.db,source.name) if p).lower())

    def unwrap(expression):
        while isinstance(expression,(exp.Alias,exp.Cast,exp.Paren)):
            expression=expression.this
        return expression

    def resolve(scope,column,seen=frozenset()):
        column=unwrap(column)
        if not isinstance(column,exp.Column):return None
        marker=(id(scope),column.table.lower(),column.name.lower())
        if marker in seen:return None
        seen=seen|{marker}
        sources={name.lower():source for name,(_,source) in scope.selected_sources.items()}
        if column.table and column.table.lower() not in sources and scope.parent is not None:
            return resolve(scope.parent,column,seen)
        choices=[sources.get(column.table.lower())] if column.table else list(sources.values())
        found=[]
        for source in choices:
            if isinstance(source,exp.Table):
                name=table_name(source)
                if name:
                    match=next((c['name'] for c in tables[name]['columns'] if c['name'].lower()==column.name.lower()),None)
                    if match:found.append((name,match))
            elif isinstance(source,Scope):
                selections=source.expression.selects
                aliases=source.outer_columns
                for index,selection in enumerate(selections):
                    alias=aliases[index] if index<len(aliases) else selection.alias_or_name
                    if alias.lower()==column.name.lower():
                        branches=getattr(source,'set_operation_scopes',getattr(source,'union_scopes',[]))
                        if branches:
                            origins=[resolve(branch,branch.expression.selects[index],seen) for branch in branches]
                            identities=[identity(*origin) if origin else None for origin in origins]
                            if identities and all(item and item[0]==identities[0][0] for item in identities):
                                found.append(origins[0])
                        else:
                            result=resolve(source,selection,seen)
                            if result:found.append(result)
        return found[0] if len(found)==1 else None

    def identity(name,column,seen=frozenset()):
        marker=(name,column)
        if marker in seen:return None
        table=tables[name]
        links=[fk for fk in table.get('foreign_keys',[]) if fk['columns']==[column] and len(fk['references_columns'])==1]
        if len(links)==1:
            target=links[0]['references_table'];key=links[0]['references_columns'][0]
            canonical=identity(target,key,seen|{marker})
            return (canonical[0] if canonical else (target,key),True)
        if table.get('primary_key')==[column]:return (marker,False)
        return None

    problems=[];seen=set()
    for scope in traverse_scope(tree):
        comparisons = [(equal.this, equal.expression) for equal in scope.find_all(exp.EQ)]
        comparisons.extend((inside.this, candidate)
                           for inside in scope.find_all(exp.In) for candidate in inside.expressions)
        for left_expression, right_expression in comparisons:
            left,right=resolve(scope,left_expression),resolve(scope,right_expression)
            if not left or not right:continue
            first,second=identity(*left),identity(*right)
            if not first or not second or not (first[1] or second[1]) or first[0]==second[0]:continue
            signature=tuple(sorted((left,right)))
            if signature in seen:continue
            seen.add(signature)
            problems.append({'left':'.'.join(left),'left_identity':'.'.join(first[0]),
                             'right':'.'.join(right),'right_identity':'.'.join(second[0])})
    return problems


def identity_join_problem(spec,sql,table_ref,*,dialect='spark'):
    problems=identity_join_problems(spec,sql,table_ref,dialect=dialect)
    if not problems:return None
    descriptions=[f"{row['left']} identifies {row['left_identity']}, while {row['right']} identifies {row['right_identity']}"
                  for row in problems[:4]]
    return ('Equality joins incompatible entity keys: '+'; '.join(descriptions)+
            '. Follow declared foreign keys through the appropriate bridge. Similar names or key values do not establish a relationship.')
