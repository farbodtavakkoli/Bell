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
"""Step 3 - download the pinned checkpoint (2.4 GB) into weights/hf, verify the SHA-256 of every file listed in
config/sources.json, strict-load the upstream model. ~1 min. Run with the overlay venv:
  venv/bin/python setup/03_prepare_weights.py            (--record: maintainers only, rewrite the hashes)
Transient network errors and rate limits are retried with backoff (an interrupted download resumes from
the files already in weights/hf). Every failure ends with a "STEP 03: FAIL - <cause>" line and exit 1."""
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

DOWNLOAD_ATTEMPTS = 4
BACKOFF_BASE_S = 10          # waits 10, 20, 40 s between attempts
HASH_CHUNK_BYTES = 1 << 22   # 4 MiB
RECORD_PATTERNS = ["*.json", "*.safetensors", "*.py", "LICENSE", "README.md"]


def sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fail(cause: str) -> None:
    print(f"STEP 03: FAIL - {cause}")
    sys.exit(1)


def download(repo: str, revision: str, patterns: list) -> Path:
    from huggingface_hub import snapshot_download
    try:
        from huggingface_hub.errors import (GatedRepoError, HfHubHTTPError, RepositoryNotFoundError,
                                            RevisionNotFoundError)
    except ImportError:  # older huggingface_hub releases
        from huggingface_hub.utils import (GatedRepoError, HfHubHTTPError, RepositoryNotFoundError,
                                           RevisionNotFoundError)
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            return Path(snapshot_download(repo, revision=revision, allow_patterns=patterns))
        except GatedRepoError as e:
            fail(f"authentication: {repo} is gated; accept its license on huggingface.co and set HF_TOKEN ({e})")
        except (RepositoryNotFoundError, RevisionNotFoundError) as e:
            fail(f"not found: {repo}@{revision} (check config/sources.json, or set HF_TOKEN if private) ({e})")
        except HfHubHTTPError as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (401, 403):
                fail(f"authentication (HTTP {status}): set a valid HF_TOKEN ({e})")
            cause = "rate limit (HTTP 429)" if status == 429 else f"Hugging Face HTTP error {status}"
        except (OSError, TimeoutError) as e:  # connection refused/reset, DNS, timeouts, disk errors
            cause = f"network or filesystem error: {e!r}"
        if attempt == DOWNLOAD_ATTEMPTS:
            fail(f"download failed after {DOWNLOAD_ATTEMPTS} attempts, last cause: {cause}")
        wait_s = BACKOFF_BASE_S * 2 ** (attempt - 1)
        print(f"  attempt {attempt}/{DOWNLOAD_ATTEMPTS} failed ({cause}); retrying in {wait_s} s", flush=True)
        time.sleep(wait_s)
    raise AssertionError("unreachable")


def main():
    sources_path = ROOT / "config/sources.json"
    sources = json.loads(sources_path.read_text())
    model_source = sources["model"]
    record = "--record" in sys.argv
    t0 = time.time()
    patterns = RECORD_PATTERNS if record else list(model_source["files_sha256"])
    snapshot = download(model_source["repo"], model_source["revision"], patterns)
    print(f"downloaded to {snapshot} in {time.time() - t0:.0f} s")
    if record:
        model_source["files_sha256"] = {path.name: sha256_of_file(path) for path in sorted(snapshot.iterdir())
                                        if path.is_file()}
        sources_path.write_text(json.dumps(sources, indent=1) + "\n")
        print("recorded", model_source["files_sha256"])
    mismatched = [name for name, expected in model_source["files_sha256"].items()
                  if not (snapshot / name).is_file() or sha256_of_file(snapshot / name) != expected]
    for name in model_source["files_sha256"]:
        print(f"  {'BAD ' if name in mismatched else 'OK  '} {name}")
    if mismatched:
        fail(f"SHA-256 mismatch or missing file: {mismatched}; delete weights/hf and retry")
    import torch
    import nrr_neuron as nr
    if nr.snapshot_dir() != snapshot:
        fail(f"snapshot path {snapshot} differs from the path the service uses ({nr.snapshot_dir()})")
    model = nr.build_upstream(snapshot, torch.float32)  # strict=True load of every tensor
    parameters = sum(param.numel() for param in model.parameters())
    print(f"strict load OK: {parameters:,} parameters")
    print("STEP 03: PASS")


if __name__ == "__main__":
    main()
