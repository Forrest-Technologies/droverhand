#!/usr/bin/env bash
# The NuGet check reads licenses/allowed.json. The dependency review reads allow-licenses in
# the security workflow. Fail when the two lists differ, so a license is never allowed in one
# place only.
set -euo pipefail
cd "$(dirname "$0")/.."

workflow=$(sed -n 's/^ *allow-licenses: *//p' .github/workflows/security.yml | tr ',' '\n' | sed 's/^ *//; s/ *$//' | sort)
file=$(jq -r '.[]' licenses/allowed.json | tr -d '\r' | sort)

if [ -z "$workflow" ] || [ "$workflow" != "$file" ]; then
  echo "licenses/allowed.json and allow-licenses in .github/workflows/security.yml differ:" >&2
  diff <(echo "$file") <(echo "$workflow") >&2 || true
  exit 1
fi
echo "License allowlist matches: $(echo "$file" | wc -l) identifiers."
