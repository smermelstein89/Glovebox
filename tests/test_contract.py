"""The Homelab-tools app contract: deploy/app.env, VERSION, .env.example, service file, TEST.md, LOG.md."""
import re
from pathlib import Path

from glovebox import changelog, config
from glovebox.version import __version__

ROOT = Path(__file__).resolve().parent.parent


def kv(path):
    out = {}
    for line in (ROOT / path).read_text().splitlines():
        if re.match(r"^[A-Z_][A-Z0-9_]*=", line):
            k, v = line.split("=", 1)
            out[k] = v
    return out


def test_app_env_has_every_contract_key():
    env = kv("deploy/app.env")
    for k in ("APPSYNC_CONTRACT", "APP_NAME", "APP_DISPLAY", "APP_PORT", "APP_HEALTH", "APP_INSTALLER",
              "APP_UPDATER", "APP_VERSION_FILE", "APP_DEPS", "APP_DATA_DIR", "APP_MIGRATE", "APP_MIGRATE_CHECK",
              "APP_LEGACY_PROBE", "APP_LEGACY_VERSION", "APP_KIT"):
        assert env.get(k), k
    assert env["APPSYNC_CONTRACT"] == "1" and env["APP_NAME"] == "glovebox" and env["APP_PORT"] == "8038"
    assert env["APP_UPDATER"] == "glovebox-update" and (ROOT / "deploy/glovebox-update").exists()
    assert (ROOT / env["APP_INSTALLER"]).exists() and (ROOT / env["APP_SERVICE_FILE"]).exists()


def test_one_version_everywhere():
    v = (ROOT / "VERSION").read_text().strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", v) and v == __version__
    assert changelog.changes()[0]["version"] == v, "LOG.md needs a Changes entry for this version"


def test_env_example_has_every_setting_with_its_default():
    ex = kv("deploy/.env.example")
    assert set(ex) == set(config.DEFAULTS), set(ex) ^ set(config.DEFAULTS)
    for k, v in config.DEFAULTS.items():
        assert ex[k] == v, k


def test_service_file_uses_the_kit_layout():
    unit = (ROOT / "deploy/glovebox.service").read_text()
    assert "EnvironmentFile=/opt/glovebox/.env" in unit and "/opt/glovebox/app" in unit
    assert "ReadWritePaths=/var/lib/glovebox" in unit and "User=glovebox" in unit


def test_test_md_is_for_this_version():
    text = (ROOT / "deploy/TEST.md").read_text()
    assert f"v{__version__}" in text and len(text.splitlines()) <= 40


def test_auto_networks_come_from_the_routing_table(tmp_path):
    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
        "eth0\t00000000\t0126A8C0\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"     # default route via the router
        "eth0\t0026A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"     # 192.168.38.0/24, on-link
        "tailscale0\t00004064\t00000000\t0001\t0\t0\t0\t0000C0FF\t0\t0\t0\n")
    nets = [str(n) for n in config.parse_networks("auto,10.9.0.0/16", str(route))]
    assert "192.168.38.0/24" in nets and "127.0.0.0/8" in nets and "10.9.0.0/16" in nets
    assert "0.0.0.0/0" not in nets


def test_blank_secret_is_generated_once_and_kept(tmp_path):
    a = config.Config(DATA_DIR=str(tmp_path), SECRET_KEY="")
    b = config.Config(DATA_DIR=str(tmp_path), SECRET_KEY="")
    assert a.secret_key == b.secret_key and len(a.secret_key) == 64
    assert oct((tmp_path / ".secret_key").stat().st_mode & 0o777) == "0o600"
    assert config.Config(DATA_DIR=str(tmp_path), SECRET_KEY="mine").secret_key == "mine"
