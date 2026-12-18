# Explicit revision of frozen SQL

A business question normally keeps the same SQL across data-generation rounds. Executable SQL can still use the wrong business meaning, such as counting actual closures when the question asks about upcoming contractual expiry. An explicit SQL revision queues that measurement correction separately from a data-generation change.

Use `QuestionLoop.request_sql_revision` or the locally callable `request_sql_revision` function. Inspect the frozen question first, record its exact hash, and supply the evidence and reason for changing its SQL. Run this operation only while the local question loop is idle.

```python
import json
from pathlib import Path
from telco_synthetic_data_framework.evaluate.query_revisions import (
    query_hash, request_sql_revision,
)

store = Path("project/rounds/questions")
frozen = next(q for q in json.loads((store / "bank.json").read_text())
              if q["question_id"] == "BQ-example")
expected_hash = query_hash(frozen)

request_sql_revision(
    store,
    frozen["question_id"],
    reason="Upcoming expiry requires the planned contractual expiry field. "
           "The current query uses actual closure, which records a different event.",
    expected_query_hash=expected_hash,
)
```

The hash covers the full ordered list of exact SQL strings, encoded as compact UTF-8 JSON. Whitespace and order are significant. A legacy single `sql` value is treated as a one-element list. A stale hash, a missing reason, an unknown or ambiguous question, a holdout, a missing explicit nonholdout flag, a nonexecutable query or a duplicate pending request is rejected.

The request archives the original SQL, query list, approach, round, hash and version inside `bank.json`. It records the reason and request time, then marks only that question pending. The local bank update uses one atomic replacement. No model, query or judge runs when the request is made. Existing verdicts and round reports remain untouched.

The next round uses the same configured SQL writer, schema and question with the revision reason as feedback. The ordinary read-only SQL guard and execution checks still apply. The same configured judges assess the new answer under the existing contract. A successful SQL rewrite advances the query version. Failed attempts stay pending and retain their original evidence for the next round. Final SQL after an ordinary empty-result or judge-requested rewrite is recorded in the revision receipt. Prior verdict bytes remain an unchanged prefix of the verdict history.

Round reports and briefs identify explicit corrections and their count. Verdicts mark the correction as incomparable with the prior SQL and do not label it a data regression. Later rounds freeze the new SQL normally. `compare` lists corrected-question closures and openings separately, with separate counts. Its keep/revert evidence excludes affected question IDs across the compared SQL versions. Unaffected question findings remain available to assess independent data fixes. A query correction alone cannot justify keeping a generation change.

This capability does not request revisions automatically. Existing stricter-guard, execution-failure and judge-reported query-error retries retain their ordinary behavior. Holdout selection, question definitions, judges, release criteria, checks and benchmarks are unchanged. Local revision requests must be serialized with all other bank writers. Concurrent editing and cloud-volume atomic replacement are outside this local request method.
