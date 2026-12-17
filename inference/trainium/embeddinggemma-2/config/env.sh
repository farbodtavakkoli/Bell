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
: "${EG2_ROOT:?EG2_ROOT must be set by the calling script}"
if [ -z "${EG2_DLAMI_VENV:-}" ]; then
  EG2_DLAMI_VENV=$(ls -d /opt/aws_neuronx_venv_torch_neuronx_2_14_0 2>/dev/null || ls -d /opt/aws_neuronx_venv_torch_neuronx_* 2>/dev/null | tail -1)
fi
export EG2_ROOT EG2_DLAMI_VENV
export HF_HOME=$EG2_ROOT/weights/hf
export HF_HUB_OFFLINE=${HF_HUB_OFFLINE:-1} TRANSFORMERS_OFFLINE=${TRANSFORMERS_OFFLINE:-1}
export PYTHONNOUSERSITE=1 HF_DEACTIVATE_ASYNC_LOAD=1
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-4}
export TORCH_NEURONX_NEFF_CACHE_DIR=$EG2_ROOT/cache/neff
export TORCH_NEURONX_HLO_CACHE_DIR=$EG2_ROOT/cache/hlo
export NEURON_RT_LOG_LEVEL=${NEURON_RT_LOG_LEVEL:-ERROR}
export PYTHONPATH=$EG2_ROOT/src${PYTHONPATH:+:$PYTHONPATH}
# torch-neuronx spawns neuronx-cc by name: the DLAMI venv bin must be on PATH.
export PATH=$EG2_ROOT/venv/bin:$EG2_DLAMI_VENV/bin:/opt/aws/neuron/bin:$PATH
PY=$EG2_ROOT/venv/bin/python
[ -f "$EG2_ROOT/config/serving.env" ] && { set -a; . "$EG2_ROOT/config/serving.env"; set +a; }
export EG2_URL=${EG2_URL:-http://127.0.0.1:${EG2_PORT:-8030}}
