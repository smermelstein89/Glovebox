#!/bin/sh
# /usr/local/bin/glovebox: runs Glovebox's command-line helpers as the glovebox user.
# Try: glovebox version | check | backups | backup | restore NAME | import FILE | set-password
set -a
. /etc/glovebox/glovebox.env
set +a
cd /opt/glovebox/app || exit 1
PY=/opt/glovebox/venv/bin/python
case "$1" in
  set-password|env-merge)
    [ "$(id -u)" = 0 ] || { echo "Run with sudo."; exit 1; }
    exec "$PY" -m glovebox.cli "$@" ;;
esac
if [ "$(id -u)" = 0 ]; then
  exec runuser -u glovebox -- "$PY" -m glovebox.cli "$@"
fi
exec "$PY" -m glovebox.cli "$@"
