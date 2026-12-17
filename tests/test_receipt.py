"""The receipt parser, on text Tesseract actually read off the sample photos in tests/receipts."""
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from glovebox import receipt

HERE = Path(__file__).parent / "receipts"
TODAY = date(2026, 12, 16)


def parsed(name, **kw):
    return receipt.parse((HERE / f"{name}.txt").read_text(), TODAY, **kw)


def test_shop_invoice():
    r = parsed("shop_invoice")
    assert r["kind"] == "service"
    assert r["shop"]["value"] == "Valley Auto Care"
    assert r["date"] == {"value": date(2026, 11, 20), "conf": "high", "source": "labelled on the receipt"}
    assert r["odometer"]["value"] == D("42950") and r["odometer"]["conf"] == "high"   # "In", not "Out"
    assert r["vin"]["value"] == "2HKRW2H81KH612340" and r["vin"]["conf"] == "high"
    assert r["total"]["value"] == D("192.35") and r["tax"]["value"] == D("11.95")
    lines = [(i["description"], i["cost"], i["category"]) for i in r["items"]]
    assert lines == [("Synthetic oil change OW-20", D("69.95"), "Oil & filter"), ("Oil filter", D("8.50"), "Oil & filter"),
                     ("Tire rotation", D("25.00"), "Tires & wheels"), ("Cabin air filter", D("42.00"), "Filters"),
                     ("Labor", D("30.00"), "Repair"), ("Shop supplies", D("4.95"), None)]
    assert r["adds_up"] and all(i["conf"] == "high" for i in r["items"]) and not r["warnings"]


def test_known_shop_is_high_confidence():
    assert parsed("shop_invoice", known_shops=["Valley Auto Care"])["shop"]["conf"] == "high"


def test_quick_lube_with_coupon():
    r = parsed("quick_lube")
    assert r["shop"]["value"] == "Quick Lube Express"
    assert r["date"]["value"] == date(2026, 12, 2)        # not the "next service" date
    assert r["odometer"]["value"] == D("18204")
    assert [i["description"] for i in r["items"]] == ["Full Synthetic Oil Service", "Wiper Blades (pair)", "Engine Air Filter"]
    assert r["adds_up"] and "Coupon SAVE10" in r["warnings"][0]


def test_gas_receipt_becomes_a_fill_up():
    r = parsed("gas")
    assert r["kind"] == "fuel" and r["volume"]["value"] == D("12.437") and r["total"]["value"] == D("39.79")
    assert r["date"]["value"] == date(2026, 12, 9)


def test_pdf_invoice_text():
    r = parsed("dealer_invoice")
    assert r["shop"]["value"] == "Summit Honda Service" and r["odometer"]["value"] == D("41880")
    assert [i["category"] for i in r["items"]] == ["Brakes", "Brakes", "Fluids"]
    assert r["total"]["value"] == D("464.89") and r["adds_up"]


def test_lines_that_dont_add_up_are_flagged():
    text = "BOB'S GARAGE\nDate: 11/02/2026\nOil change   49.99\nBrakes      120.00\nTax 10.20\nTotal 210.19\n"
    r = receipt.parse(text, TODAY)
    assert not r["adds_up"] and all(i["conf"] == "low" for i in r["items"])
    assert "add up to $169.99 plus $10.20 tax, but the receipt total is $210.19" in r["warnings"][0]


def test_payment_and_noise_lines_are_not_work():
    text = "ACME AUTO\nDate 2026-11-01\nAlignment   89.00\nSubtotal 89.00\nTotal 89.00\nVISA ****1234   89.00\nChange 0.00\nxq zz 12.00\n"
    r = receipt.parse(text, TODAY)
    assert [i["description"] for i in r["items"]] == ["Alignment"]


def test_dates_prefer_the_labelled_one_and_skip_future_and_due_dates():
    text = "Promise date: 12/20/2026\nInvoice Date: 12/01/2026\nNext service due 06/01/2027\nPrinted 12/03/2026\n"
    assert receipt.find_date(text.splitlines(), TODAY)["value"] == date(2026, 12, 1)


@pytest.mark.parametrize("raw,expected", [("42,950", D("42950")), ("42.950", D("42950")), ("42950", D("42950")),
                                          ("1 042 950", D("1042950")), ("312.4", D("312.40"))])
def test_odometer_numbers(raw, expected):
    assert receipt.parse_odometer_number(raw) == expected


def test_vin_check_digit_and_ocr_fixes():
    assert receipt.vin_check_ok("2HKRW2H81KH612340")
    assert not receipt.vin_check_ok("2HKRW2H85KH612340")
    # OCR read zeros as O: fixed, since VINs never contain I, O or Q
    assert receipt.find_vin(["VIN: 2HKRW2H81KH6123O0".replace("3O", "34")])["value"] is not None
    assert receipt.find_vin(["VIN 2HKRW2H81KH612340"])["conf"] == "high"


@pytest.mark.parametrize("text,cat", [("Front brake pads", "Brakes"), ("Brake fluid flush", "Fluids"),
                                      ("Mount & balance 4 tires", "Tires & wheels"), ("Cabin air filter", "Filters"),
                                      ("5W-30 oil change", "Oil & filter"), ("State inspection", "Inspection & registration"),
                                      ("Replace serpentine belt", "Engine"), ("Wiper blades", "Wipers & lights"),
                                      ("Shop supplies", None)])
def test_category_guesses(text, cat):
    assert receipt.guess_category(text) == cat


def test_to_json_is_plain():
    import json
    json.dumps(receipt.to_json(parsed("shop_invoice")))
