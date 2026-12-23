#!/bin/sh
# Glovebox's own commands, as the glovebox user with its settings. Install once with:
#   install -m 755 /opt/glovebox/app/deploy/glovebox-cli.sh /usr/local/bin/glovebox
# Then: glovebox version | check | backups | backup | restore NAME | import FILE | set-password
# (Installing and updating are glovebox-update's job.)
ENV=/opt/glovebox/.env
cd /opt/glovebox/app || exit 1
case "$1" in
  set-password)
    [ "$(id -u)" = 0 ] || { echo "Run with sudo."; exit 1; }
    exec python3 -m glovebox.cli "$@" "$ENV" ;;
esac
if [ "$(id -u)" = 0 ]; then
  exec runuser -u glovebox -- sh -c 'set -a; . "$0"; set +a; exec python3 -m glovebox.cli "$@"' "$ENV" "$@"
fi
set -a; . "$ENV"; set +a
exec python3 -m glovebox.cli "$@"
