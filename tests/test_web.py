import io
import json
import re
import zipfile

from glovebox import create_app
from glovebox.config import Config

from conftest import Client, jpeg_bytes
from glovebox.version import __version__


def text(r):
    return r.get_data(as_text=True)


def visit_ids(client):
    return re.findall(r'/visit/([0-9a-f]{16})"', text(client.get("/history?kind=service")))


def test_first_run_goes_to_welcome_and_adds_car(client):
    r = client.get("/")
    assert r.status_code == 302 and r.location.endswith("/welcome")
    r = client.post("/welcome", {"action": "add", "nickname": "CR-V", "odometer": "42,950", "starter": "1"})
    assert r.status_code == 302
    home = text(client.get("/"))
    assert "CR-V" in home and "About 42,950 mi" in home and f"Glovebox v{__version__}" in home


def test_welcome_validation_keeps_input(client):
    r = client.post("/welcome", {"action": "add", "nickname": "", "odometer": "lots", "year": "19"})
    body = text(r)
    assert r.status_code == 200 and "Give the car a name" in body and "isn&#39;t" not in body
    assert "Current odometer: Use a number" in body and 'value="lots"' in body


def test_every_page_renders(client, car):
    for path in ["/", "/history", "/log", "/log?kind=fuel", "/log?kind=mileage", "/reminders", "/reminders/new",
                 "/reports", "/more", "/settings", "/help", "/import", "/cars", "/cars/new", f"/cars/{car}/edit",
                 f"/cars/{car}/report", "/explain/economy", f"/explain/odometer?car={car}", f"/explain/pace?car={car}",
                 "/explain/spend?period=all", "/explain/cpm?period=last12", "/healthz", "/manifest.webmanifest"]:
        r = client.get(path)
        assert r.status_code == 200, path


def test_log_visit_with_lines_photo_then_undo(client, app, car):
    r = client.post("/log", {
        "kind": "service", "car_id": car, "date": "2026-11-20", "odometer": "41,000.5", "shop": "Valley Auto",
        "item_id": ["", ""], "item_cat": ["", ""], "item_desc": ["Synthetic oil change", "Tire rotation"],
        "item_cost": ["$69.95", "25"], "item_rem": ["auto", "auto"], "total": "",
        "photos": (io.BytesIO(jpeg_bytes(3000, 2000)), "receipt.jpg"),
    }, content_type="multipart/form-data")
    assert r.status_code == 302
    home = text(client.get("/"))
    assert "Saved: Synthetic oil change, Tire rotation." in home and "Undo" in home
    vid = visit_ids(client)[0]
    page = text(client.get(f"/visit/{vid}"))
    assert "$94.95" in page and "41,000.5" in page and "Resets “Oil &amp; filter change”" in page
    pid = re.search(r"/photo/([0-9a-f]{16})/thumb", page).group(1)
    full = client.get(f"/photo/{pid}")
    assert full.status_code == 200 and full.mimetype == "image/jpeg"
    from PIL import Image
    assert max(Image.open(io.BytesIO(full.data)).size) == 2000  # shrunk from 3000
    # The oil reminder is now reset from this visit.
    rem = text(client.get("/reminders"))
    assert "last done Nov 20, 2026 at 41,000.5 mi" in rem
    # Undo the save.
    undo = re.search(r"/undo/([0-9a-f]{16})", home).group(1)
    client.post(f"/undo/{undo}")
    assert visit_ids(client) == []


def test_visit_validation_messages(client, car):
    r = client.post("/log", {"kind": "service", "car_id": car, "date": "2099-01-01", "odometer": "abc",
                             "item_desc": [""], "item_cost": [""], "item_cat": [""], "item_id": [""], "item_rem": ["auto"]})
    body = text(r)
    assert r.status_code == 422
    assert "in the future" in body and "Odometer: Use a number" in body and "Add at least one line" in body


def test_odometer_lower_than_earlier_reading_needs_confirmation(client, car):
    data = {"kind": "mileage", "car_id": car, "date": "2026-11-28", "odometer": "39000"}
    r = client.post("/log", data)
    assert r.status_code == 422 and "lower than the 40,000" in text(r)
    r = client.post("/log", dict(data, odo_ok="1"))
    assert r.status_code == 302


def test_edit_visit_and_delete_with_undo(client, car):
    client.post("/log", {"kind": "service", "car_id": car, "date": "2026-11-20", "item_id": [""], "item_cat": [""],
                         "item_desc": ["Wipers"], "item_cost": ["30"], "item_rem": ["none"]})
    vid = visit_ids(client)[0]
    form = text(client.get(f"/visit/{vid}/edit"))
    item_id = re.search(r'name="item_id" value="([0-9a-f]{16})"', form).group(1)
    r = client.post(f"/visit/{vid}/edit", {"kind": "service", "car_id": car, "date": "2026-11-21", "shop": "DIY",
                                           "item_id": [item_id], "item_cat": [""], "item_desc": ["Wiper blades"],
                                           "item_cost": ["32.50"], "item_rem": ["none"]})
    assert r.status_code == 302
    assert "Wiper blades" in text(client.get(f"/visit/{vid}"))
    client.post(f"/visit/{vid}/delete")
    hist = text(client.get("/history"))
    assert "Deleted the Nov 21, 2026 visit." in hist
    undo = re.search(r"/undo/([0-9a-f]{16})", hist).group(1)
    client.post(f"/undo/{undo}")
    assert visit_ids(client) == [vid]


def test_fill_ups_give_mpg(client, car):
    client.post("/log", {"kind": "fuel", "car_id": car, "date": "2026-11-01", "odometer": "40100", "volume": "10", "full_tank": "1"})
    r = client.post("/log", {"kind": "fuel", "car_id": car, "date": "2026-11-10", "odometer": "40400", "volume": "10.000",
                             "cost": "33.00", "full_tank": "1"})
    assert r.status_code == 302
    assert "30 mpg on this tank" in text(client.get("/"))
    r = client.post("/log", {"kind": "fuel", "car_id": car, "date": "2026-11-20", "volume": "12.5", "trip": "362.5", "full_tank": "1"})
    assert "29 mpg on this tank" in text(client.get("/"))


def test_double_submit_is_ignored(client, car):
    data = {"kind": "mileage", "car_id": car, "date": "2026-11-28", "odometer": "40500"}
    client.post("/log", data, nonce="same")
    r = client.post("/log", data, nonce="same")
    assert r.status_code == 302
    assert "already saved" in text(client.get("/"))
    assert text(client.get("/history?kind=mileage")).count("Mileage update") == 2  # start + one, not two


def test_csrf_required(app, car):
    c = app.test_client()
    r = c.post("/log", data={"kind": "mileage", "car_id": car, "date": "2026-11-28", "odometer": "1"})
    assert r.status_code == 400 and "form expired" in r.get_data(as_text=True)


def test_network_allow_list(cfg):
    cfg.allowed_networks = __import__("glovebox.config", fromlist=["x"]).parse_networks("192.168.1.0/24")
    app = create_app(cfg)
    r = app.test_client().get("/", environ_base={"REMOTE_ADDR": "10.0.0.5"})
    assert r.status_code == 403
    body = r.get_data(as_text=True)
    assert "10.0.0.5" in body and "10.0.0.0/24" in body and "systemctl restart glovebox" in body
    # The stylesheet still loads, so the refusal page is readable.
    css = app.test_client().get("/static/app.css", environ_base={"REMOTE_ADDR": "10.0.0.5"})
    assert css.status_code == 200 and css.mimetype == "text/css"
    r = app.test_client().get("/", environ_base={"REMOTE_ADDR": "100.90.1.2"})
    assert "100.64.0.0/10" in r.get_data(as_text=True)
    r = app.test_client().get("/healthz", environ_base={"REMOTE_ADDR": "192.168.1.20"})
    assert r.status_code == 200


def test_trusted_proxy_forwarded_for(cfg):
    from glovebox.config import parse_networks
    cfg.allowed_networks = parse_networks("192.168.1.0/24")
    cfg.trusted_proxy = "10.0.0.2"
    c = create_app(cfg).test_client()
    ok = c.get("/healthz", environ_base={"REMOTE_ADDR": "10.0.0.2"}, headers={"X-Forwarded-For": "192.168.1.9"})
    spoof = c.get("/healthz", environ_base={"REMOTE_ADDR": "10.0.0.9"}, headers={"X-Forwarded-For": "192.168.1.9"})
    assert ok.status_code == 200 and spoof.status_code == 403


def test_security_headers(client):
    r = client.get("/welcome")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "https://" not in r.get_data(as_text=True)  # nothing from a CDN


def test_history_search_filter_sort_and_pages(client, car):
    for i, (desc, cost) in enumerate([("Oil change", "70"), ("Brake pads", "300"), ("Oil change", "75")]):
        client.post("/log", {"kind": "service", "car_id": car, "date": f"2026-0{i + 1}-15", "item_id": [""],
                             "item_cat": [""], "item_desc": [desc], "item_cost": [cost], "item_rem": ["auto"]})
    body = text(client.get("/history?q=oil"))
    assert "2 entries" in body and "Brake pads" not in body
    body = text(client.get("/history?kind=service&sort=cost-desc"))
    assert body.index("$300.00") < body.index("$75.00") < body.index("$70.00")
    body = text(client.get("/history?kind=service&sort=cost-asc"))
    assert body.index("$70.00") < body.index("$75.00") < body.index("$300.00")
    assert 'aria-sort="ascending"' in body


def test_reminder_crud_and_starter(client, car):
    r = client.post("/reminders/new", {"car_id": car, "name": "Timing belt", "every_distance": "", "every_months": ""})
    assert r.status_code == 200 and "Fill in a distance" in text(r)
    r = client.post("/reminders/new", {"car_id": car, "name": "Timing belt", "every_distance": "105000",
                                       "start_date": "2024-01-01", "start_odometer": "20000"})
    assert r.status_code == 302
    assert "Timing belt" in text(client.get("/reminders"))
    r = client.post("/reminders/starter", {"car_id": car})  # already has them: no duplicates
    assert text(client.get("/reminders")).count(">Oil &amp; filter change<") == 1


def test_paste_import_preview_then_confirm_then_duplicates(client, car):
    paste = ("Date\tCar\tMileage\tShop\tWork done\tCost\tCategory\n"
             "7/15/2025\tCR-V\t38,100\tValley Auto\tOil change\t$69.95\tOil & filter\n"
             "7/15/2025\tCR-V\t38,100\tValley Auto\tTire rotation\t$25.00\tTires & wheels\n"
             "9/1/2025\tTruck\t90,000\tDIY\tWipers\t20\tWipers\n"
             "Total\t\t\t\t\t114.95\t\n")
    r = client.post("/import/preview", {"paste": paste})
    job = r.location
    page = text(client.get(job))
    assert "2</b> to add" in page and "summary rows ignored" in page and "A new car called “Truck”" in page
    assert len(visit_ids(client)) == 0  # nothing written yet
    r = client.post(job, {"action": "confirm", "mode": "skip", "map_0": "date", "map_1": "car", "map_2": "odometer",
                          "map_3": "shop", "map_4": "description", "map_5": "cost", "map_6": "category"})
    assert r.status_code == 302
    assert len(visit_ids(client)) == 2
    assert "Truck" in text(client.get("/cars"))
    # Same paste again: both are duplicates now.
    job2 = client.post("/import/preview", {"paste": paste}).location
    assert "0</b> to add" in text(client.get(job2)) and "2</b> duplicates skipped" in text(client.get(job2))


def test_import_preview_lets_you_fix_mapping(client, car):
    job = client.post("/import/preview", {"paste": "On,What,Money\n2025-01-02,Oil,40\n"}).location
    page = text(client.get(job))
    assert "Needed: date and car" in page
    client.post(job, {"action": "recheck", "map_0": "date", "map_1": "description", "map_2": "cost", "default_car": car, "mode": "skip"})
    assert "1</b> to add" in text(client.get(job))


def test_json_export_import_round_trip_into_fresh_app(client, car, tmp_path):
    client.post("/log", {"kind": "service", "car_id": car, "date": "2026-11-20", "odometer": "41000", "item_id": [""],
                         "item_cat": [""], "item_desc": ["Oil change"], "item_cost": ["70"], "item_rem": ["auto"],
                         "photos": (io.BytesIO(jpeg_bytes()), "r.jpg")}, content_type="multipart/form-data")
    client.post("/log", {"kind": "fuel", "car_id": car, "date": "2026-11-21", "volume": "10", "trip": "300"})
    z = client.get("/export/zip").data
    data = json.loads(client.get("/export/json").data)
    assert data["app"] == "glovebox" and len(data["data"]["visits"]) == 1

    app2 = create_app(Config(DATA_DIR=str(tmp_path / "other"), SECRET_KEY="t", ALLOWED_NETWORKS="127.0.0.0/8"))
    c2 = Client(app2)
    job = c2.post("/import/preview", {"file": (io.BytesIO(z), "export.zip")}, content_type="multipart/form-data").location
    assert "1 visits" in text(c2.get(job))
    c2.post(job, {"action": "confirm", "mode": "skip"})
    vids = visit_ids(c2)
    assert len(vids) == 1
    page = text(c2.get(f"/visit/{vids[0]}"))
    pid = re.search(r"/photo/([0-9a-f]{16})/thumb", page).group(1)
    assert c2.get(f"/photo/{pid}").status_code == 200
    # Importing again skips everything.
    job = c2.post("/import/preview", {"file": (io.BytesIO(z), "export.zip")}, content_type="multipart/form-data").location
    assert "0</b> to add" in text(c2.get(job))


def test_csv_export_reimports(client, car):
    client.post("/log", {"kind": "service", "car_id": car, "date": "2026-11-20", "odometer": "41000", "item_id": [""],
                         "item_cat": [""], "item_desc": ["=cmd"], "item_cost": ["70"], "item_rem": ["auto"]})
    csv_text = client.get("/export/csv").get_data(as_text=True)
    assert "'=cmd" in csv_text  # spreadsheet formula injection defused
    job = client.post("/import/preview", {"paste": csv_text}).location
    page = text(client.get(job))
    assert "0</b> to add" in page  # everything is already here


def test_explanations_show_entries(client, car):
    client.post("/log", {"kind": "mileage", "car_id": car, "date": "2026-11-28", "odometer": "41000"})
    body = text(client.get(f"/explain/odometer?car={car}"))
    assert "How it's worked out" in body and "Mileage update: 41,000 mi" in body


def test_settings_units_categories_and_backups(client, car):
    client.post("/settings", {"action": "prefs", "distance_unit": "km", "volume_unit": "L", "currency": "EUR", "default_sort": "cost-desc"})
    assert " km" in text(client.get("/"))
    client.post("/settings", {"action": "categories", "new_category": "Towing"})
    assert "Towing" in text(client.get("/log"))
    client.post("/settings", {"action": "backup"})
    s = text(client.get("/settings"))
    name = re.search(r"/backups/(manual-[^\"]+\.db)", s).group(1)
    assert client.get(f"/backups/{name}").status_code == 200
    r = client.post("/settings", {"action": "restore", "name": name})
    assert r.status_code == 302


def test_whats_new_shows_once_after_update(client, app, car):
    from glovebox.storage import Store
    st = Store(app.config["GLOVEBOX"])
    st.set_setting("seen_version", "0.9.0")
    st.close()
    assert f"Updated to v{__version__}" in text(client.get("/"))
    client.post("/whatsnew/dismiss")
    assert f"Updated to v{__version__}" not in text(client.get("/"))


def test_login_when_enabled(cfg):
    from werkzeug.security import generate_password_hash
    cfg.login_password_hash = generate_password_hash("hunter2")
    c = Client(create_app(cfg))
    assert c.get("/").status_code == 302 and "/login" in c.get("/").location
    assert c.get("/healthz").status_code == 200
    assert c.post("/login", {"password": "nope"}).status_code == 401
    assert c.post("/login", {"password": "hunter2"}).status_code == 302
    assert c.get("/welcome").status_code == 200


def test_sample_data_and_clear(client):
    client.post("/welcome", {"action": "sample"})
    assert "Sample CR-V" in text(client.get("/"))
    client.post("/settings", {"action": "clear_sample"})
    assert "Sample CR-V" not in text(client.get("/cars"))


def test_broken_data_file_shows_error_and_never_writes(cfg):
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.db_path.write_bytes(b"garbage" * 200)
    app = create_app(cfg)
    c = app.test_client()
    r = c.get("/")
    assert r.status_code == 503 and "can't read its data file" in r.get_data(as_text=True)
    assert c.get("/healthz").status_code == 503
    assert cfg.db_path.read_bytes() == b"garbage" * 200


def test_printable_report(client, car):
    client.post("/log", {"kind": "service", "car_id": car, "date": "2026-11-20", "odometer": "41000", "item_id": [""],
                         "item_cat": [""], "item_desc": ["Oil change"], "item_cost": ["70"], "item_rem": ["auto"]})
    assert "$70.00" in text(client.get(f"/cars/{car}/report"))
    assert "$70.00" not in text(client.get(f"/cars/{car}/report?costs=0"))


def test_healthz(client, car):
    h = client.get("/healthz").get_json()
    assert h["status"] == "ok" and h["version"] == __version__ and h["records"] == 1 and h["cars"] == 1
