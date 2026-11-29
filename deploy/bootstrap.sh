#!/usr/bin/env bash
# Runs once on a fresh Ubuntu 24.04 server (called by cloud-init).
# Needs: DUCKDNS_SUBDOMAIN, DUCKDNS_TOKEN, SETUP_CODE in /root/yt-ops.conf
set -euo pipefail
source /root/yt-ops.conf
APP=/opt/yt-ops
DOMAIN="${DUCKDNS_SUBDOMAIN}.duckdns.org"

# 1. Point the free domain at this server, and keep it updated every 5 minutes
curl -fsS "https://www.duckdns.org/update?domains=${DUCKDNS_SUBDOMAIN}&token=${DUCKDNS_TOKEN}&ip=" || true
echo "*/5 * * * * root curl -fsS 'https://www.duckdns.org/update?domains=${DUCKDNS_SUBDOMAIN}&token=${DUCKDNS_TOKEN}&ip=' >/dev/null" > /etc/cron.d/duckdns

# 2. Firewall, swap (helps rendering on 4 GB), Docker
apt-get update -y && apt-get install -y git ufw
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
if [ ! -f /swapfile ]; then fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab; fi
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh

# 3. Get the kit
[ -d "$APP/.git" ] || git clone "$REPO_URL" "$APP"
cd "$APP"
mkdir -p data/files data/clips data/music/gta data/music/kids_en data/music/kids_hi
if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s|^DOMAIN=.*|DOMAIN=${DOMAIN}|" .env
  sed -i "s|^PRODUCER_TOKEN=.*|PRODUCER_TOKEN=$(openssl rand -hex 24)|" .env
  chmod 600 .env
fi

# 4. Start HTTPS + the one-time key form
SETUP_CODE="$SETUP_CODE" docker compose --profile setup up -d caddy setup

# 5. Wait for the keys, then start everything and load the workflows
until [ -f "$APP/.configured" ]; do sleep 10; done
docker compose --profile setup stop setup || true
docker compose up -d --build n8n producer caddy
sleep 40
docker compose exec -T n8n n8n import:workflow --separate --input=/import || true
docker compose restart n8n
echo "yt-ops ready at https://${DOMAIN}"
