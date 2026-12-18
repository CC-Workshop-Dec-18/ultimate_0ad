#!/usr/bin/env bash
# Static checks for WS10 ops. Safe to run without 0 A.D., Tailscale, or a display.
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
OPS_DIR="$(cd "$(dirname "$_src")" && pwd)"
fail=0

err() { echo "FAIL: $*" >&2; fail=1; }
ok()  { echo "ok: $*"; }

echo "arena ops check  ${OPS_DIR}"

scripts=()
while IFS= read -r f; do
  scripts+=("$f")
done < <(find "$OPS_DIR" -type f -name '*.sh' | sort)

for f in "${scripts[@]}"; do
  if ! bash -n "$f"; then
    err "bash -n $f"
  else
    ok "syntax $(basename "$(dirname "$f")")/$(basename "$f")"
  fi
  if [[ ! -x "$f" ]]; then
    err "not executable: $f"
  fi
done

# Default tunnel must be Tailscale, never a live Cloudflare public tunnel.
if grep -R --include='*.service' -n 'cloudflared' "$OPS_DIR/systemd"; then
  err "systemd units must not ExecStart cloudflared (gated in run-tunnel.sh only)"
else
  ok "no cloudflared in systemd units"
fi
if grep -q 'tailscale serve --bg' "$OPS_DIR/bin/run-tunnel.sh"; then
  ok "dev tunnel is tailscale serve --bg"
else
  err "run-tunnel.sh missing tailscale serve --bg"
fi
if [[ -f "$OPS_DIR/cloudflare/README.md" ]] && grep -qi 'Mason' "$OPS_DIR/cloudflare/README.md"; then
  ok "Cloudflare documented as Mason-gated"
else
  err "ops/cloudflare/README.md must document Mason's approval gate"
fi

# No committed secrets (scan the tree, not only the index). Skip this script
# so the patterns below cannot self-match.
if grep -R -I --exclude='check.sh' -E '(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{10,}|BEGIN [A-Z ]*PRIVATE KEY)' "$OPS_DIR" >/dev/null 2>&1; then
  err "looks like a secret in ops/"
else
  ok "no obvious secrets in ops/"
fi
if grep -E '^(ARENA_LINEAR_API_KEY|GITHUB_TOKEN|LINEAR_API_KEY|SLACK_WEBHOOK_URL)=' "$OPS_DIR/env.example" | grep -v '^#' | grep -q '=.\+'; then
  err "env.example must not set token values"
else
  ok "env.example tokens are unset"
fi

# systemd-analyze verify (warnings are ok; fatal errors are not).
if command -v systemd-analyze >/dev/null 2>&1; then
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  cp "$OPS_DIR/systemd/"* "$tmp/"
  # Provide dummy files so %h paths do not make verify abort.
  mkdir -p "$tmp/bin"
  ln -sf "$OPS_DIR/bin/"*.sh "$tmp/bin/" 2>/dev/null || true
  verify_fail=0
  for u in "$tmp"/*; do
    [[ -f "$u" ]] || continue
    case "$(basename "$u")" in
      *.service|*.timer|*.target) ;;
      *) continue ;;
    esac
    if ! systemd-analyze verify "$u" 2>"$tmp/err"; then
      # verify often fails off a machine with missing ExecStart paths; treat missing-exec as warn.
      if grep -qiE 'No such file|executable|Failed to prepare filename' "$tmp/err"; then
        ok "verify $(basename "$u") (missing-path warning on this host, expected)"
      else
        cat "$tmp/err" >&2
        err "systemd-analyze verify $(basename "$u")"
        verify_fail=1
      fi
    else
      ok "verify $(basename "$u")"
    fi
  done
  [[ "$verify_fail" -eq 0 ]] || true
else
  echo "skip: systemd-analyze not installed"
fi

# Wrappers refuse root.
if grep -q arena_refuse_root "$OPS_DIR/bin/run-game.sh"; then
  ok "game wrapper refuses root"
else
  err "run-game.sh must refuse root"
fi

# Match letter -> RL port (A=6000, B=6001). Not a player cap.
# shellcheck source=lib.sh
source "${OPS_DIR}/lib.sh"
if [[ "$(arena_rl_port A)" == "6000" && "$(arena_rl_port B)" == "6001" && "$(arena_rl_port C)" == "6002" ]]; then
  ok "RL ports A/B/C = 6000/6001/6002"
else
  err "arena_rl_port mapping"
fi
if [[ "$(ARENA_RL_PORT_BASE=6320 arena_rl_port A)" == "6320" && "$(ARENA_RL_PORT_BASE=6320 arena_rl_port B)" == "6321" ]]; then
  ok "ARENA_RL_PORT_BASE=6320 -> A/B = 6320/6321"
else
  err "ARENA_RL_PORT_BASE mapping"
fi

# up.sh dry-run must succeed here.
if ! "$OPS_DIR/up.sh" --dry-run >/dev/null; then
  err "up.sh --dry-run"
else
  ok "up.sh --dry-run"
fi

if [[ "$fail" -ne 0 ]]; then
  echo "arena ops check FAILED"
  exit 1
fi
echo "arena ops check PASSED"
