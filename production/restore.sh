#!/usr/bin/env bash
# Restore code that demo-mode cleanup deleted. Switching profiles needs no patch:
# use production/switch.sh. Usage: production/restore.sh --with-compat-facades
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
case "${1:-}" in
  --with-compat-facades) ;;
  *) echo "usage: $0 --with-compat-facades" >&2; exit 2 ;;
esac
echo "+ git apply --3way --index production/patches/compat-facades.patch"
git apply --3way --index production/patches/compat-facades.patch
echo "Compatibility facades restored (staged, not committed). Review 'git diff --cached'."
