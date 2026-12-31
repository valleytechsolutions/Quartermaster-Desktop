#!/usr/bin/env bash
# Prepare/control the optional WSL2 MeshStick bridge. Never installs WSL or restarts Windows.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$HERE/mesh_bridge/control.py" "$@"
