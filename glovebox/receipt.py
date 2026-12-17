"""Turn the text read off a receipt into a proposed visit or fill-up. Pure: no I/O.

OCR text is messy, so every field carries a confidence: "high" when the
receipt labels it clearly or it cross-checks (VIN check digit, lines adding
up to the total), otherwise "low", which the review screen highlights.
Nothing here is saved; the person approves or edits it first.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from . import logic

ZERO = Decimal("0")

# Keywords -> category name (first match wins, so specific phrases come first).
CATEGORY_RULES = [
    (r"brake fluid|coolant|antifreeze|flush|power steering fluid|washer fluid|\bfluid\b|\bdef\b", "Fluids"),
    (r"\boil\b|lube|synthetic|0w-?\d\d|5w-?\d\d|10w-?\d\d|drain plug", "Oil & filter"),
    (r"cabin|air filter|engine air|\bfilter\b", "Filters"),
    (r"brake|pads?\b|rotors?\b|caliper", "Brakes"),
    (r"\btires?\b|\btyres?\b|rotat|balanc|alignment|\bwheels?\b|tpms|valve stem|mount (and|&) balance", "Tires & wheels"),
    (r"batter|alternator|starter|\bfuse|electrical|\bbulb", "Battery & electrical"),
    (r"wiper|headlight|tail ?light|\blamp", "Wipers & lights"),
    (r"inspect|emission|registration|\bsmog\b|\bdmv\b|safety check", "Inspection & registration"),
    (r"spark|\bplugs?\b|serpentine|\bbelt\b|timing|ignition|\bcoil\b|gasket|engine|thermostat|water pump", "Engine"),
    (r"transmission|clutch|cv (axle|joint|boot)|differential|transfer case|drive ?shaft", "Transmission & drivetrain"),
    (r"strut|shock|control arm|tie rod|ball joint|suspension|steering|sway bar|bushing", "Suspension & steering"),
    (r"a/c\b|\bac recharge|refrigerant|heater|hvac|blower|freon", "Heating & A/C"),
    (r"windshield|\bglass\b|bumper|\bdent\b|\bpaint\b|mirror|body work", "Body & glass"),
    (r"car wash|\bwash\b|detail|\bwax\b", "Wash & detailing"),
    (r"labor|diagnos|repair", "Repair"),
]
NOT_ITEMS = re.compile(
    r"sub ?total|\btotal\b|\btax\b|balance|amount due|\bdue\b|\bpaid\b|payment|\bvisa\b|master ?card|\bmc\b|amex|"
    r"discover|\bcash\b|change due|cash back|tender|\bcard\b|debit|credit|approval|\bauth|deposit|\btip\b|"
    r"invoice|order #|ro #|phone|\bfax\b|account|customer|thank", re.I)
DISCOUNT = re.compile(r"discount|coupon|savings|promo|rebate", re.I)
ADDRESS = re.compile(r"\b[A-Z]{2}\s+\d{5}(-\d{4})?\b|\b\d+\s+\w+.*\b(st|street|ave|avenue|rd|road|blvd|hwy|highway|rt|route|dr|drive|ln|pike|way)\b", re.I)
SHOP_SKIP = re.compile(r"invoice|receipt|repair order|estimate|customer|\bdate\b|\bpage\b|welcome|\bstore\b #|"
                       r"www\.|https?:|@|\btel\b|phone|\bfax\b|\bro\b|work order|copy|pump|regular|unleaded|premium|diesel|cashier|terminal", re.I)
PHONE = re.compile(r"\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}")
MONEY_AT_END = re.compile(r"(-)?\$?\s?(\d{1,3}(?:[,\s]\d{3})+|\d+)\s?[.,]\s?(\d{2})\s*[A-Z*]{0,2}\s*$")
MONEY_ANY = re.compile(r"(-)?\$?\s?(\d{1,3}(?:,\d{3})+|\d+)[.,](\d{2})(?!\d)")
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DATE_PATTERNS = [
    re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"),
    re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})\b"),
    re.compile(rf"\b{_MON}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\b", re.I),
    re.compile(rf"\b\d{{1,2}}\s+{_MON}\s+\d{{4}}\b", re.I),
]
ODO_LABEL = re.compile(r"(odometer|odo\b|mileage|miles|\bmi\b|kilometers|kilometres|\bkm\b)\s*(in\b)?[\s:#.=-]*"
                       r"(\d{1,3}(?:[,.\s]\d{3})+|\d{3,7})(?:\.\d)?", re.I)
VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")
VIN_TRANSLIT = {**{c: v for c, v in zip("ABCDEFGH", range(1, 9))}, **{c: v for c, v in zip("JKLMN", range(1, 6))},
                "P": 7, "R": 9, **{c: v for c, v in zip("STUVWXYZ", range(2, 10))}}
VIN_WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]
FUEL_HINT = re.compile(r"\bgal(lon)?s?\b|price\s*/\s*g|/gal\b|\bppg\b|\bpump\b|unleaded|\bdiesel\b|\bpremium\b|\bregular\b|octane", re.I)


def _field(value=None, conf="low", source=""):
    return {"value": value, "conf": conf, "source": source}


def money(m) -> Decimal:
    whole = re.sub(r"[,\s]", "", m.group(2))
    v = Decimal(f"{whole}.{m.group(3)}")
    return -v if m.group(1) else v


def guess_category(text: str):
    t = (text or "").lower()
    for pattern, name in CATEGORY_RULES:
        if re.search(pattern, t):
            return name
    return None


def vin_check_ok(vin: str) -> bool:
    """North American VIN check digit (position 9). Other regions may not use it."""
    try:
        total = sum((int(c) if c.isdigit() else VIN_TRANSLIT[c]) * w for c, w in zip(vin, VIN_WEIGHTS))
    except KeyError:
        return False
    check = total % 11
    return vin[8] == ("X" if check == 10 else str(check))


def find_vin(lines):
    best = None
    for line in lines:
        up = line.upper()
        labelled = "VIN" in up
        squashed = re.sub(r"(?<=[A-Z0-9])[\s-](?=[A-Z0-9])", "", up) if labelled else up
        for cand in VIN_RE.findall(squashed) + VIN_RE.findall(up):
            fixed = cand.replace("O", "0").replace("Q", "0").replace("I", "1")
            if not (re.search(r"\d", fixed) and re.search(r"[A-Z]", fixed)):
                continue
            ok = vin_check_ok(fixed)
            score = (ok, labelled)
            if best is None or score > best[0]:
                best = (score, fixed)
    if not best:
        return _field()
    (ok, labelled), vin = best
    return _field(vin, "high" if ok else "low", "check digit matches" if ok else "check digit doesn't match")


def find_date(lines, today: date):
    cands = []
    for i, line in enumerate(lines):
        low = line.lower()
        for pat in DATE_PATTERNS:
            for m in pat.finditer(line):
                try:
                    d = logic.parse_date(m.group(0).replace(".", " ").replace("  ", " "), today)
                except ValueError:
                    continue
                if not d or d > today + timedelta(days=1) or d < today - timedelta(days=365 * 15):
                    continue
                labelled = bool(re.search(r"\bdate\b|\bdated\b|\bin\b|invoice|service", low)) and \
                    not re.search(r"due|promise|expir|warranty|next|exp\b", low)
                cands.append((labelled, -i, d))
    if not cands:
        return _field()
    cands.sort(reverse=True)
    labelled, _, d = cands[0]
    distinct = {c[2] for c in cands}
    conf = "high" if labelled or len(distinct) == 1 else "low"
    return _field(d, conf, "labelled on the receipt" if labelled else "first date found")


def parse_odometer_number(raw: str):
    raw = raw.strip()
    if re.fullmatch(r"\d{1,3}([,.\s]\d{3})+", raw):
        return Decimal(re.sub(r"[,.\s]", "", raw))
    try:
        return logic.parse_decimal(raw)
    except ValueError:
        return None


def find_odometer(lines):
    found = []
    for line in lines:
        for m in ODO_LABEL.finditer(line):
            n = parse_odometer_number(m.group(3))
            if n is None or not (10 <= n <= 1500000):
                continue
            label = m.group(1).lower()
            strong = label.startswith(("odo", "mileage")) or bool(m.group(2))
            if re.search(r"\bout\b", line[max(0, m.start() - 6):m.start()].lower()):
                strong = False  # "Mileage Out" comes second; prefer "In"
            found.append((strong, n))
    if not found:
        return _field()
    found.sort(key=lambda x: (not x[0]))
    strong, n = found[0]
    return _field(n, "high" if strong else "low", "labelled on the receipt" if strong else "")


def find_shop(lines, known_shops):
    top = [l.strip() for l in lines[:14] if l.strip()]
    for shop in known_shops or []:
        k = logic.norm_key(shop)
        if len(k) >= 4 and any(k in logic.norm_key(l) for l in top):
            return _field(shop, "high", "matches a shop you've used")
    for l in top[:6]:
        letters = sum(c.isalpha() for c in l)
        if letters < 4 or letters / max(1, len(l.replace(" ", ""))) < 0.6:
            continue
        if SHOP_SKIP.search(l) or PHONE.search(l) or ADDRESS.search(l) or re.match(r"^\d", l) or MONEY_AT_END.search(l):
            continue
        name = re.sub(r"\s{2,}", " ", l).strip(" -*#:|;.")
        letters_only = [c for c in name if c.isalpha()]
        if sum(c.isupper() for c in letters_only) >= 0.7 * len(letters_only):
            name = name.title()
        return _field(name, "low", "top of the receipt")
    return _field()


def find_labelled_amount(lines, pattern, exclude=None, last=True):
    hits = []
    for l in lines:
        if re.search(pattern, l, re.I) and not (exclude and re.search(exclude, l, re.I)):
            m = MONEY_AT_END.search(l) or (list(MONEY_ANY.finditer(l)) or [None])[-1]
            if m:
                hits.append(money(m))
    if not hits:
        return None
    return hits[-1] if last else hits[0]


def find_items(lines):
    items, discounts = [], []
    for l in lines:
        m = MONEY_AT_END.search(l)
        if not m:
            continue
        desc = l[:m.start()].strip()
        letters = len(re.sub(r"[^A-Za-z]", "", desc))
        if NOT_ITEMS.search(desc) or letters < 3 or "***" in desc or re.match(r"\s*change\b", desc, re.I):
            continue
        if not re.search(r"[aeiouy]{1}[a-z]", desc.lower()) or not re.search(r"[A-Za-z]{3,}", desc):
            continue  # OCR noise, not words
        amt = money(m)
        if DISCOUNT.search(desc) or amt < 0:
            discounts.append((desc, abs(amt)))
            continue
        # Drop quantity / unit-price columns and part numbers at the end of the description.
        desc = re.sub(r"(\s+(\d+(\.\d+)?|\$?\d+[.,]\d{2}|[xX@]))+\s*$", "", desc)
        desc = re.sub(r"^\s*(\d+\s+|[A-Z0-9-]{6,}\s+)", "", desc)   # leading qty or part number
        desc = re.sub(r"\s{2,}", " ", desc).strip(" .:-*|")
        if not desc:
            continue
        items.append({"description": desc[:120], "cost": amt, "category": guess_category(desc)})
    return items, discounts


def parse(text: str, today: date, known_shops=()) -> dict:
    """Propose a visit (or fill-up) from OCR text. Returns plain types for JSON (see to_json)."""
    lines = [re.sub(r"[|]", " ", l).rstrip() for l in (text or "").splitlines()]
    lines = [l for l in lines if l.strip()]
    fuel = bool(re.search(r"\bgal(lon)?s?\b|price\s*/\s*g|/gal\b|\bppg\b", text or "", re.I)) and \
        len(FUEL_HINT.findall(text or "")) >= 2
    out = {"kind": "fuel" if fuel else "service", "warnings": [],
           "shop": find_shop(lines, known_shops), "date": find_date(lines, today),
           "odometer": find_odometer(lines), "vin": find_vin(lines)}
    total = find_labelled_amount(lines, r"grand total|amount due|balance due|total due|invoice total|\btotal\b",
                                 exclude=r"sub ?total|total tax|tax total|total savings|total discount")
    tax = find_labelled_amount(lines, r"\btax\b", exclude=r"tax ?id|tax ?#|pre-?tax|before tax|taxable|non-?tax", last=False)
    subtotal = find_labelled_amount(lines, r"sub ?total")
    out["total"] = _field(total, "high" if total is not None else "low", "labelled Total")
    out["tax"] = _field(tax, "high" if tax is not None else "low")
    out["subtotal"] = _field(subtotal, "high" if subtotal is not None else "low")
    if fuel:
        vol = None
        for l in lines:
            m = re.search(r"(\d{1,3}[.,]\d{2,3})\s*(gal|g\b|gallons?)", l, re.I) or \
                (re.search(r"gal(lon)?s?\b", l, re.I) and re.search(r"(\d{1,3}[.,]\d{3})", l))
            if m:
                vol = Decimal(m.group(1).replace(",", "."))
                break
        out["volume"] = _field(vol, "high" if vol else "low")
        out["items"] = []
        if total is None:
            sale = find_labelled_amount(lines, r"fuel|sale|unleaded|regular|premium|diesel|amount")
            out["total"] = _field(sale, "low")
        return out
    items, discounts = find_items(lines)
    if total is not None and len(items) > 1:  # a card or cash line repeating the total isn't work done
        items = [i for i in items if not (i["cost"] == total and not i["category"])]
    sum_items = sum((i["cost"] for i in items), ZERO)
    disc = sum((d for _, d in discounts), ZERO)
    expected = (subtotal if subtotal is not None else sum_items - disc) + (tax or ZERO)
    adds_up = total is not None and items and abs(sum_items - disc + (tax or ZERO) - total) <= Decimal("0.05")
    if subtotal is not None and items and abs(sum_items - disc - subtotal) <= Decimal("0.05"):
        adds_up = adds_up or total is None
    for i in items:
        i["conf"] = "high" if adds_up else "low"
    out["items"] = items
    if discounts:
        out["warnings"].append("Discounts on the receipt: " + ", ".join(f"{d} ({logic.fmt_money(a)})" for d, a in discounts)
                               + ". They're included in the total, not as lines.")
    if items and total is not None and not adds_up:
        out["warnings"].append(f"The lines add up to {logic.fmt_money(sum_items - disc)}"
                               + (f" plus {logic.fmt_money(tax)} tax" if tax else "")
                               + f", but the receipt total is {logic.fmt_money(total)}. Check for a missed or misread line.")
    if not items:
        out["warnings"].append("No priced lines could be read. Type what was done.")
    out["adds_up"] = bool(adds_up)
    out["expected_total"] = expected
    return out


def to_json(result: dict) -> dict:
    """Dates and Decimals as strings, so the result can be stored."""
    def conv(v):
        if isinstance(v, (Decimal, date)):
            return str(v)
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, list):
            return [conv(x) for x in v]
        return v
    return conv(result)
