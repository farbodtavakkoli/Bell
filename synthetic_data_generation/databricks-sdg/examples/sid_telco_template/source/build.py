"""Check the model and write ../schema.databricks.sql (Unity Catalog DDL), ../schema.sql (DDL for intake-ddl) and
model.json. Exits with 1 on any error."""
import json, re, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from model import CLUSTER_BY, SCHEMAS, TABLE_CHECKS, TABLES, TABLE_FOREIGN_KEYS, COLUMN_ROLES
from full_schema import settings as complete_settings, generation as complete_generation, coverage, annotate_references

HERE = Path(__file__).parent
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")
errors, warnings = [], []


def parse_column(spec):
    body, _, comment = spec.partition("|")
    tokens = body.split()
    col = {"name": tokens[0], "type": tokens[1], "nullable": True, "comment": comment.strip(), "ref": None, "in": None, "range": None}
    rest = " ".join(tokens[2:])
    if re.search(r"\bnn\b", rest):
        col["nullable"] = False
    m = re.search(r"->\s*([a-z_]+\.[a-z_]+)", rest)
    if m:
        col["ref"] = m.group(1)
    m = re.search(r"in\(([^)]*)\)", rest)
    if m:
        col["in"] = [v.strip() for v in m.group(1).split(",") if v.strip()]
    m = re.search(r"range\(([^)]*)\)", rest)
    if m:
        lo, hi = (float(x) for x in m.group(1).split(","))
        col["range"] = [lo, hi]
    return col


tables = {}
for entry in TABLES:
    name, comment, cols = entry[0], entry[1], entry[2]
    pk = entry[3] if len(entry) > 3 else None
    parsed = [parse_column(c) for c in cols]
    if name in tables:
        errors.append(f"duplicate table {name}")
    tables[name] = {"name": name, "comment": comment, "columns": parsed, "pk": pk or [parsed[0]["name"]]}

types_ok = re.compile(r"^(STRING|INT|BIGINT|DOUBLE|BOOLEAN|DATE|TIMESTAMP|DECIMAL\(\d+,\d+\))$")
for t in tables.values():
    schema, short = t["name"].split(".")
    if schema not in SCHEMAS:
        errors.append(f"{t['name']}: schema not declared")
    if not SNAKE.match(short):
        errors.append(f"{t['name']}: table name not snake_case")
    if not t["comment"]:
        errors.append(f"{t['name']}: no table comment")
    names = [c["name"] for c in t["columns"]]
    if len(names) != len(set(names)):
        errors.append(f"{t['name']}: duplicate column")
    by = {c["name"]: c for c in t["columns"]}
    for k in t["pk"]:
        if k not in by:
            errors.append(f"{t['name']}: primary key column {k} missing")
        elif by[k]["nullable"]:
            errors.append(f"{t['name']}: primary key column {k} is nullable")
    if len(t["pk"]) == 1 and t["pk"][0] not in (f"{short}_id",) and not t["pk"][0].endswith("_id") and t["pk"][0] != "calendar_date":
        warnings.append(f"{t['name']}: primary key {t['pk'][0]} is not named <table>_id")
    for c in t["columns"]:
        if not SNAKE.match(c["name"]):
            errors.append(f"{t['name']}.{c['name']}: column not snake_case")
        if not types_ok.match(c["type"]):
            errors.append(f"{t['name']}.{c['name']}: unknown type {c['type']}")
        if not c["comment"]:
            errors.append(f"{t['name']}.{c['name']}: no comment")
        if c["in"] is not None and (not c["in"] or c["type"] != "STRING"):
            errors.append(f"{t['name']}.{c['name']}: allowed values need a STRING column and at least one value")
        if c["range"] and c["range"][0] >= c["range"][1]:
            errors.append(f"{t['name']}.{c['name']}: empty range")
        if c["ref"]:
            target = tables.get(c["ref"]) or next((x for x in [e for e in TABLES if e[0] == c["ref"]]), None)
            if c["ref"] not in {e[0] for e in TABLES}:
                errors.append(f"{t['name']}.{c['name']}: references unknown table {c['ref']}")
            if not c["name"].endswith("_id") and c["ref"] != "reference.calendar_date":
                errors.append(f"{t['name']}.{c['name']}: foreign key not named *_id")

for name, checks_ in TABLE_CHECKS.items():
    cols = {c["name"] for c in tables.get(name, {"columns": []})["columns"]}
    if name not in tables:
        errors.append(f"table check on unknown table {name}")
    for label, expr in checks_:
        for word in re.findall(r"[a-z_]+", re.sub(r"'(?:''|[^'])*'", "", expr)):
            if word not in cols and word not in ("is", "null", "not", "and", "or"):
                errors.append(f"{name}: table check {label} uses unknown column {word}")
for name, keys in CLUSTER_BY.items():
    cols = {c["name"] for c in tables.get(name, {"columns": []})["columns"]}
    for k in keys:
        if k not in cols:
            errors.append(f"{name}: cluster key {k} is not a column")

# Foreign keys point at the target's single-column primary key, with the same type.
fks = []
for t in tables.values():
    for c in t["columns"]:
        if c["ref"] and c["ref"] in tables:
            target = tables[c["ref"]]
            if len(target["pk"]) != 1:
                errors.append(f"{t['name']}.{c['name']}: target {c['ref']} has a composite key")
                continue
            tcol = next(x for x in target["columns"] if x["name"] == target["pk"][0])
            if tcol["type"] != c["type"]:
                errors.append(f"{t['name']}.{c['name']}: type {c['type']} differs from {c['ref']}.{tcol['name']} {tcol['type']}")
            fks.append((t["name"], c["name"], c["ref"], tcol["name"]))

for name, references in TABLE_FOREIGN_KEYS.items():
    for cols, parent, refs in references:
        if name not in tables or parent not in tables:
            errors.append(f"{name}: unknown composite FK table {parent}")
            continue
        child_cols = {c['name']: c for c in tables[name]['columns']}
        parent_cols = {c['name']: c for c in tables[parent]['columns']}
        if len(cols) != len(refs) or refs != tables[parent]['pk']:
            errors.append(f"{name}: composite FK must match target primary key")
        for cc, pc in zip(cols, refs):
            if cc not in child_cols or pc not in parent_cols or child_cols[cc]['type'] != parent_cols[pc]['type']:
                errors.append(f"{name}: invalid composite FK column {cc} -> {parent}.{pc}")
        fks.append((name, tuple(cols), parent, tuple(refs)))

# Every table is linked to the model, and tables can be created parents first.
adj = defaultdict(set)
for child, _, parent, _ in fks:
    adj[child].add(parent); adj[parent].add(child)
seen, stack = set(), ["commercial.customer"]
while stack:
    n = stack.pop()
    if n in seen:
        continue
    seen.add(n); stack.extend(adj[n])
for name in tables:
    if name not in seen:
        errors.append(f"{name}: not connected to the rest of the model by any foreign key")
deps = {n: {p for c, _, p, _ in fks if c == n and p != n} for n in tables}
order, placed = [], set()
while len(order) < len(tables):
    ready = sorted(n for n in tables if n not in placed and deps[n] <= placed)
    if not ready:
        cycle = sorted(n for n in tables if n not in placed)
        errors.append(f"foreign-key cycle among: {cycle}")
        order.extend(cycle)
        break
    order.extend(ready); placed.update(ready)


def q(s):
    return s.replace("'", "''")


def checks(t):
    out = [(label, expr) for label, expr in TABLE_CHECKS.get(t["name"], [])]
    for c in t["columns"]:
        if c["in"]:
            vals = ", ".join(f"'{v}'" for v in c["in"])
            out.append((c["name"], f"{c['name']} IN ({vals})"))
        if c["range"]:
            lo, hi = c["range"]
            fmt = lambda v: str(int(v)) if v == int(v) else str(v)  # noqa: E731
            out.append((c["name"], f"{c['name']} BETWEEN {fmt(lo)} AND {fmt(hi)}"))
    return out


if errors:
    for error in errors:
        print('ERROR', error)
    sys.exit(1)

db, fw = [], []
db.append("-- SID-aligned template data model for a convergent telco (mobile, home internet, voice, business).")
db.append("-- Databricks Unity Catalog DDL. Run with a catalog selected: USE CATALOG <your_catalog>;")
db.append(f"-- {len(SCHEMAS)} schemas, {len(tables)} tables. Primary and foreign keys are informational (Unity Catalog);")
db.append("-- allowed values and ranges are Delta CHECK constraints, added after the tables.\n")
for s, (sid, desc) in SCHEMAS.items():
    db.append(f"CREATE SCHEMA IF NOT EXISTS {s} COMMENT '{q(desc)} ({q(sid)})';")
db.append("")
fw.append("-- SID telco template for telco-synthetic-data-framework intake-ddl (CHECK constraints inline).\n-- Generated by source/build.py from source/model.py; schema.databricks.sql is the Unity Catalog version.\n")
for name in order:
    t = tables[name]
    short = name.split(".")[1]
    lines, flines = [], []
    for c in t["columns"]:
        nn = " NOT NULL" if not c["nullable"] else ""
        lines.append(f"  {c['name']} {c['type']}{nn} COMMENT '{q(c['comment'])}'")
        chk = "".join(f" CHECK ({expr})" for col, expr in checks(t) if col == c["name"])
        flines.append(f"  {c['name']} {c['type']}{nn}{chk}")
    pk = f"  CONSTRAINT {short}_pk PRIMARY KEY ({', '.join(t['pk'])})"
    fk = [f"  CONSTRAINT {short}_{c['name']}_fk FOREIGN KEY ({c['name']}) REFERENCES {c['ref']} ({tables[c['ref']]['pk'][0]})"
          for c in t["columns"] if c["ref"]]
    fk += [f"  CONSTRAINT {short}_source_{i}_fk FOREIGN KEY ({', '.join(cols)}) REFERENCES {parent} ({', '.join(refs)})"
           for i, (cols, parent, refs) in enumerate(TABLE_FOREIGN_KEYS.get(name, []))]
    cluster = f"\nCLUSTER BY ({', '.join(CLUSTER_BY[name])})" if name in CLUSTER_BY else ""
    db.append(f"CREATE TABLE IF NOT EXISTS {name} (\n" + ",\n".join(lines + [pk] + fk) + f"\n){cluster}\nCOMMENT '{q(t['comment'])}';\n")
    tchk = [f"  CONSTRAINT {short}_{label}_chk CHECK ({expr})" for label, expr in TABLE_CHECKS.get(name, [])]
    fw.append(f"CREATE TABLE {name} (\n" + ",\n".join(flines + [pk] + fk + tchk) + f"\n) COMMENT '{q(t['comment'])}';\n")
db.append("-- Allowed values and ranges")
for name in order:
    for col, expr in checks(tables[name]):
        db.append(f"ALTER TABLE {name} ADD CONSTRAINT {name.split('.')[1]}_{col}_chk CHECK ({expr});")

(HERE.parent / "schema.databricks.sql").write_text("\n".join(db) + "\n")
(HERE.parent / "schema.sql").write_text("\n".join(fw) + "\n")
(HERE / "model.json").write_text(json.dumps({"schemas": SCHEMAS, "order": order, "tables": tables, "table_foreign_keys": TABLE_FOREIGN_KEYS}, indent=1))
# The specification is built with its reviewed generation settings alongside the DDL.
sys.path.insert(0, str(HERE.parents[2] / "src"))
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec
spec = complete_spec(spec_from_ddl((HERE.parent / "schema.sql").read_text(), name="sid_telco_template"))
# Specification order is stable when new provenance foreign keys alter DDL order.
spec_order = json.loads((HERE / "specification_table_order.json").read_text())
if len(spec_order) != len(set(spec_order)) or set(spec_order) != {table['name'] for table in spec['tables']}:
    raise ValueError('Specification table order must list every table exactly once')
positions = {name: index for index, name in enumerate(spec_order)}
spec['tables'].sort(key=lambda table: positions[table['name']])
spec["description"] = (HERE.parent / "description.md").read_text().strip()
spec["source"] = {"kind": "ddl", "reference": "schema.sql"}
settings = complete_settings(json.loads((HERE / "spec_settings.json").read_text()))
for table in spec["tables"]:
    saved = settings.get(table["name"], {})
    table.update(saved.get("table", {}))
    for column in table["columns"]:
        column.update(saved.get("columns", {}).get(column["name"], {}))
        if column["name"] in COLUMN_ROLES.get(table["name"], {}):
            column["role"] = COLUMN_ROLES[table["name"]][column["name"]]
    if table["name"] in COLUMN_ROLES:
        table["temporal_order"] = [pair for pair in table.get("temporal_order", [])
                                   if all(next(c["role"] for c in table["columns"] if c["name"] == col) != "other" for col in pair)]
annotate_references(spec)
spec["generation"] = complete_generation(json.loads((HERE / "generation.json").read_text()))
(HERE.parent / "schema_spec.json").write_text(json.dumps(spec, indent=2) + "\n")
(HERE.parent / 'schema_coverage.json').write_text(json.dumps(coverage(spec), indent=2) + '\n')
n_cols = sum(len(t["columns"]) for t in tables.values())
print(f"{len(SCHEMAS)} schemas, {len(tables)} tables, {n_cols} columns, {len(fks)} foreign keys, "
      f"{sum(len(checks(t)) for t in tables.values())} check constraints")
for w in warnings:
    print("WARN", w)
for e in errors:
    print("ERROR", e)
sys.exit(1 if errors else 0)
