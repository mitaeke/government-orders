#!/usr/bin/env bash
# The pipeline's state between two scheduled runs: the SQLite database and the last two days of documents,
# kept as an asset of this repository's "pipeline-state" release (GitHub keeps release files for good and
# does not count them against any quota).  Used by .github/workflows/orderwatch.yml; see docs/GITHUB.md.
#
#   state.sh restore   bring back the newest saved state; "found=true|false" goes to $GITHUB_OUTPUT.
#                      No saved state is not an error (the first run, or the release was deleted: the run then
#                      starts a new database). Any other failure is, so a run never saves over a good state
#                      it could not read.
#   state.sh save      prune what the next runs do not need, pack, upload, keep the two newest.
#
# Needs: GH_TOKEN, GITHUB_REPOSITORY, GOVORDERS_VAR_DIR and GOVORDERS_CORPUS_DIR (siblings in one folder).
set -euo pipefail

TAG=pipeline-state
STATE_ROOT=$(dirname "$GOVORDERS_VAR_DIR")
[ "$(dirname "$GOVORDERS_CORPUS_DIR")" = "$STATE_ROOT" ] || { echo "var and corpus must share a folder" >&2; exit 2; }
VAR_NAME=$(basename "$GOVORDERS_VAR_DIR")
CORPUS_NAME=$(basename "$GOVORDERS_CORPUS_DIR")
TMP=${RUNNER_TEMP:-/tmp}
DB="$GOVORDERS_VAR_DIR/govorders.db"
out() { echo "$1" >> "${GITHUB_OUTPUT:-/dev/null}"; }

assets() {  # names of the saved states, oldest first; exit 3 when the release does not exist
  local err
  err=$(mktemp)
  if ! gh api "repos/$GITHUB_REPOSITORY/releases/tags/$TAG" --jq '.assets[].name' 2>"$err" | grep '^state-.*\.tar\.gz$' | sort; then
    if grep -q 'HTTP 404' "$err"; then rm -f "$err"; return 3; fi
    if [ -s "$err" ]; then cat "$err" >&2; rm -f "$err"; return 1; fi
  fi
  rm -f "$err"
}

check_db() {
  (cd "$GITHUB_WORKSPACE/backend" && uv run --no-sync python -c "
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
r = c.execute('pragma quick_check').fetchone()[0]
print('database check:', r)
sys.exit(0 if r == 'ok' else 1)" "$DB")
}

restore() {
  local names rc=0
  names=$(assets) || rc=$?
  if [ "$rc" = 3 ]; then echo "no saved state yet: this run starts a new database"; out found=false; return 0; fi
  [ "$rc" = 0 ] || { echo "could not list the saved states" >&2; return 1; }
  if [ -z "$names" ]; then echo "the release holds no state: this run starts a new database"; out found=false; return 0; fi
  # newest first; an unreadable one falls back to the one before it
  for name in $(printf '%s\n' $names | sort -r); do
    rm -rf "$GOVORDERS_VAR_DIR" "$GOVORDERS_CORPUS_DIR" "$TMP/$name"
    mkdir -p "$STATE_ROOT"
    if gh release download "$TAG" --repo "$GITHUB_REPOSITORY" --pattern "$name" --dir "$TMP" \
        && tar -xzf "$TMP/$name" -C "$STATE_ROOT" && check_db; then
      rm -f "$TMP/$name"
      echo "restored $name ($(du -sh "$STATE_ROOT" | cut -f1))"
      out found=true
      out "asset=$name"
      return 0
    fi
    echo "::warning::saved state $name could not be read; trying the one before it"
  done
  echo "::error::no saved state could be read; delete the pipeline-state release to start over" >&2
  return 1
}

save() {
  [ -f "$DB" ] || { echo "no database to save" >&2; return 1; }
  (cd "$GITHUB_WORKSPACE/backend" && uv run --no-sync govorders cloud-prune)
  (cd "$GITHUB_WORKSPACE/backend" && uv run --no-sync python -c "
import sqlite3, sys
c = sqlite3.connect(sys.argv[1]); c.execute('pragma wal_checkpoint(TRUNCATE)'); c.close()" "$DB")
  local name="state-$(date -u +%Y%m%dT%H%M%SZ)-${GITHUB_RUN_ID:-local}.tar.gz"
  tar -C "$STATE_ROOT" -cf - "$VAR_NAME/govorders.db" "$CORPUS_NAME" | gzip -1 > "$TMP/$name"
  echo "packed $name ($(du -h "$TMP/$name" | cut -f1))"
  local rc=0
  assets >/dev/null || rc=$?
  if [ "$rc" = 3 ]; then
    gh release create "$TAG" --repo "$GITHUB_REPOSITORY" --prerelease --title "Pipeline state (used by the scheduled update)" \
      --notes "The scheduled update keeps its database and recent documents here between runs. Do not edit. Deleting these files makes the next run start a new database from the published snapshot (docs/GITHUB.md)."
  elif [ "$rc" != 0 ]; then
    return 1
  fi
  gh release upload "$TAG" "$TMP/$name" --repo "$GITHUB_REPOSITORY"
  rm -f "$TMP/$name"
  # keep the two newest: the one just saved and the one before it, in case the newest cannot be read
  for old in $(assets | head -n -2); do
    gh release delete-asset "$TAG" "$old" --repo "$GITHUB_REPOSITORY" --yes
  done
  echo "saved $name"
}

case "${1:-}" in
  restore) restore ;;
  save) save ;;
  *) echo "usage: $0 restore|save" >&2; exit 2 ;;
esac
