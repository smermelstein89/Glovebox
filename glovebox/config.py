"""Settings read from the environment (/etc/glovebox/glovebox.env in production)."""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path

from dotenv import load_dotenv

# Local development: a .env next to wsgi.py is picked up automatically.
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)

# Every setting, with its default. glovebox-update adds new keys from here to an
# existing .env, so keep .env.example in step with this table.
DEFAULTS = {
    "SECRET_KEY": "",
    "HOST": "0.0.0.0",
    "PORT": "8038",
    "DATA_DIR": "/var/lib/glovebox",
    "TIMEZONE": "America/New_York",
    "ALLOWED_NETWORKS": "127.0.0.0/8,::1/128",
    "TRUSTED_PROXY": "",
    "SECURE_COOKIES": "false",
    "LOGIN_PASSWORD_HASH": "",
    "BACKUP_KEEP": "30",
    "MAX_UPLOAD_MB": "40",
}


def _get(name: str) -> str:
    return os.environ.get(name, DEFAULTS[name]).strip()


def _bool(text: str) -> bool:
    return text.lower() in ("1", "true", "yes", "on")


def parse_networks(text: str):
    nets = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


class Config:
    def __init__(self, **overrides):
        env = {k: _get(k) for k in DEFAULTS}
        env.update({k: str(v) for k, v in overrides.items()})
        self.secret_key = env["SECRET_KEY"] or "dev-only-not-secret"
        self.host = env["HOST"]
        self.port = int(env["PORT"])
        self.data_dir = Path(env["DATA_DIR"])
        self.timezone = env["TIMEZONE"]
        self.allowed_networks = parse_networks(env["ALLOWED_NETWORKS"])
        self.trusted_proxy = env["TRUSTED_PROXY"]
        self.secure_cookies = _bool(env["SECURE_COOKIES"])
        self.login_password_hash = env["LOGIN_PASSWORD_HASH"]
        self.backup_keep = max(1, int(env["BACKUP_KEEP"]))
        self.max_upload_mb = int(env["MAX_UPLOAD_MB"])

    @property
    def db_path(self) -> Path:
        return self.data_dir / "glovebox.db"

    @property
    def photo_dir(self) -> Path:
        return self.data_dir / "photos"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"
