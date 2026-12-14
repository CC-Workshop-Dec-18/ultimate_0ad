#!/usr/bin/env bash
set -euo pipefail
echo "HTTP  http://127.0.0.1:8000/health"
echo "Pub/sub  ws://127.0.0.1:8100"
command -v ss >/dev/null && ss -ltn | grep -E ':8000|:8100' || true
