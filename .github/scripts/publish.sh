#!/usr/bin/env bash
# Publish a run's results: commit the dashboard's data to the repository (the lasting record of what was
# published, with its history) and put the one-file page on the "dashboard-latest" release, where anyone
# who can see the repository can download it.  Used by .github/workflows/orderwatch.yml.
#
# The data is committed when the published orders changed, by the nightly run, and by every run when
# ALWAYS_COMMIT=1 (a weekly schedule: each run's status is worth keeping).
#
# Needs: GH_TOKEN, GITHUB_REPOSITORY, GITHUB_REF_NAME, JOB (poll|nightly|history); run from the repository's root.
set -euo pipefail

DATA=dashboard/data
PAGE=build/orderwatch-dashboard.html

summary=$(python3 -c "
import json; s = json.load(open('$DATA/status.json')); h = s.get('history') or {}
print(f\"{s['orders']:,} orders ({s['new_orders']:,} new), complete through {s.get('complete_through') or '-'}\"
      + (f\", history back to {h['from']}\" if h.get('from') else '')
      + ('' if s['ok'] else ', LAST RUN FAILED'))")

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
if [ -n "$(git status --porcelain -- "$DATA/orders.json")" ] || [ "${JOB:-poll}" = nightly ] \
    || [ "${ALWAYS_COMMIT:-0}" = 1 ]; then
  git add -- "$DATA"
  if git diff --cached --quiet; then
    echo "nothing to commit"
  else
    git commit -q -m "Dashboard data: $summary"
    for attempt in 1 2 3 4; do
      if git push -q origin "HEAD:$GITHUB_REF_NAME"; then echo "pushed: $summary"; break; fi
      [ "$attempt" = 4 ] && { echo "::error::could not push the dashboard data" >&2; exit 1; }
      sleep $((attempt * 10))
      # Someone pushed meanwhile (code, or an earlier run's data). The data files are generated whole, so they
      # are not merged line by line: this run wrote them from the newest saved state, so they replace what the
      # branch has in $DATA, on top of the branch's newest commit.
      keep=$(mktemp -d)
      cp -a "$DATA/." "$keep/"
      git fetch -q origin "$GITHUB_REF_NAME"
      git reset -q --hard FETCH_HEAD
      rm -rf "$DATA" && mkdir -p "$DATA" && cp -a "$keep/." "$DATA/"
      rm -rf "$keep"
      git add -A -- "$DATA"
      if git diff --cached --quiet; then echo "the branch already has this data"; break; fi
      git commit -q -m "Dashboard data: $summary"
    done
  fi
else
  echo "the published orders did not change: nothing committed ($summary)"
fi

if [ -f "$PAGE" ]; then
  notes="The dashboard as one file: download orderwatch-dashboard.html and open it in any browser (no internet needed).
Updated $(date -u '+%d %b %Y %H:%M UTC'): $summary."
  if ! gh api "repos/$GITHUB_REPOSITORY/releases/tags/dashboard-latest" --silent 2>/dev/null; then
    gh release create dashboard-latest --repo "$GITHUB_REPOSITORY" --title "Dashboard (latest)" --notes "$notes" --latest
  else
    gh release edit dashboard-latest --repo "$GITHUB_REPOSITORY" --notes "$notes"
  fi
  gh release upload dashboard-latest "$PAGE" --repo "$GITHUB_REPOSITORY" --clobber
fi
