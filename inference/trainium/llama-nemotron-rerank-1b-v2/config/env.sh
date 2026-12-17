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
# Sourced by every script (POSIX sh). NRR_ROOT = package directory (derived by the caller).
: "${NRR_ROOT:?NRR_ROOT must be set by the calling script}"
if [ -z "${NRR_DLAMI_VENV:-}" ]; then
  # the validated venv if present, otherwise the newest torch-neuronx venv of the DLAMI
  NRR_DLAMI_VENV=$(ls -d /opt/aws_neuronx_venv_torch_neuronx_2_14_0 2>/dev/null \
    || ls -d /opt/aws_neuronx_venv_torch_neuronx_* 2>/dev/null | sort -V | tail -1)
fi
export NRR_ROOT NRR_DLAMI_VENV
export HF_HOME=$NRR_ROOT/weights/hf
export HF_HUB_OFFLINE=${HF_HUB_OFFLINE:-1} TRANSFORMERS_OFFLINE=${TRANSFORMERS_OFFLINE:-1}
export PYTHONNOUSERSITE=1 HF_DEACTIVATE_ASYNC_LOAD=1 TOKENIZERS_PARALLELISM=${TOKENIZERS_PARALLELISM:-true}
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-4}
export TORCH_NEURONX_NEFF_CACHE_DIR=$NRR_ROOT/cache/neff
export TORCH_NEURONX_HLO_CACHE_DIR=$NRR_ROOT/cache/hlo
export NEURON_RT_LOG_LEVEL=${NEURON_RT_LOG_LEVEL:-ERROR}
export PYTHONPATH=$NRR_ROOT/src${PYTHONPATH:+:$PYTHONPATH}
# torch-neuronx spawns neuronx-cc by name: the DLAMI venv bin must be on PATH.
export PATH=$NRR_ROOT/venv/bin:$NRR_DLAMI_VENV/bin:/opt/aws/neuron/bin:$PATH
PY=$NRR_ROOT/venv/bin/python
# serving.env holds defaults: a variable already set in the environment (even to "") keeps its value.
if [ -f "$NRR_ROOT/config/serving.env" ]; then
  while IFS= read -r _nrr_line || [ -n "$_nrr_line" ]; do
    case "$_nrr_line" in ''|'#'*) continue ;; esac
    _nrr_key=${_nrr_line%%=*}
    case "$_nrr_key" in ''|[0-9]*|*[!A-Za-z0-9_]*) continue ;; esac  # not a KEY=VALUE line
    eval "_nrr_set=\${$_nrr_key+set}"
    [ -n "$_nrr_set" ] || export "$_nrr_line"
  done < "$NRR_ROOT/config/serving.env"
  unset _nrr_line _nrr_key _nrr_set
fi
export NRR_URL=${NRR_URL:-http://127.0.0.1:${NRR_PORT:-8002}}
