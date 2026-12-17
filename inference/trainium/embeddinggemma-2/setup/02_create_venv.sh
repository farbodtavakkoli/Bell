#!/bin/bash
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
set -eu
EG2_ROOT=$(cd "$(dirname "$0")/.." && pwd); export EG2_ROOT
. "$EG2_ROOT/config/env.sh"
cd "$EG2_ROOT"
COMMIT=$(python3 -c "import json;print(json.load(open('config/sources.json'))['transformers']['commit'])")
URL=$(python3 -c "import json;print(json.load(open('config/sources.json'))['transformers']['url'])")
[ -x venv/bin/python ] || "$EG2_DLAMI_VENV/bin/python" -m venv venv
SP=$(venv/bin/python -c 'import sysconfig;print(sysconfig.get_paths()["purelib"])')
BSP=$("$EG2_DLAMI_VENV/bin/python" -c 'import sysconfig;print(sysconfig.get_paths()["purelib"])')
echo "import site; site.addsitedir('$BSP')" > "$SP/_dlami_base.pth"
echo "overlay venv: $EG2_ROOT/venv -> base $BSP"
venv/bin/python -m pip install -q --no-deps -r config/venv-overlay.lock.txt
venv/bin/python -m pip install -q --no-deps "transformers @ git+$URL@$COMMIT"
venv/bin/python - <<'PYEOF'
import importlib.metadata as m
import torch, torch_neuronx, transformers, uvicorn, fastapi, orjson, httpx  # noqa: F401
from transformers.models.embedding_gemma2.modeling_embedding_gemma2 import EmbeddingGemma2TextModel  # noqa: F401
from nkilib.core.attention.attention_cte import attention_cte  # noqa: F401
print("imports OK:", {p: m.version(p) for p in ["torch", "torch-neuronx", "transformers", "uvicorn", "orjson", "fastapi"]})
PYEOF
venv/bin/python -m pip check 2>&1 | grep -iv "^no broken" | grep -i "transformers\|uvicorn" && echo "WARN: pip check reports issues above" || true
echo "STEP 02: PASS"
