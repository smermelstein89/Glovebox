"""Receipt scans: keep the upload, read it in the background, hand the proposal to the review screen.

Reading a photo takes a few seconds, so it runs on one background thread and
the browser watches a status page. If Glovebox restarts mid-read, unfinished
scans are picked up again at start-up.
"""
from __future__ import annotations

import logging
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

from . import ocr, photos, receipt
from .storage import Store, new_id

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

log = logging.getLogger("glovebox.scan")
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="glovebox-scan")
_lock = threading.Lock()
MAX_FILES = 6


def scan_dir(cfg, sid) -> Path:
    return Path(cfg.data_dir) / "scans" / sid


def save_upload(cfg, uploads):
    """uploads = [(bytes, filename)] -> (scan id, file rows).

    Keeps each original (read at full size) and a resized copy (kept with the visit).
    """
    if not uploads:
        raise photos.PhotoError("Choose or take a photo of the receipt first.")
    if len(uploads) > MAX_FILES:
        raise photos.PhotoError(f"Up to {MAX_FILES} pages at a time.")
    sid = new_id()
    d = scan_dir(cfg, sid)
    d.mkdir(parents=True, exist_ok=True)
    files = []
    try:
        for n, (data, name) in enumerate(uploads):
            row = photos.save_upload(data, name, cfg.photo_dir)
            ext = ".pdf" if row["content_type"] == "application/pdf" else ".img"
            orig = f"page{n + 1}{ext}"
            (d / orig).write_bytes(data)
            row["orig"] = orig
            files.append(row)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        for f in files:
            for k in ("filename", "thumb"):
                if f.get(k):
                    (cfg.photo_dir / f[k]).unlink(missing_ok=True)
        raise
    return sid, files


def _today(cfg) -> date:
    if ZoneInfo:
        try:
            return datetime.now(ZoneInfo(cfg.timezone)).date()
        except Exception:
            pass
    return date.today()


def run(cfg, sid):
    """Read every page of one scan and store the proposal. Safe to call again for the same scan."""
    st = Store(cfg)
    try:
        s = st.scan(sid)
        if not s or s["status"] not in ("queued", "reading"):
            return
        st.set_scan(sid, status="reading", error=None)
        texts = []
        for f in s["files"]:
            texts.append(ocr.read(scan_dir(cfg, sid) / f["orig"]))
        text = "\n\f\n".join(t.strip() for t in texts)
        result = receipt.to_json(receipt.parse(text, _today(cfg), st.shops()))
        st.set_scan(sid, status="ready", text=text, result=result)
    except ocr.OCRError as e:
        st.set_scan(sid, status="failed", error=str(e))
    except Exception as e:  # never leave a scan spinning forever
        log.exception("Scan %s failed", sid)
        st.set_scan(sid, status="failed", error=f"Something went wrong reading it ({type(e).__name__}).")
    finally:
        st.close()


def submit(app, sid):
    cfg = app.config["GLOVEBOX"]
    if app.config.get("SCAN_SYNC"):
        run(cfg, sid)
    else:
        _pool.submit(run, cfg, sid)


def resume(app):
    """At start-up: read any scans that were waiting or interrupted."""
    st = Store(app.config["GLOVEBOX"])
    try:
        ids = [s["id"] for s in st.scans(("queued", "reading"))]
        for sid in ids:
            st.set_scan(sid, status="queued")
    finally:
        st.close()
    for sid in ids:
        submit(app, sid)


def discard_files(cfg, scan: dict, keep_photos: bool = False):
    shutil.rmtree(scan_dir(cfg, scan["id"]), ignore_errors=True)
    if not keep_photos:
        for f in scan["files"]:
            for k in ("filename", "thumb"):
                if f.get(k):
                    (Path(cfg.photo_dir) / f[k]).unlink(missing_ok=True)
