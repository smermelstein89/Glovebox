"""The numbers every page shows, computed from one storage snapshot. Pure: no I/O."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from . import logic


class Garage:
    def __init__(self, snap: dict, settings: dict, today: date):
        self.snap = snap
        self.settings = settings
        self.today = today
        self.du = settings.get("distance_unit", "mi")
        self.vu = settings.get("volume_unit", "gal")
        self.currency = settings.get("currency", "USD")
        self.cars_all = snap["cars"]
        self.cars = [c for c in self.cars_all if not c.get("archived")]
        self.car_by_id = {c["id"]: c for c in self.cars_all}
        self.cats = {c["id"]: c["name"] for c in snap["categories"]}
        self.visits = snap["visits"]
        self.visit_by_id = {v["id"]: v for v in self.visits}
        self.readings = snap["readings"]
        self.fillups = snap["fillups"]
        self.reminders = snap["reminders"]
        self._cache = {}

    def _memo(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    # ------------------------------------------------------------ odometer
    def points(self, car_id):
        car = self.car_by_id[car_id]
        return self._memo(("pts", car_id), lambda: logic.odometer_points(car, self.visits, self.readings, self.fillups))

    def odometer(self, car_id):
        return logic.current_odometer(self.points(car_id), self.car_by_id[car_id])

    def pace(self, car_id):
        return self._memo(("pace", car_id), lambda: logic.pace(self.points(car_id), self.today))

    def estimate(self, car_id):
        return self._memo(("est", car_id), lambda: logic.estimated_odometer(self.points(car_id), self.pace(car_id), self.today))

    # ------------------------------------------------------------ reminders
    def linked(self, reminder_id):
        out = []
        for v in self.visits:
            for i in v["items"]:
                if i.get("reminder_id") == reminder_id:
                    out.append({"date": v["date"], "odometer": v["odometer"], "visit_id": v["id"]})
        return out

    def due(self, reminder):
        def calc():
            last = logic.reminder_last_done(reminder, self.linked(reminder["id"]))
            est = self.estimate(reminder["car_id"])
            return logic.reminder_due(reminder, last, est["odometer"] if est else None,
                                      self.pace(reminder["car_id"]), self.today)
        return self._memo(("due", reminder["id"]), calc)

    def car_reminders(self, car_id=None):
        rows = [{"r": r, "due": self.due(r), "car": self.car_by_id[r["car_id"]]}
                for r in self.reminders
                if (car_id is None or r["car_id"] == car_id) and not self.car_by_id[r["car_id"]].get("archived")]
        rows.sort(key=lambda x: logic.reminder_sort_key(x["due"]))
        return rows

    def attention(self):
        return [x for x in self.car_reminders() if x["due"]["status"] in ("overdue", "soon")]

    # ------------------------------------------------------------ history
    def entries(self):
        """One list of everything logged: work, fill-ups and mileage updates."""
        econ = self.economy()
        out = []
        for v in self.visits:
            names = [i.get("description") or self.cats.get(i.get("category_id"), "") for i in v["items"]]
            names = [n for n in names if n]
            title = ", ".join(names) or "Shop visit"
            cats = {i.get("category_id") for i in v["items"]}
            out.append({"kind": "service", "id": v["id"], "car_id": v["car_id"], "date": v["date"],
                        "odometer": v["odometer"], "title": title, "shop": v.get("shop") or "",
                        "amount": v["amount"], "notes": v.get("notes") or "", "categories": cats,
                        "photos": len(v["photos"]), "search": " ".join([title, v.get("shop") or "", v.get("notes") or ""] + [self.cats.get(c, "") for c in cats])})
        for f in self.fillups:
            e = econ.get(f["id"])
            title = "Fill-up" + (f" · {logic.fmt_num(f['volume'], 3)} {self.vu}" if f.get("volume") else "")
            out.append({"kind": "fuel", "id": f["id"], "car_id": f["car_id"], "date": f["date"],
                        "odometer": f["odometer"], "title": title, "shop": f.get("station") or "",
                        "amount": f.get("cost"), "notes": f.get("notes") or "", "categories": set(),
                        "economy": e["value"] if e else None, "photos": 0,
                        "search": " ".join(["fuel gas fill-up", f.get("station") or "", f.get("notes") or ""])})
        for r in self.readings:
            out.append({"kind": "mileage", "id": r["id"], "car_id": r["car_id"], "date": r["date"],
                        "odometer": r["odometer"], "title": "Mileage update", "shop": "", "amount": None,
                        "notes": r.get("notes") or "", "categories": set(), "photos": 0,
                        "search": "mileage odometer " + (r.get("notes") or "")})
        return out

    def recent(self, n=5, car_id=None, kinds=("service",)):
        rows = [e for e in self.entries() if e["kind"] in kinds and (car_id is None or e["car_id"] == car_id)]
        rows.sort(key=lambda e: (e["date"], e["odometer"] or 0), reverse=True)
        return rows[:n]

    # ------------------------------------------------------------ money
    def _car_filter(self, rows, car_id):
        return [r for r in rows if car_id is None or r["car_id"] == car_id]

    def spend(self, start, end, car_id=None, kind="service"):
        src = self.visits if kind == "service" else self.fillups
        return logic.spend_between(self._car_filter(src, car_id), start, end)

    def year_range(self, year):
        return date(year, 1, 1), date(year, 12, 31)

    def last_12(self):
        return self.today - timedelta(days=364), self.today

    def driven(self, start, end, car_id=None):
        """Distance driven in a period, summed over cars."""
        ids = [car_id] if car_id else [c["id"] for c in self.cars_all]
        total, parts = Decimal(0), []
        for cid in ids:
            d = logic.distance_between(self.points(cid), start, end)
            if d:
                total += d
                parts.append((self.car_by_id[cid], d))
        return (total or None), parts

    def spend_by_year(self, car_id=None, kind="service"):
        src = self._car_filter(self.visits if kind == "service" else self.fillups, car_id)
        years = {}
        for r in src:
            if r.get("amount") is not None:
                years[r["date"].year] = years.get(r["date"].year, Decimal(0)) + r["amount"]
        return sorted(years.items(), reverse=True)

    def spend_by_category(self, start, end, car_id=None):
        totals = {}
        for v in self._car_filter(self.visits, car_id):
            if not (start <= v["date"] <= end):
                continue
            costed = [i for i in v["items"] if i.get("cost") is not None]
            for i in costed:
                k = self.cats.get(i.get("category_id"), "Uncategorised")
                totals[k] = totals.get(k, Decimal(0)) + i["cost"]
            rest = (v["amount"] or Decimal(0)) - sum((i["cost"] for i in costed), Decimal(0))
            if rest > 0:  # tax, shop fees, or a total with no per-item costs
                k = "Tax, fees and unsplit totals"
                totals[k] = totals.get(k, Decimal(0)) + rest
        return sorted(totals.items(), key=lambda x: -x[1])

    # ------------------------------------------------------------ fuel
    def economy(self, car_id=None):
        def calc():
            out = {}
            for c in self.cars_all:
                if car_id is None or c["id"] == car_id:
                    out.update(logic.fuel_economy([f for f in self.fillups if f["car_id"] == c["id"]], self.du, self.vu))
            return out
        return self._memo(("econ", car_id), calc)

    def avg_economy(self, car_id=None, start=None, end=None):
        econ = self.economy(car_id)
        if start:
            keep = {f["id"] for f in self.fillups if start <= f["date"] <= end}
            econ = {k: v for k, v in econ.items() if k in keep}
        return logic.average_economy(econ, self.du, self.vu)

    # ------------------------------------------------------------ logging
    def quick_picks(self, car_id):
        hist = []
        for v in sorted(self._car_filter(self.visits, car_id), key=lambda v: v["date"], reverse=True):
            if (self.today - v["date"]).days > 730:
                continue
            for i in v["items"]:
                hist.append({"category_id": i.get("category_id"), "description": i.get("description"), "date": v["date"]})
        due = [{"category_id": x["r"]["category_id"], "name": x["r"]["name"], "reminder_id": x["r"]["id"]}
               for x in self.car_reminders(car_id) if x["due"]["status"] in ("overdue", "soon")]
        return logic.quick_picks(hist, due, self.cats)
