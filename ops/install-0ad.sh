#!/usr/bin/env bash
# Install 0 A.D. Release 28 (0.28.0) for the Arena: extract the official AppImage
# to ~/.local/opt/0ad-r28 (persistent; NOT /tmp, which is a tmpfs wiped on reboot).
#
# Usage: ./ops/install-0ad.sh [--force] [--write-env] [--dry-run]
#   --force      re-extract even if a working install is already there
#                (the old tree is moved aside to <prefix>.old-<stamp>, never deleted)
#   --write-env  set PYROGENESIS=... in ~/.config/arena/env (creates it from env.example)
#   --dry-run    print what would happen
#
# Env overrides:
#   ARENA_0AD_PREFIX    install dir            (default ~/.local/opt/0ad-r28)
#   ARENA_0AD_APPIMAGE  local AppImage to use  (default ~/Applications/0ad-0.28.0-x86_64.AppImage
#                       if present, else download to ~/.cache/arena-ops/)
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
OPS_DIR="$(cd "$(dirname "$_src")" && pwd)"
# shellcheck source=lib.sh
source "${OPS_DIR}/lib.sh"
arena_refuse_root

VERSION="0.28.0"
NAME="0ad-${VERSION}-x86_64.AppImage"
URL="https://releases.wildfiregames.com/${NAME}"
# Official checksum: ${URL}.sha256sum (checked Dec 16 2026).
SHA256="869dd85adcb4e02b7dc8f76853a20003b1c50e328fc43b3a12336f33570add18"

PREFIX="${ARENA_0AD_PREFIX:-${HOME}/.local/opt/0ad-r28}"
CACHE="${HOME}/.cache/arena-ops"
BIN="${PREFIX}/squashfs-root/usr/bin/pyrogenesis"

FORCE=0
WRITE_ENV=0
DRY=0
for arg in "$@"; do
  case "$arg" in
    --force)     FORCE=1 ;;
    --write-env) WRITE_ENV=1 ;;
    --dry-run)   DRY=1 ;;
    -h|--help)   sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "usage: $0 [--force] [--write-env] [--dry-run]" >&2; exit 2 ;;
  esac
done

say() { echo "install-0ad: $*"; }

installed_ok() {
  [[ -x "$BIN" ]] && "$BIN" --version 2>/dev/null | grep -q "$VERSION"
}

pick_appimage() {
  if [[ -n "${ARENA_0AD_APPIMAGE:-}" ]]; then
    printf '%s\n' "$ARENA_0AD_APPIMAGE"
  elif [[ -f "${HOME}/Applications/${NAME}" ]]; then
    printf '%s\n' "${HOME}/Applications/${NAME}"
  else
    printf '%s\n' "${CACHE}/${NAME}"
  fi
}

write_env() {
  local cfg="${HOME}/.config/arena/env"
  if [[ "$DRY" -eq 1 ]]; then
    say "dry-run: would set PYROGENESIS=${BIN} in ${cfg}"
    return
  fi
  mkdir -p "$(dirname "$cfg")"
  chmod 700 "$(dirname "$cfg")"
  if [[ ! -f "$cfg" ]]; then
    cp "${OPS_DIR}/env.example" "$cfg"
    chmod 600 "$cfg"
    say "created ${cfg} from env.example"
  fi
  if grep -q '^PYROGENESIS=' "$cfg"; then
    sed -i "s|^PYROGENESIS=.*|PYROGENESIS=${BIN}|" "$cfg"
  else
    printf 'PYROGENESIS=%s\n' "$BIN" >> "$cfg"
  fi
  say "PYROGENESIS=${BIN} written to ${cfg}"
}

# The arena 'user' mod (loading title, camera script; ARENA_GAME_ARGS passes -mod=user).
# Copied only when missing: an existing user mod is never overwritten.
install_user_mod() {
  local target="${XDG_DATA_HOME:-${HOME}/.local/share}/0ad/mods/user"
  if [[ -e "$target" ]]; then
    if diff -rq -x "arena_cam_*.json" "${OPS_DIR}/0ad-mod/user" "$target" >/dev/null 2>&1; then
      say "user mod up to date at ${target}"
    else
      say "user mod at ${target} differs from ops/0ad-mod/user; left as is (compare by hand)"
    fi
    return
  fi
  if [[ "$DRY" -eq 1 ]]; then
    say "dry-run: would copy ops/0ad-mod/user to ${target}"
    return
  fi
  mkdir -p "$(dirname "$target")"
  cp -r "${OPS_DIR}/0ad-mod/user" "$target"
  say "user mod installed at ${target}"
}

if installed_ok && [[ "$FORCE" -eq 0 ]]; then
  say "already installed: $("$BIN" --version 2>/dev/null | tail -n 1) at ${BIN}"
  install_user_mod
  [[ "$WRITE_ENV" -eq 1 ]] && write_env
  echo "PYROGENESIS=${BIN}"
  exit 0
fi

APPIMAGE="$(pick_appimage)"
say "prefix   ${PREFIX}"
say "appimage ${APPIMAGE}"
if [[ "$DRY" -eq 1 ]]; then
  [[ -f "$APPIMAGE" ]] || say "dry-run: would download ${URL}"
  say "dry-run: would verify sha256, extract to ${PREFIX}/squashfs-root"
  install_user_mod
  [[ "$WRITE_ENV" -eq 1 ]] && write_env
  exit 0
fi

if [[ ! -f "$APPIMAGE" ]]; then
  mkdir -p "$CACHE"
  say "downloading ${URL} (~1.8 GB) to ${CACHE}"
  curl -fL --retry 3 -o "${APPIMAGE}.part" "$URL"
  mv "${APPIMAGE}.part" "$APPIMAGE"
fi

say "verifying sha256"
echo "${SHA256}  ${APPIMAGE}" | sha256sum -c --quiet - || {
  echo "install-0ad: checksum mismatch for ${APPIMAGE}. Delete it and re-run." >&2
  exit 1
}
chmod +x "$APPIMAGE"

# Extract next to the target (same filesystem, ~3.6 GB), then swap in.
parent="$(dirname "$PREFIX")"
mkdir -p "$parent"
stage="$(mktemp -d "${parent}/.0ad-stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
say "extracting (takes a minute)"
( cd "$stage" && "$APPIMAGE" --appimage-extract >/dev/null )
"${stage}/squashfs-root/usr/bin/pyrogenesis" --version | grep -q "$VERSION" || {
  echo "install-0ad: extracted binary does not report ${VERSION}" >&2
  exit 1
}

if [[ -e "$PREFIX" ]]; then
  # A running engine may use the old tree: move it aside, never delete it here.
  old="${PREFIX}.old-$(date +%Y%m%d-%H%M%S)"
  mv "$PREFIX" "$old"
  say "previous install moved to ${old} (delete it once no engine runs from it)"
fi
mkdir -p "$PREFIX"
mv "${stage}/squashfs-root" "${PREFIX}/squashfs-root"

say "installed: $("$BIN" --version | tail -n 1)"
install_user_mod
[[ "$WRITE_ENV" -eq 1 ]] && write_env
echo "PYROGENESIS=${BIN}"
