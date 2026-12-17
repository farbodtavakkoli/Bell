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
"""Download the released checkpoint at the pinned revision, merge the LoRA adapter in FP32 on CPU, and write
the serving checkpoint to weights/prepared/ plus the frozen reference cases to data/refs/reference-cases.json.

Checks, in order: provenance (base revision, head/adapter SHA-256), merged model vs unmerged reference on four
fixed cases (logits atol/rtol 1e-4, probabilities 1e-5), reload equality, and the SHA-256 manifest of the
validated deployment (config/checkpoint-manifest.json). A manifest mismatch is reported, not fatal, because
different CPU math libraries can change the last bit of merged weights; the tolerance checks are the gate.

Run: DECIDER_ONLINE=1 . config/env.sh && python setup/03_prepare_weights.py
(CPU only, ~20 GB RAM, ~1-2 min plus the ~6 GB download)

Fine-tuned checkpoint: DECIDER_CHECKPOINT_DIR=/path/to/checkpoint uses a local strands-decider checkpoint
(head.safetensors, lora/, tokenizer, strands_decider_config.json) instead of the Hugging Face release. Its
files are verified against its SHA256SUMS.json (every listed file) or, for Hugging Face-style exports, its
provenance.json (head and adapter); its base revision must equal the pinned one; the manifest comparison is
skipped (it describes the released model).
"""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(os.environ.get("DECIDER_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / "src"))

SRC = json.loads((ROOT / "config/sources.json").read_text())
MODEL, REVISION = SRC["model"]["repo"], SRC["model"]["revision"]
BASE_REVISION = SRC["base_model"]["revision"]
CASES = [
    ("I cannot log in.", "Route this request.", {"access": "Password or login", "billing": "Payments"}),
    ("我的付款失败了。", "Route this request.", {"access": "Password or login", "billing": "Payments"}),
    ("", "Select the first named option.", {"one": "First", "two": "Second"}),
    ("<answer> مرحبا 🙂", "Choose a category.", {"a": "Greeting", "b": "Invoice", "c": "Delivery"}),
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fetch_released(released: Path) -> str:
    """Download and verify the pinned Hugging Face release. Returns the checkpoint label."""
    from huggingface_hub import snapshot_download

    snapshot_download(MODEL, revision=REVISION, local_dir=released)
    prov = json.loads((released / "provenance.json").read_text())
    if prov["base_model_revision"] != BASE_REVISION:
        raise SystemExit(f"checkpoint base revision {prov['base_model_revision']} != pinned {BASE_REVISION}")
    for name, field in [("head.safetensors", "head_sha256"), ("lora/adapter_model.safetensors", "adapter_sha256")]:
        if sha(released / name) != prov[field]:
            raise SystemExit(f"{name} sha256 mismatch")
    print("released checkpoint verified", flush=True)
    return REVISION


def verify_local(src: Path) -> int:
    """Verify a local checkpoint's files and base revision. Returns the number of files checked."""
    sums_file, prov_file = src / "SHA256SUMS.json", src / "provenance.json"
    prov = json.loads(prov_file.read_text()) if prov_file.exists() else {}
    if sums_file.exists():
        want = json.loads(sums_file.read_text())
    elif prov:  # Hugging Face-style export, as in the released checkpoint
        want = {"head.safetensors": prov["head_sha256"], "lora/adapter_model.safetensors": prov["adapter_sha256"]}
    else:
        raise SystemExit(f"{src}: SHA256SUMS.json or provenance.json is required to verify a local checkpoint")
    bad = [name for name, h in want.items() if not (src / name).is_file() or sha(src / name) != h]
    if bad:
        raise SystemExit(f"{src}: sha256 mismatch or missing file: {bad}")
    cfg = json.loads((src / "strands_decider_config.json").read_text())
    base_revision = cfg.get("base_revision") or prov.get("base_model_revision")
    if base_revision != BASE_REVISION:
        raise SystemExit(f"checkpoint base revision {base_revision} != pinned {BASE_REVISION}")
    return len(want)


def stage_local(src: Path, released: Path) -> str:
    """Copy a local fine-tuned checkpoint into weights/released and verify it. Returns the checkpoint label."""
    checked = verify_local(src)
    if released.exists():
        shutil.rmtree(released)
    shutil.copytree(src, released)
    print(json.dumps({"local_checkpoint": str(src), "files_verified": checked, "base_revision": BASE_REVISION}),
          flush=True)
    return "local:" + sha(released / "lora/adapter_model.safetensors")[:16]


def main():
    import torch
    from safetensors.torch import load_file, save_file
    from strands_decider.modeling import StrandsDeciderModel

    from decider_tn.model import MAX_OPTIONS, Decider
    from decider_tn.protocol import encode_question  # Same tokenization path as serving.

    torch.set_num_threads(4)
    torch.manual_seed(20261106)
    released, dest = ROOT / "weights/released", ROOT / "weights/prepared"
    local = os.environ.get("DECIDER_CHECKPOINT_DIR")
    label = stage_local(Path(local).resolve(), released) if local else fetch_released(released)

    ref = StrandsDeciderModel.load(str(released), attn_implementation="eager").float().eval().requires_grad_(False)
    # Fitted per-kind temperature where present, else the global one (upstream infer._temperatures).
    temp = float((ref.config.temperature_by_kind or {}).get("choice", ref.config.temperature))
    rows = []
    for state, instructions, options in CASES:
        ids, idx = encode_question(ref.tokenizer, {"state": state, "instructions": instructions, "options": options})
        with torch.inference_mode():
            out = ref(input_ids=torch.tensor([ids]), attention_mask=torch.ones(1, len(ids), dtype=torch.long),
                      opt_idx=torch.tensor([idx]), n_slots=torch.tensor([len(idx)]), temperature=temp)
        rows.append(dict(state=state, instructions=instructions, options=options, ids=ids, option_indices=idx,
                         logits=out["logits"][0].tolist(), probabilities=out["log_probs"][0].exp().tolist()))

    torso = ref.torso.merge_and_unload(safe_merge=True)  # FP32 merge
    cand = Decider(torso, ref.head).eval().requires_grad_(False)
    report = []
    for r in rows:
        opt = torch.tensor(r["option_indices"] + [0] * (MAX_OPTIONS - len(r["option_indices"])), dtype=torch.long)
        with torch.inference_mode():
            raw = cand(torch.tensor([r["ids"]]), torch.tensor([len(r["ids"]) - 1]), opt)
        logits = raw[:len(r["option_indices"])] / temp
        exp_l, exp_p = torch.tensor(r["logits"]), torch.tensor(r["probabilities"])
        prob_diff = float((logits.softmax(-1) - exp_p).abs().max())
        ok = torch.allclose(logits, exp_l, atol=1e-4, rtol=1e-4) and prob_diff <= 1e-5
        report.append({"passed": bool(ok), "logit_max_abs": float((logits - exp_l).abs().max())})
    print(json.dumps({"merge_check": report}), flush=True)
    if not all(r["passed"] for r in report):
        raise SystemExit("merged model does not match the unmerged reference")

    dest.mkdir(parents=True, exist_ok=True)
    config = torso.config.to_dict()
    config.update(architectures=["FreshDeciderForSequenceClassification"],
                  decider_pointer_dim=int(ref.config.pointer_dim),
                  decider_temperature=temp, num_labels=24, decider_checkpoint_revision=label)
    (dest / "config.json").write_text(json.dumps(config, indent=2))
    ref.tokenizer.save_pretrained(dest)
    state = {k: v.detach().cpu().contiguous() for k, v in cand.state_dict().items()}
    save_file(state, str(dest / "model.safetensors"))
    back = load_file(str(dest / "model.safetensors"))
    if set(back) != set(state) or not all(torch.equal(back[k], v) for k, v in state.items()):
        raise SystemExit("reload mismatch")

    refs = ROOT / "data/refs"
    refs.mkdir(parents=True, exist_ok=True)
    (refs / "reference-cases.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False))

    if local:
        print(json.dumps({"prepared": str(dest), "checkpoint": label, "manifest_match": None,
                          "note": "local checkpoint: no recorded manifest; the merge check above is the gate"}),
              flush=True)
        return
    want = json.loads((ROOT / "config/checkpoint-manifest.json").read_text())
    got = {n: sha(dest / n) for n in want}
    diff = [n for n in want if got[n] != want[n]]
    print(json.dumps({"prepared": str(dest), "manifest_match": not diff, "mismatched": diff}), flush=True)
    if diff:
        print("NOTE: merged weights differ bitwise from the validated deployment; tolerance checks passed. "
              "Check the service with setup/06_smoke_test.sh and scripts/client_eval.py quality.", flush=True)


if __name__ == "__main__":
    main()
