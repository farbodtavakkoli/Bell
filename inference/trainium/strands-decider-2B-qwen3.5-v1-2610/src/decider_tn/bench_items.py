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
"""Bucket lengths and fixed-length benchmark inputs (stdlib only, so the HTTP client can import it without torch).

One frozen reference case, left-padded with the frozen filler token to exactly `bucket` tokens, with the
option indices shifted by the padding. Used by the latency benchmark, the L5 perf/soak checks, the latency
split and the profiler, so every tool measures the same input.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(os.environ.get("DECIDER_HOME", Path(__file__).resolve().parents[2]))
REFS = ROOT / "data/refs"
BUCKETS = (128, 256, 512, 1024, 2048, 4096)  # static padded lengths (decider_tn.model re-exports this)
MIXED_BUCKETS = (128, 512, 2048, 4096)  # concurrency mix: one short, two mid, the longest


def padded_item(bucket: int) -> tuple[list[int], list[int]]:
    """Return (ids, option_indices) of exactly `bucket` tokens."""
    seed = json.loads((REFS / "reference-cases.json").read_text())[0]
    filler = json.loads((REFS / "reference-boundaries-4096.json").read_text())[0]["filler_token"]
    extra = bucket - len(seed["ids"])
    if extra < 0:
        raise ValueError(f"bucket {bucket} is shorter than the {len(seed['ids'])}-token seed case")
    return [filler] * extra + seed["ids"], [i + extra for i in seed["option_indices"]]
