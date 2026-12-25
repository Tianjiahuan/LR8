#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export MLFLOW_DISABLE_TELEMETRY=true DO_NOT_TRACK=true
exec 9>run.lock
flock -n 9 || { echo 'LR8 already running'; exit 0; }
R=../recovery_runtime
PY=$R/venv/bin/python
sha256sum -c <<<"2fde00ce69dd4899c70d020845e2638353015bba0fdf161b3eb965f2bca4464e  $R/model.gguf"
if pgrep -x llama-server >/dev/null; then echo 'Existing llama-server; stop and inspect'; exit 1; fi
$R/llama-b12919/llama-server --version
$PY -m pytest -q | tee tests_latest.log
mkdir -p runs
$R/llama-b12919/llama-server -m "$R/model.gguf" --alias Qwen/Qwen3-4B-Instruct-2507 --host 127.0.0.1 --port 8080 -ngl 0 -c 16384 -np 1 -t 6 -tb 7 --poll 0 --poll-batch 0 --cache-ram 0 --no-repack --load-mode mmap -ub 128 --no-warmup --no-kv-unified --cache-prompt --jinja >runs/server.log 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
for i in $(seq 1 120); do curl -fsS http://127.0.0.1:8080/health >/dev/null 2>&1 && break; kill -0 "$server"; sleep 2; done
curl -fsS http://127.0.0.1:8080/health
$PY -u evaluate.py
