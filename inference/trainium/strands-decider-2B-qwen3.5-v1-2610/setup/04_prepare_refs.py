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
"""Frozen FP32 CPU references for the smoke test and quality gates (unmerged released model, eager attention).

  python setup/04_prepare_refs.py                 # boundary fixtures for every bucket (~10-30 min CPU)
  python setup/04_prepare_refs.py --quality       # + download the public quality sources and build the 346-item
                                                  #   reference set (resumable; ~65-75 min on CPU, 4 threads)

Boundary fixtures: the first reference case, left-padded with a neutral token to lengths at and around each
bucket edge. Quality set: choice rows from JevBench public (held out) and the strands-decider synthetic eval
(development), pinned by commit and SHA-256 in config/sources.json; exclusions use only task type, duplicates
and the 4096-token contract, never labels or model outputs.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
from pathlib import Path

ROOT = Path(os.environ.get("DECIDER_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / "src"))

import torch  # noqa: E402
from strands_decider.modeling import StrandsDeciderModel  # noqa: E402

from decider_tn.protocol import encode_question, validate_payload  # noqa: E402
from decider_tn.http import open_http  # noqa: E402

REFS = ROOT / "data/refs"
LENGTHS = {256: (127, 128, 129, 255, 256), 512: (257, 511, 512), 1024: (513, 1023, 1024),
           2048: (1025, 2047, 2048), 4096: (2049, 4095, 4096)}
KNOWN = {  # SHA-256 of the files produced for the validated deployment (informational)
    "reference-boundaries-256.json": "f414f3c68ea4af7340c18e90b1ecf41085412c342959add72a17824b43f35e20",
    "reference-boundaries-512.json": "5b15f63c6e75b05e6d41c0cb333445338f1c88443822e8fffd75c417e4ee5de5",
    "reference-boundaries-1024.json": "023500ba780b9b7f44df1ca675ecceb1e55816a3c9e1a24e022d89c7db3f7a61",
    "reference-boundaries-2048.json": "f4dc11d97c1fd6120a86b192bb08b8d94ef7c266a8ccd56e3c88741d57eac815",
    "reference-boundaries-4096.json": "9f9f76ea6eecd15e7a3f24f31bc47bf67d94205db12320236c1ad8c5a223ab92",
    "quality-inputs.jsonl": "fd4e861e6eeefa615022f14770a20794ce8eff5e3a071a8e52f598a1df742e5d",
}


def digest(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def run(ref, ids, idx, temp):
    with torch.inference_mode():
        out = ref(input_ids=torch.tensor([ids]), attention_mask=torch.ones(1, len(ids), dtype=torch.long),
                  opt_idx=torch.tensor([idx]), n_slots=torch.tensor([len(idx)]), temperature=temp)
    if not torch.isfinite(out["logits"]).all():
        raise RuntimeError("reference forward produced non-finite logits")
    return out


def boundaries(ref, temp):
    seed = json.loads((REFS / "reference-cases.json").read_text())[0]
    filler = ref.tokenizer.backend_tokenizer.encode(" context", add_special_tokens=False).ids[0]
    for bucket, lengths in LENGTHS.items():
        name = f"reference-boundaries-{bucket}.json"
        if (REFS / name).exists():
            print("exists", name, flush=True)
            continue
        rows = []
        for length in lengths:
            extra = length - len(seed["ids"])
            ids, idx = [filler] * extra + seed["ids"], [i + extra for i in seed["option_indices"]]
            logits = run(ref, ids, idx, temp)["logits"][0]
            rows.append({"case_id": f"synthetic-length-{length}",
                         "provenance": "Frozen first fixture with repeated neutral token prefix",
                         "representative_quality_case": False, "length": length, "filler_token": filler,
                         "ids": ids, "option_indices": idx, "logits": logits.tolist(),
                         "probabilities": logits.softmax(-1).tolist()})
        payload = json.dumps(rows, indent=2).encode()
        (REFS / name).write_bytes(payload)
        sha = digest(payload)
        print(json.dumps({"file": name, "sha256": sha, "matches_validated": sha == KNOWN[name]}), flush=True)


DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_TIMEOUT_S = 120


def download(url, dest, sha256):
    """Fetch `url` to `dest` only if its SHA-256 matches: written to a .part file, verified, then renamed, so a
    failed or partial download is never reused by a later run. Retries transient network errors."""
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with open_http(url, timeout=DOWNLOAD_TIMEOUT_S, allow_redirects=True) as r:
                part.write_bytes(r.read())
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            part.unlink(missing_ok=True)
            if attempt == DOWNLOAD_ATTEMPTS:
                sys.exit(f"download of {dest.name} from {url} failed after {attempt} attempts: {e}")
            print(f"download of {dest.name} failed ({e}); retry {attempt}/{DOWNLOAD_ATTEMPTS - 1}", flush=True)
            time.sleep(5 * attempt)
    got = digest(part.read_bytes())
    if got != sha256:
        part.unlink()
        sys.exit(f"sha256 mismatch for {dest.name} from {url}: got {got}, expected {sha256} (pinned in "
                 f"config/sources.json); the upstream file changed or the download was corrupted")
    os.replace(part, dest)


def fetch_sources():
    src = ROOT / "data/sources"
    src.mkdir(parents=True, exist_ok=True)
    for e in json.loads((ROOT / "config/sources.json").read_text())["quality_sources"]:
        p = src / e["file"]
        if p.exists() and digest(p.read_bytes()) == e["sha256"]:
            continue
        if p.exists():
            print(f"{p.name}: sha256 mismatch on disk, downloading again", flush=True)
        download(e["url"], p, e["sha256"])
    return src


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def quality(ref, temp):
    src = fetch_sources()
    roles = {e["file"]: e["role"] for e in json.loads((ROOT / "config/sources.json").read_text())["quality_sources"]}
    seen, records, exclusions = {}, [], []
    for name in ["development.jsonl", "original.jsonl", "easy.jsonl", "hard.jsonl"]:  # development first: dedupe
        role = roles[name]
        for i, line in enumerate((src / name).read_text().splitlines()):
            row = json.loads(line)
            item_id = f"{name}:{row.get('id', i)}"
            kind = row.get("kind") if name == "development.jsonl" else row["question"]["type"]
            if kind != "choice":
                exclusions.append({"id": item_id, "role": role, "reason": "not_choice"})
                continue
            if name == "development.jsonl":
                options = dict(row["options"])
                q = {"state": row["state"], "instructions": row["instructions"], "options": options}
                label = row["label"]
            else:
                q = {"state": row["state"], "instructions": row["question"]["instructions"],
                     "options": row["question"]["criteria"]}
                label = list(q["options"]).index(row["expected"])
            fp = digest(canonical(q))
            if fp in seen:
                exclusions.append({"id": item_id, "role": role, "reason": "duplicate_input",
                                   "first_occurrence": seen[fp]})
                continue
            seen[fp] = item_id
            try:
                validate_payload({"questions": [q]})
                ids, pos = encode_question(ref.tokenizer, q)
            except ValueError as err:
                # Log the upstream text when protocol wrapped it (offline log, not a client response).
                exclusions.append({"id": item_id, "role": role, "reason": "contract_or_context",
                                   "detail": str(err.__cause__ or err)})
                continue
            records.append({"id": item_id, "role": role, "input_sha256": fp, "question": q, "label_index": label,
                            "token_ids": ids, "option_indices": pos, "token_length": len(ids)})
    encoded = b"".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode() + b"\n" for r in records)
    (REFS / "quality-inputs.jsonl").write_bytes(encoded)
    (REFS / "quality-exclusions.json").write_text(json.dumps(exclusions, indent=2))
    print(json.dumps({"eligible": len(records), "excluded": len(exclusions), "inputs_sha256": digest(encoded),
                      "matches_validated": digest(encoded) == KNOWN["quality-inputs.jsonl"]}), flush=True)
    out = REFS / "quality-reference.jsonl"
    done = {json.loads(l)["id"] for l in out.read_text().splitlines()} if out.exists() else set()
    for r in records:
        if r["id"] in done:
            continue
        o = run(ref, r["token_ids"], r["option_indices"], temp)
        res = {"id": r["id"], "input_sha256": r["input_sha256"], "logits": o["logits"][0].tolist(),
               "probabilities": o["log_probs"][0].exp().tolist()}
        with out.open("a") as f:
            f.write(json.dumps(res, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        done.add(r["id"])
        print(json.dumps({"completed": len(done), "eligible": len(records), "tokens": r["token_length"]}), flush=True)
    (REFS / "quality-reference-complete.json").write_text(json.dumps(
        {"reference_count": len(done), "reference_sha256": digest(out.read_bytes()),
         "reference_precision": "fp32", "reference_adapter": "unmerged"}, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quality", action="store_true", help="also build the 346-item quality references (hours)")
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args()
    torch.set_num_threads(args.threads)
    ref = StrandsDeciderModel.load(str(ROOT / "weights/released"), attn_implementation="eager")
    ref = ref.float().eval().requires_grad_(False)
    # Fitted per-kind temperature where present, else the global one (upstream infer._temperatures).
    temp = float((ref.config.temperature_by_kind or {}).get("choice", ref.config.temperature))
    boundaries(ref, temp)
    if args.quality:
        quality(ref, temp)
    sums = "".join(f"{digest(p.read_bytes())}  {p.name}\n" for p in sorted(REFS.iterdir()) if p.name != "SHA256SUMS")
    (REFS / "SHA256SUMS").write_text(sums)


if __name__ == "__main__":
    main()
