# Copyright 2026 Amazon.com, Inc. or its affiliates. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Rebuild data/retrieval-set.json (texts) from the pinned OTel-Embedding file and config/retrieval-ids.json."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
out = ROOT / "data/retrieval-set.json"


def main():
    ids = json.loads((ROOT / "config/retrieval-ids.json").read_text())
    want = json.loads((ROOT / "config/reference-hashes.json").read_text())["retrieval_content_sha256"]
    if out.exists():
        print(f"  exists: {out}")
        return
    from huggingface_hub import hf_hub_download
    src = json.loads((ROOT / "config/sources.json").read_text())["dataset"]
    p = Path(hf_hub_download(src["repo"], src["file"], repo_type="dataset", revision=src["revision"],
                             cache_dir=str(ROOT / "data/hf")))
    h = hashlib.sha256(p.read_bytes()).hexdigest()
    if h != src["sha256"]:
        sys.exit(f"dataset SHA-256 mismatch: {h}")
    ident = lambda s: hashlib.sha256(" ".join(s.split()).encode()).hexdigest()  # noqa: E731
    qset, dset = set(ids["queries"]), set(ids["documents"])
    queries, documents = {}, {}
    for line in p.open():
        row = json.loads(line)
        for k, v in row.items():
            if not isinstance(v, str) or not v.strip():
                continue
            i = ident(v)
            if k == "anchor" and i in qset:
                queries.setdefault(i, v)
            elif k != "anchor" and i in dset:
                documents.setdefault(i, v)
    missing = (qset - set(queries)) | (dset - set(documents))
    if missing:
        sys.exit(f"{len(missing)} ids not found in the dataset file")
    content = {"queries": queries, "documents": documents, "relevant_docs": ids["relevant_docs"]}
    csha = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if csha != want:
        sys.exit(f"retrieval content SHA-256 {csha} != validated {want}")
    full = {k: ids[k] for k in ("dataset", "revision", "selection", "limitations", "threshold_ndcg10_degradation")}
    full.update(content)
    out.write_text(json.dumps(full, ensure_ascii=False))
    print(f"  {len(queries)} queries, {len(documents)} documents, content sha256 matches the validated set")


if __name__ == "__main__":
    main()
