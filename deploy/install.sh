#!/usr/bin/env bash
# Glovebox installer. Run as root inside the container:
#   bash /root/glovebox-web-vX.Y.Z/deploy/install.sh [/root/glovebox-export.json|.zip]
# The optional file is a Glovebox export to load in after installing.
set -euo pipefail
# Some containers start with a short PATH or no locale: set both so nothing depends on the shell.
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
export LC_ALL=C.UTF-8 LANG=C.UTF-8

APP=glovebox
GB=/usr/local/bin/glovebox
SRC="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/glovebox/version.py")"
RESTORE="${1:-}"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Run this as root (in the Proxmox console you already are)."
[[ -n "$VERSION" ]] || die "Can't read the version from $SRC/glovebox/version.py"
if [[ -f /etc/systemd/system/$APP.service ]]; then
  die "Glovebox is already installed ($(cat /opt/$APP/VERSION 2>/dev/null || echo unknown)). To upgrade:  /usr/local/sbin/glovebox-update /root/glovebox-web-v$VERSION.zip"
fi
if [[ -d /opt/$APP/app ]]; then
  echo "An earlier install stopped partway; starting it again (no data is lost)."
  rm -rf /opt/$APP/app /opt/$APP/venv /etc/$APP/$APP.env
fi
if [[ -n "$RESTORE" && ! -f "$RESTORE" ]]; then die "Can't find $RESTORE"; fi

say "Installing Glovebox v$VERSION"

say "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
PKGS="$(grep -v '^\s*#' "$SRC/deploy/apt-packages.txt" | tr '\n' ' ')"
apt-get install -y -q $PKGS >/dev/null
PYV="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || die "Python 3.9 or newer is needed (found $PYV)."

say "User and folders"
id "$APP" &>/dev/null || useradd --system --home-dir /var/lib/$APP --no-create-home --shell /usr/sbin/nologin "$APP"
install -d -o root -g root -m 755 /opt/$APP
install -d -o $APP -g $APP -m 750 /var/lib/$APP /var/lib/$APP/backups /var/lib/$APP/photos
install -d -o root -g $APP -m 750 /etc/$APP

say "App code"
cp -a "$SRC" /opt/$APP/app
rm -rf /opt/$APP/app/tests/__pycache__ /opt/$APP/app/.pytest_cache
chown -R root:root /opt/$APP/app
chmod -R u=rwX,go=rX /opt/$APP/app
echo "$VERSION" > /opt/$APP/VERSION

say "Python packages (this takes a minute)"
python3 -m venv /opt/$APP/venv
/opt/$APP/venv/bin/python -m pip install -q --upgrade pip
/opt/$APP/venv/bin/python -m pip install -q -r /opt/$APP/app/requirements.txt

say "Settings"
ENV=/etc/$APP/$APP.env
ENV_PATH=$ENV
PORT=8038
NETS="$(python3 - <<'PY'
import ipaddress, subprocess
nets = []
try:
    out = subprocess.run(["ip", "-o", "-f", "inet", "addr", "show", "scope", "global"], capture_output=True, text=True).stdout
    cidrs = [line.split()[3] for line in out.splitlines()]
except OSError:  # no iproute2: guess a /24 from hostname -I
    out = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout
    cidrs = [a + "/24" for a in out.split() if ":" not in a]
for c in cidrs:
    n = str(ipaddress.ip_interface(c).network)
    if n not in nets:
        nets.append(n)
print(",".join(nets + ["127.0.0.0/8"]))
PY
)"
TZNAME="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
[[ -n "$TZNAME" ]] || TZNAME="$(cat /etc/timezone 2>/dev/null || true)"
case "$TZNAME" in
  ""|UTC|Etc/UTC|Etc/Universal|Universal|Zulu)
    TZNAME=America/New_York
    TZNOTE="  (the container is on UTC; using America/New_York. Change TIMEZONE in $ENV_PATH if you're elsewhere)" ;;
  *) TZNOTE="" ;;
esac
if [[ ! -f $ENV ]]; then
  SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  sed -e "s|^SECRET_KEY=.*|SECRET_KEY=$SECRET|" \
      -e "s|^ALLOWED_NETWORKS=.*|ALLOWED_NETWORKS=$NETS|" \
      -e "s|^TIMEZONE=.*|TIMEZONE=$TZNAME|" \
      -e "s|^PORT=.*|PORT=$PORT|" \
      "$SRC/.env.example" > $ENV
fi
chown root:$APP $ENV
chmod 640 $ENV
PORT="$(sed -n 's/^PORT=//p' $ENV)"
NETS="$(sed -n 's/^ALLOWED_NETWORKS=//p' $ENV)"
NETS4="$(echo "$NETS" | tr ',' '\n' | grep -v ':' | paste -sd, - | sed 's/,/, /g')"
sed -e "s|@PORT@|$PORT|g" -e "s|@NETS4@|$NETS4|g" "$SRC/deploy/nftables-glovebox.nft" > /etc/$APP/nftables-glovebox.nft
echo "  allowed networks: $NETS"
echo "  time zone:        $(sed -n 's/^TIMEZONE=//p' $ENV)${TZNOTE:-}"

say "Commands"
install -m 755 "$SRC/deploy/glovebox-cli.sh" /usr/local/bin/glovebox
install -m 755 "$SRC/deploy/glovebox-update" /usr/local/sbin/glovebox-update
# Make sure root's shell finds those commands too.
cat > /etc/profile.d/glovebox-path.sh <<'SH'
case ":$PATH:" in *:/usr/local/bin:*) ;; *) PATH="/usr/local/sbin:/usr/local/bin:$PATH"; export PATH ;; esac
SH

say "Data"
"$GB" migrate
if [[ -n "$RESTORE" ]]; then
  cp "$RESTORE" /var/lib/$APP/restore-upload
  chown $APP:$APP /var/lib/$APP/restore-upload
  "$GB" import /var/lib/$APP/restore-upload
  rm -f /var/lib/$APP/restore-upload
fi

say "Service"
install -m 644 "$SRC/deploy/$APP.service" /etc/systemd/system/$APP.service
systemctl daemon-reload
systemctl enable --now $APP >/dev/null 2>&1 || true
ok=""
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
if [[ -z "$ok" ]]; then
  journalctl -u $APP -n 30 --no-pager || true
  die "Glovebox didn't start. If you see 226/NAMESPACE above, turn on nesting for this container (Options → Features → Nesting) and run: systemctl restart glovebox"
fi

IP="$( { hostname -I 2>/dev/null || true; } | awk '{print $1}')"
HOST="$(hostname)"
say "Done: Glovebox v$VERSION is running"
echo "  Open:          http://$IP:$PORT   (or http://$HOST.lan:$PORT if your router has a DNS name for it)"
echo "  Health check:  $(curl -fsS "http://127.0.0.1:$PORT/healthz")"
echo "  Memory now:    $(free -m | awk '/^Mem:/ {print $3 " MB used of " $2 " MB"}'); app $(ps -o rss= -C python3 -C python | awk '{s+=$1} END {printf "%d MB", s/1024}')"
echo "  Disk now:      $(df -h / | awk 'NR==2 {print $3 " used of " $2 " (" $5 ")"}'); app $(du -sh /opt/$APP | cut -f1), data $(du -sh /var/lib/$APP | cut -f1)"
echo
echo "  Paste into Proxmox → this CT → Notes:"
echo "    Glovebox v$VERSION · http://$IP:$PORT · installed $(date +%F) · update: glovebox-update /root/glovebox-web-vX.Y.Z.zip"
echo "  On the Proxmox host, tag it with the version:  pct set <CTID> --tags glovebox,v$VERSION"
echo
echo "  Optional firewall rule (only your networks may reach port $PORT):  nft -f /etc/$APP/nftables-glovebox.nft"
echo "  Optional sign-in:  glovebox set-password"
echo "  (If a new shell says 'glovebox: command not found', log out and back in once, or use /usr/local/bin/glovebox.)"
