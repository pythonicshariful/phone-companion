#!/usr/bin/env bash
# Phone Companion server deploy — Ubuntu VPS (root), behind nginx + Let's Encrypt.
# Usage: bash deploy-vps.sh phone.pythonicshariful.tech
set -euo pipefail
DOMAIN="${1:?Usage: bash deploy-vps.sh <domain>}"
REPO="https://github.com/pythonicshariful/phone-companion.git"
APP_DIR="/opt/phone-companion"
ENV_FILE="/etc/phone-companion.env"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y python3 git nginx certbot python3-certbot-nginx curl

if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only
else
  git clone "$REPO" "$APP_DIR"
fi
mkdir -p "$APP_DIR/server/data"

if [ ! -f "$ENV_FILE" ]; then
  PW="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
  umask 077
  printf 'HOST=127.0.0.1\nPORT=8766\nADMIN_PASSWORD=%s\nDATA_DIR=%s/server/data\n' "$PW" "$APP_DIR" > "$ENV_FILE"
  echo "ADMIN_PASSWORD_GENERATED=$PW"
  echo "Save this password now — it is also in $ENV_FILE (root only)."
else
  echo "Existing $ENV_FILE kept (admin password unchanged)."
fi
chmod 600 "$ENV_FILE"

cat > /etc/systemd/system/phone-companion.service <<EOF
[Unit]
Description=Phone Companion Server
After=network.target

[Service]
WorkingDirectory=$APP_DIR/server
EnvironmentFile=$ENV_FILE
ExecStart=/usr/bin/python3 $APP_DIR/server/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/nginx/sites-available/phone-companion <<EOF
server {
    listen 80;
    server_name $DOMAIN;
    client_max_body_size 25m;
    location / {
        proxy_pass http://127.0.0.1:8766;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF
ln -sf /etc/nginx/sites-available/phone-companion /etc/nginx/sites-enabled/phone-companion

systemctl daemon-reload
systemctl enable --now phone-companion
nginx -t && systemctl reload nginx

# Wait for the app, then get HTTPS. DNS for $DOMAIN must already point to this VPS.
for i in $(seq 1 15); do
  curl -fsS -o /dev/null http://127.0.0.1:8766/ && break || sleep 2
done
certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect || \
  echo "CERTBOT_FAILED: check DNS for $DOMAIN points to this VPS, then re-run: certbot --nginx -d $DOMAIN"

systemctl --no-pager --full status phone-companion | head -20
echo "DEPLOY_DONE https://$DOMAIN/"
curl -fsS -o /dev/null -w 'HTTPS_STATUS=%{http_code}\n' "https://$DOMAIN/" || true
