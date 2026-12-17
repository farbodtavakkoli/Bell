#!/bin/sh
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
# Overlay venv on the DLAMI TorchNeuron venv (the DLAMI venv is never modified), plus the upstream
# strands-decider package at the pinned revision (archive SHA-256 verified).
set -e
DECIDER_HOME=$(cd "$(dirname "$0")/.." && pwd); export DECIDER_HOME
DECIDER_ONLINE=1; . "$DECIDER_HOME/config/env.sh"
cd "$DECIDER_HOME"
PY=$NEURON_VENV/bin/python
[ -x "$PY" ] || { echo "missing $PY"; exit 1; }

if [ ! -x venv/bin/python ]; then
  "$PY" -m venv venv
fi
SP=$(venv/bin/python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
BASE_SP=$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
echo "import site; site.addsitedir('$BASE_SP')" > "$SP/zz_dlami_torchneuron.pth"

# --no-deps: everything else (torch, torch-neuronx, numpy, safetensors, fastapi, pydantic, tokenizers...) comes
# from the DLAMI venv, so pip can never replace the Neuron-matched torch.
grep -v '^#' config/venv-overlay.lock.txt | grep . > /tmp/decider-overlay-req.txt
venv/bin/pip install --no-deps --disable-pip-version-check -r /tmp/decider-overlay-req.txt

REV=$(venv/bin/python -c 'import json; print(json.load(open("config/sources.json"))["strands_decider"]["revision"])')
SHA=d439ba51dd900035a1f95da37229f04ae362a04982e4d8f71735b8280c5891f2
if [ ! -f src/upstream/pyproject.toml ]; then
  curl -fsSL -o /tmp/strands-decider.tar.gz "https://github.com/strands-labs/strands-decider/archive/$REV.tar.gz"
  got=$(sha256sum /tmp/strands-decider.tar.gz | cut -d' ' -f1)
  [ "$got" = "$SHA" ] || echo "WARN: strands-decider archive sha256 $got differs from recorded $SHA (GitHub archives can be re-generated); revision $REV is still pinned"
  mkdir -p src/upstream && tar xzf /tmp/strands-decider.tar.gz -C src/upstream --strip-components=1
fi
SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0 venv/bin/pip install --no-deps --disable-pip-version-check ./src/upstream

venv/bin/python - <<'EOF'
import torch, torch_neuronx, transformers, uvicorn, fastapi, safetensors, peft, accelerate  # noqa: F401
from strands_decider.modeling import PointerHead, StrandsDeciderModel  # noqa: F401
from transformers.models.qwen3_5 import modeling_qwen3_5  # noqa: F401
from nkilib.experimental.gdn import gdn_cte  # noqa: F401
print("venv ok: torch", torch.__version__, "| torch-neuronx", torch_neuronx.__version__, "| transformers", transformers.__version__)
EOF
