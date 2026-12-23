#!/bin/bash
# appkit 1.1.0 — the shared installer for homelab web apps (smermelstein89/Homelab-tools/kit).
# Do not edit inside an app repo: change it in Homelab-tools and re-vendor (kit/vendor.sh).
#
# Runs inside the CT, as root, from an unpacked release or git tree:
#   cd /root && tar xzf <app>-vX.Y.Z.tar.gz && <app>-vX.Y.Z/deploy/install.sh     (or appsync does it)
# Fresh CT: installs APP_DEPS with apt, creates the service user and folders, then the updater
# finishes the install. Already installed: hands off to the updater and never reinstalls over data.
set -euo pipefail
R="${APPKIT_ROOT:-}"; APT="${APPKIT_APT:-apt-get}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
die() { echo "ERROR: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root (inside the CT)"
[ -f "$SRC/VERSION" ] && [ -f "$SRC/deploy/app.env" ] || die "run this from an unpacked app release (needs VERSION and deploy/app.env)"
kv() { sed -n "s/^$1=//p" "$SRC/deploy/app.env" | tail -n1 | tr -d '\r' | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"; }
APP="$(kv APP_NAME)"; [[ $APP =~ ^[a-z0-9-]+$ ]] || die "deploy/app.env has no valid APP_NAME"
UPD="$SRC/deploy/$APP-update"; [ -f "$UPD" ] || die "deploy/$APP-update is missing (vendor the kit: Homelab-tools/kit/vendor.sh)"
BASE="$R/opt/$APP"; PROBE="$(kv APP_LEGACY_PROBE)"

mkdir -p "$R/usr/local/sbin"
if [ -f "$BASE/app/VERSION" ] || { [ -n "$PROBE" ] && [ -e "$BASE/$PROBE" ]; }; then
  echo "$APP is already installed — handing off to the updater (your data is kept)."
  install -m 0755 "$UPD" "$R/usr/local/sbin/$APP-update"
  exec "$R/usr/local/sbin/$APP-update" --from-dir "$SRC"
fi

DEPS="$(kv APP_DEPS)"; DEPS="${DEPS:-curl ca-certificates tar}"
if [ "$APT" != true ]; then
  export DEBIAN_FRONTEND=noninteractive
  # shellcheck disable=SC2086  # DEPS is a list of package names
  $APT update -qq && $APT install -y -qq $DEPS >/dev/null
fi
DATA="$(kv APP_DATA_DIR)"; DATA="${DATA:-/var/lib/$APP}"
[ -n "$R" ] || id "$APP" >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$APP"
mkdir -p "$BASE" "$R$DATA" "$R/var/backups/$APP" "$R/etc/systemd/system"
install -m 0755 "$UPD" "$R/usr/local/sbin/$APP-update"
exec "$R/usr/local/sbin/$APP-update" --install "$SRC"
