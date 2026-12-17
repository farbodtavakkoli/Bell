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
set -u
EG2_ROOT=$(cd "$(dirname "$0")/.." && pwd); export EG2_ROOT
. "$EG2_ROOT/config/env.sh"
fail=0; warn=0
ok()  { echo "  OK    $*"; }
bad() { echo "  FAIL  $*"; fail=1; }
wrn() { echo "  WARN  $*"; warn=1; }
want() { python3 -c "import json,sys;print(json.load(open('$EG2_ROOT/config/sources.json'))['neuron_stack_validated']['$1'])"; }

echo "[1/8] Neuron devices"
if command -v neuron-ls >/dev/null; then
  NC=$(neuron-ls --json-output 2>/dev/null | python3 -c "import json,sys;print(sum(int(d.get('nc_count',0)) for d in json.load(sys.stdin)))" 2>/dev/null || echo 0)
  [ "${NC:-0}" -ge 1 ] && ok "$NC logical NeuronCores visible ($(neuron-ls 2>/dev/null | grep -m1 instance-type))" || bad "no NeuronCores visible (is this a Trainium instance with the Neuron driver?)"
else bad "neuron-ls not found (/opt/aws/neuron/bin): use the Neuron DLAMI"; fi

echo "[2/8] DLAMI PyTorch venv"
if [ -x "${EG2_DLAMI_VENV:-/nonexistent}/bin/python" ]; then ok "$EG2_DLAMI_VENV"
else bad "no /opt/aws_neuronx_venv_torch_neuronx_* venv (set EG2_DLAMI_VENV)"; fi

echo "[3/8] Neuron software versions (validated: see config/sources.json)"
if [ -x "${EG2_DLAMI_VENV:-/nonexistent}/bin/python" ]; then
  for p in torch torch-neuronx neuronx-cc nki; do
    have=$("$EG2_DLAMI_VENV/bin/python" -c "import importlib.metadata as m;print(m.version('$p'))" 2>/dev/null || echo missing)
    exp=$(want "$p")
    if [ "$have" = "$exp" ]; then ok "$p $have"
    elif [ "$have" = missing ]; then bad "$p missing"
    else wrn "$p $have (validated $exp) - should work, but run the full validation"; fi
  done
  rt=$(dpkg-query -W -f='${Version}' aws-neuronx-runtime-lib 2>/dev/null || echo unknown)
  [ "$rt" = "$(want aws-neuronx-runtime-lib)" ] && ok "runtime $rt" || wrn "runtime $rt (validated $(want aws-neuronx-runtime-lib))"
  "$EG2_DLAMI_VENV/bin/python" -c "import inspect;from nkilib.core.attention.attention_cte import attention_cte as k;assert 'bound_min' in inspect.signature(k).parameters" 2>/dev/null \
    && ok "nkilib attention_cte with bound_min/bound_max" || bad "nkilib attention_cte with KV bounds not importable from the DLAMI venv"
fi

echo "[4/8] Tools"
for t in git curl python3 systemctl flock; do command -v $t >/dev/null && ok "$t" || bad "$t missing"; done

echo "[5/8] Disk and memory"
free_gb=$(df -Pk "$EG2_ROOT" | awk 'NR==2{print int($4/1048576)}')
[ "$free_gb" -ge 12 ] && ok "${free_gb} GB free under $EG2_ROOT (need ~10: weights 1.5, venv 0.1, refs 0.1, cache 0.4, dataset 0.1, headroom)" || bad "${free_gb} GB free, need >= 12"
mem_gb=$(awk '/MemTotal/{print int($2/1048576)}' /proc/meminfo)
[ "$mem_gb" -ge 32 ] && ok "${mem_gb} GB RAM" || wrn "${mem_gb} GB RAM (validated with 124; each worker uses ~1.5 GB, CPU references ~6 GB)"

echo "[6/8] Network (setup downloads from these; serving is offline)"
for u in https://huggingface.co https://github.com https://pypi.org; do
  c=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$u"); [ "$c" != 000 ] && ok "$u ($c)" || bad "$u unreachable"
done

echo "[7/8] Accelerator ownership"
owners=$(fuser /dev/neuron* 2>/dev/null | tr -s ' ' '\n' | grep -E '^[0-9]+$' | sort -u | tr '\n' ' ')
if [ -n "$owners" ]; then wrn "NeuronCores in use by PID(s): $owners - stop that workload before step 05 (two services cannot share cores)"
else ok "no process holds the NeuronCores"; fi

echo "[8/8] Privileges"
[ "$(id -u)" = 0 ] && ok "running as root" || wrn "not root: steps 02-04 work as any user; step 05 needs sudo (systemd)"

echo
[ $fail = 0 ] && { [ $warn = 0 ] && echo "PREFLIGHT: PASS" || echo "PREFLIGHT: PASS with warnings"; exit 0; }
echo "PREFLIGHT: FAIL"; exit 1
