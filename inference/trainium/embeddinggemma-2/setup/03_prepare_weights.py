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
"""Step 3 - download the pinned checkpoint into weights/hf, verify every file's SHA-256, and strict-load the
text model. ~1-3 min (1.5 GB). Run with the overlay venv: venv/bin/python setup/03_prepare_weights.py"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["HF_HOME"] = str(ROOT / "weights/hf")
os.environ["HF_HUB_OFFLINE"] = "0"
os.environ.pop("TRANSFORMERS_OFFLINE", None)
sys.path.insert(0, str(ROOT / "src"))


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    from huggingface_hub import snapshot_download
    src = json.loads((ROOT / "config/sources.json").read_text())["model"]
    files = src["files_sha256"]
    t0 = time.time()
    path = Path(snapshot_download(src["repo"], revision=src["revision"], allow_patterns=list(files)))
    print(f"downloaded to {path} in {time.time() - t0:.0f} s")
    bad = []
    for name, want in files.items():
        have = sha256(path / name)
        print(f"  {'OK  ' if have == want else 'BAD '} {name} {have[:16]}")
        if have != want:
            bad.append(name)
    if bad:
        sys.exit(f"STEP 03: FAIL - SHA-256 mismatch for {bad}; delete weights/hf and retry")
    import torch
    import eg2_neuron as eg
    if eg.snapshot_dir() != path:
        sys.exit(f"STEP 03: FAIL - snapshot dir mismatch: {eg.snapshot_dir()} != {path}")
    m = eg.build_upstream(path, torch.float32)  # strict=True load of every text-model tensor
    n = sum(p.numel() for p in m.parameters())
    print(f"strict load OK: text model {n / 1e6:.1f} M parameters")
    print("STEP 03: PASS (manifest_match=True)")


if __name__ == "__main__":
    main()
