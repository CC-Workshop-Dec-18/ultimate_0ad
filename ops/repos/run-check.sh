#!/usr/bin/env bash
# GitHub Actions `check` entrypoint. No 0 A.D. Must finish the tests in < 60 s.
#
# Preference order (do not fight WS0/WS3):
#   1. Always prove this harness: testdata good accepted, bad rejected.
#   2. If Makefile exists (WS0): make test
#   3. Else if tests/test_contract.py exists (WS3): pytest that file
#   4. Else smoke factions/*/strategy.py (or an old general.py) when present (skip if none)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

export PYTHONUNBUFFERED=1

if [[ -z "${PYTHON:-}" && -f uv.lock && -x .venv/bin/python ]]; then
  # `uv sync --locked` already installed the project (editable) and every group.
  PYTHON="$ROOT/.venv/bin/python"
  echo "Using the uv venv: $PYTHON"
elif [[ -f pyproject.toml ]]; then
  PYTHON="${PYTHON:-python3}"
  echo "Installing SDK from pyproject.toml (no 0 A.D.)"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --system -e . || uv pip install -e .
  else
    "$PYTHON" -m pip install -e .
  fi
else
  echo "No pyproject.toml yet (WS0); skipping SDK install"
fi
PYTHON="${PYTHON:-python3}"

echo "WS8 harness: accept good bot, reject bad bot"
"$PYTHON" "$ROOT/ops/repos/contract_smoke.py" --self-test
"$PYTHON" "$ROOT/ops/repos/contract_smoke.py" --bot "$ROOT/ops/repos/template"
echo "WS8 league unit tests (GitHub mocked)"
"$PYTHON" "$ROOT/ops/repos/test_league.py" -q

if [[ -f Makefile ]]; then
  echo "WS0 Makefile present; running make test"
  "$PYTHON" -c "import pytest" 2>/dev/null || "$PYTHON" -m pip install -q pytest
  make test PYTHON="$PYTHON"
elif [[ -f tests/test_contract.py ]]; then
  echo "WS3 tests/test_contract.py present; running pytest"
  "$PYTHON" -m pytest tests/test_contract.py -q --tb=short
else
  echo "No make test / test_contract.py yet; smoking factions if any"
  shopt -s nullglob
  factions=(factions/*/strategy.py factions/*/general.py)
  if ((${#factions[@]})); then
    for bot_file in "${factions[@]}"; do
      "$PYTHON" "$ROOT/ops/repos/contract_smoke.py" --bot "$(dirname "$bot_file")"
    done
  else
    echo "No factions/*/strategy.py; harness self-test is the check"
  fi
fi

echo "check passed"
