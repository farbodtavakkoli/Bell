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
# One-command deployment: runs the numbered setup steps in order, stops at the first failure.
#
#   sudo bash deploy.sh               # all six steps 01-06 (~45 min; step 04 CPU references ~28 min)
#   sudo bash deploy.sh --full        # same, step 06 with --full (adds OTel quality + full benchmark)
#   sudo bash deploy.sh --skip-refs   # skip 04 AND 06 (06 needs 04): service runs but is NOT checked (~15 min)
#   sudo bash deploy.sh --from 05     # (re)start at a given step
#
# Steps run as the user who called sudo; only step 05 (systemd unit) runs as root. A failed run resumes at the
# failed step when deploy.sh is run again; a successful run clears that state, so the next run does every step
# (01-03 are idempotent and fast, 04 keeps finished references). Per-step logs: logs/deploy-<step>.log.
# Environment for the steps (HF_TOKEN, NRR_*) must survive sudo:  sudo HF_TOKEN=... bash deploy.sh
set -u -o pipefail
NRR_ROOT=$(cd "$(dirname "$0")" && pwd); export NRR_ROOT
cd "$NRR_ROOT"
LOG_TAIL_LINES=25   # log lines shown when a step fails

usage() {   # print the comment block at the top of this file (without license lines)
  awk 'NR > 1 && !/^#/ { exit } NR > 1 && !/SPDX|Copyright/ { sub(/^# ?/, ""); print }' "$0"; exit 2
}
full=0; skip_refs=0; from=""
while [ $# -gt 0 ]; do
  case "$1" in
    --full) full=1 ;;
    --skip-refs) skip_refs=1 ;;
    --from) [ $# -ge 2 ] || usage; from=$2; shift ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $1"; usage ;;
  esac
  shift
done
[ $full = 1 ] && [ $skip_refs = 1 ] && { echo "--full runs step 06, --skip-refs skips it: pick one"; exit 2; }
case "$from" in ''|01|02|03|04|05|06) ;; 1|2|3|4|5|6) from=0$from ;; *) echo "--from: 01..06"; exit 2 ;; esac
[ "$(id -u)" = 0 ] || { echo "run with sudo: sudo bash deploy.sh  (step 05 installs a systemd unit)"; exit 1; }

run_user=${SUDO_USER:-root}
step_env=()   # HF_TOKEN and NRR_* settings are passed on to the steps that run as $run_user
for name in $(compgen -e | grep -E '^(HF_TOKEN|NRR_[A-Z0-9_]+)$'); do step_env+=("$name=${!name}"); done
as_user() {
  if [ "$run_user" = root ]; then "$@"; else sudo -u "$run_user" -H env "${step_env[@]}" "$@"; fi
}

as_user mkdir -p logs
state=logs/deploy.state   # steps that passed in an unfinished deploy
[ -f "$state" ] || as_user touch "$state"
[ -n "$from" ] && : > "$state"

steps=(01 02 03)
[ $skip_refs = 1 ] || steps+=(04)
steps+=(05)
[ $skip_refs = 1 ] || steps+=(06)   # step 06 compares the service with step 04's references
check_args=(); [ $full = 1 ] && check_args=(--full)

run_step() {   # run_step <step>: the command of each numbered step
  case "$1" in
    01) as_user bash setup/01_check_host.sh ;;
    02) as_user bash setup/02_create_venv.sh ;;
    03) as_user venv/bin/python setup/03_prepare_weights.py ;;
    04) as_user bash setup/04_prepare_refs.sh ;;
    05) bash setup/05_install_service.sh ;;
    06) as_user bash setup/06_smoke_test.sh "${check_args[@]}" ;;
  esac
}
title() {
  case "$1" in
    01) echo "host check" ;; 02) echo "python environment" ;; 03) echo "model weights (2.4 GB)" ;;
    04) echo "CPU references (~28 min)" ;; 05) echo "service start (first start ~11 min)" ;;
    06) echo "service checks" ;;
  esac
}

mode="all steps"; [ $full = 1 ] && mode="all steps, step 06 --full"; [ $skip_refs = 1 ] && mode="steps 04 and 06 skipped"
echo "deploying from $NRR_ROOT as $run_user ($mode)"
t_start=$(date +%s)
index=0
for step in "${steps[@]}"; do
  index=$((index + 1))
  label="[$index/${#steps[@]}] $step $(title "$step")"
  if [ -n "$from" ] && [ "$step" \< "$from" ]; then echo "$label ... skipped (--from $from)"; continue; fi
  if [ -z "$from" ] && grep -qx "$step" "$state"; then echo "$label ... already passed"; continue; fi
  log=logs/deploy-$step.log
  [ -f "$log" ] || as_user touch "$log"
  : > "$log"
  printf '%s ... ' "$label"
  t0=$(date +%s)
  run_step "$step" >> "$log" 2>&1; rc=$?
  elapsed=$(( $(date +%s) - t0 ))
  if [ $rc != 0 ]; then
    echo "FAIL (${elapsed} s)"
    echo "---- last $LOG_TAIL_LINES lines of $log"
    tail -n $LOG_TAIL_LINES "$log"
    echo "----"
    echo "DEPLOY: FAIL at step $step. Fix the cause above, then run the same command again (resumes at step $step)."
    exit 1
  fi
  echo "PASS (${elapsed} s)"
  grep -E '^\s*WARN' "$log" | sed 's/^ */      /'
  echo "$step" >> "$state"
done
: > "$state"

. config/env.sh   # NRR_URL, NRR_UNIT defaults
unit=${NRR_UNIT:-nemotron-rerank.service}
echo
if [ $skip_refs = 1 ]; then
  echo "DEPLOY: PASS (service NOT checked: steps 04 and 06 skipped) in $(( ($(date +%s) - t_start) / 60 )) min."
  echo "Service $unit is running on $NRR_URL"
else
  echo "DEPLOY: PASS in $(( ($(date +%s) - t_start) / 60 )) min. Service $unit is running on $NRR_URL"
fi
echo "Try it:"
echo "  curl -s $NRR_URL/rerank -H 'Content-Type: application/json' \\"
echo "    -d '{\"query\": \"What is the capital of France?\", \"documents\": [\"Bananas are yellow.\", \"Paris is the capital of France.\"]}'"
if [ $skip_refs = 1 ]; then
  echo "Check it any time (no restart): bash setup/04_prepare_refs.sh && bash setup/06_smoke_test.sh"
fi
exit 0
