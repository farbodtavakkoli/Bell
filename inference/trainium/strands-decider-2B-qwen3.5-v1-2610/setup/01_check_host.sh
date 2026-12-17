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
# Read-only preflight: Neuron devices, DLAMI TorchNeuron venv and versions, nkilib GDN kernel, disk, RAM,
# network, and whether something already owns the accelerator. Exits 1 on a blocking problem.
DECIDER_HOME=$(cd "$(dirname "$0")/.." && pwd); export DECIDER_HOME
. "$DECIDER_HOME/config/env.sh"
fail=0; warn() { echo "WARN: $*"; }; die() { echo "FAIL: $*"; fail=1; }

echo "== devices"
if command -v neuron-ls >/dev/null 2>&1; then neuron-ls 2>&1 | head -30; else die "neuron-ls not found (is this a Neuron DLAMI?)"; fi
echo "NEURON_LOGICAL_NC_CONFIG=${NEURON_LOGICAL_NC_CONFIG:-<platform default>}"

echo "== DLAMI venv: $NEURON_VENV"
[ -x "$NEURON_VENV/bin/python" ] || die "TorchNeuron venv not found; set NEURON_VENV=/opt/aws_neuronx_venv_torch_neuronx_<version>"
if [ -x "$NEURON_VENV/bin/python" ]; then
  "$NEURON_VENV/bin/python" - "$DECIDER_HOME/config/dlami-base.lock.txt" <<'EOF' || fail=1
import importlib.metadata as m, sys
bad = 0
for line in open(sys.argv[1]):
    if not line.startswith("* "):
        continue
    name, want = line[2:].split()[0].split("==")
    try:
        have = m.version(name)
    except m.PackageNotFoundError:
        if name == "nkilib":  # nkilib may ship without dist-info; checked by import below
            continue
        print(f"FAIL: {name} missing (validated with {want})"); bad = 1; continue
    print(("ok  " if have == want else "WARN") + f" {name}=={have} (validated {want})")
try:
    from nkilib.experimental.gdn import gdn_cte, build_mask_pack  # noqa: F401
    import nkilib.version as v
    print(f"ok   nkilib {getattr(v, '__version__', '?')} with experimental.gdn.gdn_cte")
except Exception as e:
    print(f"FAIL: nkilib.experimental.gdn not importable: {e}"); bad = 1
sys.exit(bad)
EOF
fi

echo "== resources"
free_gb=$(df -Pk "$DECIDER_HOME" | awk 'NR==2{print int($4/1048576)}')
echo "free disk at $DECIDER_HOME: ${free_gb} GB (need >= 40: 7.5 GB merged FP32 weights, ~6 GB HF cache, compile cache, venv)"
[ "$free_gb" -ge 40 ] || warn "less than 40 GB free"
free -g | head -2; [ "$(free -g | awk '/Mem:/{print $2}')" -ge 32 ] || warn "less than 32 GB RAM: FP32 weight merge and CPU references need ~20 GB"

echo "== network"
for u in https://huggingface.co https://github.com https://pypi.org; do
  printf '%s %s\n' "$(curl -s -m 10 -o /dev/null -w '%{http_code}' $u)" "$u"
done

echo "== accelerator owners"
systemctl list-units --type=service --state=running --no-pager 2>/dev/null | grep -Ei 'neuron|trainium|vllm|decider' || echo "no matching running services"
# fuser lists every process with a Neuron device open (stdout: PIDs, with an access suffix such as "m").
if command -v fuser >/dev/null 2>&1; then
  pids=$(fuser /dev/neuron* 2>/dev/null | tr -cs '0-9' ' ')
  if [ -n "${pids# }" ]; then
    warn "the Neuron device is in use; stop these before 05_install_service.sh (the service needs the whole device):"
    ps -o pid=,args= -p "$(echo $pids | tr ' ' ',')" | cut -c1-160 | sed 's/^/  /'
  else
    echo "no process holds /dev/neuron*"
  fi
else
  warn "fuser not found (package psmisc); cannot check whether another process holds the Neuron device"
fi

[ $fail = 0 ] && echo "PREFLIGHT OK" || echo "PREFLIGHT FAILED"
exit $fail
