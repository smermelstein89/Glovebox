from datetime import date
from decimal import Decimal as D

import pytest

from glovebox.storage import DataError, MIGRATIONS, Store
from glovebox.version import SCHEMA_VERSION


@pytest.fixture
def store(cfg):
    s = Store(cfg)
    s.migrate()
    yield s
    s.close()


def test_fresh_database_has_schema_categories_and_settings(store):
    assert store.schema_version() == SCHEMA_VERSION
    assert len(store.categories()) >= 10
    assert store.settings()["distance_unit"] == "mi"
    assert store.migrate() == []  # idempotent


def test_every_migration_runs_from_empty(cfg):
    # Every schema step from 1 to the current one exists and runs in order.
    assert sorted(MIGRATIONS) == list(range(1, SCHEMA_VERSION + 1))
    s = Store(cfg)
    assert s.migrate() == list(range(1, SCHEMA_VERSION + 1))


def test_amounts_round_trip_exactly(store):
    with store.write("add") as w:
        cid = w.insert("cars", {"nickname": "CR-V"})
        w.insert("fillups", {"car_id": cid, "date": date(2026, 1, 2), "odometer": D("40512.47"),
                             "volume": D("13.212"), "cost": D("48.30"), "full_tank": 1})
    f = store.snapshot()["fillups"][0]
    assert f["odometer"] == D("40512.47") and f["volume"] == D("13.212") and f["cost"] == D("48.30")


def test_undo_reverts_insert_update_and_delete(store):
    with store.write("add") as w:
        cid = w.insert("cars", {"nickname": "A"})
    with store.write("rename") as w2:
        w2.update("cars", cid, {"nickname": "B"})
    assert store.get("cars", cid)["nickname"] == "B"
    assert store.undo(w2.undo_id) == "rename"
    assert store.get("cars", cid)["nickname"] == "A"
    assert store.undo(w2.undo_id) is None  # only once
    with store.write("delete") as w3:
        w3.soft_delete("cars", cid)
    assert store.get("cars", cid) is None
    store.undo(w3.undo_id)
    assert store.get("cars", cid)["nickname"] == "A"
    store.undo(w.undo_id)
    assert store.conn.execute("SELECT COUNT(*) FROM cars").fetchone()[0] == 0


def test_failed_write_changes_nothing(store):
    with pytest.raises(RuntimeError):
        with store.write("boom") as w:
            w.insert("cars", {"nickname": "A"})
            raise RuntimeError
    assert store.counts()["cars"] == 0


def test_daily_backup_once_per_day_and_pruning(store, cfg):
    cfg.backup_keep = 3
    store.ensure_daily_backup(date(2026, 1, 1))
    store.ensure_daily_backup(date(2026, 1, 1))
    assert len([b for b in store.list_backups() if b["name"].startswith("daily-2026-01-01")]) == 1
    for _ in range(5):
        store.backup("manual")
    assert len(store.list_backups()) == 3


def test_backup_and_restore(store):
    with store.write("add") as w:
        w.insert("cars", {"nickname": "Keep"})
    name = store.backup("manual").name
    with store.write("add") as w:
        w.insert("cars", {"nickname": "Later"})
    store.restore_backup(name)
    assert [c["nickname"] for c in store.snapshot()["cars"]] == ["Keep"]
    assert any(b["name"].startswith("pre-restore") for b in store.list_backups())


def test_corrupt_file_is_refused_and_untouched(cfg):
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.db_path.write_bytes(b"this is not a database at all" * 100)
    before = cfg.db_path.read_bytes()
    s = Store(cfg)
    with pytest.raises(DataError):
        s.check()
    assert cfg.db_path.read_bytes() == before


def test_newer_schema_is_refused(store):
    store.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    with pytest.raises(DataError):
        store.migrate()


def test_export_contains_everything_live(store):
    with store.write("add") as w:
        cid = w.insert("cars", {"nickname": "A"})
        vid = w.insert("visits", {"car_id": cid, "date": date(2026, 1, 1), "total": D("10")})
        w.insert("items", {"visit_id": vid, "description": "x", "cost": D("10")})
        gone = w.insert("visits", {"car_id": cid, "date": date(2026, 1, 2)})
        w.soft_delete("visits", gone)
    e = store.export_data()
    assert e["app"] == "glovebox" and e["schema_version"] == SCHEMA_VERSION
    assert len(e["data"]["visits"]) == 1 and e["data"]["visits"][0]["total"] == "10.00"
    assert len(e["data"]["items"]) == 1


def test_upgrade_from_schema_1_keeps_everything(cfg):
    """A v1.0.x data file (schema 1) upgrades to the current schema with nothing lost."""
    import sqlite3
    from glovebox.storage import _m1
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(cfg.db_path), isolation_level=None)
    _m1(c)
    c.execute("PRAGMA user_version=1")
    c.execute("INSERT INTO cars(id, nickname, created_at, updated_at) VALUES('c1','CR-V','t','t')")
    c.execute("INSERT INTO visits(id, car_id, date, total, created_at, updated_at) VALUES('v1','c1','2026-01-02',1234,'t','t')")
    c.close()
    s = Store(cfg)
    assert s.migrate() == list(range(2, SCHEMA_VERSION + 1))
    assert s.schema_version() == SCHEMA_VERSION
    snap = s.snapshot()
    assert snap["cars"][0]["nickname"] == "CR-V" and snap["visits"][0]["total"] == D("12.34")
    assert any(b["name"].startswith("pre-migrate-s1") for b in s.list_backups())   # backed up first
    s.add_scan([], sid="s1")
    assert s.scan("s1")["status"] == "queued"
    s.close()
