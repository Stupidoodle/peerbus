#!/bin/sh
# peerbus installer:
#   curl -fsSL https://raw.githubusercontent.com/Stupidoodle/peerbus/main/install.sh | sh
#   ... | sh -s -- --yes        (accept every step; the optional root step stays off)
#   ... | sh -s -- --dry-run    (only show what would change)
# Gets uv if it is missing (asks first), then runs `peerbus setup`, which asks before every change.
set -eu

yes="" dry=""
for arg in "$@"; do
  case "$arg" in --yes) yes=1 ;; --dry-run) dry=1 ;; esac
done

ask() { # ask "question" default(y|n)
  [ -n "$yes" ] && return 0
  printf '%s ' "$1"
  read -r answer </dev/tty 2>/dev/null || answer=""
  case "${answer:-$2}" in y* | Y*) return 0 ;; *) return 1 ;; esac
}

[ -x "$HOME/.local/bin/uvx" ] && PATH="$HOME/.local/bin:$PATH"
if ! command -v uvx >/dev/null 2>&1; then
  if [ -n "$dry" ]; then
    echo "[dry run] would offer to install uv (https://astral.sh/uv/install.sh), then run peerbus setup"
    exit 0
  fi
  if ! ask "peerbus runs on uv (https://docs.astral.sh/uv). Install uv with its official installer? [y/N]" n; then
    echo "Install uv, then run: uvx --from git+https://github.com/Stupidoodle/peerbus peerbus setup"
    exit 1
  fi
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$PATH"
fi

here="$(cd "$(dirname "$0")" 2>/dev/null && pwd || true)"
if [ -n "$here" ] && [ -x "$here/scripts/peerbus" ] && [ -f "$here/pyproject.toml" ]; then
  exec "$here/scripts/peerbus" setup "$@" # running from a clone
fi
exec uvx --from "${PEERBUS_FROM:-git+https://github.com/Stupidoodle/peerbus}" peerbus setup "$@"
