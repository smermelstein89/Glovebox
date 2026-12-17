import io
import re
import secrets
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from glovebox import create_app  # noqa: E402
from glovebox.config import Config  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    return Config(DATA_DIR=str(tmp_path / "data"), SECRET_KEY="test", ALLOWED_NETWORKS="127.0.0.0/8",
                  TIMEZONE="America/New_York")


@pytest.fixture
def app(cfg):
    a = create_app(cfg)
    a.config["TESTING"] = True
    return a


class Client:
    """Test client that fills in the CSRF token and a fresh nonce on every POST."""

    def __init__(self, app):
        self.c = app.test_client()
        with self.c.session_transaction() as s:
            s["csrf"] = "tok"

    def get(self, *a, **k):
        return self.c.get(*a, **k)

    def post(self, url, data=None, nonce=None, **k):
        data = dict(data or {})
        data.setdefault("csrf", "tok")
        data.setdefault("nonce", nonce or secrets.token_hex(6))
        return self.c.post(url, data=data, **k)


@pytest.fixture
def client(app):
    return Client(app)


@pytest.fixture
def car(client):
    """A car called CR-V with starter reminders and a reading of 40,000 on Oct 1, 2026."""
    r = client.post("/cars/new", {"nickname": "CR-V", "starter": "1", "make": "Honda", "model": "CR-V"})
    assert r.status_code == 302
    html = client.get("/cars").get_data(as_text=True)
    cid = re.search(r'/cars/([0-9a-f]{16})/edit', html).group(1)
    r = client.post("/log", {"kind": "mileage", "car_id": cid, "date": "2026-10-01", "odometer": "40000"})
    assert r.status_code == 302
    return cid


def jpeg_bytes(w=800, h=600):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 100, 50)).save(buf, "JPEG")
    return buf.getvalue()
