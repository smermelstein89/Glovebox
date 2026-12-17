"""Optional sample data, marked so it can be cleared in one tap."""
from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from . import logic


def load(store, w, today: date):
    rnd = random.Random(7)
    cats = {c["name"]: c["id"] for c in store.categories()}
    cars = [
        {"nickname": "Sample CR-V", "year": 2019, "make": "Honda", "model": "CR-V", "trim": "EX", "start": 30200, "per_day": 31},
        {"nickname": "Sample F-150", "year": 2015, "make": "Ford", "model": "F-150", "trim": "XLT", "start": 88400, "per_day": 22},
    ]
    for c in cars:
        start, per_day = c.pop("start"), c.pop("per_day")
        cid = w.insert("cars", dict(c, is_sample=1))
        store.add_starter_reminders(w, cid)
        first = today - timedelta(days=420)
        odo = lambda d: Decimal(start + per_day * (d - first).days)
        for k in range(0, 420, 35):
            d = first + timedelta(days=k)
            w.insert("readings", {"car_id": cid, "date": d, "odometer": odo(d) + rnd.randint(-40, 40)})
        jobs = [
            (20, "Valley Auto Care", [("Oil & filter", "Synthetic oil & filter change", "74.95"), ("Tires & wheels", "Tire rotation", "25.00")], "107.12"),
            (30, "DIY", [("Wipers & lights", "Wiper blades", "38.40")], None),
            (180, "Valley Auto Care", [("Oil & filter", "Synthetic oil & filter change", "74.95"), ("Filters", "Cabin air filter", "42.00")], "125.40"),
            (70, "DMV", [("Inspection & registration", "Registration renewal", "96.00")], None),
            (300, "Brake Masters", [("Brakes", "Front pads and rotors", "389.00"), ("Fluids", "Brake fluid flush", "99.00")], "521.55"),
            (345, "Valley Auto Care", [("Oil & filter", "Synthetic oil & filter change", "79.95"), ("Tires & wheels", "Tire rotation", "25.00")], "112.48"),
        ]
        car_rems = [r for r in store.conn.execute("SELECT * FROM reminders WHERE car_id=?", (cid,)).fetchall()]
        car_rems = [{"id": r["id"], "name": r["name"], "category_id": r["category_id"]} for r in car_rems]
        for day, shop, items, total in jobs:
            d = first + timedelta(days=day)
            vid = w.insert("visits", {"car_id": cid, "date": d, "odometer": odo(d), "shop": shop,
                                      "total": Decimal(total) if total else None, "notes": ""})
            for pos, (cat, desc, cost) in enumerate(items):
                m = logic.auto_reminder(cats.get(cat), desc, car_rems)
                w.insert("items", {"visit_id": vid, "category_id": cats.get(cat), "description": desc,
                                   "cost": Decimal(cost), "reminder_id": m["id"] if m else None, "position": pos})
        for k in range(330, 420, 9):
            d = first + timedelta(days=k)
            gal = Decimal(rnd.randint(10500, 14500)) / 1000
            mpg = Decimal(rnd.randint(2700, 3200) if c["make"] == "Honda" else rnd.randint(1700, 2000)) / 100
            w.insert("fillups", {"car_id": cid, "date": d, "odometer": odo(d), "volume": gal,
                                 "cost": logic.q(gal * Decimal("3.29")), "trip": logic.q(gal * mpg), "full_tank": 1,
                                 "station": rnd.choice(["Shell", "Costco", "Wawa"])})
