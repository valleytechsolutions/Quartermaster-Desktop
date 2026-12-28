#!/bin/sh
# Copy the Quartermaster engine (the quartermaster/ package without its CardputerZero and Pi screens) from a
# release of https://github.com/valleytechsolutions/Quartermaster into engine/quartermaster.
# Usage: tools/sync-engine.sh v1.3.0
set -eu
if [ -f "$(dirname "$0")/../engine/SCANNING_UPSTREAM.md" ]; then
    echo "This engine includes a selective modular scanning update. Follow engine/SCANNING_UPSTREAM.md before syncing." >&2
    exit 1
fi
tag="${1:?usage: tools/sync-engine.sh <Quartermaster tag, such as v1.3.0>}"
here="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git -c advice.detachedHead=false clone -q --depth 1 --branch "$tag" https://github.com/valleytechsolutions/Quartermaster "$work/qm"
# Replay Desktop changes from the previously synced engine onto the new copy before modifying the checkout.
read -r previous_tag < "$here/engine/VERSION"
mkdir "$work/base" "$work/desktop"
if [ "$previous_tag" = "$tag" ]; then
    cp -a "$work/qm/quartermaster" "$work/base/quartermaster"
else
    git -c advice.detachedHead=false clone -q --depth 1 --branch "$previous_tag" https://github.com/valleytechsolutions/Quartermaster "$work/base-src"
    cp -a "$work/base-src/quartermaster" "$work/base/quartermaster"
fi
cp -a "$here/engine/quartermaster" "$work/desktop/quartermaster"
rm -rf "$work/base/quartermaster/ui" "$work/base/quartermaster/__main__.py"
find "$work/desktop" -name __pycache__ -prune -exec rm -rf {} +
(cd "$work" && git diff --no-index --binary base/quartermaster desktop/quartermaster > desktop.patch) || [ "$?" -eq 1 ]
if [ -s "$work/desktop.patch" ]; then
    git -C "$work/qm" apply -p2 "$work/desktop.patch"
fi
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
