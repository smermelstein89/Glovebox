"""Pure import parsing: pasted tables, CSV text and the app's own JSON export.

Nothing here touches the database. web.py turns the plan into writes only
after the preview is confirmed.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date

from . import logic

# Field -> header aliases (compared after logic.norm_key).
FIELDS = {
    "type": ["type", "entrytype", "kind", "record", "recordtype"],
    "car": ["car", "vehicle", "auto", "nickname", "carname"],
    "date": ["date", "servicedate", "day", "when", "dateofservice", "invoicedate"],
    "odometer": ["odometer", "mileage", "miles", "odo", "km", "kilometres", "kilometers", "odometerreading"],
    "shop": ["shop", "vendor", "where", "garage", "station", "place", "mechanic", "dealer", "location"],
    "category": ["category", "typeofwork", "worktype", "group", "system"],
    "description": ["description", "work", "service", "item", "what", "details", "workdone", "job", "task", "summary"],
    "cost": ["cost", "price", "amount", "itemcost", "linetotal", "charge", "paid"],
    "visit_total": ["total", "visittotal", "invoicetotal", "receipttotal", "grandtotal", "totalcost"],
    "gallons": ["gallons", "gal", "volume", "litres", "liters", "fuel", "fuelamount", "qty", "quantity"],
    "trip": ["trip", "tripmiles", "tankmiles", "milesontank", "range", "distanceontank", "tripodometer"],
    "notes": ["notes", "note", "comments", "comment", "memo", "remarks"],
}
FIELD_LABELS = {
    "type": "Type (service, fuel, mileage)", "car": "Car", "date": "Date", "odometer": "Odometer",
    "shop": "Shop or station", "category": "Category", "description": "Work done", "cost": "Cost",
    "visit_total": "Receipt total", "gallons": "Fuel amount", "trip": "Distance on this tank", "notes": "Notes",
}
TEMPLATE_HEADERS = ["type", "car", "date", "odometer", "shop", "category", "description", "cost",
                    "visit_total", "gallons", "trip", "notes"]
TEMPLATE_EXAMPLE = [
    ["service", "CR-V", "2025-07-15", "40100", "Valley Auto", "Oil & filter", "Synthetic 0W-20 oil change", "69.95", "", "", "", ""],
    ["service", "CR-V", "2025-07-15", "40100", "Valley Auto", "Tires & wheels", "Tire rotation", "25.00", "", "", "", ""],
    ["fuel", "CR-V", "2025-08-02", "40512.4", "Shell", "", "", "48.30", "", "13.212", "402.6", ""],
    ["mileage", "CR-V", "2025-09-01", "41200", "", "", "", "", "", "", "", "From the dash"],
]
SUMMARY_WORDS = re.compile(r"^(sub)?(total|totals|sum|average|avg|mean|grandtotal)\b", re.I)
KINDS = {"service": "service", "repair": "service", "maintenance": "service", "visit": "service",
         "fuel": "fuel", "gas": "fuel", "fillup": "fuel", "fill": "fuel",
         "mileage": "mileage", "odometer": "mileage", "reading": "mileage"}


def detect_delimiter(text: str) -> str:
    lines = [l for l in text.splitlines() if l.strip()][:20]
    if not lines:
        return ","
    best, best_score = ",", -1
    for d in ("\t", ",", ";"):
        counts = [len(next(csv.reader([l], delimiter=d))) for l in lines]
        # Prefer the delimiter that splits most lines into the same many columns.
        common = max(set(counts), key=counts.count)
        score = (counts.count(common) if common > 1 else 0) * 100 + common
        if score > best_score:
            best, best_score = d, score
    return best


def parse_table(text: str):
    """-> (headers, [(row_number, cells)]); blank rows dropped. Row 1 is the header."""
    text = text.lstrip("﻿")
    delim = detect_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = list(reader)
    while rows and not any(c.strip() for c in rows[0]):
        rows.pop(0)
    if not rows:
        return [], [], delim
    headers = [h.strip() for h in rows[0]]
    body = []
    for n, r in enumerate(rows[1:], start=2):
        if any(c.strip() for c in r):
            body.append((n, [c.strip() for c in r]))
    return headers, body, delim


def map_headers(headers: list, overrides: dict | None = None):
    """-> ({column_index: field}, [unknown headers]). overrides: {index: field or ''}."""
    alias = {}
    for f, names in FIELDS.items():
        for n in names:
            alias.setdefault(n, f)
    mapping, unknown, used = {}, [], set()
    for i, h in enumerate(headers):
        f = alias.get(logic.norm_key(h))
        if f and f not in used:
            mapping[i] = f
            used.add(f)
        elif h:
            unknown.append(h)
    for i, f in (overrides or {}).items():
        i = int(i)
        for k in [k for k, v in mapping.items() if v == f and k != i]:
            del mapping[k]
        if f:
            mapping[i] = f
        else:
            mapping.pop(i, None)
    unknown = [h for i, h in enumerate(headers) if h and i not in mapping]
    return mapping, unknown


def is_summary_row(cells: list) -> bool:
    first = next((c for c in cells if c.strip()), "")
    return bool(SUMMARY_WORDS.match(logic.norm_key(first)))


def parse_rows(headers, body, mapping, today: date, default_car: str = ""):
    """Validate each row -> list of dicts with 'errors' and 'skip_reason'."""
    out = []
    for n, cells in body:
        get = lambda f: next((cells[i] for i, v in mapping.items() if v == f and i < len(cells)), "")
        row = {"row": n, "errors": [], "skip_reason": None}
        if is_summary_row(cells):
            row["skip_reason"] = "Looks like a total or summary row"
            out.append(row)
            continue
        kind_raw = logic.norm_key(get("type"))
        row["kind"] = KINDS.get(kind_raw, "service" if not kind_raw else None)
        if row["kind"] is None:
            row["errors"].append(f"Type '{get('type')}' should be service, fuel or mileage")
            row["kind"] = "service"
        row["car"] = get("car") or default_car
        for f, places in (("odometer", logic.CENT), ("cost", logic.CENT), ("visit_total", logic.CENT),
                          ("gallons", logic.MILLI), ("trip", logic.CENT)):
            try:
                row[f] = logic.parse_decimal(get(f), places)
            except ValueError:
                row[f] = None
                row["errors"].append(f"{FIELD_LABELS[f]} '{get(f)}' isn't a number")
        try:
            row["date"] = logic.parse_date(get("date"), today)
        except ValueError:
            row["date"] = None
            row["errors"].append(f"Date '{get('date')}' isn't a date I recognise (try 2025-11-03)")
        if row["date"] is None and not any("Date" in e for e in row["errors"]):
            row["errors"].append("Date is missing")
        if row["date"] and row["date"] > today:
            row["errors"].append("Date is in the future")
        for f in ("shop", "category", "description", "notes"):
            row[f] = get(f)
        if not row["car"]:
            row["errors"].append("Car is missing (add a Car column or pick a car for every row)")
        if row["kind"] == "mileage" and row["odometer"] is None:
            row["errors"].append("Mileage rows need an odometer reading")
        if row["kind"] == "service" and not (row["description"] or row["category"] or row["cost"] is not None or row["visit_total"] is not None):
            row["errors"].append("Service rows need the work done, a category or a cost")
        out.append(row)
    return out


def visit_key(car_id, d, odometer, shop) -> tuple:
    """Duplicate key for a shop visit: car + date + odometer + shop name."""
    return (car_id, d.isoformat() if d else "", str(logic.q(odometer)) if odometer is not None else "", logic.norm_key(shop))


def simple_key(kind, car_id, d, odometer) -> tuple:
    """Duplicate key for fuel and mileage rows: kind + car + date + odometer."""
    return (kind, car_id, d.isoformat() if d else "", str(logic.q(odometer)) if odometer is not None else "")


def group_rows(rows: list) -> list:
    """Service rows on the same car, date, odometer and shop become one visit."""
    groups, index = [], {}
    for r in rows:
        if r["skip_reason"] or r["errors"]:
            continue
        if r["kind"] != "service":
            groups.append({"kind": r["kind"], "rows": [r]})
            continue
        k = (logic.norm_key(r["car"]), r["date"], r["odometer"], logic.norm_key(r["shop"]))
        if k not in index:
            index[k] = {"kind": "service", "rows": []}
            groups.append(index[k])
        index[k]["rows"].append(r)
    return groups


def migrate_export(data: dict) -> dict:
    """Bring an export from any older schema up to the current one.

    Schema 1 is the first; future versions add steps here, in order.
    """
    v = int(data.get("schema_version") or 1)
    # if v < 2: ... convert ...; v = 2
    data["schema_version"] = v
    return data


def validate_export(data) -> list:
    errors = []
    if not isinstance(data, dict) or data.get("app") != "glovebox":
        return ["This isn't a Glovebox export (it should start with \"app\": \"glovebox\")."]
    d = data.get("data")
    if not isinstance(d, dict):
        return ["The export has no data section."]
    for key in ("cars", "visits", "items", "readings", "fillups", "reminders", "categories"):
        if key in d and not isinstance(d[key], list):
            errors.append(f"'{key}' should be a list.")
    for n, c in enumerate(d.get("cars", []), 1):
        if not c.get("id") or not c.get("nickname"):
            errors.append(f"Car {n} needs an id and a nickname.")
    return errors
