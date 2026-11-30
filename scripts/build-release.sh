#!/usr/bin/env bash
#
# Builds one release into dist/:
#
#   caelum-<version>-py3-none-any.whl   backend + bundled local web UI
#   manifest.json                       what cameras read to find the update
#   install.sh                          the one-line system installer
#   SHA256SUMS
#
# Publishing a release = uploading these files: CI attaches them to a GitHub
# release (.github/workflows/release.yml); to host an update channel anywhere
# else, copy them to any static web server and point update.manifest_url at
# that copy of manifest.json.
#
#   scripts/build-release.sh [--channel stable|nightly] [--notes "text"] [--version X.Y.Z]
#
# --channel is the update channel the build is for (default: stable):
#
#   stable    pyproject's version as it is; published by a vX.Y.Z tag
#             (.github/workflows/release.yml)
#   nightly   a development build of the current tree, versioned as the next
#             patch release's X.Y.Z.dev<UTC date and time> — newer than the
#             last stable release, older than the next one; published every
#             night from master (.github/workflows/nightly.yml)
#
# The channel also becomes the default of dist/install.sh, so that the
# installer downloaded from a channel installs — and then follows — that one.
#
# --version overrides the version for this build only (for testing the update
# path with throwaway versions). Whenever the built version differs from
# pyproject's, pyproject.toml is restored afterwards.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

CHANNEL="stable"
NOTES=""
VERSION_OVERRIDE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --channel) CHANNEL="$2"; shift 2 ;;
    --notes) NOTES="$2"; shift 2 ;;
    --version) VERSION_OVERRIDE="$2"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 64 ;;
  esac
done

case "$CHANNEL" in
  stable) ;;
  nightly)
    if [[ -z "$VERSION_OVERRIDE" ]]; then
      BASE="$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -n 1)"
      [[ "$BASE" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)$ ]] \
        || { echo "cannot derive a nightly version from '$BASE' — pass --version" >&2; exit 1; }
      VERSION_OVERRIDE="${BASH_REMATCH[1]}.${BASH_REMATCH[2]}.$((BASH_REMATCH[3] + 1)).dev$(date -u +%Y%m%d%H%M)"
    fi ;;
  *) echo "unknown channel: $CHANNEL (stable or nightly)" >&2; exit 64 ;;
esac

# Before the web build: the UI reads its version from pyproject.toml too
# (web/build-info.ts).
if [[ -n "$VERSION_OVERRIDE" ]]; then
  cp pyproject.toml pyproject.toml.orig
  trap 'mv pyproject.toml.orig pyproject.toml' EXIT
  sed -i "0,/^version = .*/s//version = \"$VERSION_OVERRIDE\"/" pyproject.toml
fi

echo "==> Web UI"
pnpm -C web install --frozen-lockfile
pnpm -C web --filter local-web build
rm -rf src/caelum/webui
cp -r web/apps/local-web/dist src/caelum/webui

echo "==> Wheel"
rm -rf dist
uv build --wheel --out-dir dist
WHEEL="$(cd dist && ls caelum-*.whl)"
VERSION="$(echo "$WHEEL" | sed -n 's/^caelum-\([^-]*\)-.*\.whl$/\1/p')"

# Only the wheel should carry this copy; left in the source tree it would
# shadow web/'s own build output in a dev checkout (see settings.py).
rm -rf src/caelum/webui

# A wheel without the UI would install fine and serve nothing — refuse it.
unzip -l "dist/$WHEEL" | grep -q "caelum/webui/index.html" || { echo "UI missing from $WHEEL" >&2; exit 1; }

echo "==> Manifest"
sed "s/^DEFAULT_CHANNEL=.*/DEFAULT_CHANNEL=$CHANNEL/" scripts/install-system.sh > dist/install.sh
grep -qx "DEFAULT_CHANNEL=$CHANNEL" dist/install.sh || { echo "install.sh has no DEFAULT_CHANNEL line to stamp" >&2; exit 1; }
python3 - "$VERSION" "$WHEEL" "$NOTES" <<'EOF'
import hashlib, json, sys
version, wheel, notes = sys.argv[1:]
sha = hashlib.sha256(open(f"dist/{wheel}", "rb").read()).hexdigest()
manifest = {"releases": [{"version": version, "wheel": wheel, "sha256": sha, "notes": notes}]}
open("dist/manifest.json", "w").write(json.dumps(manifest, indent=2) + "\n")
EOF
(cd dist && sha256sum "$WHEEL" install.sh manifest.json > SHA256SUMS)

ls -l dist
echo "Built caelum $VERSION ($CHANNEL channel)."
