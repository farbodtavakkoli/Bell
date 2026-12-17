#!/usr/bin/env bash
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
# Entry point for strands-decider-trn.service (see setup/05_install_service.sh)
# SIGTERM/SIGINT are forwarded to rank 0 only: it drains HTTP, stops the worker ranks over the control
# channel, and every process exits 0. (Signalling torchrun directly kills all ranks and exits 1.)
set -uo pipefail
R="$(cd "$(dirname "$0")/.." && pwd)"
source "$R/config/env.sh"
set -a; source "$R/config/serving.env"; set +a
mkdir -p "$R/compiled/neff" "$R/compiled/hlo" "$R/logs" /tmp/decider-tn-local
rm -f "$R/logs/rank0.pid"
cd "$R"
python -m torch.distributed.run --standalone --nproc-per-node "$DECIDER_TP" scripts/serve.py &
TR=$!
stop() {
  p=$(cat "$R/logs/rank0.pid" 2>/dev/null || true)
  if [ -n "$p" ] && kill -0 "$p" 2>/dev/null; then kill -TERM "$p"; else kill -TERM "$TR"; fi
  wait "$TR"; exit $?
}
trap stop TERM INT
wait "$TR"; exit $?
