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
# Step 5 - install and start the systemd service (needs root). The first start compiles all 10 length
# buckets on core 0 and then loads them on the other cores: 672 s on an empty cache (measured on
# trn2.3xlarge); later starts ~3 min. Prints the elapsed time.
#   sudo setup/05_install_service.sh            # unit name from NRR_UNIT (default nemotron-rerank.service)
set -eu
NRR_ROOT=$(cd "$(dirname "$0")/.." && pwd); export NRR_ROOT
. "$NRR_ROOT/config/env.sh"
UNIT=${NRR_UNIT:-nemotron-rerank.service}
START_TIMEOUT_S=3600      # a cold start compiles 10 buckets (~11 min measured); give up after 60 min
POLL_INTERVAL_S=5         # health polling interval while waiting
HEALTH_PREVIEW_BYTES=300  # how much of /health to print when ready
JOURNAL_LINES=40          # service log lines shown if the start fails
[ "$(id -u)" = 0 ] || { echo "run with sudo (systemd unit install)"; exit 1; }
owners=$(fuser /dev/neuron* 2>/dev/null | tr -s ' ' '\n' | grep -E '^[0-9]+$' | sort -u | tr '\n' ' ')
if [ -n "$owners" ] && ! systemctl is-active -q "$UNIT"; then
  echo "NeuronCores are held by PID(s) $owners (another workload). Stop it first."; exit 1
fi
mkdir -p "$NRR_ROOT/logs" "$NRR_ROOT/cache/neff" "$NRR_ROOT/cache/hlo"
cat > "/etc/systemd/system/$UNIT" <<UNITEOF
[Unit]
Description=llama-nemotron-rerank-1b-v2 reranker on Trainium ($NRR_ROOT)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=600
StartLimitBurst=3

[Service]
Type=exec
WorkingDirectory=$NRR_ROOT
Environment=NRR_ROOT=$NRR_ROOT
EnvironmentFile=$NRR_ROOT/config/serving.env
ExecStart=/bin/bash $NRR_ROOT/scripts/serve.sh
Restart=on-failure
RestartSec=15
# SIGTERM to the front process only: it drains HTTP, stops the per-core workers and exits 0.
KillMode=mixed
TimeoutStopSec=90
# The first start compiles every bucket (~11 min).
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
UNITEOF
systemctl daemon-reload
systemctl reset-failed "$UNIT" 2>/dev/null || true
t0=$(date +%s)
systemctl restart "$UNIT"
echo "started $UNIT at $(date -u +%FT%TZ); waiting for $NRR_URL/health (first start ~11 min, later ~3 min)"
while :; do
  c=$(curl -s -o /dev/null -w '%{http_code}' "$NRR_URL/health" || true)
  [ "$c" = 200 ] && break
  state=$(systemctl is-active "$UNIT" || true)
  case "$state" in
    active|activating|reloading) ;;
    *) echo "service $state"; journalctl -u "$UNIT" -n $JOURNAL_LINES --no-pager; exit 1 ;;
  esac
  sleep $POLL_INTERVAL_S
  [ $(( $(date +%s) - t0 )) -gt $START_TIMEOUT_S ] && { echo "not healthy after $START_TIMEOUT_S s"; exit 1; }
done
echo "healthy after $(( $(date +%s) - t0 )) s: $(curl -s "$NRR_URL/health" | head -c $HEALTH_PREVIEW_BYTES)"
echo "boot start is OFF; enable with: sudo systemctl enable $UNIT"
echo "STEP 05: PASS"
