#!/usr/bin/env bash
# WS10: cold-boot the stack. WS0 only starts the fake match locally.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "WS0: use 'make dev' for the fake match on 127.0.0.1:8000"
echo "WS10 will enable systemd user units and the tunnel."
make dev
