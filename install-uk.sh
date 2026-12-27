#!/usr/bin/env bash
# Adds a second relay for Great Britain next to an existing Lighthouse install. Safe to run again: it keeps your config.
#
#   sudo fresnel update                      # brings in the Great Britain sources
#   sudo bash /opt/lighthouse/app/install-uk.sh lighthouse-uk.example.org
#
# It shares the code and Python environment of the existing install and adds: a config and data folder
# (default /opt/lighthouse-uk), a systemd service (fresnel-uk) on its own port, and a web server entry
# (Caddy or nginx, whichever is running) for the hostname you give. Point that hostname's DNS at this server first.
set -euo pipefail

BASE=/opt/lighthouse
UK=/opt/lighthouse-uk
PORT=8788
SERVICE=fresnel-uk
HOST=""

usage() { echo "Usage: sudo bash install-uk.sh [--dir DIR] [--port PORT] [--base DIR] HOSTNAME" >&2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) UK=$2; shift 2 ;;
    --port) PORT=$2; shift 2 ;;
    --base) BASE=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "Unknown option: $1" >&2; usage; exit 2 ;;
    *) HOST=$1; shift ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
warn() { printf 'note: %s\n' "$*" >&2; }
die() { echo "install-uk: $*" >&2; exit 1; }

[ -n "$HOST" ] || { usage; exit 2; }
[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash install-uk.sh $HOST"
APP="$BASE/app"; FRESNEL="$APP/fresnel"; PY="$FRESNEL/.venv/bin/python"; CONFIG="$UK/config.yaml"; DATA="$UK/data"
[ -x "$PY" ] || die "no Lighthouse install found at $BASE (looked for $PY)"
[ -f "$FRESNEL/config.uk.example.yaml" ] || die "this install has no Great Britain config yet: run 'sudo fresnel update' first"
OWNER=$(stat -c %U "$APP")
mkdir -p "$UK"
if ! systemctl is-active --quiet "$SERVICE" 2>/dev/null && ss -ltn "sport = :$PORT" | grep -q LISTEN; then
  die "port $PORT is already in use; choose another with --port"
fi

say "Config"
mkdir -p "$DATA"
chown "$OWNER": "$DATA"
if [ -f "$CONFIG" ]; then
  echo "keeping your existing $CONFIG"
else
  EXAMPLE="$FRESNEL/config.uk.example.yaml" US="$FRESNEL/config.yaml" OUT="$CONFIG" HOST="$HOST" PORT="$PORT" DATA="$DATA" BOARD="$APP/board" \
  "$PY" - <<'PYEOF'
import os, yaml
c = yaml.safe_load(open(os.environ["EXAMPLE"]))
c["server"] = {"host": "127.0.0.1", "port": int(os.environ["PORT"]), "data_dir": os.environ["DATA"],
               "board_dir": os.environ["BOARD"], "public_url": "https://" + os.environ["HOST"]}
try:
    us = yaml.safe_load(open(os.environ["US"])) or {}
except OSError:
    us = {}
ua = (us.get("http") or {}).get("user_agent")
if ua:
    c.setdefault("http", {})["user_agent"] = ua  # the same contact address as the main relay
header = (us.get("visitors") or {}).get("client_ip_header")
if header:
    c.setdefault("visitors", {})["client_ip_header"] = header  # for example CF-Connecting-IP behind Cloudflare
beacon = (us.get("server") or {}).get("script_src")
if beacon:
    c["server"]["script_src"] = beacon
with open(os.environ["OUT"], "w") as f:
    f.write("# Fresnel for Great Britain. Written by install-uk.sh from config.uk.example.yaml; edit freely.\n")
    f.write("# After an edit: sudo systemctl restart fresnel-uk\n")
    yaml.safe_dump(c, f, sort_keys=False)
PYEOF
  echo "wrote $CONFIG"
fi
chown root:"$OWNER" "$CONFIG"; chmod 640 "$CONFIG"
"$FRESNEL/.venv/bin/fresnel" --config "$CONFIG" check >/dev/null || die "the config did not validate; fix $CONFIG and run this again"

say "Service"
cat > "/etc/systemd/system/$SERVICE.service" <<UNIT
[Unit]
Description=Fresnel relay (Lighthouse, Great Britain)
After=network-online.target
Wants=network-online.target

[Service]
User=$OWNER
Group=$OWNER
ExecStart=$FRESNEL/.venv/bin/fresnel --config $CONFIG run
Restart=always
RestartSec=5
Environment=PYTHONDONTWRITEBYTECODE=1
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA
RuntimeDirectory=lighthouse
RuntimeDirectoryPreserve=yes

[Install]
WantedBy=multi-user.target
UNIT
# Both relays ask adsb.fi from this machine, which allows one request a second. A folder they share lets them take turns.
mkdir -p /etc/systemd/system/fresnel.service.d
printf '[Service]\nRuntimeDirectory=lighthouse\nRuntimeDirectoryPreserve=yes\n' > /etc/systemd/system/fresnel.service.d/lighthouse-gate.conf
systemctl daemon-reload
systemctl restart fresnel
systemctl enable "$SERVICE" >/dev/null 2>&1
systemctl restart "$SERVICE"
printf 'waiting for the relay'
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$PORT/v1/health" >/dev/null 2>&1 && break
  printf '.'; sleep 1
done
echo
curl -fsS "http://127.0.0.1:$PORT/v1/health" >/dev/null 2>&1 || die "the relay did not come up. See: journalctl -u $SERVICE -n 30 --no-pager"
echo "the relay is running on 127.0.0.1:$PORT"

# fresnel update restarts only the main service; this restarts both.
cat > /usr/local/bin/lighthouse-update <<'UPD'
#!/bin/sh
fresnel update "$@" && systemctl restart fresnel-uk
UPD
chmod 755 /usr/local/bin/lighthouse-update

say "Web server for $HOST"
getent hosts "$HOST" >/dev/null || warn "$HOST does not resolve yet. Add its DNS record (same address as the main relay) before the certificate can be issued."
if systemctl is-active --quiet caddy 2>/dev/null; then
  CADDYFILE=/etc/caddy/Caddyfile
  if grep -qE "^$HOST[[:space:],{]" "$CADDYFILE"; then
    echo "$CADDYFILE already has $HOST"
  else
    printf '\n%s {\n\treverse_proxy 127.0.0.1:%s\n}\n' "$HOST" "$PORT" >> "$CADDYFILE"
    caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null 2>&1 || die "Caddy rejected $CADDYFILE; remove the $HOST block at its end and add it by hand"
    systemctl reload caddy
    echo "added $HOST to $CADDYFILE; Caddy gets its own certificate"
  fi
elif systemctl is-active --quiet nginx 2>/dev/null; then
  VHOST="/etc/nginx/conf.d/$SERVICE.conf"
  if [ -f "$VHOST" ]; then
    echo "$VHOST already exists"
  else
    cat > "$VHOST" <<'NGINX'
server {
    listen 80;
    listen [::]:80;
    server_name @HOST@;
    client_max_body_size 256k;
    location / {
        proxy_pass http://127.0.0.1:@PORT@;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
NGINX
    sed -i "s/@HOST@/$HOST/; s/@PORT@/$PORT/" "$VHOST"
    nginx -t >/dev/null 2>&1 || { rm -f "$VHOST"; die "nginx rejected the new entry (removed it); run: fresnel proxy-snippet"; }
    systemctl reload nginx
    if command -v certbot >/dev/null; then
      certbot --nginx -d "$HOST" --non-interactive --agree-tos --redirect \
        || warn "certbot did not finish (DNS not ready?). When $HOST resolves, run: certbot --nginx -d $HOST --redirect"
    else
      warn "certbot is not installed, so $HOST is served over plain HTTP only. Install it: apt install certbot python3-certbot-nginx"
    fi
  fi
else
  warn "neither Caddy nor nginx is running. Put a reverse proxy in front of 127.0.0.1:$PORT; 'fresnel proxy-snippet' prints an nginx block."
fi

say "Done"
cat <<NEXT
Board:        https://$HOST/
Config:       $CONFIG   (edit, then: sudo systemctl restart $SERVICE)
Logs:         journalctl -u $SERVICE -n 30 --no-pager
Update both:  sudo lighthouse-update
Owner token:  sudo fresnel --config $CONFIG token add me --slots admin
NEXT
