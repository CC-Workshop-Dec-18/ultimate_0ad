#!/usr/bin/env bash
# UNTESTED DRAFT. Workshop helper for macOS: install 0 A.D. 0.28.0 (R28) and,
# optionally, fetch one arena match replay into the replays folder.
#
#   bash scripts/setup-mac.sh                      # install / check only
#   ARENA_URL=https://<host> TEAM_KEY=... bash scripts/setup-mac.sh <match_id>
#
# The replay endpoint (/api/replays/<match>.zip) is planned, not built yet.
# See docs/WORKSHOP_READINESS.md section 3.4.
set -euo pipefail

WANT="0.28.0"
APP="/Applications/0 A.D..app"
REPLAYS="$HOME/Library/Application Support/0ad/replays/$WANT"

if [[ -d "$APP" ]]; then
  echo "0 A.D. found at $APP (check the main menu shows $WANT)."
elif command -v brew >/dev/null 2>&1; then
  echo "Installing 0 A.D. with Homebrew (cask 0-ad)..."
  brew install --cask 0-ad
  brew info --cask 0-ad | head -1
  echo "Check that the cask version above is $WANT. If not, use the .dmg from https://play0ad.com/download/mac/"
else
  echo "No Homebrew. Download the $WANT .dmg from https://play0ad.com/download/mac/ and drag it to Applications."
  open "https://play0ad.com/download/mac/" || true
  exit 1
fi
echo "First launch: right-click the app, Open (Gatekeeper)."

mkdir -p "$REPLAYS"
echo "Replays folder: $REPLAYS"

MATCH="${1:-}"
if [[ -n "$MATCH" ]]; then
  : "${ARENA_URL:?set ARENA_URL}" "${TEAM_KEY:?set TEAM_KEY}"
  tmp="$(mktemp -d)"
  curl -fsS -H "X-Team-Key: $TEAM_KEY" -o "$tmp/replay.zip" "$ARENA_URL/api/replays/$MATCH.zip"
  mkdir -p "$REPLAYS/arena-$MATCH"
  unzip -o -q "$tmp/replay.zip" -d "$REPLAYS/arena-$MATCH"
  rm -rf "$tmp"
  echo "Replay installed. In 0 A.D.: Main menu > Replays > arena-$MATCH"
fi
