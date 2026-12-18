from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import validate_spec


def test_postgres_alter_constraints_keep_composite_foreign_keys_and_types():
    spec = spec_from_ddl('''
        CREATE TABLE "catalog"."parent" (
            "tenant" TEXT NOT NULL, "id" TEXT NOT NULL,
            PRIMARY KEY ("tenant", "id")
        );
        CREATE TABLE "catalog"."child" (
            "id" TEXT PRIMARY KEY, "tenant" TEXT, "parent_id" TEXT,
            "amount" NUMERIC(38,10)
        );
        ALTER TABLE "catalog"."child" ADD CONSTRAINT "parent link"
            FOREIGN KEY ("tenant", "parent_id")
            REFERENCES "catalog"."parent" ("tenant", "id");
    ''', name="external_schema", dialect="postgres")
    child = spec["tables"][1]
    assert child["foreign_keys"] == [{"columns": ["tenant", "parent_id"],
                                      "references_table": "catalog.parent",
                                      "references_columns": ["tenant", "id"]}]
    assert child["columns"][-1]["type"] == "decimal(38,10)"
    assert validate_spec(spec) == []


def test_inline_named_and_unnamed_unique_constraints_are_retained():
    spec = spec_from_ddl('''CREATE TABLE item (
        id TEXT PRIMARY KEY, code TEXT UNIQUE, a TEXT, b TEXT,
        CONSTRAINT uq_pair UNIQUE (a,b), UNIQUE (b,a)
    );''', name="constraints", dialect="sqlite")
    assert spec["tables"][0]["unique_keys"] == [["code"], ["a", "b"], ["b", "a"]]


def test_alter_primary_key_marks_columns_required_and_keeps_unique_and_checks():
    spec = spec_from_ddl('''
        CREATE TABLE item (id TEXT, code TEXT, status TEXT);
        ALTER TABLE item ADD CONSTRAINT pk PRIMARY KEY (id);
        ALTER TABLE item ADD CONSTRAINT uq UNIQUE (code);
        ALTER TABLE item ADD CONSTRAINT allowed CHECK (status IN ('open','closed'));
    ''', name="constraints", dialect="postgres")
    table = spec["tables"][0]
    assert table["primary_key"] == ["id"]
    assert table["columns"][0]["nullable"] is False
    assert table["unique_keys"] == [["code"]]
    assert table["columns"][2]["allowed_values"] == ["open", "closed"]


def test_unique_indexes_keep_column_keys_without_strengthening_partial_indexes():
    spec = spec_from_ddl('''
        CREATE TABLE item (id TEXT PRIMARY KEY, a TEXT, b TEXT);
        CREATE UNIQUE INDEX uq ON item (a,b);
        CREATE UNIQUE INDEX partial_uq ON item (b) WHERE a IS NOT NULL;
        CREATE UNIQUE INDEX expression_uq ON item (lower(a));
    ''', name="indexes", dialect="postgres")
    assert spec["tables"][0]["unique_keys"] == [["a", "b"]]


def test_repeated_declarations_do_not_duplicate_constraints():
    spec = spec_from_ddl('''
        CREATE TABLE p (id TEXT PRIMARY KEY);
        CREATE TABLE c (id TEXT PRIMARY KEY, p_id TEXT,
                       FOREIGN KEY (p_id) REFERENCES p(id), UNIQUE(p_id));
        ALTER TABLE c ADD CONSTRAINT fk FOREIGN KEY (p_id) REFERENCES p(id);
        ALTER TABLE c ADD CONSTRAINT uq UNIQUE(p_id);
    ''', name="duplicates", dialect="postgres")
    assert len(spec["tables"][1]["foreign_keys"]) == 1
    assert spec["tables"][1]["unique_keys"] == [["p_id"]]
