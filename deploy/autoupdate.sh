#!/usr/bin/env bash
# Pull new code from GitHub; rebuild only when something changed.
# n8n workflows are NOT re-imported automatically (that would drop your credential choices).
set -euo pipefail
cd /opt/yt-ops
# A rebuild restarts the producer and loses any video it is making, so wait until it is idle.
if docker compose exec -T producer python -c "import json,sys,urllib.request; sys.exit(0 if json.load(urllib.request.urlopen('http://localhost:8000/health', timeout=5)).get('busy') else 1)" 2>/dev/null; then
  echo "$(date -Is) producer busy, update postponed"
  exit 0
fi
before=$(git rev-parse HEAD)
git pull -q
after=$(git rev-parse HEAD)
if [ "$before" != "$after" ]; then
  echo "$(date -Is) updating $before -> $after"
  docker compose up -d --build
  docker compose up -d --force-recreate --no-deps caddy
  [ -x deploy/post-update.sh ] && bash deploy/post-update.sh || true
fi
