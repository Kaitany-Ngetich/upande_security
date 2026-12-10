#!/usr/bin/env bash
# Upande Security - CCTV site agent on a cloud VPS (InterServer, Ubuntu 24.04).
#
# The agent normally sits on a box inside the farm. Here it runs on the VPS and
# reaches the farm's recorder through a WireGuard tunnel that the farm dials
# out to (from its router or a small VPN device), so nothing at the farm is
# opened to the internet:
#
#   HVR 192.168.0.100 -- farm LAN -- [farm VPN end] ==WireGuard==> VPS wg0
#                                                         |- CCTV agent (talks to the HVR)
#                                                         '- MediaMTX -- nginx HTTPS --> phones / web
#
# Run as root on the VPS, from this folder (cctv_agent/deploy/vps):
#     sudo bash setup.sh
# Safe to run again: keys, certificates and secrets already made are kept.
#
# It does NOT start the agent until the ERP side exists (CCTV Site Agent,
# agent API user, CCTV Server + cameras) and its three secrets are in
# ./secrets - see the steps printed at the end.

set -euo pipefail

# ---- Settings (change before running if needed) ---------------------------
PUBLIC_IP="${PUBLIC_IP:-162.35.42.55}"
DOMAIN="${DOMAIN:-cctv.162-35-42-55.sslip.io}"   # sslip.io resolves to PUBLIC_IP, no DNS setup
ERP_URL="${ERP_URL:-https://kaitet-group.upande.com}"
AGENT_ID="${AGENT_ID:-kaitet-cloud-agent}"        # = CCTV Site Agent.agent_id in the ERP
WG_PORT="${WG_PORT:-51820}"
WG_VPS_IP="10.66.0.1"
WG_SITE_IP="10.66.0.2"
SITE_LAN="${SITE_LAN:-192.168.0.0/24}"            # the farm network the HVR is on
APP_USER="${APP_USER:-upande}"
WEBRTC_PORT=8189
# ----------------------------------------------------------------------------

HERE="$(cd "$(dirname "$0")" && pwd)"
say() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Run with sudo: sudo bash setup.sh"
[ -f "$HERE/../../Dockerfile" ] || die "Run from cctv_agent/deploy/vps (the agent code must be two folders up)."

say "1/7 Packages: WireGuard, Docker, certbot"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq wireguard docker.io docker-compose-v2 certbot python3-certbot-nginx >/dev/null
systemctl enable --now docker >/dev/null
usermod -aG docker "$APP_USER" || true

say "2/7 WireGuard tunnel for the farm (wg0, UDP $WG_PORT)"
umask 077
mkdir -p /etc/wireguard
cd /etc/wireguard
[ -f vps.key ]  || wg genkey | tee vps.key  | wg pubkey > vps.pub
[ -f site.key ] || wg genkey | tee site.key | wg pubkey > site.pub
cat > wg0.conf <<EOF
# CCTV: the farm's VPN end dials in here; the farm LAN ($SITE_LAN) is reached through it.
[Interface]
Address = $WG_VPS_IP/24
ListenPort = $WG_PORT
PrivateKey = $(cat vps.key)

[Peer]
# Farm (router or VPN device)
PublicKey = $(cat site.pub)
AllowedIPs = $WG_SITE_IP/32, $SITE_LAN
EOF
systemctl enable wg-quick@wg0 >/dev/null
systemctl restart wg-quick@wg0
cat > /root/cctv-site-wireguard.conf <<EOF
# Put this on the FARM side (router WireGuard client, or a GL.iNet device).
# The farm end must let VPN traffic reach its LAN ("Allow remote access LAN" /
# masquerade from $WG_VPS_IP to $SITE_LAN).
[Interface]
PrivateKey = $(cat site.key)
Address = $WG_SITE_IP/32

[Peer]
PublicKey = $(cat vps.pub)
Endpoint = $PUBLIC_IP:$WG_PORT
AllowedIPs = $WG_VPS_IP/32
PersistentKeepalive = 25
EOF
chmod 600 /root/cctv-site-wireguard.conf
umask 022

say "3/7 Firewall: WireGuard and WebRTC media (HTTPS is already open)"
ufw allow "$WG_PORT"/udp comment 'CCTV WireGuard' >/dev/null
ufw allow "$WEBRTC_PORT"/udp comment 'CCTV WebRTC media' >/dev/null
ufw allow "$WEBRTC_PORT"/tcp comment 'CCTV WebRTC media (TCP fallback)' >/dev/null

say "4/7 HTTPS gateway: https://$DOMAIN"
NGX=/etc/nginx/conf.d/cctv-gateway.conf
if [ ! -f "$NGX" ]; then
	cat > "$NGX" <<EOF
# CCTV media gateway (MediaMTX). WHEP (WebRTC) -> 8889, everything else (HLS) -> 8888.
# Every request carries a short-lived token from the ERP; MediaMTX asks the agent to check it.
server {
	listen 80;
	server_name $DOMAIN;

	location ~ /whep(/|\$) {
		proxy_pass http://127.0.0.1:8889;
		proxy_http_version 1.1;
		proxy_set_header Host \$host;
		proxy_read_timeout 60s;
	}
	location / {
		proxy_pass http://127.0.0.1:8888;
		proxy_http_version 1.1;
		proxy_set_header Host \$host;
		proxy_buffering off;
		proxy_read_timeout 60s;
	}
}
EOF
	nginx -t
	systemctl reload nginx
fi
if [ ! -d "/etc/letsencrypt/live/$DOMAIN" ]; then
	certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect
fi

say "5/7 Agent configuration"
cd "$HERE"
sed "s/__PUBLIC_IP__/$PUBLIC_IP/" mediamtx.vps.yml > mediamtx.yml
if [ ! -f agent.yml ]; then
	cat > agent.yml <<EOF
# CCTV site agent on the VPS. Recorders, cameras and credentials are NOT here -
# they are managed in the ERP (CCTV Server / CCTV Camera) and pulled by the agent.
agent:
  id: $AGENT_ID
  erp_url: $ERP_URL
  api_key_file: /run/secrets/erp_api_key        # API user with ONLY the CCTV Agent role
  api_secret_file: /run/secrets/erp_api_secret
  hmac_secret_file: /run/secrets/agent_hmac     # = CCTV Site Agent > Signing Secret
  site_timezone: Africa/Nairobi
  batch_size: 100
  batch_interval_ms: 1000
  heartbeat_seconds: 30
  config_poll_seconds: 60
  health_seconds: 60
  upload_snapshots: true

buffer:
  path: /data/buffer.db
  max_size_mb: 2048
  site_config_cache: /data/site_config.json

gateway:
  api: http://127.0.0.1:9997
  auth_listen: 127.0.0.1:8765
  rtsp_port: 8554
  transcode_h265: false        # set the HVR sub-streams to H.264 instead (this VPS has little CPU)

log_level: INFO
EOF
fi
mkdir -p secrets
chown -R 10001:10001 secrets      # the agent container runs as uid 10001
chmod 700 secrets
find secrets -type f -exec chmod 600 {} +
chown "$APP_USER": agent.yml mediamtx.yml

say "6/7 Building the agent and gateway images (a few minutes the first time)"
docker compose -f docker-compose.vps.yml build -q

say "7/7 Start"
missing=""
for f in erp_api_key erp_api_secret agent_hmac; do [ -s "secrets/$f" ] || missing="$missing $f"; done
if [ -z "$missing" ]; then
	docker compose -f docker-compose.vps.yml up -d
	docker compose -f docker-compose.vps.yml ps
else
	echo "Not started yet - missing secrets:$missing"
fi

cat <<EOF

------------------------------------------------------------------------------
Done on the VPS.

Tunnel:   wg0 $WG_VPS_IP  <-  farm $WG_SITE_IP (+ $SITE_LAN)   UDP $WG_PORT
Gateway:  https://$DOMAIN        (CCTV Site Agent > Media Gateway URL)
Agent id: $AGENT_ID

Next:
 1. Farm side: load /root/cctv-site-wireguard.conf into the farm router's
    WireGuard client (or the GL.iNet device). Check from here:
        sudo wg show            # "latest handshake" appears
        ping -c3 192.168.0.100  # the HVR answers through the tunnel
 2. ERP: CCTV Site Agent "$AGENT_ID" (Media Gateway URL above, Signing Secret),
    an API user with only the CCTV Agent role, CCTV Server (Hikvision, DVR,
    host 192.168.0.100, view-only recorder account) and its cameras.
 3. Put the three secrets here (one value per file, no newline issues):
        $HERE/secrets/erp_api_key
        $HERE/secrets/erp_api_secret
        $HERE/secrets/agent_hmac
    then run:  sudo bash setup.sh      (it starts the agent once they exist)
 4. Logs:  docker compose -f docker-compose.vps.yml logs -f
------------------------------------------------------------------------------
EOF
