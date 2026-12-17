"""SQLite storage: schema and migrations, typed reads, undoable writes, backups.

All amounts are stored as integers (cents, hundredths of a mile, thousandths
of a gallon) so nothing is ever rounded by floating point.
"""
from __future__ import annotations

import fcntl
import json
import secrets
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from . import logic
from .version import SCHEMA_VERSION, __version__

# Column -> integer scale. Everything else is stored as-is.
SCALE = {"odometer": 100, "purchase_odometer": 100, "trip": 100, "every_distance": 100,
         "start_odometer": 100, "total": 100, "cost": 100, "volume": 1000}
DATES = {"date", "purchase_date", "start_date"}
TABLES = ("categories", "cars", "visits", "items", "readings", "fillups", "reminders", "photos")
SOFT = ("cars", "visits", "readings", "fillups", "reminders", "photos")
PURGE_AFTER_DAYS = 30

DEFAULT_CATEGORIES = [
    "Oil & filter", "Tires & wheels", "Brakes", "Fluids", "Filters", "Battery & electrical", "Engine",
    "Transmission & drivetrain", "Suspension & steering", "Heating & A/C", "Body & glass",
    "Wipers & lights", "Inspection & registration", "Wash & detailing", "Upgrades", "Repair", "Other",
]
# name, category, every distance, every months
STARTER_REMINDERS = [
    ("Oil & filter change", "Oil & filter", 5000, 6),
    ("Tire rotation", "Tires & wheels", 7500, None),
    ("Engine air filter", "Filters", 15000, 24),
    ("Cabin air filter", "Filters", 15000, 12),
    ("Brake inspection", "Brakes", 15000, 12),
    ("Brake fluid", "Fluids", None, 36),
    ("Coolant", "Fluids", 60000, 60),
    ("Wiper blades", "Wipers & lights", None, 12),
    ("Registration renewal", "Inspection & registration", None, 12),
]
DEFAULT_SETTINGS = {"distance_unit": "mi", "volume_unit": "gal", "currency": "USD",
                    "default_sort": "date-desc", "seen_version": "", "welcome_done": ""}

_SCHEMA_1 = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE categories(id TEXT PRIMARY KEY, name TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE cars(id TEXT PRIMARY KEY, nickname TEXT NOT NULL, year INTEGER, make TEXT, model TEXT,
  trim TEXT, vin TEXT, plate TEXT, purchase_date TEXT, purchase_odometer INTEGER, notes TEXT,
  is_sample INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, deleted_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE visits(id TEXT PRIMARY KEY, car_id TEXT NOT NULL, date TEXT NOT NULL, odometer INTEGER,
  shop TEXT, total INTEGER, notes TEXT, deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE items(id TEXT PRIMARY KEY, visit_id TEXT NOT NULL, category_id TEXT, description TEXT,
  cost INTEGER, reminder_id TEXT, position INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE readings(id TEXT PRIMARY KEY, car_id TEXT NOT NULL, date TEXT NOT NULL,
  odometer INTEGER NOT NULL, notes TEXT, deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE fillups(id TEXT PRIMARY KEY, car_id TEXT NOT NULL, date TEXT NOT NULL, odometer INTEGER,
  volume INTEGER, cost INTEGER, trip INTEGER, full_tank INTEGER NOT NULL DEFAULT 1, station TEXT,
  notes TEXT, deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE reminders(id TEXT PRIMARY KEY, car_id TEXT NOT NULL, name TEXT NOT NULL, category_id TEXT,
  every_distance INTEGER, every_months INTEGER, start_date TEXT, start_odometer INTEGER, notes TEXT,
  deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE photos(id TEXT PRIMARY KEY, visit_id TEXT NOT NULL, filename TEXT NOT NULL, thumb TEXT,
  original_name TEXT, content_type TEXT, bytes INTEGER, width INTEGER, height INTEGER,
  scan_status TEXT, scan_json TEXT, deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE undo(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, label TEXT, payload TEXT NOT NULL,
  used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE import_jobs(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX visits_car ON visits(car_id, date);
CREATE INDEX items_visit ON items(visit_id);
CREATE INDEX readings_car ON readings(car_id, date);
CREATE INDEX fillups_car ON fillups(car_id, date);
CREATE INDEX reminders_car ON reminders(car_id);
CREATE INDEX photos_visit ON photos(visit_id);
"""


def _m1(conn):
    # Statement by statement (executescript would commit early and break the transaction).
    for stmt in _SCHEMA_1.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    now = utcnow()
    for i, name in enumerate(DEFAULT_CATEGORIES):
        conn.execute("INSERT INTO categories VALUES(?,?,?,0,?,?)", (new_id(), name, i, now, now))
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings VALUES(?,?)", (k, v))


def _m2(conn):
    """v1.1.0: receipt scans waiting to be read, checked or saved."""
    conn.execute("""CREATE TABLE scans(id TEXT PRIMARY KEY, status TEXT NOT NULL, car_id TEXT, files TEXT NOT NULL,
      text TEXT, result TEXT, error TEXT, visit_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX scans_status ON scans(status)")


# schema_version -> function that upgrades from version-1 to version. Run in order, each in one transaction.
MIGRATIONS = {1: _m1, 2: _m2}


def new_id() -> str:
    return secrets.token_hex(8)


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def to_db(col, value):
    if value is None or value == "":
        return None
    if col in SCALE:
        return int((Decimal(value) * SCALE[col]).to_integral_value())
    if col in DATES and isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return int(value)
    return value


def from_db(col, value):
    if value is None:
        return None
    if col in SCALE:
        places = logic.MILLI if SCALE[col] == 1000 else logic.CENT
        return (Decimal(value) / SCALE[col]).quantize(places)
    if col in DATES:
        return date.fromisoformat(value)
    return value


def typed(row) -> dict:
    return {k: from_db(k, row[k]) for k in row.keys()}


class DataError(Exception):
    """The database file can't be read; nothing will be written to it."""


class Writer:
    """Collects before-images of every row it changes, so the change can be undone."""

    def __init__(self, conn):
        self.conn = conn
        self.touched = {}
        self.undo_id = None

    def touch(self, table, rid):
        t = self.touched.setdefault(table, {})
        if rid not in t:
            row = self.conn.execute(f"SELECT * FROM {table} WHERE id=?", (rid,)).fetchone()
            t[rid] = dict(row) if row else None

    def insert(self, table, row: dict) -> str:
        row = dict(row)
        row.setdefault("id", new_id())
        now = utcnow()
        row.setdefault("created_at", now)
        row.setdefault("updated_at", now)
        self.touch(table, row["id"])
        cols = list(row)
        self.conn.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                          [to_db(c, row[c]) for c in cols])
        return row["id"]

    def update(self, table, rid, fields: dict):
        self.touch(table, rid)
        fields = dict(fields, updated_at=utcnow())
        cols = list(fields)
        self.conn.execute(f"UPDATE {table} SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                          [to_db(c, fields[c]) for c in cols] + [rid])

    def soft_delete(self, table, rid):
        self.update(table, rid, {"deleted_at": utcnow()})

    def delete(self, table, rid):
        self.touch(table, rid)
        self.conn.execute(f"DELETE FROM {table} WHERE id=?", (rid,))


class Store:
    _lock = threading.Lock()

    def __init__(self, cfg):
        self.cfg = cfg
        self.path = Path(cfg.db_path)
        self._conn = None

    # ---------------------------------------------------------- connection

    @property
    def conn(self):
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            c = sqlite3.connect(str(self.path), timeout=15, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            try:
                c.execute("PRAGMA busy_timeout=15000")
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=FULL")
            except sqlite3.DatabaseError as e:
                c.close()
                raise DataError(str(e))
            self._conn = c
        return self._conn

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def check(self):
        """Raise DataError if the file isn't a healthy Glovebox database."""
        try:
            r = self.conn.execute("PRAGMA quick_check").fetchone()[0]
        except sqlite3.DatabaseError as e:
            raise DataError(str(e))
        if r != "ok":
            raise DataError(r)

    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self, backup_first: bool = True) -> list:
        """Run every migration newer than the file's schema, in order."""
        current = self.schema_version()
        if current > SCHEMA_VERSION:
            raise DataError(f"The data is from a newer Glovebox (schema {current}); this is schema {SCHEMA_VERSION}.")
        done = []
        if current < SCHEMA_VERSION and current > 0 and backup_first:
            self.backup(f"pre-migrate-s{current}")
        for v in range(current + 1, SCHEMA_VERSION + 1):
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                MIGRATIONS[v](self.conn)
                self.conn.execute(f"PRAGMA user_version={v}")
                self.conn.execute("INSERT OR REPLACE INTO meta VALUES('schema_version',?)", (str(v),))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            done.append(v)
        return done

    # ---------------------------------------------------------- writes

    @contextmanager
    def write(self, label: str, undo: bool = True):
        self.ensure_daily_backup()
        w = Writer(self.conn)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield w
            if undo and w.touched:
                w.undo_id = new_id()
                self.conn.execute("INSERT INTO undo(id, created_at, label, payload) VALUES(?,?,?,?)",
                                  (w.undo_id, utcnow(), label, json.dumps(w.touched)))
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def undo(self, undo_id: str):
        row = self.conn.execute("SELECT * FROM undo WHERE id=?", (undo_id,)).fetchone()
        if not row or row["used"]:
            return None
        payload = json.loads(row["payload"])
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for table, rows in payload.items():
                for rid, before in rows.items():
                    self.conn.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
                    if before is not None:
                        cols = list(before)
                        self.conn.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                                          [before[c] for c in cols])
            self.conn.execute("UPDATE undo SET used=1 WHERE id=?", (undo_id,))
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        return row["label"]

    # ---------------------------------------------------------- settings

    def settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        s.update({r["key"]: r["value"] for r in self.conn.execute("SELECT key, value FROM settings")})
        return s

    def set_setting(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))

    # ---------------------------------------------------------- reads

    def categories(self, include_hidden=True) -> list:
        sql = "SELECT * FROM categories" + ("" if include_hidden else " WHERE hidden=0") + " ORDER BY position, name"
        return [typed(r) for r in self.conn.execute(sql)]

    def snapshot(self) -> dict:
        """Everything live (not deleted), typed, in one go. Small data: this is fast."""
        c = self.conn
        cars = [typed(r) for r in c.execute("SELECT * FROM cars WHERE deleted_at IS NULL ORDER BY archived, created_at")]
        live = {x["id"] for x in cars}
        visits = [typed(r) for r in c.execute("SELECT * FROM visits WHERE deleted_at IS NULL")]
        visits = [v for v in visits if v["car_id"] in live]
        by_visit = {v["id"]: v for v in visits}
        for v in visits:
            v["items"], v["photos"] = [], []
        for r in c.execute("SELECT * FROM items ORDER BY position"):
            if r["visit_id"] in by_visit:
                by_visit[r["visit_id"]]["items"].append(typed(r))
        for r in c.execute("SELECT * FROM photos WHERE deleted_at IS NULL ORDER BY created_at"):
            if r["visit_id"] in by_visit:
                by_visit[r["visit_id"]]["photos"].append(typed(r))
        for v in visits:
            v["amount"], v["computed_total"] = logic.visit_total(v["items"], v["total"])
        pick = lambda t: [x for x in (typed(r) for r in c.execute(f"SELECT * FROM {t} WHERE deleted_at IS NULL")) if x["car_id"] in live]
        fillups = pick("fillups")
        for f in fillups:
            f["amount"] = f["cost"]
        return {"cars": cars, "visits": visits, "readings": pick("readings"), "fillups": fillups,
                "reminders": pick("reminders"), "categories": self.categories()}

    def get(self, table, rid):
        r = self.conn.execute(f"SELECT * FROM {table} WHERE id=? AND deleted_at IS NULL", (rid,)).fetchone()
        return typed(r) if r else None

    def counts(self) -> dict:
        c = self.conn
        return {t: c.execute(f"SELECT COUNT(*) FROM {t} WHERE deleted_at IS NULL").fetchone()[0]
                for t in ("cars", "visits", "readings", "fillups", "reminders", "photos")}

    def shops(self) -> list:
        rows = self.conn.execute("SELECT shop, COUNT(*) n FROM visits WHERE deleted_at IS NULL AND shop<>'' GROUP BY lower(shop) ORDER BY n DESC LIMIT 40")
        st = self.conn.execute("SELECT station, COUNT(*) n FROM fillups WHERE deleted_at IS NULL AND station<>'' GROUP BY lower(station) ORDER BY n DESC LIMIT 20")
        return [r[0] for r in rows] + [r[0] for r in st]

    # ---------------------------------------------------------- receipt scans

    def add_scan(self, files: list, car_id=None, sid=None) -> str:
        sid, now = sid or new_id(), utcnow()
        self.conn.execute("INSERT INTO scans(id, status, car_id, files, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                          (sid, "queued", car_id, json.dumps(files), now, now))
        return sid

    def scan(self, sid):
        r = self.conn.execute("SELECT * FROM scans WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["files"] = json.loads(d["files"] or "[]")
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def set_scan(self, sid, **fields):
        if "result" in fields and fields["result"] is not None:
            fields["result"] = json.dumps(fields["result"])
        fields["updated_at"] = utcnow()
        cols = list(fields)
        self.conn.execute(f"UPDATE scans SET {','.join(c + '=?' for c in cols)} WHERE id=?", [fields[c] for c in cols] + [sid])

    def scans(self, statuses) -> list:
        q = ",".join("?" * len(statuses))
        return [self.scan(r[0]) for r in self.conn.execute(
            f"SELECT id FROM scans WHERE status IN ({q}) ORDER BY created_at", list(statuses))]

    # ---------------------------------------------------------- jobs

    def save_job(self, payload: dict, job_id: str | None = None) -> str:
        job_id = job_id or new_id()
        self.conn.execute("INSERT OR REPLACE INTO import_jobs VALUES(?,?,?)", (job_id, utcnow(), json.dumps(payload, default=str)))
        return job_id

    def load_job(self, job_id):
        r = self.conn.execute("SELECT payload FROM import_jobs WHERE id=?", (job_id,)).fetchone()
        return json.loads(r[0]) if r else None

    def delete_job(self, job_id):
        self.conn.execute("DELETE FROM import_jobs WHERE id=?", (job_id,))

    # ---------------------------------------------------------- backups

    def _backup_lock(self):
        self.cfg.backup_dir.mkdir(parents=True, exist_ok=True)
        return open(self.cfg.backup_dir / ".lock", "w")

    def ensure_daily_backup(self, today: date | None = None):
        """A copy before the first change of each day."""
        today = today or date.today()
        prefix = f"daily-{today.isoformat()}"
        bdir = self.cfg.backup_dir
        if bdir.exists() and any(p.name.startswith(prefix) for p in bdir.glob("*.db")):
            return None
        with self._lock, self._backup_lock() as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            if any(p.name.startswith(prefix) for p in bdir.glob("*.db")):
                return None
            path = self.backup("daily", stamp=today.isoformat())
            self.purge()
            return path

    def backup(self, reason: str, stamp: str | None = None) -> Path:
        self.cfg.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = self.cfg.backup_dir / f"{reason}-{stamp}-v{__version__}.db"
        n = 1
        while dest.exists():
            n += 1
            dest = self.cfg.backup_dir / f"{reason}-{stamp}-{n}-v{__version__}.db"
        tmp = dest.with_suffix(".tmp")
        out = sqlite3.connect(str(tmp))
        try:
            self.conn.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
        finally:
            out.close()
        with open(tmp, "rb") as fh:
            import os
            os.fsync(fh.fileno())
        tmp.rename(dest)
        self.prune_backups()
        return dest

    def list_backups(self) -> list:
        d = self.cfg.backup_dir
        if not d.exists():
            return []
        files = sorted(d.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [{"name": p.name, "bytes": p.stat().st_size,
                 "when": datetime.fromtimestamp(p.stat().st_mtime)} for p in files]

    def prune_backups(self):
        files = sorted(self.cfg.backup_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[self.cfg.backup_keep:]:
            p.unlink(missing_ok=True)

    def restore_backup(self, name: str):
        src_path = self.cfg.backup_dir / Path(name).name
        if not src_path.exists():
            raise FileNotFoundError(name)
        src = sqlite3.connect(str(src_path))
        try:
            r = src.execute("PRAGMA quick_check").fetchone()[0]
            if r != "ok":
                raise DataError(f"That backup is damaged ({r}).")
            v = src.execute("PRAGMA user_version").fetchone()[0]
            if v > SCHEMA_VERSION:
                raise DataError("That backup is from a newer version of Glovebox.")
            self.backup("pre-restore")
            src.backup(self.conn)
        finally:
            src.close()
        self.migrate(backup_first=False)

    # ---------------------------------------------------------- housekeeping

    def purge(self):
        """Remove things deleted more than 30 days ago (undo has expired by then)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=PURGE_AFTER_DAYS)).replace(microsecond=0).isoformat()
        c = self.conn
        gone_cars = [r[0] for r in c.execute("SELECT id FROM cars WHERE deleted_at < ?", (cutoff,))]
        files, old_scan_ids = [], []
        c.execute("BEGIN IMMEDIATE")
        try:
            for cid in gone_cars:
                c.execute("UPDATE visits SET deleted_at=? WHERE car_id=? AND deleted_at IS NULL", (cutoff, cid))
                for t in ("readings", "fillups", "reminders"):
                    c.execute(f"DELETE FROM {t} WHERE car_id=?", (cid,))
                c.execute("DELETE FROM cars WHERE id=?", (cid,))
            gone_visits = [r[0] for r in c.execute("SELECT id FROM visits WHERE deleted_at <= ?", (cutoff,))]
            for vid in gone_visits:
                c.execute("UPDATE photos SET deleted_at=? WHERE visit_id=? AND deleted_at IS NULL", (cutoff, vid))
                c.execute("DELETE FROM items WHERE visit_id=?", (vid,))
                c.execute("DELETE FROM visits WHERE id=?", (vid,))
            for r in c.execute("SELECT filename, thumb FROM photos WHERE deleted_at <= ?", (cutoff,)).fetchall():
                files += [r[0], r[1]]
            c.execute("DELETE FROM photos WHERE deleted_at <= ?", (cutoff,))
            for t in ("readings", "fillups", "reminders"):
                c.execute(f"DELETE FROM {t} WHERE deleted_at < ?", (cutoff,))
            c.execute("DELETE FROM undo WHERE created_at < ?", (cutoff,))
            day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
            c.execute("DELETE FROM import_jobs WHERE created_at < ?", (day_ago,))
            old_scans = c.execute("SELECT id, files FROM scans WHERE created_at < ? AND status IN ('saved','discarded','failed','ready')",
                                  (cutoff,)).fetchall()
            kept = {r[0] for r in c.execute("SELECT id FROM photos")}
            for sid, fjson in old_scans:
                for f in json.loads(fjson or "[]"):
                    if f["id"] not in kept:  # a photo nobody saved with a visit
                        files += [f.get("filename"), f.get("thumb")]
                c.execute("DELETE FROM scans WHERE id=?", (sid,))
            old_scan_ids = [r[0] for r in old_scans]
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        for f in files:
            if f:
                (self.cfg.photo_dir / Path(f).name).unlink(missing_ok=True)
        for sid in old_scan_ids:
            shutil.rmtree(self.cfg.data_dir / "scans" / sid, ignore_errors=True)

    # ---------------------------------------------------------- export

    def export_data(self) -> dict:
        def rows(table, where="deleted_at IS NULL"):
            out = []
            for r in self.conn.execute(f"SELECT * FROM {table}" + (f" WHERE {where}" if where else "")):
                d = typed(r)
                out.append({k: (str(v) if isinstance(v, (Decimal, date)) else v) for k, v in d.items()})
            return out
        live_visits = {r["id"] for r in rows("visits")}
        items = [i for i in rows("items", "") if i["visit_id"] in live_visits]
        photos = [p for p in rows("photos") if p["visit_id"] in live_visits]
        for p in photos:
            p.pop("scan_json", None) if p.get("scan_json") is None else None
        return {
            "app": "glovebox", "version": __version__, "schema_version": SCHEMA_VERSION,
            "exported_at": utcnow(), "settings": self.settings(),
            "data": {"categories": rows("categories", ""), "cars": rows("cars"), "visits": rows("visits"),
                     "items": items, "readings": rows("readings"), "fillups": rows("fillups"),
                     "reminders": rows("reminders"), "photos": photos},
        }

    def add_starter_reminders(self, w: Writer, car_id: str, start_date=None, start_odometer=None):
        cats = {c["name"]: c["id"] for c in self.categories()}
        for name, cat, dist, months in STARTER_REMINDERS:
            w.insert("reminders", {"car_id": car_id, "name": name, "category_id": cats.get(cat),
                                   "every_distance": dist, "every_months": months})

    def link_reminder(self, w: Writer, reminder: dict):
        """Point existing unlinked items on the same car at a new reminder when they clearly match."""
        rems = [typed(r) for r in self.conn.execute("SELECT * FROM reminders WHERE car_id=? AND deleted_at IS NULL", (reminder["car_id"],))]
        rows = self.conn.execute(
            "SELECT items.id, items.category_id, items.description FROM items JOIN visits ON visits.id=items.visit_id "
            "WHERE visits.car_id=? AND visits.deleted_at IS NULL AND items.reminder_id IS NULL", (reminder["car_id"],)).fetchall()
        for r in rows:
            m = logic.auto_reminder(r["category_id"], r["description"], rems)
            if m and m["id"] == reminder["id"]:
                w.update("items", r["id"], {"reminder_id": reminder["id"]})
