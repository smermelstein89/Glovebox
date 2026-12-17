"""Receipt scanning: real OCR on the sample photos (when Tesseract is installed) and the whole web flow."""
import io
import re
import shutil
from decimal import Decimal as D
from pathlib import Path

import pytest

from glovebox import ocr, receipt
from glovebox.storage import Store

HERE = Path(__file__).parent / "receipts"
needs_tesseract = pytest.mark.skipif(not ocr.available(), reason="Tesseract isn't installed")


@needs_tesseract
@pytest.mark.parametrize("name,total", [("shop_invoice.jpg", "192.35"), ("quick_lube.jpg", "141.77"),
                                        ("gas.jpg", "39.79"), ("dealer_invoice.pdf", "464.89")])
def test_real_ocr_reads_the_total(name, total):
    from datetime import date
    r = receipt.parse(ocr.read(HERE / name), date(2026, 12, 16))
    assert r["total"]["value"] == D(total)


def test_skew_angle_is_found():
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("L", (1200, 900), 255)
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 28) if Path(
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf").exists() else None
    for y in range(60, 860, 45):
        d.text((60, y), "Synthetic oil change 0W-20     1   69.95   69.95", fill=0, font=font)
    tilted = img.rotate(3, expand=True, fillcolor=255)
    assert abs(ocr.skew_angle(tilted) + 3) <= 0.5


@pytest.fixture
def scan_app(app, monkeypatch):
    app.config["SCAN_SYNC"] = True
    texts = {"shop": (HERE / "shop_invoice.txt").read_text()}
    monkeypatch.setattr(ocr, "read", lambda path: texts["shop"])
    return app


def upload(client, name="shop_invoice.jpg", **form):
    data = {"photos": (io.BytesIO((HERE / name).read_bytes()), name), **form}
    return client.post("/scan", data, content_type="multipart/form-data")


def test_scan_review_save_and_undo(client, scan_app, car):
    client.post(f"/cars/{car}/edit", {"nickname": "CR-V", "vin": "2HKRW2H81KH612340"})
    r = upload(client)
    sid = re.search(r"/scan/([0-9a-f]{16})", r.location).group(1)
    r = client.get(f"/scan/{sid}")
    assert r.status_code == 302 and f"/log?scan={sid}" in r.location
    page = client.get(r.location).get_data(as_text=True)
    assert "Read from your receipt" in page and 'value="Valley Auto Care"' in page and 'value="2026-11-20"' in page
    assert 'value="42950"' in page and 'value="69.95"' in page and 'value="192.35"' in page
    assert f'name="scan_id" value="{sid}"' in page
    # Save it as reviewed (one line edited by hand).
    lines = [("Synthetic oil change 0W-20", "69.95"), ("Oil filter", "8.50"), ("Tire rotation", "25.00"),
             ("Cabin air filter", "42.00"), ("Labor", "30.00"), ("Shop supplies", "4.95")]
    r = client.post("/log", {"kind": "service", "scan_id": sid, "car_id": car, "date": "2026-11-20", "odometer": "42950",
                             "shop": "Valley Auto Care", "total": "192.35", "item_id": [""] * 6, "item_cat": [""] * 6,
                             "item_desc": [d for d, _ in lines], "item_cost": [c for _, c in lines], "item_rem": ["auto"] * 6})
    assert r.status_code == 302
    home = client.get("/").get_data(as_text=True)
    vid = re.search(r'/visit/([0-9a-f]{16})', home).group(1)
    visit = client.get(f"/visit/{vid}").get_data(as_text=True)
    assert "$192.35" in visit and "/photo/" in visit          # the receipt photo is kept with the visit
    st = Store(scan_app.config["GLOVEBOX"])
    assert st.scan(sid)["status"] == "saved" and st.scan(sid)["visit_id"] == vid
    assert not (scan_app.config["GLOVEBOX"].data_dir / "scans" / sid).exists()   # original deleted once saved
    # Undo brings the receipt back to "waiting to be checked".
    undo = re.search(r"/undo/([0-9a-f]{16})", home).group(1)
    client.post(f"/undo/{undo}")
    assert st.scan(sid)["status"] == "ready"
    st.close()


def test_scan_picks_car_from_vin(client, scan_app, car):
    client.post("/cars/new", {"nickname": "Civic"})
    client.post(f"/cars/{car}/edit", {"nickname": "CR-V", "vin": "2HKRW2H81KH612340"})
    loc = client.get(upload(client).location).location
    page = client.get(loc).get_data(as_text=True)
    assert re.search(rf'<option value="{car}" selected>CR-V</option>', page)


def test_unknown_car_is_flagged_and_duplicate_warned(client, scan_app, car):
    client.post("/cars/new", {"nickname": "Civic"})
    client.post("/log", {"kind": "service", "car_id": car, "date": "2026-11-20", "item_id": [""], "item_cat": [""],
                         "item_desc": ["Wipers"], "item_cost": ["20"], "item_rem": ["none"]})
    page = client.get(client.get(upload(client, car_id=car).location).location).get_data(as_text=True)
    assert "doesn&#39;t match any of your cars" in page or "match any of your cars" in page
    assert "You already logged a visit for this car on Nov 20, 2026" in page


def test_failed_scan_can_be_typed_in_or_retried(client, scan_app, car, monkeypatch):
    def boom(path):
        raise ocr.OCRError("Reading took too long. Try a closer, sharper photo.")
    monkeypatch.setattr(ocr, "read", boom)
    r = upload(client)
    status = client.get(r.location).get_data(as_text=True)
    assert "Couldn&#39;t read that receipt" in status and "Try a closer, sharper photo" in status
    sid = re.search(r"/scan/([0-9a-f]{16})", r.location).group(1)
    page = client.get(f"/log?scan={sid}").get_data(as_text=True)
    assert "couldn't be read" in page or "couldn&#39;t be read" in page
    monkeypatch.setattr(ocr, "read", lambda p: (HERE / "quick_lube.txt").read_text())
    client.post(f"/scan/{sid}/retry")
    assert client.get(f"/scan/{sid}").status_code == 302  # read fine this time -> review


def test_gas_receipt_saves_a_fill_up(client, scan_app, car, monkeypatch):
    monkeypatch.setattr(ocr, "read", lambda p: (HERE / "gas.txt").read_text())
    loc = client.get(upload(client, "gas.jpg").location).location
    page = client.get(loc).get_data(as_text=True)
    assert "Log fill-up" in page and 'value="12.437"' in page and 'value="39.79"' in page
    sid = re.search(r"scan=([0-9a-f]{16})", loc).group(1)
    r = client.post("/log", {"kind": "fuel", "scan_id": sid, "car_id": car, "date": "2026-12-09", "volume": "12.437",
                             "cost": "39.79", "full_tank": "1"})
    assert r.status_code == 302
    assert "Fill-up · 12.437 gal" in client.get("/history?kind=fuel").get_data(as_text=True)


def test_discard_removes_files(client, scan_app, car):
    r = upload(client)
    sid = re.search(r"/scan/([0-9a-f]{16})", r.location).group(1)
    cfg = scan_app.config["GLOVEBOX"]
    st = Store(cfg)
    photo = cfg.photo_dir / st.scan(sid)["files"][0]["filename"]
    assert photo.exists()
    client.post(f"/scan/{sid}/discard")
    assert not photo.exists() and not (cfg.data_dir / "scans" / sid).exists() and st.scan(sid)["status"] == "discarded"
    assert "already saved or discarded" in client.get(f"/log?scan={sid}", follow_redirects=True).get_data(as_text=True)
    st.close()


def test_upload_needs_a_file_and_rejects_junk(client, scan_app, car):
    r = client.post("/scan", {}, content_type="multipart/form-data")
    assert r.status_code == 422 and "Choose or take a photo" in r.get_data(as_text=True)
    r = client.post("/scan", {"photos": (io.BytesIO(b"not a picture"), "x.heic")}, content_type="multipart/form-data")
    assert r.status_code == 422 and "isn&#39;t a photo I can read" in r.get_data(as_text=True)


def test_interrupted_scans_resume_at_start_up(cfg, monkeypatch):
    from glovebox import create_app, scanning
    app = create_app(cfg)
    st = Store(cfg)
    sid, files = scanning.save_upload(cfg, [((HERE / "shop_invoice.jpg").read_bytes(), "r.jpg")])
    st.add_scan(files, sid=sid)
    st.set_scan(sid, status="reading")  # as if the app stopped mid-read
    monkeypatch.setattr(ocr, "read", lambda p: (HERE / "shop_invoice.txt").read_text())
    app2 = create_app(cfg)
    app2.config["SCAN_SYNC"] = True
    scanning.resume(app2)
    assert st.scan(sid)["status"] == "ready"
    st.close()


def test_scan_page_explains_missing_tesseract(client, car, monkeypatch):
    monkeypatch.setattr(ocr, "missing_packages", lambda: ["tesseract-ocr"])
    page = client.get("/scan").get_data(as_text=True)
    assert "apt install -y tesseract-ocr" in page
