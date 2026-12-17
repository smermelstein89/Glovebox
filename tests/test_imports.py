from datetime import date
from decimal import Decimal as D

from glovebox import imports

TODAY = date(2026, 11, 29)


def test_detect_delimiters():
    assert imports.detect_delimiter("date\tcar\tcost\n2025-01-01\tCR-V\t10") == "\t"
    assert imports.detect_delimiter("date,car,cost\n2025-01-01,CR-V,10") == ","
    assert imports.detect_delimiter("date;car;cost\n2025-01-01;CR-V;10,50") == ";"


def test_header_aliases_ignore_case_and_punctuation():
    mapping, unknown = imports.map_headers(["Service Date", "Vehicle", "MILEAGE", "Work Done", "Price ($)", "Mood"])
    assert mapping == {0: "date", 1: "car", 2: "odometer", 3: "description", 4: "cost"}
    assert unknown == ["Mood"]


def test_header_overrides():
    mapping, unknown = imports.map_headers(["When", "Thing", "Mood"], {"1": "description", "2": "notes", "0": ""})
    assert mapping == {1: "description", 2: "notes"}
    assert unknown == ["When"]


PASTE = (
    "Date\tCar\tOdometer\tShop\tWork\tCost\n"
    "7/15/2025\tCR-V\t40,100\tValley Auto\tOil change\t$69.95\n"
    "7/15/2025\tCR-V\t40,100\tValley Auto\tTire rotation\t$25.00\n"
    "\n"
    "Aug 2, 2025\tCR-V\t40512.4\tShell\t\t48.30\n"
    "Total\t\t\t\t\t$143.25\n"
    "13/45/2025\tCR-V\t\t\tWipers\tabc\n"
)


def test_parse_paste_end_to_end():
    headers, body, delim = imports.parse_table(PASTE)
    assert delim == "\t"
    assert [n for n, _ in body] == [2, 3, 5, 6, 7]  # blank row 4 dropped, row numbers kept
    mapping, _ = imports.map_headers(headers)
    rows = imports.parse_rows(headers, body, mapping, TODAY)
    assert rows[0]["date"] == date(2025, 7, 15) and rows[0]["odometer"] == D("40100.00") and rows[0]["cost"] == D("69.95")
    assert rows[2]["odometer"] == D("40512.40")
    assert rows[3]["skip_reason"]                      # the Total row
    bad = rows[4]
    assert bad["row"] == 7 and len(bad["errors"]) == 2  # bad date and bad cost, both reported
    groups = imports.group_rows(rows)
    assert len(groups) == 2 and len(groups[0]["rows"]) == 2  # two lines -> one visit


def test_quoted_csv_and_kinds():
    text = 'type,car,date,odometer,gallons,cost,description\n' \
           'fuel,CR-V,2025-08-02,"40,512",13.212,"$48.30",\n' \
           'mileage,CR-V,2025-09-01,41200,,,\n' \
           'oops,CR-V,2025-09-01,41200,,,\n'
    headers, body, _ = imports.parse_table(text)
    mapping, _ = imports.map_headers(headers)
    rows = imports.parse_rows(headers, body, mapping, TODAY)
    assert rows[0]["kind"] == "fuel" and rows[0]["gallons"] == D("13.212") and rows[0]["odometer"] == D("40512")
    assert rows[1]["kind"] == "mileage" and not rows[1]["errors"]
    assert any("service, fuel or mileage" in e for e in rows[2]["errors"])


def test_missing_car_uses_default():
    headers, body, _ = imports.parse_table("date,work\n2025-01-02,Oil change\n")
    mapping, _ = imports.map_headers(headers)
    assert imports.parse_rows(headers, body, mapping, TODAY)[0]["errors"]
    assert not imports.parse_rows(headers, body, mapping, TODAY, default_car="CR-V")[0]["errors"]


def test_future_dates_rejected():
    headers, body, _ = imports.parse_table("date,car,work\n2030-01-02,CR-V,Oil\n")
    mapping, _ = imports.map_headers(headers)
    assert "future" in imports.parse_rows(headers, body, mapping, TODAY)[0]["errors"][0]


def test_duplicate_keys_normalise_shop_names():
    a = imports.visit_key("c", date(2025, 7, 15), D("40100"), "Valley Auto")
    b = imports.visit_key("c", date(2025, 7, 15), D("40100.00"), "valley auto!")
    assert a == b


def test_validate_export():
    assert imports.validate_export({"app": "other"})
    assert imports.validate_export({"app": "glovebox", "data": {"cars": [{"id": "x"}]}})
    assert not imports.validate_export({"app": "glovebox", "data": {"cars": [{"id": "x", "nickname": "A"}]}})
    assert imports.migrate_export({"app": "glovebox"})["schema_version"] == 1
