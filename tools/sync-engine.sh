#!/bin/sh
# Copy the Quartermaster engine (the quartermaster/ package without its CardputerZero and Pi screens) from a
# release of https://github.com/valleytechsolutions/Quartermaster into engine/quartermaster.
# Usage: tools/sync-engine.sh v1.3.0
set -eu
tag="${1:?usage: tools/sync-engine.sh <Quartermaster tag, such as v1.3.0>}"
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git -c advice.detachedHead=false clone -q --depth 1 --branch "$tag" https://github.com/valleytechsolutions/Quartermaster "$work/qm"
rm -rf "$here/engine/quartermaster"
mkdir -p "$here/engine"
cp -a "$work/qm/quartermaster" "$here/engine/quartermaster"
# The device screens and their entry point are not part of the engine.
rm -rf "$here/engine/quartermaster/ui" "$here/engine/quartermaster/__main__.py"
find "$here/engine" -name __pycache__ -prune -exec rm -rf {} +
cp "$work/qm/LICENSE" "$here/engine/LICENSE"
# The radio helper: the one privileged service Deep scan, direct scans and radio tuning need. install.sh sets it up.
rm -rf "$here/engine/packaging"
mkdir -p "$here/engine/packaging"
for f in radiod.py quartermaster-radio.socket quartermaster-radio.service 70-quartermaster.rules; do
    cp "$work/qm/packaging/$f" "$here/engine/packaging/$f"
done
commit="$(git -C "$work/qm" rev-parse HEAD)"
printf '%s\n%s\n' "$tag" "$commit" > "$here/engine/VERSION"
echo "Engine synced to Quartermaster $tag ($commit)"
