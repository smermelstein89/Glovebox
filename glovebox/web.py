"""Routes. Forms are plain HTML and work without JavaScript."""
from __future__ import annotations

import csv
import io
import ipaddress
import json
import secrets
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

from flask import (Blueprint, Response, abort, current_app, g, redirect, render_template, request,
                   send_file, session, url_for)
from markupsafe import Markup
from werkzeug.security import check_password_hash

from . import changelog, charts, imports, logic, photos, samples, scanning
from .garage import Garage
from .storage import DEFAULT_CATEGORIES, STARTER_REMINDERS, DataError, Store, new_id
from .version import SCHEMA_VERSION, __version__

bp = Blueprint("web", __name__)

PAGE_SIZE = 50
OPEN_ENDPOINTS = {"web.login", "web.healthz", "static", "web.manifest"}
SORTS = {"date": "Date", "car": "Car", "what": "Work", "odometer": "Odometer", "shop": "Shop", "cost": "Cost"}
KIND_WORD = {"service": "Work", "fuel": "Fill-up", "mileage": "Mileage"}


# ====================================================================== plumbing

def cfg():
    return current_app.config["GLOVEBOX"]


def st() -> Store:
    if "store" not in g:
        g.store = Store(cfg())
    return g.store


def today() -> date:
    if ZoneInfo:
        try:
            return datetime.now(ZoneInfo(cfg().timezone)).date()
        except Exception:
            pass
    return date.today()


def garage() -> Garage:
    if "garage" not in g:
        g.garage = Garage(st().snapshot(), st().settings(), today())
    return g.garage


def settings_cached() -> dict:
    if "settings" not in g:
        try:
            g.settings = st().settings()
        except DataError:
            g.settings = {}
    return g.settings


def notice(msg, undo=None, links=(), kind="ok"):
    session["notice"] = {"msg": msg, "undo": undo, "links": list(links), "kind": kind}


def client_ip() -> str:
    remote = request.remote_addr or ""
    proxy = cfg().trusted_proxy
    if proxy and remote == proxy:
        fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        return fwd or remote
    return remote


def ip_allowed(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr in n for n in cfg().allowed_networks if n.version == addr.version)


def _suggest_network(ip: str) -> str:
    """The network to add for a refused address: Tailscale's range, or the address's /24 (/64 for IPv6)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 4 and addr in ipaddress.ip_network("100.64.0.0/10"):
        return "100.64.0.0/10"
    return str(ipaddress.ip_network(f"{ip}/{24 if addr.version == 4 else 64}", strict=False))


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def guard() -> Markup:
    """Hidden fields for every POST form: CSRF token and a one-time nonce against double submits."""
    return Markup(f'<input type="hidden" name="csrf" value="{csrf_token()}">'
                  f'<input type="hidden" name="nonce" value="{secrets.token_urlsafe(9)}">')


def render(template, **kw):
    return render_template(template, **kw)


def install(app):
    @app.before_request
    def _gate():
        if request.endpoint == "static":
            return None  # styles, scripts and icons hold nothing private; the "not allowed" page needs them too
        if not ip_allowed(client_ip()):
            ip = client_ip()
            app.logger.warning("Refused %s: not in ALLOWED_NETWORKS", ip)
            return render("blocked.html", ip=ip, suggest=_suggest_network(ip),
                          nets=", ".join(str(n) for n in cfg().allowed_networks)), 403
        if request.endpoint == "web.healthz":
            return None
        if app.config.get("DB_ERROR"):
            return render("data_error.html", error=app.config["DB_ERROR"], backups=_backup_files()), 503
        if cfg().login_password_hash and not session.get("auth") and request.endpoint not in OPEN_ENDPOINTS:
            return redirect(url_for("web.login", next=request.full_path))
        if request.method == "POST":
            sent = request.form.get("csrf", "")
            if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
                return render("message.html", title="This form expired",
                              body="Go back, reload the page and try again. If it keeps happening on plain "
                                   "http://, make sure SECURE_COOKIES=false in the settings file."), 400
            nonce = request.form.get("nonce")
            if nonce:
                used = session.get("used", [])
                if nonce in used:
                    notice("That was already saved.", kind="info")
                    return redirect(request.referrer or url_for("web.home"))
                session["used"] = (used + [nonce])[-40:]
        return None

    @app.after_request
    def _headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
            "font-src 'self'; connect-src 'self'; manifest-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; object-src 'none'")
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "geolocation=(), microphone=(), payment=(), usb=()"
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.teardown_appcontext
    def _close(exc):
        s = g.pop("store", None)
        if s:
            s.close()

    @app.context_processor
    def _ctx():
        s = {} if app.config.get("DB_ERROR") else settings_cached()
        return {"version": __version__, "guard": guard, "du": s.get("distance_unit", "mi"),
                "vu": s.get("volume_unit", "gal"), "currency": s.get("currency", "USD"),
                "notice": session.pop("notice", None), "charts": charts, "logic": logic,
                "login_on": bool(cfg().login_password_hash), "today": today(),
                "status_word": logic.STATUS_WORD, "status_symbol": logic.STATUS_SYMBOL, "kind_word": KIND_WORD}

    @app.template_filter("num")
    def _num(v, places=2):
        return logic.fmt_num(v, places)

    @app.template_filter("money")
    def _money(v, cents=True):
        cur = "USD" if current_app.config.get("DB_ERROR") else settings_cached().get("currency", "USD")
        return logic.fmt_money(v, cur, cents)

    @app.template_filter("d")
    def _date(v, year=True):
        return logic.fmt_date(v, year)

    @app.template_filter("rel")
    def _rel(v):
        return logic.relative_days(v, today()) if v else ""

    @app.template_filter("iso")
    def _iso(v):
        return v.isoformat() if v else ""

    @app.template_global()
    def car_label(car):
        return logic.car_label(car) if car else ""

    @app.template_global()
    def static_url(name):
        return url_for("static", filename=name, v=__version__)

    @app.template_global()
    def url_with(**changes):
        args = request.args.to_dict()
        args.update({k: v for k, v in changes.items() if v is not None})
        for k in [k for k, v in changes.items() if v is None]:
            args.pop(k, None)
        return request.path + ("?" + urlencode(args) if args else "")

    for code, title, body in (
        (404, "Page not found", "That page or record doesn't exist. It may have been deleted."),
        (413, "That upload is too big", "Try fewer photos at once, or smaller ones."),
    ):
        app.register_error_handler(code, lambda e, t=title, b=body, c=code: (render("message.html", title=t, body=b), c))

    @app.errorhandler(500)
    def _500(e):
        return render("message.html", title="Something went wrong",
                      body="Nothing was saved. Try again; if it keeps happening, check the log with: journalctl -u glovebox -n 50"), 500


def _backup_files():
    d = cfg().backup_dir
    if not d.exists():
        return []
    return sorted((p.name for p in d.glob("*.db")), reverse=True)[:10]


# ====================================================================== form helpers

def _dec(v, errors, key, label, places=logic.CENT, required=False):
    try:
        val = logic.parse_decimal(v, places)
    except ValueError as e:
        errors[key] = f"{label}: {e}."
        return None
    if val is None and required:
        errors[key] = f"{label} is needed."
    return val


def _date(v, errors, key="date", required=True):
    try:
        d = logic.parse_date(v, today())
    except ValueError as e:
        errors[key] = str(e) + "."
        return None
    if d is None and required:
        errors[key] = "Pick a date."
    elif d and d > today() + timedelta(days=1):
        errors[key] = "That date is in the future."
    return d


def _odometer_conflict(G, car_id, d, odo, exclude_id):
    if odo is None or d is None or car_id not in G.car_by_id:
        return None
    pts = [p for p in G.points(car_id) if p["id"] != exclude_id]
    earlier = [p for p in pts if p["date"] <= d and p["odometer"] > odo]
    later = [p for p in pts if p["date"] >= d and p["odometer"] < odo]
    if earlier:
        p = max(earlier, key=lambda p: p["odometer"])
        return f"That's lower than the {logic.fmt_num(p['odometer'])} recorded on {logic.fmt_date(p['date'])}."
    if later:
        p = min(later, key=lambda p: p["odometer"])
        return f"That's higher than the {logic.fmt_num(p['odometer'])} recorded later, on {logic.fmt_date(p['date'])}."
    return None


def _pick_car(G, wanted=None):
    s = G.settings
    for cid in (wanted, s.get("last_car")):
        if cid in G.car_by_id and not G.car_by_id[cid].get("archived"):
            return cid
    return G.cars[0]["id"] if G.cars else None


def _car_or_404(cid):
    G = garage()
    if cid not in G.car_by_id:
        abort(404)
    return G.car_by_id[cid]


# ====================================================================== home & welcome

@bp.get("/")
def home():
    G = garage()
    s = G.settings
    if not G.cars_all and not s.get("welcome_done"):
        return redirect(url_for("web.welcome"))
    whatsnew = None
    if not s.get("seen_version"):
        st().set_setting("seen_version", __version__)
    elif s["seen_version"] != __version__:
        whatsnew = {"version": __version__, "notes": changelog.notes_for(__version__), "from": s["seen_version"]}
    cars = [{"car": c, "odo": G.odometer(c["id"]), "est": G.estimate(c["id"]), "pace": G.pace(c["id"])} for c in G.cars]
    y0, y1 = G.year_range(G.today.year)
    l0, l1 = G.last_12()
    spend12 = G.spend(l0, l1)[0]
    driven12 = G.driven(l0, l1)[0]
    return render("home.html", G=G, cars=cars, attention=G.attention()[:8], whatsnew=whatsnew,
                  recent=G.recent(5),
                  spend_year=G.spend(y0, y1)[0], fuel_year=G.spend(y0, y1, kind="fuel")[0],
                  cpm=logic.per_distance(spend12, driven12),
                  has_sample=any(c.get("is_sample") for c in G.cars_all),
                  reminder_count=len(G.reminders),
                  unknown=sum(1 for x in G.car_reminders() if x["due"]["status"] == "unknown"),
                  scans_ready=st().scans(("ready", "failed")), scans_reading=st().scans(("queued", "reading")))


@bp.post("/whatsnew/dismiss")
def whatsnew_dismiss():
    st().set_setting("seen_version", __version__)
    return redirect(url_for("web.home"))


@bp.route("/welcome", methods=["GET", "POST"])
def welcome():
    errors, v = {}, {"starter": "1"}
    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "skip":
            st().set_setting("welcome_done", "1")
            return redirect(url_for("web.home"))
        if action == "sample":
            with st().write("Load sample data") as w:
                samples.load(st(), w, today())
            st().set_setting("welcome_done", "1")
            notice("Sample cars loaded. Clear them any time from Settings.", undo=w.undo_id)
            return redirect(url_for("web.home"))
        v = request.form.to_dict()
        car, odo = _car_fields(v, errors, new=True)
        if not errors:
            cid = _create_car(car, odo, bool(v.get("starter")))
            st().set_setting("welcome_done", "1")
            st().set_setting("last_car", cid)
            notice(f"Added {car['nickname']}.", links=[("Add another car", url_for("web.car_new")),
                                                       ("Log work", url_for("web.log", car=cid))])
            return redirect(url_for("web.home"))
    return render("welcome.html", v=v, errors=errors, starters=STARTER_REMINDERS)


# ====================================================================== cars

def _car_fields(v, errors, new=False):
    car = {k: (v.get(k) or "").strip() for k in ("nickname", "make", "model", "trim", "vin", "plate", "notes")}
    car["vin"] = car["vin"].upper().replace(" ", "")
    car["plate"] = car["plate"].upper()
    if not car["nickname"]:
        guess = " ".join(x for x in (car["make"], car["model"]) if x)
        if guess:
            car["nickname"] = guess
        else:
            errors["nickname"] = "Give the car a name, like “CR-V” or “Dad's truck”."
    year = (v.get("year") or "").strip()
    car["year"] = None
    if year:
        if year.isdigit() and 1900 <= int(year) <= today().year + 2:
            car["year"] = int(year)
        else:
            errors["year"] = "Year should look like 2019."
    if car["vin"] and len(car["vin"]) != 17:
        errors["vin"] = "A VIN has 17 characters (leave it blank if you don't have it)."
    car["purchase_date"] = _date(v.get("purchase_date"), errors, "purchase_date", required=False)
    car["purchase_odometer"] = _dec(v.get("purchase_odometer"), errors, "purchase_odometer", "Odometer when bought")
    odo = _dec(v.get("odometer"), errors, "odometer", "Current odometer") if new else None
    if not new:
        car["archived"] = 1 if v.get("archived") else 0
    return car, odo


def _create_car(car, odo, starter):
    with st().write(f"Add {car['nickname']}") as w:
        cid = w.insert("cars", car)
        if odo is not None:
            w.insert("readings", {"car_id": cid, "date": today(), "odometer": odo, "notes": "Starting mileage"})
        if starter:
            st().add_starter_reminders(w, cid)
    return cid


@bp.get("/cars")
def cars():
    G = garage()
    rows = [{"car": c, "odo": G.odometer(c["id"]), "visits": sum(1 for v in G.visits if v["car_id"] == c["id"]),
             "spend": G.spend(date(1900, 1, 1), G.today, c["id"])[0]} for c in G.cars_all]
    return render("cars.html", rows=rows)


@bp.route("/cars/new", methods=["GET", "POST"])
def car_new():
    errors, v = {}, {"starter": "1"}
    if request.method == "POST":
        v = request.form.to_dict()
        car, odo = _car_fields(v, errors, new=True)
        if not errors:
            cid = _create_car(car, odo, bool(v.get("starter")))
            notice(f"Added {car['nickname']}.", links=[("Log work", url_for("web.log", car=cid))])
            return redirect(url_for("web.home"))
    return render("car_form.html", v=v, errors=errors, new=True)


@bp.route("/cars/<cid>/edit", methods=["GET", "POST"])
def car_edit(cid):
    car = _car_or_404(cid)
    errors = {}
    v = {k: ("" if car.get(k) is None else car[k]) for k in car}
    v["purchase_date"] = car["purchase_date"].isoformat() if car.get("purchase_date") else ""
    v["purchase_odometer"] = logic.fmt_num(car.get("purchase_odometer")).replace(",", "")
    v["archived"] = "1" if car.get("archived") else ""
    if request.method == "POST":
        v = request.form.to_dict()
        fields, _ = _car_fields(v, errors)
        if not errors:
            with st().write(f"Edit {fields['nickname']}") as w:
                w.update("cars", cid, fields)
            notice(f"Saved {fields['nickname']}.", undo=w.undo_id)
            return redirect(url_for("web.cars"))
    return render("car_form.html", v=v, errors=errors, new=False, car=car)


@bp.post("/cars/<cid>/delete")
def car_delete(cid):
    car = _car_or_404(cid)
    with st().write(f"Delete {car['nickname']}") as w:
        w.soft_delete("cars", cid)
    notice(f"Deleted {car['nickname']} and its records.", undo=w.undo_id)
    return redirect(url_for("web.cars"))


@bp.get("/cars/<cid>/report")
def car_report(cid):
    car = _car_or_404(cid)
    G = garage()
    show_costs = request.args.get("costs", "1") == "1"
    visits = sorted((v for v in G.visits if v["car_id"] == cid), key=lambda v: (v["date"], v["odometer"] or 0))
    total = sum((v["amount"] or Decimal(0) for v in visits), Decimal(0))
    return render("report.html", car=car, G=G, visits=visits, total=total, odo=G.odometer(cid),
                  show_costs=show_costs, avg=G.avg_economy(cid),
                  fills=sum(1 for f in G.fillups if f["car_id"] == cid))


# ====================================================================== logging

def _blank_item(**kw):
    item = {"id": "", "category_id": "", "description": "", "cost": "", "reminder": "auto"}
    item.update(kw)
    return item


def _service_defaults(G, car_id):
    v = {"kind": "service", "car_id": car_id, "date": G.today.isoformat(), "odometer": "", "shop": "",
         "total": "", "notes": "", "items": [], "photos": []}
    a = request.args
    if a.get("copy") and a["copy"] in G.visit_by_id:
        src = G.visit_by_id[a["copy"]]
        v["car_id"], v["shop"] = src["car_id"], src.get("shop") or ""
        v["items"] = [_blank_item(category_id=i.get("category_id") or "", description=i.get("description") or "",
                                  cost=logic.fmt_num(i.get("cost")).replace(",", "")) for i in src["items"]]
    if a.get("reminder"):
        r = next((r for r in G.reminders if r["id"] == a["reminder"]), None)
        if r:
            v["car_id"] = r["car_id"]
            v["items"].append(_blank_item(category_id=r.get("category_id") or "", description=r["name"], reminder=r["id"]))
    if a.get("cat") or a.get("desc"):
        v["items"].append(_blank_item(category_id=a.get("cat", ""), description=a.get("desc", "")))
    while len(v["items"]) < 2:
        v["items"].append(_blank_item())
    return v


def _visit_to_form(visit):
    return {"kind": "service", "id": visit["id"], "car_id": visit["car_id"], "date": visit["date"].isoformat(),
            "odometer": logic.fmt_num(visit["odometer"]).replace(",", ""), "shop": visit.get("shop") or "",
            "total": logic.fmt_num(visit["total"]).replace(",", "") if visit["total"] is not None else "",
            "notes": visit.get("notes") or "", "photos": visit["photos"],
            "items": [_blank_item(id=i["id"], category_id=i.get("category_id") or "", description=i.get("description") or "",
                                  cost=logic.fmt_num(i.get("cost")).replace(",", "") if i.get("cost") is not None else "",
                                  reminder=i.get("reminder_id") or "none") for i in visit["items"]] + [_blank_item()]}


def _parse_service(G, f, existing=None):
    errors = {}
    v = {k: (f.get(k) or "").strip() for k in ("car_id", "date", "odometer", "shop", "total", "notes")}
    v["kind"] = "service"
    lists = [f.getlist(k) for k in ("item_id", "item_cat", "item_desc", "item_cost", "item_rem")]
    n = max(len(x) for x in lists) if lists else 0
    pad = lambda lst, i: (lst[i] if i < len(lst) else "").strip()
    v["items"], parsed_items = [], []
    for i in range(n):
        item = _blank_item(id=pad(lists[0], i), category_id=pad(lists[1], i), description=pad(lists[2], i),
                           cost=pad(lists[3], i), reminder=pad(lists[4], i) or "auto")
        v["items"].append(item)
        if not (item["category_id"] or item["description"] or item["cost"]):
            continue
        cost = _dec(item["cost"], errors, f"item_cost_{i}", "Cost")
        if item["category_id"] and item["category_id"] not in G.cats:
            item["category_id"] = ""
        parsed_items.append({"id": item["id"], "category_id": item["category_id"] or None,
                             "description": item["description"], "cost": cost, "reminder": item["reminder"]})
    v["photos"] = existing["photos"] if existing else []
    v["remove_photos"] = set(f.getlist("remove_photo"))
    if v["car_id"] not in G.car_by_id:
        errors["car_id"] = "Pick a car."
    d = _date(v["date"], errors)
    odo = _dec(v["odometer"], errors, "odometer", "Odometer")
    total = _dec(v["total"], errors, "total", "Receipt total")
    if not parsed_items and total is None:
        errors["items"] = "Add at least one line saying what was done (or a receipt total)."
    if "odometer" not in errors and not f.get("odo_ok"):
        msg = _odometer_conflict(G, v["car_id"], d, odo, existing["id"] if existing else None)
        if msg:
            errors["odometer"] = msg + " Check it, or tick “This reading is right” to save anyway."
            v["odo_warn"] = True
    return v, errors, {"car_id": v["car_id"], "date": d, "odometer": odo, "shop": v["shop"],
                       "total": total, "notes": v["notes"]}, parsed_items


def _save_photos(errors):
    rows = []
    for fs in request.files.getlist("photos"):
        if not fs or not fs.filename:
            continue
        data = fs.read()
        if not data:
            continue
        try:
            rows.append(photos.save_upload(data, fs.filename, cfg().photo_dir))
        except photos.PhotoError as e:
            errors["photos"] = str(e)
    return rows


def _save_service(G, f, existing=None, scan=None):
    v, errors, visit, items = _parse_service(G, f, existing)
    if scan:
        v["scan_id"] = scan["id"]
    new_photos = [] if errors else _save_photos(errors)
    if errors:
        for p in new_photos:  # nothing saved, so don't keep the files
            (cfg().photo_dir / p["filename"]).unlink(missing_ok=True)
        return v, errors, None
    car_rems = [r for r in G.reminders if r["car_id"] == visit["car_id"]]
    rem_ids = {r["id"] for r in car_rems}
    title = ", ".join(i["description"] or G.cats.get(i["category_id"], "") for i in items) or "shop visit"
    with st().write(("Edit " if existing else "Log ") + title) as w:
        vid = existing["id"] if existing else None
        if existing:
            w.update("visits", vid, visit)
        else:
            vid = w.insert("visits", visit)
        keep = {i["id"] for i in items if i["id"]}
        for old in (existing["items"] if existing else []):
            if old["id"] not in keep:
                w.delete("items", old["id"])
        old_ids = {i["id"] for i in (existing["items"] if existing else [])}
        for pos, i in enumerate(items):
            if i["reminder"] == "auto":
                m = logic.auto_reminder(i["category_id"], i["description"], car_rems)
                rid = m["id"] if m else None
            elif i["reminder"] in rem_ids:
                rid = i["reminder"]
            else:
                rid = None
            row = {"category_id": i["category_id"], "description": i["description"], "cost": i["cost"],
                   "reminder_id": rid, "position": pos}
            if i["id"] and i["id"] in old_ids:
                w.update("items", i["id"], row)
            else:
                w.insert("items", dict(row, visit_id=vid))
        for p in new_photos:
            w.insert("photos", dict(p, visit_id=vid))
        if scan:  # the receipt's own photos go with the visit
            for p in scan["files"]:
                if p["id"] not in v["remove_photos"]:
                    w.insert("photos", {k: p[k] for k in p if k != "orig"} | {"visit_id": vid})
            w.update("scans", scan["id"], {"status": "saved", "visit_id": vid})
        for pid in v["remove_photos"]:
            if existing and any(p["id"] == pid for p in existing["photos"]):
                w.soft_delete("photos", pid)
    st().set_setting("last_car", visit["car_id"])
    return v, None, (vid, w.undo_id, title)


def _parse_fuel(G, f, existing=None):
    errors = {}
    v = {k: (f.get(k) or "").strip() for k in ("car_id", "date", "odometer", "volume", "cost", "trip", "station", "notes")}
    v["kind"] = "fuel"
    v["full_tank"] = "1" if f.get("full_tank") else ""
    if v["car_id"] not in G.car_by_id:
        errors["car_id"] = "Pick a car."
    row = {"car_id": v["car_id"], "date": _date(v["date"], errors),
           "odometer": _dec(v["odometer"], errors, "odometer", "Odometer"),
           "volume": _dec(v["volume"], errors, "volume", "Fuel amount", logic.MILLI),
           "cost": _dec(v["cost"], errors, "cost", "Cost"),
           "trip": _dec(v["trip"], errors, "trip", "Distance on this tank"),
           "full_tank": 1 if v["full_tank"] else 0, "station": v["station"], "notes": v["notes"]}
    if not any(row[k] is not None for k in ("odometer", "volume", "cost", "trip")):
        errors["volume"] = "Add at least one of: fuel amount, cost, odometer or distance on this tank."
    if "odometer" not in errors and not f.get("odo_ok"):
        msg = _odometer_conflict(G, v["car_id"], row["date"], row["odometer"], existing["id"] if existing else None)
        if msg:
            errors["odometer"] = msg + " Check it, or tick “This reading is right” to save anyway."
            v["odo_warn"] = True
    return v, errors, row


def _parse_mileage(G, f, existing=None):
    errors = {}
    v = {k: (f.get(k) or "").strip() for k in ("car_id", "date", "odometer", "notes")}
    v["kind"] = "mileage"
    if v["car_id"] not in G.car_by_id:
        errors["car_id"] = "Pick a car."
    row = {"car_id": v["car_id"], "date": _date(v["date"], errors),
           "odometer": _dec(v["odometer"], errors, "odometer", "Odometer", required=True), "notes": v["notes"]}
    if "odometer" not in errors and not f.get("odo_ok"):
        msg = _odometer_conflict(G, v["car_id"], row["date"], row["odometer"], existing["id"] if existing else None)
        if msg:
            errors["odometer"] = msg + " Check it, or tick “This reading is right” to save anyway."
            v["odo_warn"] = True
    return v, errors, row


def _log_context(G, v, errors, existing=None):
    car_id = v.get("car_id") or _pick_car(G)
    est = G.estimate(car_id) if car_id in G.car_by_id else None
    scan = st().scan(v["scan_id"]) if v.get("scan_id") else None
    return dict(v=v, errors=errors, G=G, est=est, existing=existing, shops=st().shops(), scan=scan,
                picks=G.quick_picks(car_id) if car_id in G.car_by_id and v["kind"] == "service" and not existing else [],
                car_reminders=[r for r in G.reminders if r["car_id"] == car_id],
                categories=[c for c in G.snap["categories"] if not c["hidden"]],
                econ_unit=logic.economy_unit(G.du, G.vu))


@bp.route("/log", methods=["GET", "POST"])
def log():
    G = garage()
    if not G.cars:
        notice("Add a car first, then you can log work for it.", kind="info")
        return redirect(url_for("web.car_new"))
    kind = request.values.get("kind", "service")
    if kind not in KIND_WORD:
        kind = "service"
    if request.method == "POST":
        scan = None
        if request.form.get("scan_id"):
            scan = st().scan(request.form["scan_id"])
            if not scan or scan["status"] not in ("ready", "failed"):
                notice("That receipt was already saved or discarded.", kind="info")
                return redirect(url_for("web.home"))
        if kind == "service" and request.form.get("action") == "more":
            v, _, _, _ = _parse_service(G, request.form)
            v["items"] += [_blank_item(), _blank_item()]
            if scan:
                v["scan_id"] = scan["id"]
            return render("log.html", **_log_context(G, v, {}))
        if kind == "service":
            v, errors, result = _save_service(G, request.form, scan=scan)
            if errors:
                return render("log.html", **_log_context(G, v, errors)), 422
            vid, undo, title = result
            if scan:
                scanning.discard_files(cfg(), scan, keep_photos=True)
            notice(f"Saved: {title}.", undo=undo, links=[("Log another", url_for("web.log", car=v["car_id"])),
                                                         ("View", url_for("web.visit", vid=vid))])
            return redirect(url_for("web.home"))
        parse = _parse_fuel if kind == "fuel" else _parse_mileage
        v, errors, row = parse(G, request.form)
        if scan:
            v["scan_id"] = scan["id"]
        if errors:
            return render("log.html", **_log_context(G, v, errors)), 422
        table = "fillups" if kind == "fuel" else "readings"
        label = "fill-up" if kind == "fuel" else f"mileage {logic.fmt_num(row['odometer'])}"
        with st().write("Log " + label) as w:
            row_id = w.insert(table, row)
            if scan:
                w.update("scans", scan["id"], {"status": "saved"})
        st().set_setting("last_car", row["car_id"])
        extra = ""
        if kind == "fuel":
            g.pop("garage", None)
            G2 = garage()
            e = G2.economy(row["car_id"]).get(row_id)
            if e:
                extra = f" {logic.fmt_num(e['value'])} {logic.economy_unit(G.du, G.vu)} on this tank."
        notice(f"Saved {label}.{extra}", undo=w.undo_id,
               links=[("Log another", url_for("web.log", kind=kind, car=row["car_id"]))])
        return redirect(url_for("web.home"))
    car_id = _pick_car(G, request.args.get("car"))
    if request.args.get("scan"):
        scan = st().scan(request.args["scan"])
        if not scan or scan["status"] in ("saved", "discarded"):
            notice("That receipt was already saved or discarded.", kind="info")
            return redirect(url_for("web.home"))
        if scan["status"] in ("queued", "reading"):
            return redirect(url_for("web.scan_status", sid=scan["id"]))
        if "kind" in request.args and kind in ("service", "fuel"):
            scan = dict(scan, result=dict(scan.get("result") or {}, kind=kind))
        return render("log.html", **_log_context(G, _scan_form(G, scan, car_id), {}))
    if kind == "service":
        v = _service_defaults(G, car_id)
    else:
        v = {"kind": kind, "car_id": car_id, "date": G.today.isoformat(), "odometer": "", "volume": "",
             "cost": "", "trip": "", "station": "", "notes": "", "full_tank": "1"}
    return render("log.html", **_log_context(G, v, {}))


def _scan_form(G, scan, fallback_car):
    """Fill the Log form from what was read off a receipt, flagging what to check."""
    r = scan.get("result") or {}
    val = lambda k: (r.get(k) or {}).get("value")
    low = lambda k: (r.get(k) or {}).get("conf") != "high"
    check, warnings = set(), list(r.get("warnings", []))
    # Which car: the VIN on the receipt, then the one picked when scanning, then the usual.
    car_id, vin = None, val("vin")
    if vin:
        car = next((c for c in G.cars_all if c.get("vin") and (c["vin"] == vin or c["vin"][-6:] == vin[-6:])), None)
        if car:
            car_id = car["id"]
        elif len(G.cars) > 1:
            warnings.append(f"The VIN on the receipt ({vin}) doesn't match any of your cars. Pick the right car.")
    if not car_id:
        car_id = scan.get("car_id") if scan.get("car_id") in G.car_by_id else fallback_car
        if len(G.cars) > 1 and not scan.get("car_id"):
            check.add("car_id")
    shop = val("shop") or ""
    if shop and low("shop"):
        m = logic.match_by_name(shop, [{"name": x} for x in st().shops()])
        shop = m["name"] if m else shop
    d = val("date") or G.today.isoformat()
    odo = val("odometer") or ""
    if scan["status"] != "failed":
        for k in ("date", "odometer", "shop", "total"):
            if low(k) and (val(k) or k == "date"):
                check.add(k)
    if not val("date") and scan["status"] != "failed":
        warnings.append("No date could be read, so it's set to today.")
    if odo:
        conflict = _odometer_conflict(G, car_id, logic.parse_date(d), logic.parse_decimal(odo), None)
        if conflict:
            check.add("odometer")
            warnings.append("Odometer: " + conflict + " If the receipt is right, tick “This reading is right” below it.")
    v = {"kind": r.get("kind", "service"), "car_id": car_id, "date": d, "odometer": str(odo).replace(",", ""),
         "notes": "", "scan_id": scan["id"], "check": check, "scan_warnings": warnings, "photos": [],
         "odo_warn": "odometer" in check and any(w.startswith("Odometer:") for w in warnings)}
    same_day = [x for x in G.visits if x["car_id"] == car_id and x["date"].isoformat() == d]
    if same_day:
        v["duplicate"] = same_day[0]
    if v["kind"] == "fuel":
        v.update({"volume": val("volume") or "", "cost": val("total") or "", "trip": "", "station": shop,
                  "full_tank": "1"})
        if low("volume"):
            check.add("volume")
        return v
    cats = [c for c in G.snap["categories"] if not c["hidden"]]
    items = []
    for i in r.get("items", []):
        cat = logic.match_by_name(i.get("category"), cats) if i.get("category") else None
        items.append(_blank_item(category_id=cat["id"] if cat else "", description=i.get("description") or "",
                                 cost=str(i.get("cost") or ""), check=i.get("conf") != "high"))
    items.append(_blank_item())
    v.update({"shop": shop, "total": str(val("total") or ""), "items": items})
    return v


@bp.route("/scan", methods=["GET", "POST"])
def scan_new():
    G = garage()
    if not G.cars:
        notice("Add a car first.", kind="info")
        return redirect(url_for("web.car_new"))
    errors = {}
    wanted = request.values.get("car_id") or request.args.get("car")
    car_id = wanted if wanted in G.car_by_id else None  # otherwise worked out from the receipt
    if request.method == "POST":
        ups = [(fs.read(), fs.filename) for fs in request.files.getlist("photos") if fs and fs.filename]
        ups = [u for u in ups if u[0]]
        try:
            sid, files = scanning.save_upload(cfg(), ups)
        except photos.PhotoError as e:
            errors["photos"] = str(e)
        else:
            chosen = request.form.get("car_id") if request.form.get("car_id") in G.car_by_id else None
            st().add_scan(files, chosen if len(G.cars) > 1 else (G.cars[0]["id"]), sid=sid)
            scanning.submit(current_app._get_current_object(), sid)
            return redirect(url_for("web.scan_status", sid=sid))
    from . import ocr
    return render("scan.html", G=G, car_id=car_id, errors=errors, missing=ocr.missing_packages(),
                  manual_car=car_id or _pick_car(G)), (422 if errors else 200)


@bp.get("/scan/<sid>")
def scan_status(sid):
    s = st().scan(sid) or abort(404)
    if s["status"] == "ready":
        return redirect(url_for("web.log", scan=sid))
    if s["status"] in ("saved",) and s.get("visit_id"):
        return redirect(url_for("web.visit", vid=s["visit_id"]))
    return render("scan_status.html", s=s)


@bp.get("/scan/<sid>/photo/<pid>")
@bp.get("/scan/<sid>/photo/<pid>/<size>")
def scan_photo(sid, pid, size="full"):
    s = st().scan(sid) or abort(404)
    f = next((f for f in s["files"] if f["id"] == pid), None) or abort(404)
    name = f["thumb"] if size == "thumb" and f.get("thumb") else f["filename"]
    path = cfg().photo_dir / Path(name).name
    if not path.exists():
        abort(404)
    return send_file(path, mimetype=f["content_type"], max_age=3600)


@bp.post("/scan/<sid>/discard")
def scan_discard(sid):
    s = st().scan(sid) or abort(404)
    if s["status"] != "saved":
        st().set_scan(sid, status="discarded")
        scanning.discard_files(cfg(), s)
    notice("Receipt discarded.", kind="info")
    return redirect(url_for("web.home"))


@bp.post("/scan/<sid>/retry")
def scan_retry(sid):
    s = st().scan(sid) or abort(404)
    if s["status"] == "failed" and (scanning.scan_dir(cfg(), sid)).exists():
        st().set_scan(sid, status="queued", error=None)
        scanning.submit(current_app._get_current_object(), sid)
    return redirect(url_for("web.scan_status", sid=sid))


@bp.get("/visit/<vid>")
def visit(vid):
    G = garage()
    v = G.visit_by_id.get(vid) or abort(404)
    rems = {r["id"]: r for r in G.reminders}
    return render("visit.html", visit=v, car=G.car_by_id[v["car_id"]], G=G, rems=rems)


@bp.route("/visit/<vid>/edit", methods=["GET", "POST"])
def visit_edit(vid):
    G = garage()
    existing = G.visit_by_id.get(vid) or abort(404)
    if request.method == "POST":
        if request.form.get("action") == "more":
            v, _, _, _ = _parse_service(G, request.form, existing)
            v["items"] += [_blank_item(), _blank_item()]
            v["id"] = vid
            return render("log.html", **_log_context(G, v, {}, existing))
        v, errors, result = _save_service(G, request.form, existing)
        if errors:
            v["id"] = vid
            return render("log.html", **_log_context(G, v, errors, existing)), 422
        notice("Saved changes.", undo=result[1])
        return redirect(url_for("web.visit", vid=vid))
    return render("log.html", **_log_context(G, _visit_to_form(existing), {}, existing))


@bp.post("/visit/<vid>/delete")
def visit_delete(vid):
    G = garage()
    v = G.visit_by_id.get(vid) or abort(404)
    with st().write("Delete visit") as w:
        w.soft_delete("visits", vid)
    notice(f"Deleted the {logic.fmt_date(v['date'])} visit.", undo=w.undo_id)
    return redirect(url_for("web.history"))


def _simple_edit(table, rid, kind):
    G = garage()
    rows = G.fillups if table == "fillups" else G.readings
    existing = next((r for r in rows if r["id"] == rid), None) or abort(404)
    if request.method == "POST":
        parse = _parse_fuel if kind == "fuel" else _parse_mileage
        v, errors, row = parse(G, request.form, existing)
        if errors:
            v["id"] = rid
            return render("log.html", **_log_context(G, v, errors, existing)), 422
        with st().write("Edit " + KIND_WORD[kind].lower()) as w:
            w.update(table, rid, row)
        notice("Saved changes.", undo=w.undo_id)
        return redirect(url_for("web.history"))
    v = {"kind": kind, "id": rid, "car_id": existing["car_id"], "date": existing["date"].isoformat(),
         "notes": existing.get("notes") or ""}
    for k in ("odometer", "volume", "cost", "trip"):
        if k in existing:
            v[k] = logic.fmt_num(existing[k], 3).replace(",", "") if existing[k] is not None else ""
    v["station"] = existing.get("station") or ""
    v["full_tank"] = "1" if existing.get("full_tank") else ""
    return render("log.html", **_log_context(G, v, {}, existing))


@bp.route("/fuel/<rid>/edit", methods=["GET", "POST"])
def fuel_edit(rid):
    return _simple_edit("fillups", rid, "fuel")


@bp.route("/mileage/<rid>/edit", methods=["GET", "POST"])
def mileage_edit(rid):
    return _simple_edit("readings", rid, "mileage")


@bp.post("/<kind>/<rid>/delete")
def simple_delete(kind, rid):
    table = {"fuel": "fillups", "mileage": "readings"}.get(kind) or abort(404)
    if not st().get(table, rid):
        abort(404)
    with st().write("Delete " + KIND_WORD[kind].lower()) as w:
        w.soft_delete(table, rid)
    notice(f"Deleted the {KIND_WORD[kind].lower()} entry.", undo=w.undo_id)
    return redirect(url_for("web.history"))


@bp.post("/undo/<uid>")
def undo(uid):
    label = st().undo(uid)
    notice(f"Undone: {label}." if label else "That change was already undone.", kind="info")
    return redirect(request.form.get("next") or request.referrer or url_for("web.home"))


# ====================================================================== history

def _filtered_entries(G, a):
    rows = G.entries()
    if a.get("car"):
        rows = [r for r in rows if r["car_id"] == a["car"]]
    if a.get("kind") in KIND_WORD:
        rows = [r for r in rows if r["kind"] == a["kind"]]
    if a.get("cat"):
        rows = [r for r in rows if a["cat"] in r["categories"]]
    if a.get("year", "").isdigit():
        rows = [r for r in rows if r["date"].year == int(a["year"])]
    words = (a.get("q") or "").lower().split()
    if words:
        rows = [r for r in rows if all(w in r["search"].lower() for w in words)]
    return rows


def _sort_entries(G, rows, sort):
    key, _, direction = (sort or "date-desc").partition("-")
    if key not in SORTS:
        key, direction = "date", "desc"
    big = Decimal("-1")
    keyf = {
        "date": lambda r: (r["date"], r["odometer"] or big),
        "car": lambda r: (logic.car_label(G.car_by_id[r["car_id"]]).lower(), r["date"]),
        "what": lambda r: (r["title"].lower(), r["date"]),
        "odometer": lambda r: (r["odometer"] if r["odometer"] is not None else big, r["date"]),
        "shop": lambda r: (r["shop"].lower(), r["date"]),
        "cost": lambda r: (r["amount"] if r["amount"] is not None else big, r["date"]),
    }[key]
    rows.sort(key=keyf, reverse=(direction != "asc"))
    return key, ("asc" if direction == "asc" else "desc")


@bp.get("/history")
def history():
    G = garage()
    a = request.args
    rows = _filtered_entries(G, a)
    sort_key, sort_dir = _sort_entries(G, rows, a.get("sort") or G.settings.get("default_sort"))
    total = sum((r["amount"] for r in rows if r["amount"] is not None), Decimal(0))
    page = max(1, int(a.get("page", "1")) if a.get("page", "1").isdigit() else 1)
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    years = sorted({e["date"].year for e in G.entries()}, reverse=True)
    used_cats = {c for v in G.visits for i in v["items"] for c in [i.get("category_id")] if c}
    return render("history.html", G=G, rows=rows[(page - 1) * PAGE_SIZE: page * PAGE_SIZE], count=len(rows),
                  total=total, page=page, pages=pages, sort_key=sort_key, sort_dir=sort_dir, sorts=SORTS,
                  years=years, cats=[c for c in G.snap["categories"] if c["id"] in used_cats], a=a)


# ====================================================================== reminders

@bp.get("/reminders")
def reminders():
    G = garage()
    car = request.args.get("car")
    groups = []
    for c in G.cars:
        if car and c["id"] != car:
            continue
        groups.append({"car": c, "rows": G.car_reminders(c["id"]), "est": G.estimate(c["id"]), "pace": G.pace(c["id"])})
    return render("reminders.html", G=G, groups=groups)


def _reminder_fields(G, v, errors):
    r = {"car_id": v.get("car_id", ""), "name": (v.get("name") or "").strip(),
         "category_id": v.get("category_id") or None, "notes": (v.get("notes") or "").strip()}
    if r["car_id"] not in G.car_by_id:
        errors["car_id"] = "Pick a car."
    if not r["name"]:
        errors["name"] = "Name it, like “Oil change”."
    if r["category_id"] and r["category_id"] not in G.cats:
        r["category_id"] = None
    r["every_distance"] = _dec(v.get("every_distance"), errors, "every_distance", "Distance")
    months = (v.get("every_months") or "").strip()
    r["every_months"] = None
    if months:
        if months.isdigit() and 0 < int(months) <= 240:
            r["every_months"] = int(months)
        else:
            errors["every_months"] = "Months should be a whole number, like 6."
    if r["every_distance"] is None and r["every_months"] is None and "every_distance" not in errors:
        errors["every_distance"] = "Fill in a distance, a number of months, or both."
    r["start_date"] = _date(v.get("start_date"), errors, "start_date", required=False)
    r["start_odometer"] = _dec(v.get("start_odometer"), errors, "start_odometer", "Odometer when last done")
    return r


@bp.route("/reminders/new", methods=["GET", "POST"])
@bp.route("/reminders/<rid>/edit", methods=["GET", "POST"])
def reminder_form(rid=None):
    G = garage()
    existing = None
    if rid:
        existing = next((r for r in G.reminders if r["id"] == rid), None) or abort(404)
    errors = {}
    if request.method == "POST":
        v = request.form.to_dict()
        r = _reminder_fields(G, v, errors)
        if not errors:
            with st().write(("Edit " if existing else "Add ") + r["name"]) as w:
                if existing:
                    w.update("reminders", rid, r)
                    r["id"] = rid
                else:
                    r["id"] = w.insert("reminders", r)
                st().link_reminder(w, r)
            notice(f"Saved reminder: {r['name']}.", undo=w.undo_id)
            return redirect(url_for("web.reminders"))
    elif existing:
        v = {"car_id": existing["car_id"], "name": existing["name"], "category_id": existing.get("category_id") or "",
             "every_distance": logic.fmt_num(existing.get("every_distance")).replace(",", ""),
             "every_months": existing.get("every_months") or "",
             "start_date": existing["start_date"].isoformat() if existing.get("start_date") else "",
             "start_odometer": logic.fmt_num(existing.get("start_odometer")).replace(",", ""),
             "notes": existing.get("notes") or ""}
    else:
        v = {"car_id": _pick_car(G, request.args.get("car")) or ""}
    due = G.due(existing) if existing else None
    return render("reminder_form.html", v=v, errors=errors, existing=existing, G=G, due=due,
                  categories=[c for c in G.snap["categories"] if not c["hidden"]])


@bp.post("/reminders/<rid>/delete")
def reminder_delete(rid):
    r = st().get("reminders", rid) or abort(404)
    with st().write("Delete " + r["name"]) as w:
        w.soft_delete("reminders", rid)
    notice(f"Deleted reminder: {r['name']}.", undo=w.undo_id)
    return redirect(url_for("web.reminders"))


@bp.post("/reminders/starter")
def reminders_starter():
    cid = request.form.get("car_id")
    car = _car_or_404(cid)
    G = garage()
    have = {logic.norm_key(r["name"]) for r in G.reminders if r["car_id"] == cid}
    with st().write("Add starter reminders") as w:
        cats = {c["name"]: c["id"] for c in G.snap["categories"]}
        for name, cat, dist, months in STARTER_REMINDERS:
            if logic.norm_key(name) not in have:
                rid = w.insert("reminders", {"car_id": cid, "name": name, "category_id": cats.get(cat),
                                             "every_distance": dist, "every_months": months})
                st().link_reminder(w, {"id": rid, "car_id": cid})
    notice(f"Added starter reminders for {car['nickname']}. Edit any to match the owner's manual.", undo=w.undo_id)
    return redirect(url_for("web.reminders", car=cid))


# ====================================================================== reports & explanations

@bp.get("/reports")
def reports():
    G = garage()
    a = request.args
    car_id = a.get("car") if a.get("car") in G.car_by_id else None
    years = sorted({v["date"].year for v in G.visits} | {f["date"].year for f in G.fillups} | {G.today.year}, reverse=True)
    year = int(a["year"]) if a.get("year", "").isdigit() and int(a["year"]) in years else None
    y0, y1 = G.year_range(year or G.today.year)
    l0, l1 = G.last_12()
    p0, p1 = (y0, y1) if year else (date(1900, 1, 1), G.today)
    spend12 = G.spend(l0, l1, car_id)[0]
    fuel12 = G.spend(l0, l1, car_id, "fuel")[0]
    driven12 = G.driven(l0, l1, car_id)[0]
    by_car = []
    if not car_id and len(G.cars_all) > 1:
        by_car = [(logic.car_label(c), G.spend(p0, p1, c["id"])[0]) for c in G.cars_all]
    fills = sorted((f for f in G.fillups if car_id is None or f["car_id"] == car_id), key=lambda f: f["date"])
    econ = G.economy(car_id)
    trend = [econ[f["id"]]["value"] for f in fills if f["id"] in econ][-24:]
    return render("reports.html", G=G, car_id=car_id, year=year, years=years,
                  t={"year": G.spend(y0, y1, car_id)[0], "last12": spend12,
                     "all": G.spend(date(1900, 1, 1), G.today, car_id)[0],
                     "fuel_year": G.spend(y0, y1, car_id, "fuel")[0], "fuel12": fuel12},
                  driven12=driven12, cpm=logic.per_distance(spend12, driven12), fcpm=logic.per_distance(fuel12, driven12),
                  avg=G.avg_economy(car_id), econ_unit=logic.economy_unit(G.du, G.vu), trend=trend,
                  by_year=G.spend_by_year(car_id), fuel_by_year=G.spend_by_year(car_id, "fuel"),
                  by_cat=G.spend_by_category(p0, p1, car_id), by_car=by_car)


@bp.get("/explain/<what>")
def explain(what):
    G = garage()
    a = request.args
    car_id = a.get("car") if a.get("car") in G.car_by_id else None
    car = G.car_by_id.get(car_id)
    du = G.du
    ctx = {"what": what, "car": car, "steps": [], "records": [], "formula": "", "title": ""}
    fmt = logic.fmt_num
    money = lambda x: logic.fmt_money(x, G.currency)

    def rec_point(p):
        url = {"visit": url_for("web.visit", vid=p["id"]), "reading": url_for("web.mileage_edit", rid=p["id"]),
               "fillup": url_for("web.fuel_edit", rid=p["id"]), "purchase": url_for("web.car_edit", cid=p["id"])}[p["source"]]
        word = {"visit": "Work", "reading": "Mileage update", "fillup": "Fill-up", "purchase": "Purchase"}[p["source"]]
        return {"date": p["date"], "label": f"{word}: {fmt(p['odometer'])} {du}", "url": url}

    if what in ("odometer", "pace") and car:
        pts = G.points(car_id)
        cur, pace, est = G.odometer(car_id), G.pace(car_id), G.estimate(car_id)
        if what == "odometer":
            ctx["title"] = f"{logic.car_label(car)}: odometer"
            ctx["formula"] = "Odometer now = latest reading + pace × days since that reading (never lower than the highest reading)."
            if est:
                ctx["steps"] = [("Latest reading", f"{fmt(est['from']['odometer'])} {du} on {logic.fmt_date(est['from']['date'])}"),
                                ("Days since", str(est["days_since"])),
                                ("Pace", f"{fmt(pace['per_day'])} {du} a day" if pace else "not enough history yet"),
                                ("Estimate today", f"{fmt(est['odometer'], 0)} {du}")]
        else:
            ctx["title"] = f"{logic.car_label(car)}: driving pace"
            ctx["formula"] = "Pace = (newest reading − oldest reading in the past year) ÷ days between them. Needs at least 14 days of readings."
            if pace:
                ctx["steps"] = [("Oldest reading used", f"{fmt(pace['start']['odometer'])} {du} on {logic.fmt_date(pace['start']['date'])}"),
                                ("Newest reading", f"{fmt(pace['end']['odometer'])} {du} on {logic.fmt_date(pace['end']['date'])}"),
                                ("Distance", f"{fmt(pace['distance'])} {du} over {pace['days']} days"),
                                ("Pace", f"{fmt(pace['per_day'])} {du} a day ≈ {fmt(pace['per_month'], 0)} {du} a month")]
        ctx["records"] = [rec_point(p) for p in reversed(pts)][:40]
    elif what == "reminder":
        r = next((r for r in G.reminders if r["id"] == a.get("id")), None) or abort(404)
        d = G.due(r)
        car = G.car_by_id[r["car_id"]]
        ctx["car"] = car
        ctx["title"] = f"{logic.car_label(car)}: {r['name']}"
        ctx["formula"] = ("Due at = last done odometer + every distance; due by = last done date + every months. "
                          "Whichever comes first counts. Due soon = within 30 days, or within 10% of the distance (at least 300).")
        last = d["last"]
        steps = [("Last done", (f"{logic.fmt_date(last['date'])}" if last and last.get("date") else "date unknown")
                  + (f" at {fmt(last['odometer'])} {du}" if last and last.get("odometer") is not None else "")
                  + (" (starting point you entered)" if last and last["source"] == "start" else "") if last else "not recorded yet")]
        if r.get("every_distance"):
            steps.append(("Every", f"{fmt(r['every_distance'])} {du}"))
        if r.get("every_months"):
            steps.append(("Every", f"{r['every_months']} months"))
        if d["due_odometer"] is not None:
            est = G.estimate(r["car_id"])
            steps += [("Due at", f"{fmt(d['due_odometer'])} {du}"), ("Odometer now (estimate)", f"{fmt(est['odometer'], 0)} {du}"),
                      ("Left", f"{fmt(d['distance_left'], 0)} {du}")]
        if d["est_date"] and d["distance_left"] and d["distance_left"] > 0:
            steps.append(("At your pace, reached around", logic.fmt_date(d["est_date"])))
        if d["due_date"]:
            steps.append(("Due by date", f"{logic.fmt_date(d['due_date'])} ({d['days_left']} days)"))
        steps.append(("Status", logic.STATUS_WORD[d["status"]]))
        ctx["steps"] = steps
        ctx["records"] = [{"date": x["date"], "label": f"Logged at {fmt(x['odometer'])} {du}" if x["odometer"] is not None else "Logged",
                           "url": url_for("web.visit", vid=x["visit_id"])} for x in sorted(G.linked(r["id"]), key=lambda x: x["date"], reverse=True)]
    elif what in ("spend", "fuel", "cpm", "fcpm"):
        period = a.get("period", "year")
        if period == "last12":
            start, end, label = *G.last_12(), "the last 12 months"
        elif period == "all":
            start, end, label = date(1900, 1, 1), G.today, "all time"
        else:
            y = int(a["year"]) if a.get("year", "").isdigit() else G.today.year
            start, end, label = date(y, 1, 1), date(y, 12, 31), str(y)
        kind = "fuel" if what in ("fuel", "fcpm") else "service"
        amount, rows = G.spend(start, end, car_id, kind)
        who = logic.car_label(car) if car else "All cars"
        word = "Fuel" if kind == "fuel" else "Maintenance and repairs"
        if what in ("spend", "fuel"):
            ctx["title"] = f"{who}: {word.lower()}, {label}"
            ctx["formula"] = f"Total = the sum of every {'fill-up cost' if kind == 'fuel' else 'visit total'} dated in {label}. A visit's total is the receipt total if you typed one, otherwise its line costs added up."
            ctx["steps"] = [("Entries", str(len(rows))), ("Total", money(amount))]
        else:
            driven, parts = G.driven(start, end, car_id)
            ctx["title"] = f"{who}: {word.lower()} per {du}, {label}"
            ctx["formula"] = f"Cost per {du} = spend in the period ÷ distance driven in the period (highest reading by the end − highest reading before the start)."
            ctx["steps"] = [("Spend", money(amount))] + [(f"Driven ({logic.car_label(c)})", f"{fmt(dd)} {du}") for c, dd in parts] + \
                           [("Cost per " + du, logic.fmt_money(logic.per_distance(amount, driven), G.currency) if driven else "not enough mileage readings")]
        ctx["records"] = [{"date": r["date"], "label": f"{money(r['amount'])} · {logic.car_label(G.car_by_id[r['car_id']])}" + (f" · {r.get('shop') or r.get('station') or ''}"),
                           "url": url_for("web.visit", vid=r["id"]) if kind == "service" else url_for("web.fuel_edit", rid=r["id"])}
                          for r in sorted(rows, key=lambda r: r["date"], reverse=True)]
    elif what == "economy":
        econ = G.economy(car_id)
        avg = G.avg_economy(car_id)
        unit = logic.economy_unit(G.du, G.vu)
        ctx["title"] = f"{logic.car_label(car) if car else 'All cars'}: fuel economy"
        ctx["formula"] = ("Each tank = distance on this tank ÷ fuel added, or, with odometer readings, "
                          "(odometer − last full fill-up's odometer) ÷ fuel added since. Average = total distance ÷ total fuel.")
        if avg:
            ctx["steps"] = [("Tanks counted", str(len(econ))), ("Distance", f"{fmt(avg['distance'])} {du}"),
                            ("Fuel", f"{fmt(avg['volume'], 3)} {G.vu}"), ("Average", f"{fmt(avg['value'])} {unit}")]
        fl = {f["id"]: f for f in G.fillups}
        ctx["records"] = [{"date": fl[k]["date"], "label": f"{fmt(e['value'])} {unit} ({fmt(e['distance'])} {du} ÷ {fmt(e['volume'], 3)} {G.vu})",
                           "url": url_for("web.fuel_edit", rid=k)} for k, e in sorted(econ.items(), key=lambda kv: fl[kv[0]]["date"], reverse=True)]
    else:
        abort(404)
    return render("explain.html", **ctx)


# ====================================================================== more, settings, help

@bp.get("/more")
def more():
    return render("more.html", counts=st().counts())


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    s = st().settings()
    if request.method == "POST":
        action = request.form.get("action")
        f = request.form
        if action == "prefs":
            for key, allowed in (("distance_unit", ("mi", "km")), ("volume_unit", ("gal", "L")),
                                 ("currency", tuple(logic.CURRENCY_SYMBOLS)), ("default_sort", None)):
                val = f.get(key, "")
                if allowed is None:
                    k, _, d = val.partition("-")
                    if k not in SORTS or d not in ("asc", "desc"):
                        continue
                elif val not in allowed:
                    continue
                st().set_setting(key, val)
            notice("Settings saved.")
        elif action == "categories":
            cats = st().categories()
            with st().write("Edit categories") as w:
                for c in cats:
                    name = (f.get(f"name_{c['id']}") or "").strip()
                    hidden = 0 if f.get(f"show_{c['id']}") else 1
                    if name and (name != c["name"] or hidden != c["hidden"]):
                        w.update("categories", c["id"], {"name": name, "hidden": hidden})
                new = (f.get("new_category") or "").strip()
                if new and not logic.match_by_name(new, cats):
                    w.insert("categories", {"name": new, "position": len(cats)})
            notice("Categories saved.", undo=w.undo_id)
        elif action == "backup":
            p = st().backup("manual")
            notice(f"Backup made: {p.name}")
        elif action == "restore":
            name = f.get("name", "")
            try:
                st().restore_backup(name)
                notice(f"Restored {name}. A backup of what was there before was made first.")
            except (FileNotFoundError, DataError) as e:
                notice(f"Couldn't restore: {e}", kind="error")
        elif action == "clear_sample":
            G = garage()
            with st().write("Clear sample data") as w:
                for c in G.cars_all:
                    if c.get("is_sample"):
                        w.soft_delete("cars", c["id"])
            notice("Sample data cleared.", undo=w.undo_id)
        return redirect(url_for("web.settings"))
    G = garage()
    return render("settings.html", s=s, backups=st().list_backups(), categories=st().categories(), sorts=SORTS,
                  currencies=logic.CURRENCY_SYMBOLS, has_sample=any(c.get("is_sample") for c in G.cars_all),
                  cfg=cfg())


@bp.get("/backups/<name>")
def backup_download(name):
    p = cfg().backup_dir / Path(name).name
    if not p.exists() or p.suffix != ".db":
        abort(404)
    return send_file(p, as_attachment=True, download_name=p.name, mimetype="application/vnd.sqlite3")


@bp.get("/help")
def help_page():
    return render("help.html", changes=changelog.changes(), host=request.host, schema=SCHEMA_VERSION,
                  starters=STARTER_REMINDERS)


@bp.get("/healthz")
def healthz():
    if current_app.config.get("DB_ERROR"):
        return {"status": "error", "version": __version__, "error": current_app.config["DB_ERROR"]}, 503
    c = st().counts()
    return {"status": "ok", "version": __version__, "schema_version": SCHEMA_VERSION,
            "records": c["visits"] + c["readings"] + c["fillups"], "cars": c["cars"]}


@bp.get("/manifest.webmanifest")
def manifest():
    body = {
        "name": "Glovebox", "short_name": "Glovebox", "start_url": url_for("web.home"), "scope": "/",
        "display": "standalone", "background_color": "#16181b", "theme_color": "#16181b",
        "description": "Service history, mileage and costs for your cars.",
        "icons": [
            {"src": url_for("static", filename="icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": url_for("static", filename="icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": url_for("static", filename="icons/maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return Response(json.dumps(body), mimetype="application/manifest+json")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if not cfg().login_password_hash:
        return redirect(url_for("web.home"))
    error = None
    if request.method == "POST":
        if check_password_hash(cfg().login_password_hash, request.form.get("password", "")):
            session.clear()
            session["auth"] = True
            session.permanent = True
            nxt = request.form.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("web.home"))
        error = "That password isn't right."
    return render("login.html", error=error, next=request.args.get("next", "")), (401 if error else 200)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("web.login"))


# ====================================================================== photos

@bp.get("/photo/<pid>")
@bp.get("/photo/<pid>/<size>")
def photo(pid, size="full"):
    p = st().get("photos", pid) or abort(404)
    name = p["thumb"] if size == "thumb" and p.get("thumb") else p["filename"]
    path = cfg().photo_dir / Path(name).name
    if not path.exists():
        abort(404)
    resp = send_file(path, mimetype=p["content_type"], max_age=86400 * 30,
                     download_name=p.get("original_name") or name)
    return resp


# ====================================================================== import & export

ONENOTE_PROMPT = (
    "Turn these car service notes into CSV with exactly this header row:\n"
    + ",".join(imports.TEMPLATE_HEADERS) + "\n"
    "Rules: one row per line item of work (several rows can share a date and shop). type is service, fuel or mileage. "
    "car is the car's nickname. date is YYYY-MM-DD. odometer, cost, gallons and trip are plain numbers with no units "
    "or $ signs. category is one of: " + ", ".join(DEFAULT_CATEGORIES) + ". "
    "Put the receipt's grand total (with tax) in visit_total on the first row of that visit only. Leave unknown cells empty. "
    "Output only the CSV.\n\nNotes:\n"
)


@bp.get("/import")
def import_page():
    G = garage()
    return render("import.html", G=G, prompt=ONENOTE_PROMPT, headers=imports.TEMPLATE_HEADERS, labels=imports.FIELD_LABELS)


@bp.get("/import/template.csv")
def import_template():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(imports.TEMPLATE_HEADERS)
    w.writerows(imports.TEMPLATE_EXAMPLE)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=glovebox-import-template.csv"})


@bp.post("/import/preview")
def import_preview():
    f = request.form
    up = request.files.get("file")
    text, kind, photo_blobs = f.get("paste", ""), "table", {}
    if up and up.filename:
        data = up.read()
        if data[:2] == b"PK":
            try:
                z = zipfile.ZipFile(io.BytesIO(data))
                text = z.read("data.json").decode("utf-8")
                kind = "json"
                pdir = cfg().data_dir / "import-photos"
                pdir.mkdir(exist_ok=True)
                for n in z.namelist():
                    if n.startswith("photos/") and not n.endswith("/"):
                        dest = pdir / Path(n).name
                        dest.write_bytes(z.read(n))
                        photo_blobs[Path(n).name] = str(dest)
            except (zipfile.BadZipFile, KeyError):
                notice("That zip isn't a Glovebox export (it needs a data.json inside).", kind="error")
                return redirect(url_for("web.import_page"))
        else:
            text = data.decode("utf-8-sig", errors="replace")
            if text.lstrip().startswith("{"):
                kind = "json"
    if not text.strip():
        notice("Paste a table or choose a file first.", kind="error")
        return redirect(url_for("web.import_page"))
    if kind == "json":
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as e:
            notice(f"That JSON file can't be read (line {e.lineno}).", kind="error")
            return redirect(url_for("web.import_page"))
        errs = imports.validate_export(payload)
        if errs:
            notice(" ".join(errs), kind="error")
            return redirect(url_for("web.import_page"))
        job = {"kind": "json", "data": imports.migrate_export(payload), "photos": photo_blobs, "mode": "skip"}
    else:
        job = {"kind": "table", "text": text, "overrides": {}, "mode": "skip", "default_car": "", "car_map": {}}
    jid = st().save_job(job)
    return redirect(url_for("web.import_job", jid=jid))


def _plan_table(G, job):
    headers, body, delim = imports.parse_table(job["text"])
    mapping, unknown = imports.map_headers(headers, job.get("overrides"))
    default_car = job.get("default_car", "")
    default_name = logic.car_label(G.car_by_id[default_car]) if default_car in G.car_by_id else ""
    rows = imports.parse_rows(headers, body, mapping, G.today, default_name)
    # Cars: match names to existing cars, or plan new ones.
    car_names = sorted({r["car"] for r in rows if r.get("car") and not r["skip_reason"]})
    car_map = {}
    for name in car_names:
        chosen = job.get("car_map", {}).get(name)
        if chosen in G.car_by_id or chosen == "__new__":
            car_map[name] = chosen
        else:
            m = logic.match_by_name(name, G.cars_all, ("nickname", "vin", "model"))
            car_map[name] = m["id"] if m else "__new__"
    existing_v = {imports.visit_key(v["car_id"], v["date"], v["odometer"], v.get("shop")): v for v in G.visits}
    existing_s = {imports.simple_key("fuel", f["car_id"], f["date"], f["odometer"]): f for f in G.fillups}
    existing_s.update({imports.simple_key("mileage", r["car_id"], r["date"], r["odometer"]): r for r in G.readings})
    plan = []
    for grp in imports.group_rows(rows):
        first = grp["rows"][0]
        cid = car_map.get(first["car"])
        key_car = cid if cid != "__new__" else "new:" + logic.norm_key(first["car"])
        if grp["kind"] == "service":
            key = imports.visit_key(key_car, first["date"], first["odometer"], first["shop"])
            dup = existing_v.get(key)
        else:
            key = imports.simple_key(grp["kind"], key_car, first["date"], first["odometer"])
            dup = existing_s.get(key)
        action = "add"
        if dup:
            action = {"skip": "skip", "update": "update", "add": "add"}[job.get("mode", "skip")]
        plan.append({"kind": grp["kind"], "rows": grp["rows"], "car": first["car"], "car_id": cid,
                     "dup": dup["id"] if dup else None, "action": action,
                     "reason": "Already in Glovebox (same car, date, odometer and shop)" if dup else ""})
    field_rows = [(i, h, mapping.get(i, "")) for i, h in enumerate(headers)]
    return {"headers": field_rows, "unknown": unknown, "rows": rows, "plan": plan, "car_map": car_map,
            "delim": {"\t": "tabs", ",": "commas", ";": "semicolons"}[delim],
            "missing": [f for f in ("date", "car") if f not in mapping.values() and not (f == "car" and default_car)]}


def _plan_json(G, job):
    d = job["data"]["data"]
    mode = job.get("mode", "skip")
    have = {t: {r["id"] for r in rows} for t, rows in (("cars", G.cars_all), ("visits", G.visits), ("readings", G.readings),
                                                       ("fillups", G.fillups), ("reminders", G.reminders))}
    plan = []
    for t in ("cars", "visits", "readings", "fillups", "reminders"):
        for r in d.get(t, []):
            dup = r.get("id") in have[t]
            plan.append({"table": t, "id": r.get("id"), "action": (mode if dup else "add"),
                         "reason": "Same record already here" if dup else "",
                         "label": r.get("nickname") or r.get("name") or r.get("date") or ""})
    return {"plan": plan, "counts": {t: len(d.get(t, [])) for t in ("cars", "visits", "items", "readings", "fillups", "reminders", "photos")},
            "exported_at": job["data"].get("exported_at", ""), "from_version": job["data"].get("version", "?")}


@bp.route("/import/<jid>", methods=["GET", "POST"])
def import_job(jid):
    job = st().load_job(jid) or abort(404)
    G = garage()
    if request.method == "POST":
        f = request.form
        job["mode"] = f.get("mode", "skip") if f.get("mode") in ("skip", "update", "add") else "skip"
        if job["kind"] == "table":
            job["overrides"] = {k[4:]: v for k, v in f.items() if k.startswith("map_")}
            job["default_car"] = f.get("default_car", "")
            job["car_map"] = {k[4:]: v for k, v in f.items() if k.startswith("car_")}
        st().save_job(job, jid)
        if f.get("action") == "confirm":
            return _import_apply(G, jid, job)
        return redirect(url_for("web.import_job", jid=jid))
    if job["kind"] == "table":
        p = _plan_table(G, job)
        return render("import_preview.html", job=job, jid=jid, p=p, G=G, fields=imports.FIELD_LABELS)
    return render("import_preview_json.html", job=job, jid=jid, p=_plan_json(G, job), G=G)


def _import_apply(G, jid, job):
    st().backup("pre-import")
    cats = st().categories()
    n = {"add": 0, "update": 0, "skip": 0}
    with st().write("Import") as w:
        if job["kind"] == "table":
            p = _plan_table(G, job)
            if p["missing"]:
                notice("Map a Date column (and a Car column or a car for every row) first.", kind="error")
                return redirect(url_for("web.import_job", jid=jid))
            new_cars = {}
            for name, cid in p["car_map"].items():
                if cid == "__new__":
                    new_cars[name] = w.insert("cars", {"nickname": name})
            car_of = lambda name: new_cars.get(name) or p["car_map"].get(name)
            rems = {c["id"]: [r for r in G.reminders if r["car_id"] == c["id"]] for c in G.cars_all}

            def cat_id(text):
                if not text:
                    return None
                m = logic.match_by_name(text, cats)
                if m:
                    return m["id"]
                cid = w.insert("categories", {"name": text, "position": len(cats)})
                cats.append({"id": cid, "name": text})
                return cid

            for item in p["plan"]:
                if item["action"] == "skip":
                    n["skip"] += 1
                    continue
                cid = car_of(item["car"])
                r0 = item["rows"][0]
                if item["kind"] == "service":
                    totals = [r["visit_total"] for r in item["rows"] if r["visit_total"] is not None]
                    visit = {"car_id": cid, "date": r0["date"], "odometer": r0["odometer"], "shop": r0["shop"],
                             "total": totals[0] if totals else None,
                             "notes": "\n".join(r["notes"] for r in item["rows"] if r["notes"])}
                    if item["action"] == "update" and item["dup"]:
                        vid = item["dup"]
                        w.update("visits", vid, visit)
                        for old in G.visit_by_id[vid]["items"]:
                            w.delete("items", old["id"])
                    else:
                        vid = w.insert("visits", visit)
                    for pos, r in enumerate(item["rows"]):
                        if not (r["description"] or r["category"] or r["cost"] is not None):
                            continue
                        cat = cat_id(r["category"])
                        m = logic.auto_reminder(cat, r["description"], rems.get(cid, []))
                        w.insert("items", {"visit_id": vid, "category_id": cat, "description": r["description"],
                                           "cost": r["cost"], "reminder_id": m["id"] if m else None, "position": pos})
                else:
                    table = "fillups" if item["kind"] == "fuel" else "readings"
                    row = {"car_id": cid, "date": r0["date"], "odometer": r0["odometer"], "notes": r0["notes"]}
                    if table == "fillups":
                        row.update({"volume": r0["gallons"], "cost": r0["cost"], "trip": r0["trip"], "station": r0["shop"], "full_tank": 1})
                    if item["action"] == "update" and item["dup"]:
                        w.update(table, item["dup"], row)
                    else:
                        w.insert(table, row)
                n[item["action"]] += 1
        else:
            _apply_json(G, job, w, n, cats)
    st().delete_job(jid)
    for leftover in job.get("photos", {}).values():
        Path(leftover).unlink(missing_ok=True)
    notice(f"Imported: {n['add']} added, {n['update']} updated, {n['skip']} skipped. A backup was made first.",
           undo=w.undo_id, links=[("See history", url_for("web.history"))])
    return redirect(url_for("web.home"))


def _apply_json(G, job, w, n, cats):
    d = job["data"]["data"]
    mode = job.get("mode", "skip")
    exists = lambda t, rid: st().conn.execute(f"SELECT 1 FROM {t} WHERE id=?", (rid,)).fetchone() is not None
    remap = {}  # old id -> new id when adding a copy of something already here

    def rid_of(x):
        return remap.get(x, x)

    def clean(t, r):
        allowed = {c[1] for c in st().conn.execute(f"PRAGMA table_info({t})")}
        out = {k: v for k, v in r.items() if k in allowed}
        for k in ("date", "purchase_date", "start_date"):
            if out.get(k):
                out[k] = date.fromisoformat(str(out[k])[:10])
        for k in ("car_id", "visit_id", "category_id", "reminder_id"):
            if out.get(k):
                out[k] = rid_of(out[k])
        return out

    # Categories by id or name.
    for c in d.get("categories", []):
        m = next((x for x in cats if x["id"] == c["id"]), None) or logic.match_by_name(c["name"], cats)
        if m:
            remap[c["id"]] = m["id"]
        else:
            w.insert("categories", clean("categories", c))
            cats.append(c)
    skipped_visits = set()
    for t in ("cars", "reminders", "visits", "readings", "fillups"):
        for r in d.get(t, []):
            if t != "cars" and rid_of(r.get("car_id")) is None:
                continue
            if exists(t, r["id"]) and remap.get(r["id"]) is None:
                if mode == "skip":
                    n["skip"] += 1
                    if t == "visits":
                        skipped_visits.add(r["id"])
                    continue
                if mode == "update":
                    row = clean(t, r)
                    row.pop("id")
                    w.update(t, r["id"], row)
                    if t == "visits":
                        for old in st().conn.execute("SELECT id FROM items WHERE visit_id=?", (r["id"],)).fetchall():
                            w.delete("items", old[0])
                    n["update"] += 1
                    continue
                remap[r["id"]] = new_id()
            row = clean(t, r)
            row["id"] = rid_of(r["id"])
            row.pop("deleted_at", None)
            w.insert(t, row)
            n["add"] += 1
    for i in d.get("items", []):
        if i["visit_id"] in skipped_visits:
            continue
        row = clean("items", i)
        row["id"] = new_id() if exists("items", i["id"]) else i["id"]
        w.insert("items", row)
    pdir = cfg().photo_dir
    blobs = job.get("photos", {})
    for ph in d.get("photos", []):
        if ph["visit_id"] in skipped_visits or exists("photos", ph["id"]):
            continue
        src = blobs.get(ph.get("filename"))
        if not src or not Path(src).exists():
            continue
        Path(src).replace(pdir / Path(ph["filename"]).name)
        if ph.get("thumb") and blobs.get(ph["thumb"]) and Path(blobs[ph["thumb"]]).exists():
            Path(blobs[ph["thumb"]]).replace(pdir / Path(ph["thumb"]).name)
        w.insert("photos", clean("photos", ph))


@bp.get("/export/json")
def export_json():
    body = json.dumps(st().export_data(), indent=1, ensure_ascii=False)
    name = f"glovebox-{today().isoformat()}-v{__version__}.json"
    return Response(body, mimetype="application/json", headers={"Content-Disposition": f"attachment; filename={name}"})


@bp.get("/export/zip")
def export_zip():
    data = st().export_data()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.json", json.dumps(data, indent=1, ensure_ascii=False))
        for p in data["data"]["photos"]:
            for fn in (p.get("filename"), p.get("thumb")):
                if fn and (cfg().photo_dir / fn).exists():
                    z.write(cfg().photo_dir / fn, f"photos/{fn}")
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"glovebox-{today().isoformat()}-v{__version__}-with-photos.zip")


def _csv_safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") and not s[1:2].isdigit() else s


@bp.get("/export/csv")
def export_csv():
    G = garage()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(imports.TEMPLATE_HEADERS + ["id"])
    n = lambda x: "" if x is None else str(x)
    for v in sorted(G.visits, key=lambda v: v["date"]):
        car = logic.car_label(G.car_by_id[v["car_id"]])
        items = v["items"] or [{"category_id": None, "description": "", "cost": None}]
        for k, i in enumerate(items):
            w.writerow([_csv_safe(x) for x in ["service", car, v["date"], n(v["odometer"]), v.get("shop") or "",
                        G.cats.get(i.get("category_id"), ""), i.get("description") or "", n(i.get("cost")),
                        n(v["total"]) if k == 0 else "", "", "", (v.get("notes") or "") if k == 0 else "", v["id"]]])
    for f in sorted(G.fillups, key=lambda f: f["date"]):
        w.writerow([_csv_safe(x) for x in ["fuel", logic.car_label(G.car_by_id[f["car_id"]]), f["date"], n(f["odometer"]),
                    f.get("station") or "", "", "", n(f["cost"]), "", n(f["volume"]), n(f["trip"]), f.get("notes") or "", f["id"]]])
    for r in sorted(G.readings, key=lambda r: r["date"]):
        w.writerow([_csv_safe(x) for x in ["mileage", logic.car_label(G.car_by_id[r["car_id"]]), r["date"], n(r["odometer"]),
                    "", "", "", "", "", "", "", r.get("notes") or "", r["id"]]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=glovebox-{today().isoformat()}.csv"})
