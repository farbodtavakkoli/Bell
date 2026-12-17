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
# Runtime environment, sourced by every script (POSIX sh). DECIDER_HOME = the package directory.
: "${DECIDER_HOME:=$(cd "$(dirname "${BASH_SOURCE:-$0}")/.." 2>/dev/null && pwd)}"
[ -f "$DECIDER_HOME/config/serving.env" ] || DECIDER_HOME=$(pwd)
export DECIDER_HOME
# DLAMI TorchNeuron venv (override if your DLAMI version differs; see config/dlami-base.lock.txt).
: "${NEURON_VENV:=/opt/aws_neuronx_venv_torch_neuronx_2_14_0}"
export NEURON_VENV
export PATH=$DECIDER_HOME/venv/bin:$NEURON_VENV/bin:/opt/aws/neuron/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PYTHONNOUSERSITE=1 HF_DEACTIVATE_ASYNC_LOAD=1
# Serving runs offline from local weights; setup scripts set DECIDER_ONLINE=1 to download.
if [ "${DECIDER_ONLINE:-0}" != 1 ]; then export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1; fi
export TORCH_NEURONX_NEFF_CACHE_DIR=$DECIDER_HOME/compiled/neff
export TORCH_NEURONX_HLO_CACHE_DIR=$DECIDER_HOME/compiled/hlo
export TORCH_NEURONX_NEFF_LOCAL_CACHE_DIR=/tmp/decider-tn-local
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-4}
