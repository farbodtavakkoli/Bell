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
# Install and start the systemd service (needs root). Usage: sudo sh setup/05_install_service.sh [unit-name]
# First start compiles every bucket into compiled/ (3-4 min on trn2.3xlarge); later starts load the cache (70-90 s).
set -e
DECIDER_HOME=$(cd "$(dirname "$0")/.." && pwd)
UNIT=${1:-strands-decider-trn}
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
[ -f "$DECIDER_HOME/weights/prepared/model.safetensors" ] || { echo "run setup/03_prepare_weights.py first"; exit 1; }
cat > /etc/systemd/system/$UNIT.service <<EOF
[Unit]
Description=Strands Decider 2B on Trainium (TorchNeuron torch.compile, TP over all NeuronCores)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=3

[Service]
Type=exec
Environment=DECIDER_HOME=$DECIDER_HOME
WorkingDirectory=$DECIDER_HOME
ExecStart=/bin/bash $DECIDER_HOME/scripts/serve.sh
Restart=on-failure
RestartSec=15
# serve.sh forwards SIGTERM to rank 0 for a graceful drain; remaining processes get SIGKILL after the timeout.
KillMode=mixed
TimeoutStopSec=90
# The first start compiles all buckets.
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now $UNIT
echo "started $UNIT; follow with: journalctl -u $UNIT -f"
. "$DECIDER_HOME/config/serving.env"
echo "waiting for http://$DECIDER_HOST:$DECIDER_PORT/health (first start compiles; this can take a long time)"
i=0
until [ "$(curl -s -o /dev/null -w '%{http_code}' http://$DECIDER_HOST:$DECIDER_PORT/health)" = 200 ]; do
  i=$((i + 1)); [ $((i % 20)) = 0 ] && echo "  still starting ($((i * 15 / 60)) min)"
  systemctl is-active -q $UNIT || { echo "service stopped; see journalctl -u $UNIT"; exit 1; }
  sleep 15
done
curl -s http://$DECIDER_HOST:$DECIDER_PORT/health; echo
