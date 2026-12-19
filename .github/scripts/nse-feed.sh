#!/usr/bin/env bash
# Copies of NSE's live announcements feed, kept on this repository's "nse-feed" release between the weekly
# updates (docs/GITHUB.md). NSE's feed holds only the current day, and it is where NSE links its documents: a
# weekly run that read it once would miss most orders of the companies listed only on NSE.
#
#   nse-feed.sh save      fetch the feed whole, keep it on the release as Online_announcements_<UTC time>.xml.gz,
#                         and delete the copies older than KEEP_DAYS (.github/workflows/nse-feed.yml, twice a day)
#   nse-feed.sh restore   bring the copies into the corpus's raw/nse/saved folder for the weekly run, which reads
#                         those it has not read before (govorders/nsefeed.py). Never fails the run: without the
#                         copies the update still runs, and its summary says none were read.
#
# Needs: GH_TOKEN, GITHUB_REPOSITORY; save also GITHUB_WORKSPACE (the app installed in backend/); restore also
# GOVORDERS_CORPUS_DIR.
set -euo pipefail

TAG=nse-feed
KEEP_DAYS=21
TMP=${RUNNER_TEMP:-/tmp}

has_release() { gh api "repos/$GITHUB_REPOSITORY/releases/tags/$TAG" >/dev/null 2>&1; }

save() {
  local dir="$TMP/nse-feed" file cutoff
  rm -rf "$dir"
  mkdir -p "$dir"
  (cd "$GITHUB_WORKSPACE/backend" && uv run --no-sync govorders nse-feed-save --out "$dir")
  file=$(find "$dir" -name 'Online_announcements_*.xml' | head -1)
  [ -n "$file" ] || { echo "no copy was written" >&2; return 1; }
  gzip -9 "$file"
  if ! has_release; then
    gh release create "$TAG" --repo "$GITHUB_REPOSITORY" --title "NSE feed copies" --latest=false \
      --notes "Copies of NSE's live announcements feed, saved twice a day for the weekly update and kept for $KEEP_DAYS days (docs/GITHUB.md)."
  fi
  gh release upload "$TAG" "$file.gz" --repo "$GITHUB_REPOSITORY"
  echo "saved $(basename "$file.gz") ($(du -h "$file.gz" | cut -f1))"
  cutoff=$(date -u -d "-$KEEP_DAYS days" +%Y%m%dT%H%M%SZ)
  gh api "repos/$GITHUB_REPOSITORY/releases/tags/$TAG" --jq '.assets[] | "\(.id) \(.name)"' |
    while read -r id name; do
      when=${name#Online_announcements_}
      when=${when%.xml.gz}
      if [[ "$when" < "$cutoff" ]]; then
        gh api -X DELETE "repos/$GITHUB_REPOSITORY/releases/assets/$id" && echo "deleted $name (older than $KEEP_DAYS days)"
      fi
    done
}

restore() {
  local dest="$GOVORDERS_CORPUS_DIR/raw/nse/saved" n
  if ! has_release; then
    echo "no copies of NSE's feed saved yet (the nse-feed job saves them twice a day)"
    return 0
  fi
  mkdir -p "$dest"
  if ! gh release download "$TAG" --repo "$GITHUB_REPOSITORY" --pattern 'Online_announcements_*.xml.gz' \
      --dir "$dest" --clobber; then
    echo "::warning::the saved copies of NSE's feed could not be downloaded; this update reads only today's feed"
    return 0
  fi
  n=$(find "$dest" -name '*.xml.gz' | wc -l)
  [ "$n" -gt 0 ] && gunzip -f "$dest"/*.xml.gz
  echo "brought back $n copies of NSE's feed"
}

case "${1:-}" in
  save) save ;;
  restore) restore ;;
  *) echo "usage: $0 save|restore" >&2; exit 2 ;;
esac
