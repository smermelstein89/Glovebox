"""Gunicorn settings. Host and port come from /etc/glovebox/glovebox.env."""
import os

bind = f"{os.environ.get('HOST', '0.0.0.0')}:{os.environ.get('PORT', '8038')}"
# One process with a few threads: plenty for a household, and SQLite likes a single writer.
workers = 1
threads = 4
worker_class = "gthread"
timeout = 60
graceful_timeout = 20
accesslog = "-"   # to the journal: journalctl -u glovebox
errorlog = "-"
loglevel = "info"
# Only a reverse proxy you name may set X-Forwarded-Proto.
forwarded_allow_ips = os.environ.get("TRUSTED_PROXY") or "127.0.0.1"
