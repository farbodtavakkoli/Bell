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
# Step 1 - read-only preflight (~10 s). Exit 1 on blocking problems, 0 with warnings otherwise.
set -u
NRR_ROOT=$(cd "$(dirname "$0")/.." && pwd); export NRR_ROOT
. "$NRR_ROOT/config/env.sh"
MIN_FREE_GB=8      # weights 2.4 + venv 0.2 + compile cache 0.25 + references, with headroom
MIN_FREE_GB_INSTALLED=2   # re-run on an existing install (weights already present): headroom only
MIN_RAM_GB=32      # each worker ~3 GB host RAM; CPU FP32 references ~10 GB
NETWORK_TIMEOUT_S=10
fail=0; warn=0
ok()  { echo "  OK    $*"; }
bad() { echo "  FAIL  $*"; fail=1; }
wrn() { echo "  WARN  $*"; warn=1; }

validated_version() {   # validated build string of a package, from config/sources.json
  python3 - "$NRR_ROOT/config/sources.json" "$1" <<'PYEOF'
import json, sys
print(json.load(open(sys.argv[1]))["neuron_stack_validated"][sys.argv[2]])
PYEOF
}
logical_core_count() {  # total logical NeuronCores reported by neuron-ls
  neuron-ls --json-output 2>/dev/null | python3 -c '
import json, sys
print(sum(int(device.get("nc_count", 0)) for device in json.load(sys.stdin)))' 2>/dev/null || echo 0
}
installed_version() {   # version of a Python package in the DLAMI venv, or "missing"
  "$NRR_DLAMI_VENV/bin/python" -c "import importlib.metadata as m; print(m.version('$1'))" 2>/dev/null || echo missing
}
nki_packing_kernel_available() {
  "$NRR_DLAMI_VENV/bin/python" - 2>/dev/null <<'PYEOF'
import inspect
from nkilib.core.attention.attention_cte import attention_cte
assert "bound_min" in inspect.signature(attention_cte).parameters
PYEOF
}

echo "[1/8] Neuron devices"
if command -v neuron-ls >/dev/null; then
  cores=$(logical_core_count)
  if [ "${cores:-0}" -ge 1 ]; then
    ok "$cores logical NeuronCores visible (one worker per core)"
  else
    bad "no NeuronCores visible (Trainium instance with the Neuron driver?)"
  fi
else
  bad "neuron-ls not found (/opt/aws/neuron/bin): use the Neuron DLAMI"
fi

echo "[2/8] DLAMI PyTorch venv"
if [ -x "${NRR_DLAMI_VENV:-/nonexistent}/bin/python" ]; then
  ok "$NRR_DLAMI_VENV"
else
  bad "no /opt/aws_neuronx_venv_torch_neuronx_* venv (set NRR_DLAMI_VENV)"
fi

echo "[3/8] Neuron software versions (validated: config/sources.json)"
if [ -x "${NRR_DLAMI_VENV:-/nonexistent}/bin/python" ]; then
  for package in torch torch-neuronx neuronx-cc nki; do
    have=$(installed_version "$package")
    expected=$(validated_version "$package")
    if [ "$have" = "$expected" ]; then
      ok "$package $have"
    elif [ "$have" = missing ]; then
      bad "$package missing"
    else
      wrn "$package $have (validated $expected) - may work; run the full validation (06 --full)"
    fi
  done
  for deb in aws-neuronx-runtime-lib aws-neuronx-dkms; do
    have=$(dpkg-query -W -f='${Version}' "$deb" 2>/dev/null || echo unknown)
    expected=$(validated_version "$deb")
    if [ "$have" = "$expected" ]; then ok "$deb $have"; else wrn "$deb $have (validated $expected)"; fi
  done
  if nki_packing_kernel_available; then
    ok "nkilib attention_cte with bound_min/bound_max (sequence packing)"
  else
    bad "nkilib attention_cte with KV bounds not importable from the DLAMI venv"
  fi
fi

echo "[4/8] Tools"
for tool in curl python3 systemctl fuser; do
  if command -v "$tool" >/dev/null; then ok "$tool"; else bad "$tool missing"; fi
done

echo "[5/8] Disk and memory"
free_gb=$(df -Pk "$NRR_ROOT" | awk 'NR==2{print int($4/1048576)}')
need_gb=$MIN_FREE_GB; install_note="fresh install: weights 2.4, venv 0.2, compile cache 0.25, references, headroom"
if [ -d "$NRR_ROOT/weights/hf/hub/models--nvidia--llama-nemotron-rerank-1b-v2" ]; then
  need_gb=$MIN_FREE_GB_INSTALLED; install_note="weights already downloaded: headroom only"
fi
if [ "$free_gb" -ge $need_gb ]; then
  ok "${free_gb} GB free under $NRR_ROOT (need >= $need_gb; $install_note)"
else
  bad "${free_gb} GB free, need >= $need_gb ($install_note)"
fi
mem_gb=$(awk '/MemTotal/{print int($2/1048576)}' /proc/meminfo)
if [ "$mem_gb" -ge $MIN_RAM_GB ]; then
  ok "${mem_gb} GB RAM"
else
  wrn "${mem_gb} GB RAM (validated with 124; each worker ~3 GB host RAM, CPU FP32 references ~10 GB)"
fi

echo "[6/8] Network (setup downloads from these; serving is offline)"
for url in https://huggingface.co https://pypi.org; do
  status=$(curl -s -o /dev/null -m $NETWORK_TIMEOUT_S -w '%{http_code}' "$url")
  if [ "$status" != 000 ]; then ok "$url ($status)"; else bad "$url unreachable"; fi
done

echo "[7/8] Accelerator ownership"
owners=$(fuser /dev/neuron* 2>/dev/null | tr -s ' ' '\n' | grep -E '^[0-9]+$' | sort -u | tr '\n' ' ')
if [ -n "$owners" ]; then
  wrn "NeuronCores in use by PID(s): $owners - stop that workload before step 05 (services cannot share cores)"
else
  ok "no process holds the NeuronCores"
fi

echo "[8/8] Privileges"
if [ "$(id -u)" = 0 ]; then
  ok "running as root"
else
  wrn "not root: steps 02-04 work as any user; step 05 needs sudo (systemd)"
fi

echo
if [ $fail = 0 ]; then
  if [ $warn = 0 ]; then echo "STEP 01: PASS"; else echo "STEP 01: PASS with warnings"; fi
  exit 0
fi
echo "STEP 01: FAIL"; exit 1
