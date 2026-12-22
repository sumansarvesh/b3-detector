#!/usr/bin/env bash
# Push the built site (_site) to the branch "scanner-site" as one fresh commit, then start the Pages deploy workflow.
# Runs inside the live workflow; needs GH_TOKEN, GITHUB_REPOSITORY and DEFAULT_BRANCH in the environment.
set -euo pipefail
SITE="${1:-_site}"
SUM=$(cat "$SITE"/bbscanner/data.json "$SITE"/bbscanner/data5.json | sha256sum | cut -c1-16)
if [ -f /tmp/tps_last_publish ] && [ "$(cat /tmp/tps_last_publish)" = "$SUM" ]; then
  echo "data unchanged, not publishing"; exit 0
fi
D=$(mktemp -d /tmp/tps_site.XXXXXX)
cp -r "$SITE"/. "$D"/
printf '<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="refresh" content="0; url=bbscanner/"><a href="bbscanner/">TPS breakout scanner</a>\n' > "$D/index.html"
AUTH=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
(
  cd "$D"
  git init -q -b scanner-site
  git add -A
  git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
      commit -q -m "scanner data $(date -u +%Y-%m-%dT%H:%MZ)"
  git -c http.https://github.com/.extraheader="AUTHORIZATION: basic $AUTH" \
      push -q -f "${PUSH_URL:-https://github.com/${GITHUB_REPOSITORY}.git}" scanner-site
)
rm -rf "$D"
gh workflow run bb_scanner_pages.yml --ref "$DEFAULT_BRANCH"
echo "$SUM" > /tmp/tps_last_publish
