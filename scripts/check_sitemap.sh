#!/usr/bin/env bash
#
# scripts/check_sitemap.sh [saved-file] (NEU-3459): fetch the live sitemap index and every file
# it names, and check them as a crawler would. Runs on the host, with curl and coreutils only.
#
# It exits non-zero unless:
# - the index is a <sitemapindex> that names at least one file;
# - every file it names answers 200 with a <urlset>;
# - no file holds more than 50,000 URLs;
# - no URL appears twice across all the files.
#
# It prints the URL count of each file and of each kind of page. Given a saved sitemap (one file,
# fetched earlier), it also compares the two sets of URLs, and fails if they differ by anything
# but /film/ addresses, which an hourly run can add or remove between the save and the check.
#
# SITEMAP_BASE names another site (default https://backlotter.com).

set -euo pipefail
export LC_ALL=C # sort and comm must agree on the order

MAX_URLS=50000
SHOWN=50 # the most URLs printed from one list
FILM='^https?://[^/]+/film/'

base=${SITEMAP_BASE:-https://backlotter.com}
base=${base%/}
saved=${1:-}
if [[ -n "$saved" && ! -r "$saved" ]]; then
  echo "cannot read the saved file: $saved" >&2
  exit 2
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

status=0
fail() { echo "FAIL: $*" >&2; status=1; }

# fetch <url> <file>: print the response's status code, or 000 when it did not arrive whole: a
# body cut short still has a 200.
fetch() {
  local code
  code=$(curl -sS --max-time 120 -o "$2" -w '%{http_code}' "$1") || code=000
  echo "$code"
}

# The URLs in a sitemap file, one a line. `|| true`: none is an answer, not an error.
locs() { { grep -o '<loc>[^<]*</loc>' "$1" || true; } | sed 's|<loc>||; s|</loc>||'; }

count() { wc -l < "$1" | tr -d ' '; }

# per_kind <urls-file>: how many of each kind of page.
per_kind() {
  awk '{
    path = $0; sub("^https?://[^/]*", "", path)
    if (path == "/") kind = "root"
    else { split(path, part, "/"); kind = part[2] }
    if (kind !~ /^(root|calendar|film|person|studio|franchise)$/) kind = "other"
    n[kind]++
  } END {
    split("root calendar film person studio franchise other", kinds, " ")
    for (i = 1; i <= 7; i++) if (i < 7 || n["other"]) printf "  %-10s %d\n", kinds[i], n[kinds[i]]
  }' "$1"
}

# films_last: the same lines with the film pages at the end, so `show` never cuts off the URLs
# that fail the comparison in favour of the ones that don't.
films_last() { awk -v film="$FILM" '$0 ~ film { films = films $0 "\n"; next } { print } END { printf "%s", films }'; }

# show <label> <urls-file>: the list with its length, cut at SHOWN.
show() {
  local n; n=$(count "$2")
  echo "$1: $n"
  head -n "$SHOWN" "$2" | sed 's/^/  /'
  if ((n > SHOWN)); then echo "  ... and $((n - SHOWN)) more"; fi
}

code=$(fetch "$base/sitemap.xml" "$work/index")
if [[ "$code" != 200 ]] || ! grep -q '<sitemapindex' "$work/index"; then
  echo "FAIL: $base/sitemap.xml answered $code and is not a sitemapindex" >&2
  exit 1
fi
locs "$work/index" > "$work/files"
if [[ ! -s "$work/files" ]]; then
  echo "FAIL: the index names no file" >&2
  exit 1
fi

echo "index: $(count "$work/files") files"
: > "$work/all"
while IFS= read -r url; do
  rm -f "$work/file"
  code=$(fetch "$url" "$work/file")
  if [[ "$code" != 200 ]] || ! grep -q '<urlset' "$work/file"; then
    fail "$url answered $code and is not a urlset"
    continue
  fi
  locs "$work/file" > "$work/urls"
  n=$(count "$work/urls")
  printf '  %-14s %d\n' "${url##*file=}" "$n"
  if ((n > MAX_URLS)); then fail "$url holds $n URLs, over $MAX_URLS"; fi
  cat "$work/urls" >> "$work/all"
done < "$work/files"

echo "URLs by kind:"
per_kind "$work/all"

sort "$work/all" | uniq -d > "$work/twice"
show "URLs listed twice" "$work/twice"
if [[ -s "$work/twice" ]]; then fail "a URL is listed twice"; fi

if [[ -n "$saved" ]]; then
  locs "$saved" > "$work/saved"
  echo "URLs by kind in $saved:"
  per_kind "$work/saved"
  sort -u "$work/saved" > "$work/saved.sorted"
  sort -u "$work/all" > "$work/all.sorted"
  comm -23 "$work/saved.sorted" "$work/all.sorted" | films_last > "$work/gone"
  comm -13 "$work/saved.sorted" "$work/all.sorted" | films_last > "$work/new"
  show "only in the saved file" "$work/gone"
  show "only in the new files" "$work/new"
  if grep -qvE "$FILM" "$work/gone" "$work/new"; then
    fail "the sets differ by more than /film/ addresses"
  fi
fi

if ((status == 0)); then echo "OK"; fi
exit "$status"
