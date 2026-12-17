"""Receipt photos: resized, rotated upright, location data stripped."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .storage import new_id

MAX_SIDE = 2000      # enough to read small print on a receipt
THUMB_SIDE = 360
JPEG_QUALITY = 82
PDF_MAX_BYTES = 15 * 1024 * 1024


class PhotoError(ValueError):
    pass


def save_upload(data: bytes, original_name: str, photo_dir: Path) -> dict:
    """Store one uploaded image or PDF. Returns the photo row (without visit_id)."""
    photo_dir.mkdir(parents=True, exist_ok=True)
    pid = new_id()
    name = (original_name or "receipt").rsplit("/", 1)[-1][:120]
    if data[:5] == b"%PDF-":
        if len(data) > PDF_MAX_BYTES:
            raise PhotoError(f"{name} is larger than 15 MB.")
        fn = f"{pid}.pdf"
        _atomic_write(photo_dir / fn, data)
        return {"id": pid, "filename": fn, "thumb": None, "original_name": name,
                "content_type": "application/pdf", "bytes": len(data), "width": None, "height": None}
    try:
        img = Image.open(io.BytesIO(data))
        img.draft("RGB", (MAX_SIDE, MAX_SIDE))  # JPEG: decode at reduced size, far less memory
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError):
        raise PhotoError(f"{name} isn't a photo I can read. Use JPEG, PNG or PDF "
                         "(on iPhone: Settings → Camera → Formats → Most Compatible).")
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    full = io.BytesIO()
    img.save(full, "JPEG", quality=JPEG_QUALITY, optimize=True)  # no EXIF: GPS etc. dropped
    th = img.copy()
    th.thumbnail((THUMB_SIDE, THUMB_SIDE))
    tbuf = io.BytesIO()
    th.save(tbuf, "JPEG", quality=75)
    fn, tn = f"{pid}.jpg", f"{pid}_t.jpg"
    _atomic_write(photo_dir / fn, full.getvalue())
    _atomic_write(photo_dir / tn, tbuf.getvalue())
    return {"id": pid, "filename": fn, "thumb": tn, "original_name": name, "content_type": "image/jpeg",
            "bytes": len(full.getvalue()), "width": img.width, "height": img.height}


def _atomic_write(path: Path, data: bytes):
    import os
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
