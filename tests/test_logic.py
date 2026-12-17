"""Every calculation, checked against the worked examples in the design brief (LOG.md)."""
from datetime import date
from decimal import Decimal as D

import pytest

from glovebox import logic

CAR = {"id": "c1", "purchase_date": None, "purchase_odometer": None}
TODAY = date(2026, 11, 29)


def pts(*pairs):
    return [{"date": d, "odometer": D(o), "source": "reading", "id": f"r{i}"} for i, (d, o) in enumerate(pairs)]


# ------------------------------------------------------------------ brief: odometer, pace, estimate

def test_current_odometer_is_highest_reading():
    p = pts((date(2026, 9, 1), 41200), (date(2026, 11, 1), 42950))
    assert logic.current_odometer(p)["odometer"] == D("42950")


def test_pace_worked_example():
    # (42,950 - 38,000) / 184 days = 26.9 mi/day, about 820 a month
    p = pts((date(2026, 5, 1), 38000), (date(2026, 11, 1), 42950))
    pace = logic.pace(p, TODAY)
    assert pace["days"] == 184
    assert round(pace["per_day"], 1) == D("26.9")
    assert round(pace["per_month"]) == 819


def test_estimate_worked_example():
    # 42,950 + 26.9 x 28 days = about 43,700
    p = pts((date(2026, 5, 1), 38000), (date(2026, 11, 1), 42950))
    est = logic.estimated_odometer(p, logic.pace(p, TODAY), TODAY)
    assert est["days_since"] == 28
    assert est["odometer"] == D("43703")
    assert est["estimated"]


def test_pace_needs_two_weeks_and_ignores_old_readings():
    assert logic.pace(pts((date(2026, 11, 20), 100), (date(2026, 11, 25), 300)), TODAY) is None
    p = pts((date(2020, 1, 1), 0), (date(2026, 1, 1), 10000), (date(2026, 11, 1), 13040))
    assert logic.pace(p, TODAY)["start"]["odometer"] == D("10000")  # 2020 reading is outside the year window


def test_estimate_never_below_highest_reading():
    p = pts((date(2026, 1, 1), 1000), (date(2026, 6, 1), 900))  # a typo lower later
    est = logic.estimated_odometer(p, None, TODAY)
    assert est["odometer"] == D("1000")


# ------------------------------------------------------------------ brief: reminders

OIL = {"id": "r1", "every_distance": D("5000"), "every_months": 6, "start_date": None, "start_odometer": None}


def test_due_worked_example():
    # Oil last at 40,100 on Jul 15, every 5,000 mi or 6 months
    last = logic.reminder_last_done(OIL, [{"date": date(2026, 7, 15), "odometer": D("40100"), "visit_id": "v"}])
    pace = {"per_day": D("26.9")}
    due = logic.reminder_due(OIL, last, D("43703"), pace, TODAY)
    assert due["due_odometer"] == D("45100")
    assert due["distance_left"] == D("1397")
    assert due["due_date"] == date(2027, 1, 15)
    assert due["est_date"] == date(2027, 1, 20)  # 1,397 / 26.9 = 52 days
    assert due["due_by"] == date(2027, 1, 15)     # the date comes first
    assert due["status"] == "ok"
    assert logic.due_summary(due, "mi") == "1,397 mi left · by Jan 15, 2027"


@pytest.mark.parametrize("odo,today,status", [
    (D("45200"), TODAY, "overdue"),                  # past the distance
    (D("44700"), TODAY, "soon"),                     # within 500 (10% of 5,000)
    (D("41000"), date(2027, 1, 1), "soon"),          # within 30 days of the date
    (D("41000"), date(2027, 1, 16), "overdue"),      # past the date
])
def test_due_status(odo, today, status):
    last = {"date": date(2026, 7, 15), "odometer": D("40100"), "source": "visit"}
    assert logic.reminder_due(OIL, last, odo, None, today)["status"] == status


def test_due_soon_minimum_distance():
    r = dict(OIL, every_distance=D("2000"), every_months=None)  # 10% = 200, but at least 300
    last = {"date": date(2026, 7, 15), "odometer": D("40000"), "source": "visit"}
    assert logic.reminder_due(r, last, D("41750"), None, TODAY)["status"] == "soon"


def test_unknown_until_a_start_exists():
    assert logic.reminder_due(OIL, None, D("40000"), None, TODAY)["status"] == "unknown"


def test_last_done_prefers_newer_start_point():
    r = dict(OIL, start_date=date(2026, 10, 1), start_odometer=D("43000"))
    last = logic.reminder_last_done(r, [{"date": date(2026, 7, 15), "odometer": D("40100"), "visit_id": "v"}])
    assert last["source"] == "start" and last["odometer"] == D("43000")


def test_sorting_puts_overdue_first():
    rows = [{"status": "ok", "due_by": date(2027, 1, 1), "fraction": D("0.2")},
            {"status": "overdue", "due_by": date(2026, 1, 1), "fraction": D("1.2")},
            {"status": "soon", "due_by": date(2026, 12, 20), "fraction": D("0.9")}]
    assert [r["status"] for r in sorted(rows, key=logic.reminder_sort_key)] == ["overdue", "soon", "ok"]


def test_auto_reminder_matching():
    rems = [{"id": "oil", "name": "Oil & filter change", "category_id": "c-oil"},
            {"id": "eng", "name": "Engine air filter", "category_id": "c-filt"},
            {"id": "cab", "name": "Cabin air filter", "category_id": "c-filt"}]
    assert logic.auto_reminder("c-oil", "Synthetic oil", rems)["id"] == "oil"
    assert logic.auto_reminder("c-filt", "Cabin air filter", rems)["id"] == "cab"
    assert logic.auto_reminder("c-filt", "air filter", rems) is None  # ambiguous: leave it
    assert logic.auto_reminder(None, "engine air filter replaced", rems)["id"] == "eng"


# ------------------------------------------------------------------ brief: money

def test_visit_total():
    items = [{"cost": D("69.95")}, {"cost": D("25.00")}, {"cost": None}]
    assert logic.visit_total(items, None) == (D("94.95"), True)
    assert logic.visit_total(items, D("101.12")) == (D("101.12"), False)
    assert logic.visit_total([{"cost": None}], None) == (None, True)


def test_spend_between():
    rows = [{"date": date(2026, 1, 5), "amount": D("100.10")}, {"date": date(2025, 12, 31), "amount": D("50")},
            {"date": date(2026, 6, 1), "amount": None}]
    total, used = logic.spend_between(rows, date(2026, 1, 1), date(2026, 12, 31))
    assert total == D("100.10") and len(used) == 1


def test_cost_per_mile_worked_example():
    # $1,240 / 9,800 mi = $0.127 (shown as $0.13)
    assert logic.per_distance(D("1240"), D("9800")) == D("0.127")
    assert logic.fmt_money(logic.per_distance(D("1240"), D("9800"))) == "$0.13"
    assert logic.per_distance(D("10"), None) is None


def test_distance_between():
    p = pts((date(2025, 11, 1), 30000), (date(2026, 3, 1), 33000), (date(2026, 11, 1), 39800))
    assert logic.distance_between(p, date(2025, 11, 29), date(2026, 11, 29)) == D("9800")
    assert logic.distance_between(p, date(2027, 1, 1), date(2027, 2, 1)) is None


# ------------------------------------------------------------------ fuel

def test_fuel_economy_trip_and_full_to_full():
    f = [
        {"id": "a", "date": date(2026, 10, 1), "odometer": D("1000"), "volume": D("10"), "trip": None, "full_tank": 1},
        {"id": "b", "date": date(2026, 10, 8), "odometer": D("1150"), "volume": D("4"), "trip": None, "full_tank": 0},
        {"id": "c", "date": date(2026, 10, 15), "odometer": D("1300"), "volume": D("6"), "trip": None, "full_tank": 1},
        {"id": "d", "date": date(2026, 10, 22), "odometer": None, "volume": D("12.5"), "trip": D("362.5"), "full_tank": 1},
    ]
    e = logic.fuel_economy(f)
    assert "a" not in e and "b" not in e
    assert e["c"]["value"] == D("30.00")   # 300 mi / (4 + 6) gal
    assert e["d"]["value"] == D("29.00")   # 362.5 / 12.5
    avg = logic.average_economy(e)
    assert avg["value"] == D("29.44")      # 662.5 / 22.5


def test_metric_economy():
    f = [{"id": "x", "date": date(2026, 1, 1), "odometer": None, "volume": D("40"), "trip": D("500"), "full_tank": 1}]
    assert logic.fuel_economy(f, "km", "L")["x"]["value"] == D("8.00")  # L/100 km
    assert logic.economy_unit("km", "L") == "L/100 km"


# ------------------------------------------------------------------ parsing and formatting

@pytest.mark.parametrize("text,expected", [
    ("1234.5", D("1234.50")), ("$1,234.56", D("1234.56")), (" 42,950 ", D("42950.00")), ("12,5", D("12.50")),
    ("1.234,56", D("1234.56")), ("312.47 mi", D("312.47")), ("", None), (None, None), ("0", D("0.00")),
])
def test_parse_decimal(text, expected):
    assert logic.parse_decimal(text) == expected


def test_parse_decimal_rejects():
    with pytest.raises(ValueError):
        logic.parse_decimal("abc")
    with pytest.raises(ValueError):
        logic.parse_decimal("-5")
    assert logic.parse_decimal("12.4375", logic.MILLI) == D("12.438")


@pytest.mark.parametrize("text,expected", [
    ("2025-11-03", date(2025, 11, 3)), ("11/3/2025", date(2025, 11, 3)), ("11/3/25", date(2025, 11, 3)),
    ("Nov 3, 2025", date(2025, 11, 3)), ("3 November 2025", date(2025, 11, 3)), ("November 3rd 2025", date(2025, 11, 3)),
    ("2025/11/03", date(2025, 11, 3)), ("45964", date(2025, 11, 3)), ("today", TODAY), ("", None),
])
def test_parse_date(text, expected):
    assert logic.parse_date(text, TODAY) == expected


def test_parse_date_rejects():
    for bad in ("13/45/2025", "soon", "2025-02-30"):
        with pytest.raises(ValueError):
            logic.parse_date(bad, TODAY)


def test_add_months_end_of_month():
    assert logic.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert logic.add_months(date(2026, 7, 15), 6) == date(2027, 1, 15)


def test_formatting():
    assert logic.fmt_num(D("42950.00")) == "42,950"
    assert logic.fmt_num(D("312.40")) == "312.4"
    assert logic.fmt_money(D("1240")) == "$1,240.00"
    assert logic.fmt_money(D("1240.5"), "EUR", cents=False) == "€1,241"


def test_quick_picks_due_first_then_frequent():
    hist = [{"category_id": "oil", "description": "Oil change", "date": TODAY}] * 3 + \
           [{"category_id": "tire", "description": "Tire rotation", "date": TODAY}]
    due = [{"category_id": "brake", "name": "Brake fluid", "reminder_id": "r"}]
    picks = logic.quick_picks(hist, due, {})
    assert [p["label"] for p in picks] == ["Brake fluid", "Oil change", "Tire rotation"]
