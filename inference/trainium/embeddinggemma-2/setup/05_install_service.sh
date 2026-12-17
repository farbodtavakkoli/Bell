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
set -eu
EG2_ROOT=$(cd "$(dirname "$0")/.." && pwd); export EG2_ROOT
. "$EG2_ROOT/config/env.sh"
UNIT=${EG2_UNIT:-embeddinggemma2.service}
[ "$(id -u)" = 0 ] || { echo "run with sudo (systemd unit install)"; exit 1; }
owners=$(fuser /dev/neuron* 2>/dev/null | tr -s ' ' '\n' | grep -E '^[0-9]+$' | sort -u | tr '\n' ' ')
if [ -n "$owners" ] && ! systemctl is-active -q "$UNIT"; then
  echo "NeuronCores are held by PID(s) $owners (another workload). Stop it first."; exit 1
fi
mkdir -p "$EG2_ROOT/logs" "$EG2_ROOT/cache/neff" "$EG2_ROOT/cache/hlo"
cat > "/etc/systemd/system/$UNIT" <<UNITEOF
[Unit]
Description=EmbeddingGemma-2 embeddings on Trainium ($EG2_ROOT)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=600
StartLimitBurst=3

[Service]
Type=exec
WorkingDirectory=$EG2_ROOT
Environment=EG2_ROOT=$EG2_ROOT
EnvironmentFile=$EG2_ROOT/config/serving.env
ExecStart=/bin/bash $EG2_ROOT/scripts/serve.sh
Restart=on-failure
RestartSec=15
# SIGTERM to the front process only: it drains HTTP, stops the per-core workers and exits 0.
KillMode=mixed
TimeoutStopSec=90
# The first start compiles every bucket (minutes).
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
UNITEOF
systemctl daemon-reload
systemctl reset-failed "$UNIT" 2>/dev/null || true
t0=$(date +%s)
systemctl restart "$UNIT"
echo "started $UNIT at $(date -u +%FT%TZ); waiting for $EG2_URL/health (first start ~15 min, later ~3 min)"
c=000
while :; do
  c=$(curl -s -o /dev/null -w '%{http_code}' "$EG2_URL/health" || true)
  [ "$c" = 200 ] && break
  state=$(systemctl is-active "$UNIT" || true)
  case "$state" in active|activating|reloading) ;; *) echo "service $state"; journalctl -u "$UNIT" -n 40 --no-pager; exit 1;; esac
  sleep 5
  [ $(( $(date +%s) - t0 )) -gt 3600 ] && { echo "not healthy after 60 min"; exit 1; }
done
echo "healthy after $(( $(date +%s) - t0 )) s: $(curl -s "$EG2_URL/health")"
echo "boot start is OFF; enable with: sudo systemctl enable $UNIT"
echo "STEP 05: PASS"
