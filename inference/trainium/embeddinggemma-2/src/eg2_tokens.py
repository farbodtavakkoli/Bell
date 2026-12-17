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
"""Token-level constants and synthetic inputs shared by the server checks and benchmarks.
Kept free of torch/transformers imports so the HTTP clients (smoke.py, http_bench.py) stay light."""

BOS_ID = 2  # <bos> in the pinned EmbeddingGemma-2 tokenizer (tokenizer.bos_token_id)
EOS_ID = 1  # <eos> (tokenizer.eos_token_id); the server appends it when truncating
MAX_TOKENS = 8192  # largest length bucket (eg2_neuron.BUCKETS[-1])
FULL_DIM = 768  # embedding width (serve.py MATRYOSHKA[0])
# Synthetic inputs: ordinary vocabulary ids from 1000 up, clear of the low-numbered special tokens, in a
# repeating 97-token pattern. 97 is prime, so the repetition never aligns with the power-of-two bucket
# sizes; the inputs vary along the sequence yet are exactly reproducible across runs.
SYNTH_BASE_ID = 1000
SYNTH_PATTERN_LEN = 97


def synthetic_ids(length: int) -> list[int]:
    """<bos> + repeating ordinary tokens + <eos>, exactly `length` ids (length >= 2)."""
    pattern = list(range(SYNTH_BASE_ID, SYNTH_BASE_ID + SYNTH_PATTERN_LEN))
    return [BOS_ID] + (pattern * (length // SYNTH_PATTERN_LEN + 1))[: length - 2] + [EOS_ID]


def wrap_special(body: list[int]) -> list[int]:
    """<bos> + body + <eos>."""
    return [BOS_ID] + body + [EOS_ID]
