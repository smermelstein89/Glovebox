"""Read text off receipt photos and PDFs, offline, with Tesseract and Poppler.

Needs the Debian packages tesseract-ocr and poppler-utils (the installer and
updater add them). Nothing leaves the container.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

OCR_SIDE = 3000        # long side used for reading (the kept photo is smaller)
TIMEOUT = 180          # seconds per page
MIN_USEFUL_CHARS = 40  # fewer than this from a PDF's own text means it's a scan


class OCRError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("tesseract") is not None


def pdf_available() -> bool:
    return shutil.which("pdftotext") is not None and shutil.which("pdftoppm") is not None


def missing_packages() -> list:
    out = []
    if not available():
        out.append("tesseract-ocr")
    if not pdf_available():
        out.append("poppler-utils")
    return out


def _run(args, timeout=TIMEOUT) -> str:
    try:
        # One thread: on a 1-core container Tesseract's threading only slows it down.
        env = dict(os.environ, OMP_THREAD_LIMIT="1")
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise OCRError(f"{args[0]} isn't installed. Run: apt install -y tesseract-ocr poppler-utils")
    except subprocess.TimeoutExpired:
        raise OCRError("Reading took too long. Try a closer, sharper photo.")
    if r.returncode != 0:
        raise OCRError((r.stderr or "").strip().splitlines()[-1] if r.stderr.strip() else f"{args[0]} failed")
    return r.stdout


def prepare(path: Path, out_dir: Path) -> Path:
    """Upright, greyscale, evened-out contrast, at a size Tesseract reads well."""
    img = Image.open(path)
    img.draft("L", (OCR_SIDE, OCR_SIDE))
    img = ImageOps.exif_transpose(img).convert("L")
    long_side = max(img.size)
    if long_side > OCR_SIDE:
        img.thumbnail((OCR_SIDE, OCR_SIDE))
    elif long_side < 1600:  # small photos read better enlarged
        k = 1600 / long_side
        img = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=1)
    angle = skew_angle(img)
    if angle:
        img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=3))
    dest = out_dir / (path.stem + "_ocr.png")
    img.save(dest)
    return dest


def skew_angle(img: Image.Image, limit: float = 6.0, step: float = 0.25) -> float:
    """How far the text lines tilt, in degrees (0 if level).

    Text lines are level when the brightness of each row varies most (dark
    rows of text, light gaps between). Row averages come from resizing to one
    pixel wide, which Pillow does in C, so this stays fast without numpy.
    """
    small = img.copy()
    small.thumbnail((900, 900))
    small = small.point(lambda v: 0 if v < 140 else 255)

    def score(a):
        r = small.rotate(a, resample=Image.NEAREST, fillcolor=255)
        rows = list(r.resize((1, r.height), Image.BOX).tobytes())  # one brightness byte per row
        mean = sum(rows) / len(rows)
        return sum((x - mean) ** 2 for x in rows)

    best_a, best_s = 0.0, score(0.0)
    a = -limit
    while a <= limit + 1e-9:
        s = score(a)
        if s > best_s * 1.02:  # only turn when it's clearly better than level
            best_a, best_s = a, s
        a += step
    # refine around the best coarse angle
    for d in (-0.15, -0.08, 0.08, 0.15):
        s = score(best_a + d)
        if s > best_s:
            best_a, best_s = best_a + d, s
    return round(best_a, 2)


def _rotation(img_path: Path) -> int:
    """Degrees to turn the page upright, from Tesseract's orientation check (0 if unsure)."""
    try:
        out = _run(["tesseract", str(img_path), "-", "--psm", "0"], timeout=60)
    except OCRError:
        return 0
    m = re.search(r"Rotate:\s*(\d+)", out)
    c = re.search(r"Orientation confidence:\s*([\d.]+)", out)
    if m and c and float(c.group(1)) >= 0.5:
        return int(m.group(1))
    return 0


def read_image(path: Path) -> str:
    if not available():
        raise OCRError("Receipt reading needs Tesseract. In the container run: apt install -y tesseract-ocr poppler-utils")
    with tempfile.TemporaryDirectory() as tmp:
        prepped = prepare(Path(path), Path(tmp))
        base = Image.open(prepped)
        base.load()

        def ocr_at(turn, psm):
            target = prepped
            if turn:
                target = Path(tmp) / f"turn{turn}.png"
                if not target.exists():
                    base.rotate(-turn, expand=True).save(target)
            return _run(["tesseract", str(target), "-", "-l", "eng", "--psm", psm, "-c", "preserve_interword_spaces=1"])

        # Photos taken sideways often have no rotation tag: ask Tesseract, and if the text still
        # reads as nonsense, try the other ways up and keep whichever reads best.
        hint = _rotation(prepped)
        turns = [0] + ([hint] if hint else [])
        tried = {t: ocr_at(t, "4") for t in turns}
        if max(_score(t) for t in tried.values()) < 60:
            for t in (90, 270, 180):
                if t not in tried:
                    tried[t] = ocr_at(t, "4")
        turn = max(tried, key=lambda t: _score(tried[t]))
        best = tried[turn]
        # psm 4 reads a column of mixed sizes (most receipts); psm 6 one uniform block (some invoices).
        alt = ocr_at(turn, "6")
        return alt if _score(alt) > _score(best) else best


def read_pdf(path: Path) -> str:
    if not pdf_available():
        raise OCRError("Reading PDFs needs Poppler. In the container run: apt install -y poppler-utils")
    text = _run(["pdftotext", "-layout", "-l", "5", str(path), "-"])
    if len(text.strip()) >= MIN_USEFUL_CHARS:
        return text
    with tempfile.TemporaryDirectory() as tmp:  # a scanned PDF: turn pages into pictures, then read them
        _run(["pdftoppm", "-r", "300", "-l", "5", "-png", str(path), str(Path(tmp) / "page")])
        pages = sorted(Path(tmp).glob("page*.png"))
        return "\n\f\n".join(read_image(p) for p in pages)


def read(path: Path) -> str:
    path = Path(path)
    with open(path, "rb") as fh:
        head = fh.read(5)
    return read_pdf(path) if head == b"%PDF-" else read_image(path)


def _score(text: str) -> int:
    """Rough usefulness: priced lines count most, then words."""
    if not text:
        return 0
    prices = len(re.findall(r"\d[.,]\d{2}\s*$", text, re.M))
    words = len(re.findall(r"[A-Za-z]{3,}", text))
    return prices * 10 + words
