#!/usr/bin/env bash
# One-time upgrade for servers installed before the reusable key form existed.
# Also safe to run again. Run as root:  bash /opt/yt-ops/deploy/upgrade.sh
set -euo pipefail
APP=/opt/yt-ops
cd "$APP"
git pull -q
source /root/yt-ops.conf

# keep the key-form code in .env so the form survives restarts
grep -q '^SETUP_CODE=' .env || echo "SETUP_CODE=${SETUP_CODE}" >> .env

# restart services whenever .env changes (the key form writes it)
cat > /etc/systemd/system/yt-ops-apply.service <<EOF
[Unit]
Description=Apply yt-ops .env changes
[Service]
Type=oneshot
WorkingDirectory=$APP
ExecStart=/usr/bin/docker compose up -d
EOF
cat > /etc/systemd/system/yt-ops-apply.path <<EOF
[Unit]
Description=Watch yt-ops .env
[Path]
PathChanged=$APP/.env
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now yt-ops-apply.path

# pull code updates from GitHub every 15 minutes
install -m 755 deploy/autoupdate.sh /usr/local/bin/yt-ops-autoupdate
echo "*/15 * * * * root /usr/local/bin/yt-ops-autoupdate >> /var/log/yt-ops-update.log 2>&1" > /etc/cron.d/yt-ops-update

docker compose up -d --build --remove-orphans
docker compose up -d --force-recreate --no-deps caddy
echo "upgrade done"
