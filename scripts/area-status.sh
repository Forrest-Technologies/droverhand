#!/usr/bin/env bash
# Prints the open work for one capability area, so nobody states what is
# finished without seeing what is not. Uses `gh` and nothing else.
#
#   scripts/area-status.sh computers
#   scripts/area-status.sh "group chats"
#
# Prints the open issues of the area with priority and complexity, the number
# closed in the last 30 days, and the open pull requests that mention one of
# the open issues. Set DROVER_REPO to read another repository.
set -euo pipefail

REPO="${DROVER_REPO:-Forrest-Technologies/droverhand}"
AREAS=(boards computers routines voice "group chats" pages tools memory apps install settings models security)

fail() {
  echo "area-status: $1" >&2
  exit 1
}

list_areas() {
  local joined
  joined="$(printf '%s, ' "${AREAS[@]}")"
  echo "${joined%, }"
}

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
  fail "give one area. Areas: $(list_areas)"
fi

area="${1//-/ }"
known=0
for candidate in "${AREAS[@]}"; do
  if [ "$candidate" = "$area" ]; then
    known=1
  fi
done
if [ "$known" -ne 1 ]; then
  fail "'$1' is not an area. Areas: $(list_areas)"
fi

command -v gh >/dev/null 2>&1 || fail "the GitHub CLI (gh) is not installed. Install it from https://cli.github.com and run: gh auth login"
gh auth status >/dev/null 2>&1 || fail "gh is not signed in. Run: gh auth login"

label="area: $area"

since="$(date -u -d '30 days ago' +%Y-%m-%d 2>/dev/null || date -u -v-30d +%Y-%m-%d)"

rows="$(gh issue list -R "$REPO" --label "$label" --state open --limit 1000 \
  --json number,title,labels \
  --jq 'sort_by(.number)[] | "#\(.number)\t\([.labels[].name | select(startswith("priority: ")) | ltrimstr("priority: ")] | first // "none")\t\([.labels[].name | select(startswith("complexity: ")) | ltrimstr("complexity: ")] | first // "?")\t\(.title)"')" \
  || fail "could not read issues from $REPO"

if [ -z "$rows" ]; then
  count=0
else
  count="$(printf '%s\n' "$rows" | wc -l | tr -d ' ')"
fi

echo "Area: $area ($REPO)"
echo "Open issues: $count"
if [ "$count" -gt 0 ]; then
  echo
  printf '%s\n' "$rows" \
    | awk -F'\t' 'BEGIN { printf "%-7s %-9s %-11s %s\n", "Issue", "Priority", "Complexity", "Title" } { printf "%-7s %-9s %-11s %s\n", $1, $2, $3, $4 }'
fi

closed="$(gh issue list -R "$REPO" --label "$label" --state closed --search "closed:>=$since" --limit 1000 --json number --jq 'length')" \
  || fail "could not read closed issues from $REPO"
echo
echo "Closed since $since: $closed"

numbers="$(gh issue list -R "$REPO" --label "$label" --state open --limit 1000 --json number --jq '[.[].number] | @csv')"
echo
echo "Open pull requests that mention these issues:"
if [ -z "$numbers" ]; then
  echo "  none"
else
  prs="$(gh pr list -R "$REPO" --state open --limit 200 --json number,title,body \
    --jq "[$numbers] as \$open | .[] | . as \$pr | ([\$pr.title, (\$pr.body // \"\")] | join(\" \")) as \$text | select(any(\$open[]; . as \$n | \$text | test(\"#\" + (\$n | tostring) + \"([^0-9]|\$)\"))) | \"#\(\$pr.number)\t\(\$pr.title)\"")" \
    || fail "could not read pull requests from $REPO"
  if [ -z "$prs" ]; then
    echo "  none"
  else
    echo "$prs" | awk -F'\t' '{ printf "  %-7s %s\n", $1, $2 }'
  fi
fi
