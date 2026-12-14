#!/usr/bin/env bash
# Convenience wrapper so the backup can be run as ./ops/backup-arena-db.sh
set -euo pipefail
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/bin/backup-arena-db.sh" "$@"
