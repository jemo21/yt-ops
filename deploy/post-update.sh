#!/usr/bin/env bash
# Runs after each auto-update (called by the installed autoupdate script).
cd /opt/yt-ops
install -m 755 deploy/autoupdate.sh /usr/local/bin/yt-ops-autoupdate
docker compose restart keys
