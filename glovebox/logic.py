"""Pure calculations: no files, no database, no Flask.

Amounts are Decimal (money to the cent, distance to the hundredth, fuel volume
to the thousandth). Dates are datetime.date. Records are plain dicts; see
storage.py for the keys each kind carries.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
MILLI = Decimal("0.001")
ZERO = Decimal("0")

DUE_SOON_DAYS = 30
DUE_SOON_FRACTION = Decimal("0.10")
DUE_SOON_MIN_DISTANCE = Decimal("300")
PACE_WINDOW_DAYS = 365
PACE_MIN_DAYS = 14

STATUS_RANK = {"overdue": 0, "soon": 1, "unknown": 2, "ok": 3}
STATUS_WORD = {"overdue": "Overdue", "soon": "Due soon", "ok": "OK", "unknown": "Needs a start"}
# Never colour alone: each status also gets a symbol.
STATUS_SYMBOL = {"overdue": "!", "soon": "▲", "ok": "✓", "unknown": "?"}


# ---------------------------------------------------------------- numbers

def q(value, places: Decimal = CENT) -> Decimal:
    return Decimal(value).quantize(places, rounding=ROUND_HALF_UP)


_NUM_JUNK = re.compile(r"[\s$€£¥₹]|USD|CAD|EUR|GBP|AUD|mi\b|km\b|miles\b|gal\b|gallons\b|l\b", re.I)


def parse_decimal(text, places: Decimal = CENT, allow_negative: bool = False):
    """'$1,234.5' -> Decimal('1234.50'). Blank -> None. Bad -> ValueError."""
    if text is None:
        return None
    if isinstance(text, (int, float, Decimal)):
        raw = str(text)
    else:
        raw = str(text).strip()
    if raw == "":
        return None
    neg = False
    if raw.startswith("(") and raw.endswith(")"):
        neg, raw = True, raw[1:-1]
    raw = _NUM_JUNK.sub("", raw).rstrip("%")
    if raw.startswith("-"):
        neg, raw = True, raw[1:]
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):  # 1.234,56
            raw = raw.replace(".", "").replace(",", ".")
        else:  # 1,234.56
            raw = raw.replace(",", "")
    elif "," in raw:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", raw):
            raw = raw.replace(",", "")
        elif re.fullmatch(r"\d+,\d{1,2}", raw):
            raw = raw.replace(",", ".")
        else:
            raw = raw.replace(",", "")
    if not re.fullmatch(r"\d*\.?\d+|\d+\.", raw):
        raise ValueError("Use a number like 1234.56")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError("Use a number like 1234.56")
    if neg:
        if not allow_negative:
            raise ValueError("Use a number of zero or more")
        value = -value
    return q(value, places)


def fmt_num(value, max_places: int = 2) -> str:
    """42950 -> '42,950'; 312.40 -> '312.4'; None -> ''."""
    if value is None:
        return ""
    v = q(value, Decimal(1).scaleb(-max_places))
    text = f"{v:,.{max_places}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


CURRENCY_SYMBOLS = {"USD": "$", "CAD": "$", "AUD": "$", "NZD": "$", "EUR": "€", "GBP": "£", "MXN": "$"}


def fmt_money(value, currency: str = "USD", cents: bool = True) -> str:
    if value is None:
        return ""
    sym = CURRENCY_SYMBOLS.get(currency, currency + " ")
    v = q(value)
    sign = "-" if v < 0 else ""
    v = abs(v)
    body = f"{v:,.2f}" if cents else f"{q(v, Decimal(1)):,.0f}"
    return f"{sign}{sym}{body}"


# ---------------------------------------------------------------- dates

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_name) if m})
_MONTHS["sept"] = 9


def parse_date(text, today: date | None = None):
    """Common date spellings -> date. Blank -> None. Bad -> ValueError."""
    if text is None:
        return None
    if isinstance(text, datetime):
        return text.date()
    if isinstance(text, date):
        return text
    raw = str(text).strip()
    if raw == "":
        return None
    low = raw.lower()
    if today and low == "today":
        return today
    if today and low == "yesterday":
        return today - timedelta(days=1)
    low = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", low).replace(",", " ")
    low = re.sub(r"\s+", " ", low).strip()
    try:
        m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ t].*)?", low)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})", low)
        if m:  # US order: month/day/year
            y = int(m[3])
            if y < 100:
                y += 2000 if y < 70 else 1900
            return date(y, int(m[1]), int(m[2]))
        m = re.fullmatch(r"([a-z]+)\.? (\d{1,2}) (\d{4})", low)
        if m and m[1] in _MONTHS:
            return date(int(m[3]), _MONTHS[m[1]], int(m[2]))
        m = re.fullmatch(r"(\d{1,2}) ([a-z]+)\.? (\d{4})", low)
        if m and m[2] in _MONTHS:
            return date(int(m[3]), _MONTHS[m[2]], int(m[1]))
        m = re.fullmatch(r"\d{5}(\.\d+)?", low)
        if m and 20000 <= float(low) <= 80000:  # spreadsheet serial day number
            return date(1899, 12, 30) + timedelta(days=int(float(low)))
    except ValueError:
        raise ValueError("That date doesn't exist. Use a date like 2025-11-03 or 11/3/2025")
    raise ValueError("Use a date like 2025-11-03 or 11/3/2025")


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fmt_date(d, with_year: bool = True) -> str:
    if not d:
        return ""
    return f"{calendar.month_abbr[d.month]} {d.day}, {d.year}" if with_year else f"{calendar.month_abbr[d.month]} {d.day}"


def relative_days(d: date, today: date) -> str:
    n = (today - d).days
    if n == 0:
        return "today"
    if n == 1:
        return "yesterday"
    if n == -1:
        return "tomorrow"
    if 1 < n < 45:
        return f"{n} days ago"
    if -45 < n < -1:
        return f"in {-n} days"
    return fmt_date(d)


# ---------------------------------------------------------------- odometer

def odometer_points(car: dict, visits, readings, fillups) -> list:
    """Every (date, odometer, source, id) known for a car, oldest first."""
    pts = []
    if car.get("purchase_date") and car.get("purchase_odometer") is not None:
        pts.append({"date": car["purchase_date"], "odometer": car["purchase_odometer"], "source": "purchase", "id": car["id"]})
    for kind, rows in (("visit", visits), ("reading", readings), ("fillup", fillups)):
        for r in rows:
            if r.get("car_id") == car["id"] and r.get("odometer") is not None and r.get("date"):
                pts.append({"date": r["date"], "odometer": r["odometer"], "source": kind, "id": r["id"]})
    pts.sort(key=lambda p: (p["date"], p["odometer"]))
    return pts


def current_odometer(points, car: dict | None = None):
    """Highest odometer ever recorded for the car (None if nothing yet)."""
    best = None
    for p in points:
        if best is None or p["odometer"] > best["odometer"]:
            best = p
    if best is None and car and car.get("purchase_odometer") is not None:
        return {"odometer": car["purchase_odometer"], "date": car.get("purchase_date"), "source": "purchase", "id": car["id"]}
    return best


def pace(points, today: date):
    """Average distance per day over the last year of readings.

    pace = (newest odometer - oldest odometer in the window) / days between.
    The window is the 365 days before the newest reading; if that covers fewer
    than 30 days, all readings are used. Needs at least 14 days of history.
    """
    if len(points) < 2:
        return None
    newest = max(points, key=lambda p: (p["date"], p["odometer"]))
    window = [p for p in points if (newest["date"] - p["date"]).days <= PACE_WINDOW_DAYS]
    oldest = min(window, key=lambda p: (p["date"], p["odometer"]))
    if (newest["date"] - oldest["date"]).days < 30:
        oldest = min(points, key=lambda p: (p["date"], p["odometer"]))
    days = (newest["date"] - oldest["date"]).days
    if days < PACE_MIN_DAYS:
        return None
    dist = newest["odometer"] - oldest["odometer"]
    if dist <= 0:
        return None
    per_day = dist / days
    return {"per_day": per_day, "per_month": per_day * Decimal("30.44"), "days": days,
            "distance": dist, "start": oldest, "end": newest}


def estimated_odometer(points, pace_info, today: date):
    """Latest reading plus pace x days since it. Never lower than the highest reading."""
    cur = current_odometer(points)
    if cur is None:
        return None
    newest = max(points, key=lambda p: (p["date"], p["odometer"]))
    days_since = max(0, (today - newest["date"]).days)
    est = newest["odometer"]
    if pace_info and days_since:
        est = newest["odometer"] + pace_info["per_day"] * days_since
    est = max(est, cur["odometer"])
    return {"odometer": q(est, Decimal(1)), "from": newest, "days_since": days_since,
            "estimated": bool(pace_info and days_since)}


# ---------------------------------------------------------------- reminders

def reminder_last_done(reminder: dict, linked: list):
    """Latest completion: linked items' visits, or the reminder's own starting point.

    linked = [{'date', 'odometer', 'visit_id'}] for items that reset this reminder.
    """
    best = None
    for x in linked:
        if best is None or (x["date"], x.get("odometer") or ZERO) > (best["date"], best.get("odometer") or ZERO):
            best = {"date": x["date"], "odometer": x.get("odometer"), "source": "visit", "visit_id": x.get("visit_id")}
    start = None
    if reminder.get("start_date") or reminder.get("start_odometer") is not None:
        start = {"date": reminder.get("start_date"), "odometer": reminder.get("start_odometer"), "source": "start", "visit_id": None}
    if best is None:
        return start
    if start and start["date"] and start["date"] > best["date"]:
        return start
    return best


def reminder_due(reminder: dict, last, est_odometer, pace_info, today: date) -> dict:
    """When a reminder is next due, by distance and/or months, whichever is first."""
    every_d = reminder.get("every_distance")
    every_m = reminder.get("every_months")
    out = {"status": "unknown", "last": last, "due_odometer": None, "distance_left": None,
           "due_date": None, "days_left": None, "est_date": None, "due_by": None, "fraction": ZERO}
    if not last:
        return out
    fractions = []
    soon = over = False
    known = False
    if every_d and last.get("odometer") is not None and est_odometer is not None:
        known = True
        out["due_odometer"] = last["odometer"] + every_d
        left = out["due_odometer"] - est_odometer
        out["distance_left"] = left
        fractions.append((est_odometer - last["odometer"]) / every_d)
        if left < 0:
            over = True
        elif left <= max(DUE_SOON_MIN_DISTANCE, every_d * DUE_SOON_FRACTION):
            soon = True
        if pace_info and left > 0:
            out["est_date"] = today + timedelta(days=int((left / pace_info["per_day"]).to_integral_value(ROUND_HALF_UP)))
        elif left <= 0:
            out["est_date"] = today
    if every_m and last.get("date"):
        known = True
        out["due_date"] = add_months(last["date"], int(every_m))
        out["days_left"] = (out["due_date"] - today).days
        span = (out["due_date"] - last["date"]).days or 1
        fractions.append(Decimal((today - last["date"]).days) / span)
        if out["days_left"] < 0:
            over = True
        elif out["days_left"] <= DUE_SOON_DAYS:
            soon = True
    if not known:
        return out
    candidates = [d for d in (out["due_date"], out["est_date"]) if d]
    out["due_by"] = min(candidates) if candidates else None
    out["fraction"] = max(fractions) if fractions else ZERO
    out["status"] = "overdue" if over else "soon" if soon else "ok"
    return out


def reminder_sort_key(due: dict):
    far = date.max
    return (STATUS_RANK[due["status"]], due.get("due_by") or far, -(due.get("fraction") or ZERO))


def due_summary(due: dict, unit: str) -> str:
    """'1,400 mi left · by Jan 15, 2027' style one-liner."""
    if due["status"] == "unknown":
        return "Set when it was last done to start tracking"
    parts = []
    left = due.get("distance_left")
    if left is not None:
        parts.append(f"{fmt_num(-left, 0)} {unit} overdue" if left < 0 else f"{fmt_num(left, 0)} {unit} left")
    if due.get("due_date"):
        dl = due["days_left"]
        parts.append(f"was due {fmt_date(due['due_date'])}" if dl < 0 else f"by {fmt_date(due['due_date'])}")
    return " · ".join(parts)


# ---------------------------------------------------------------- money

def visit_total(items: list, total_override):
    """The receipt total if typed, else the sum of item costs (None if neither)."""
    if total_override is not None:
        return total_override, False
    costs = [i["cost"] for i in items if i.get("cost") is not None]
    if not costs:
        return None, True
    return q(sum(costs, ZERO)), True


def spend_between(entries, start: date, end: date):
    """Sum of 'amount' for entries with start <= date <= end."""
    rows = [e for e in entries if e.get("amount") is not None and start <= e["date"] <= end]
    return q(sum((e["amount"] for e in rows), ZERO)), rows


def distance_between(points, start: date, end: date):
    """Distance driven between two dates, from odometer readings.

    = highest reading on/before end - highest reading before start
      (or the lowest reading in the period if there is none before it).
    """
    before = [p["odometer"] for p in points if p["date"] < start]
    within = [p["odometer"] for p in points if start <= p["date"] <= end]
    if not within:
        return None
    hi = max(within + before)
    lo = max(before) if before else min(within)
    d = hi - lo
    return d if d > 0 else None


def per_distance(amount, distance):
    if amount is None or not distance:
        return None
    return q(amount / distance, Decimal("0.001"))


# ---------------------------------------------------------------- fuel

def fuel_economy(fillups: list, distance_unit: str = "mi", volume_unit: str = "gal") -> dict:
    """Economy for each fill-up that has enough information, keyed by id.

    - With trip distance ("how far on this tank"): trip / volume.
    - Otherwise full-to-full: (odometer - previous full fill-up's odometer)
      / volume of every fill-up since then (partial top-ups included).
    Returns {id: {'distance', 'volume', 'value'}}; value is mpg (mi + gal) or
    L/100 km (km + L), else distance per volume unit.
    """
    out = {}
    last_full = None
    vol_since = ZERO
    for f in sorted(fillups, key=lambda f: (f["date"], f.get("odometer") or ZERO)):
        vol = f.get("volume")
        if f.get("trip") and vol:
            out[f["id"]] = _econ(f["trip"], vol, distance_unit, volume_unit)
        if f.get("odometer") is not None and vol:
            vol_since += vol
            if f.get("full_tank") and last_full is not None and f["id"] not in out:
                dist = f["odometer"] - last_full
                if dist > 0:
                    out[f["id"]] = _econ(dist, vol_since, distance_unit, volume_unit)
        if f.get("full_tank") and f.get("odometer") is not None:
            last_full, vol_since = f["odometer"], ZERO
    return out


def _econ(dist, vol, du, vu):
    if du == "km" and vu == "L":
        value = q(vol * 100 / dist)
    else:
        value = q(dist / vol)
    return {"distance": dist, "volume": vol, "value": value}


def economy_unit(du: str, vu: str) -> str:
    if du == "mi" and vu == "gal":
        return "mpg"
    if du == "km" and vu == "L":
        return "L/100 km"
    return f"{du}/{vu}"


def average_economy(econ: dict, du: str = "mi", vu: str = "gal"):
    """Total distance / total volume across fill-ups with an economy figure."""
    if not econ:
        return None
    dist = sum((e["distance"] for e in econ.values()), ZERO)
    vol = sum((e["volume"] for e in econ.values()), ZERO)
    if not dist or not vol:
        return None
    return _econ(dist, vol, du, vu)


def price_per_volume(cost, volume):
    if cost is None or not volume:
        return None
    return q(cost / volume, MILLI)


# ---------------------------------------------------------------- logging helpers

def quick_picks(history: list, due_items: list, categories: dict, limit: int = 6) -> list:
    """Chips for the log form: due reminders first, then most frequent past items.

    history = [{'category_id', 'description', 'date'}] newest first;
    due_items = [{'category_id', 'name', 'reminder_id'}].
    """
    picks, seen = [], set()
    for d in due_items:
        key = (d["category_id"], (d.get("name") or "").lower())
        if key not in seen:
            seen.add(key)
            picks.append({"label": d["name"], "category_id": d["category_id"], "description": d["name"], "reason": "due"})
    counts = {}
    for i, h in enumerate(history):
        label = (h.get("description") or categories.get(h.get("category_id"), "")).strip()
        if not label:
            continue
        key = (h.get("category_id"), label.lower())
        c = counts.setdefault(key, {"n": 0, "first": i, "label": label, "category_id": h.get("category_id")})
        c["n"] += 1
    for c in sorted(counts.values(), key=lambda c: (-c["n"], c["first"])):
        key = (c["category_id"], c["label"].lower())
        if key in seen:
            continue
        seen.add(key)
        picks.append({"label": c["label"], "category_id": c["category_id"], "description": c["label"], "reason": "often"})
    return picks[:limit]


_GENERIC = {"change", "changes", "replace", "replacement", "service", "check", "inspection", "inspect",
            "fluid", "filter", "filters", "and", "the", "new", "renewal", "flush", "rotation", "rotate"}


def _words(text) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if len(w) > 2}


def auto_reminder(category_id, description, reminders: list):
    """Which reminder a logged item most likely resets (or None if unclear).

    Same category and only one such reminder -> that one. Several in the
    category -> the one whose distinctive name words appear in the
    description ("cabin", "engine air"). No category match -> a reminder
    whose distinctive words all appear in the description.
    """
    desc = _words(description)
    same = [r for r in reminders if category_id and r.get("category_id") == category_id]
    if len(same) == 1:
        return same[0]
    pool = same or reminders
    scored = []
    for r in pool:
        key = _words(r.get("name")) - _GENERIC
        hits = len(key & desc)
        if hits and (same or hits == len(key)):
            scored.append((hits, r))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def norm_key(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def match_by_name(text, rows: list, fields=("name",)):
    """Find a row whose field matches text ignoring case, spaces and punctuation."""
    k = norm_key(text)
    if not k:
        return None
    for r in rows:
        for f in fields:
            if norm_key(r.get(f)) == k:
                return r
    for r in rows:  # looser: one contains the other
        for f in fields:
            v = norm_key(r.get(f))
            if v and len(k) >= 3 and (k in v or v in k):
                return r
    return None


def car_label(car: dict) -> str:
    return car.get("nickname") or " ".join(str(x) for x in (car.get("year"), car.get("make"), car.get("model")) if x) or "Car"
