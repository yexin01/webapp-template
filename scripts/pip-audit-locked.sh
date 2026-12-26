#!/usr/bin/env sh
# Audits exactly the versions pinned in apps/api/uv.lock (runtime and dev), and the uv that CI installs: Dependabot
# reads no action's `version`, so without this nobody would hear of an advisory for that pin.
set -eu
cd "$(dirname "$0")/../apps/api"
req="$(mktemp)"
trap 'rm -f "$req"' EXIT
uv export --frozen --no-emit-project --no-hashes --no-header > "$req"
ci=../../.github/workflows/ci.yml
if [ -f "$ci" ]; then
  awk '/uses: astral-sh\/setup-uv@/ { uv = 1 } uv && $1 == "version:" { gsub(/"/, "", $2); print "uv==" $2; uv = 0 }' "$ci" | sort -u >> "$req"
fi
uv run --no-sync pip-audit --requirement "$req" --no-deps --disable-pip --strict --progress-spinner off
