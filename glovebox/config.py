"""Settings read from the environment (/opt/glovebox/.env in production, see deploy/.env.example)."""
from __future__ import annotations

import ipaddress
import os
import secrets
import socket
import struct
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
    "ALLOWED_NETWORKS": "auto",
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


LOCALHOST = ("127.0.0.0/8", "::1/128")


def local_networks(route_file: str = "/proc/net/route") -> list:
    """The networks this machine is directly on (its own LAN), from the kernel's routing table."""
    nets = []
    try:
        with open(route_file) as fh:
            next(fh, None)
            for line in fh:
                f = line.split()
                if len(f) < 8 or f[1] == "00000000" or f[2] != "00000000":
                    continue  # skip the default route and anything reached through a gateway
                dest = socket.inet_ntoa(struct.pack("<L", int(f[1], 16)))
                mask = socket.inet_ntoa(struct.pack("<L", int(f[7], 16)))
                n = ipaddress.ip_network(f"{dest}/{mask}", strict=False)
                if not n.is_loopback and n not in nets:
                    nets.append(n)
    except (OSError, ValueError):
        pass
    return nets


def parse_networks(text: str, route_file: str = "/proc/net/route"):
    """'auto,192.168.1.0/24' -> networks. auto = this machine's own networks plus localhost."""
    nets = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if part.lower() == "auto":
            found = local_networks(route_file) + [ipaddress.ip_network(n) for n in LOCALHOST]
        else:
            found = [ipaddress.ip_network(part, strict=False)]
        nets += [n for n in found if n not in nets]
    return nets


def secret_key(data_dir: Path) -> str:
    """A random key kept in the data folder, made on first start (so .env can leave SECRET_KEY blank)."""
    p = Path(data_dir) / ".secret_key"
    try:
        return p.read_text().strip()
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(key)
    except FileExistsError:
        return p.read_text().strip()
    except OSError:
        pass  # read-only data folder: sessions just won't survive a restart
    return key


class Config:
    def __init__(self, **overrides):
        env = {k: _get(k) for k in DEFAULTS}
        env.update({k: str(v) for k, v in overrides.items()})
        self.data_dir = Path(env["DATA_DIR"])
        key = env["SECRET_KEY"]
        self.secret_key = key if key and key != "change-me" else secret_key(self.data_dir)
        self.host = env["HOST"]
        self.port = int(env["PORT"])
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
