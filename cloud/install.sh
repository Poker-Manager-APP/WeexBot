#!/usr/bin/env bash
# Puts the trading bot on a cloud server (Ubuntu 24.04 or newer, or Debian 13). Run it on the server:
#
#   curl -fsSL https://raw.githubusercontent.com/Poker-Manager-APP/WeexBot/main/cloud/install.sh | sudo bash
#
# What it does: checks that WEEX answers this server (and stops, having changed nothing, if not); makes a user of its own for the
# bot; puts the latest release in /opt/weexbot and its settings in /var/lib/weexbot; starts it with the server and again whenever
# it stops; asks you for an app password; and, if you want, connects your Cloudflare tunnel. The bot only listens on the server itself:
# nothing is opened to the internet. Running it again updates the program and keeps your settings.
set -euo pipefail

REPO="${WEEXBOT_REPO:-Poker-Manager-APP/WeexBot}"
API="${WEEXBOT_UPDATE_API:-https://api.github.com}"
ZONE="${WEEXBOT_TZ:-America/New_York}"
WEEX="${WEEXBOT_PROBE:-https://api-contract.weex.com/capi/v3/market/time}"
ASK="${WEEXBOT_ASK:-1}"                       # 0: ask nothing (used by the release's own test)
ROOT=/opt/weexbot
DATA=/var/lib/weexbot

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mStopped: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "start it with sudo (see the first lines of this file)."
command -v apt-get >/dev/null && command -v systemctl >/dev/null || die "this needs an Ubuntu or Debian server."
command -v curl >/dev/null || { apt-get update -qq; apt-get install -y -qq curl ca-certificates; }

say "1 of 6: does WEEX answer this server?"
code=$(curl -4 -s -o /dev/null -m 20 -w '%{http_code}' "$WEEX" || true)
[ "$code" = 200 ] || die "WEEX does not answer this server (code ${code:-none}). Nothing was installed. Delete this server so you are not charged for it."
echo "Yes."

say "2 of 6: installing the parts (a minute or two)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv ca-certificates tar >/dev/null
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || die "this system's Python is too old. Use Ubuntu 24.04 or newer."
if [ "$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)" -lt 1500 ] && [ -z "$(swapon --show --noheadings)" ] && [ ! -e /swapfile ]; then
  if fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then   # room to spare on a small server
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  else
    rm -f /swapfile
  fi
fi

say "3 of 6: downloading the bot"
id weexbot >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin weexbot
install -d -o weexbot -g weexbot -m 755 "$ROOT" "$ROOT/app"
install -d -o weexbot -g weexbot -m 700 "$DATA"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl -fsSL "$API/repos/$REPO/releases/latest" -o "$tmp/release.json"
python3 - "$tmp" <<'PY' || die "the latest release has no server version."
import json, sys
d = sys.argv[1]
r = json.load(open(d + "/release.json"))
a = {x["name"]: x["browser_download_url"] for x in r["assets"]}
open(d + "/urls", "w").write("\n".join([r["tag_name"].lstrip("v"), a["WeexBot-linux.tar.gz"], a["WeexBot-linux.tar.gz.sha256"]]) + "\n")
PY
{ read -r VER; read -r URL; read -r SUM; } < "$tmp/urls"
[[ "$VER" =~ ^[0-9]+(\.[0-9]+)*$ ]] || die "the latest release has no version number."
curl -fsSL "$URL" -o "$tmp/WeexBot-linux.tar.gz"
curl -fsSL "$SUM" -o "$tmp/sum"
[ "$(awk '{print $1}' "$tmp/sum")" = "$(sha256sum "$tmp/WeexBot-linux.tar.gz" | awk '{print $1}')" ] || die "the download does not match its checksum."
tar -xzf "$tmp/WeexBot-linux.tar.gz" -C "$tmp" --no-same-owner
rm -rf "$ROOT/app/$VER"
mv "$tmp/WeexBot" "$ROOT/app/$VER"
[ -x "$ROOT/venv/bin/python" ] || python3 -m venv "$ROOT/venv"
"$ROOT/venv/bin/python" -m pip install --quiet --no-cache-dir --disable-pip-version-check -r "$ROOT/app/$VER/requirements.txt"
ln -sfn "$ROOT/app/$VER" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
chown -R weexbot:weexbot "$ROOT"
echo "Version $VER."

say "4 of 6: starting it, now and with every start of the server"
cat > /etc/systemd/system/weexbot.service <<UNIT
[Unit]
Description=Trading bot
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
User=weexbot
Group=weexbot
Environment=WEEXBOT_ROOT=$ROOT TZ=$ZONE PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1${WEEXBOT_UPDATE_API:+ WEEXBOT_UPDATE_API=$WEEXBOT_UPDATE_API}
ExecStart=$ROOT/venv/bin/python $ROOT/current/run.py --quiet --no-tray --home $DATA
WorkingDirectory=$DATA
Restart=always
RestartSec=3
TimeoutStopSec=20
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$ROOT $DATA
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload

if [ "$ASK" = 1 ] && [ ! -e "$DATA/password-set" ]; then
  say "5 of 6: your app password"
  echo "This is a new password for the app on this server. It can be the one you use now."
  systemctl stop weexbot 2>/dev/null || true
  runuser -u weexbot -- env HOME="$DATA" "$ROOT/venv/bin/python" "$ROOT/current/run.py" --home "$DATA" --set-password </dev/tty >/dev/tty 2>&1 || die "no password was set. Run this again."
  runuser -u weexbot -- touch "$DATA/password-set"
fi
systemctl enable --quiet weexbot
systemctl restart weexbot
ok=""
for _ in $(seq 1 40); do
  if curl -fs -m 3 http://127.0.0.1:8787/ 2>/dev/null | grep -q app.js; then ok=1; break; fi
  sleep 1
done
[ -n "$ok" ] || { journalctl -u weexbot -n 30 --no-pager || true; die "the bot did not start. The lines above say why."; }
echo "The bot is running."

if [ "$ASK" = 1 ] && ! systemctl is-active --quiet cloudflared; then
  say "6 of 6: your Cloudflare tunnel"
  echo "In Cloudflare: Zero Trust > Networks > Tunnels > Create a tunnel > Cloudflared. Copy the install command it shows and"
  echo "paste it here (nothing shows while you paste), or press Enter to do this later."
  IFS= read -rs line </dev/tty || line=""
  token=$(printf '%s' "$line" | grep -oE 'eyJ[A-Za-z0-9_=+/-]{40,}' | head -n 1 || true)
  if [ -n "$token" ]; then
    install -d -m 755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -qq
    apt-get install -y -qq cloudflared >/dev/null
    cloudflared service install "$token" >/dev/null 2>&1 && echo "The tunnel is connected." || echo "The tunnel could not be set up. Run this again to retry."
  elif [ -n "$line" ]; then
    echo "There is no tunnel token in what you pasted. Run this again to retry."
  fi
fi

ip=$(curl -4 -fs -m 10 https://checkip.amazonaws.com 2>/dev/null || curl -4 -fs -m 10 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')
say "Done."
echo "This server's address for the allow-list of your WEEX API key:  $ip"
echo "The app opens through your tunnel. It is not reachable any other way."
