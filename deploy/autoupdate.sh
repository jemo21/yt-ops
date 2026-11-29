#!/usr/bin/env bash
# Pull new code from GitHub; rebuild only when something changed.
# n8n workflows are NOT re-imported automatically (that would drop your credential choices).
set -euo pipefail
cd /opt/yt-ops
before=$(git rev-parse HEAD)
git pull -q
after=$(git rev-parse HEAD)
if [ "$before" != "$after" ]; then
  echo "$(date -Is) updating $before -> $after"
  docker compose up -d --build
  docker compose up -d --force-recreate --no-deps caddy
  [ -x deploy/post-update.sh ] && bash deploy/post-update.sh || true
fi
