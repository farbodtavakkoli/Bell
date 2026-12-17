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
"""Model/tokenizer constants shared by the server, the model code and the HTTP client scripts.
Dependency-free on purpose: the client scripts import it without loading torch or transformers."""
MODEL_ID = "nvidia/llama-nemotron-rerank-1b-v2"
REVISION = "828765652b05bd439c9789d2a6d093db1caa1443"
MAX_LEN = 8192    # model card: supported sequence length incl. template and special tokens
BOS_ID = 128000   # tokenizer bos_token_id (first token of every pair)
PAD_ID = 128001   # config.pad_token_id
PACK_ROWS = 5     # rows of a packed call: token ids, RoPE positions, segment ids, bound_min, bound_max
