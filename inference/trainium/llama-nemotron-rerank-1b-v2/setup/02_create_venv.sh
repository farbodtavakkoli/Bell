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
# Step 2 - overlay venv on top of the DLAMI venv (the DLAMI venv is never modified). ~1 min.
set -eu
NRR_ROOT=$(cd "$(dirname "$0")/.." && pwd); export NRR_ROOT
. "$NRR_ROOT/config/env.sh"
cd "$NRR_ROOT"
transformers_version=$(python3 -c "import json
print(json.load(open('config/sources.json'))['transformers']['version'])")
[ -x venv/bin/python ] || "$NRR_DLAMI_VENV/bin/python" -m venv venv
site_packages() { "$1" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])'; }
overlay_site=$(site_packages venv/bin/python)
dlami_site=$(site_packages "$NRR_DLAMI_VENV/bin/python")
# the overlay venv sees the DLAMI packages through a .pth file; the DLAMI venv itself is never modified
echo "import site; site.addsitedir('$dlami_site')" > "$overlay_site/_dlami_base.pth"
echo "overlay venv: $NRR_ROOT/venv -> base $dlami_site"
venv/bin/python -m pip install -q --no-deps -r config/venv-overlay.lock.txt "transformers==$transformers_version"
venv/bin/python - <<'PYEOF'
import importlib.metadata as metadata
import torch, torch_neuronx, transformers, uvicorn, fastapi, orjson, httpx  # noqa: F401
from transformers.models.llama.modeling_llama import LlamaDecoderLayer  # noqa: F401
from nkilib.core.attention.attention_cte import attention_cte  # noqa: F401
packages = ["torch", "torch-neuronx", "transformers", "uvicorn", "orjson", "fastapi", "tokenizers", "huggingface_hub"]
print("imports OK:", {package: metadata.version(package) for package in packages})
PYEOF
if venv/bin/python -m pip check 2>&1 | grep -i "transformers\|uvicorn"; then
  echo "WARN: pip check reports issues above"
fi
echo "STEP 02: PASS"
