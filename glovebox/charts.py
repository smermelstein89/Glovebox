"""Small server-drawn SVG charts. Colours come from CSS classes, so they follow light/dark mode.

No inline styles (the Content-Security-Policy forbids them): sizes are SVG attributes.
"""
from __future__ import annotations

from decimal import Decimal

from markupsafe import Markup, escape


def _pct(value, top) -> float:
    if not top or value is None or value <= 0:
        return 0.0
    return max(1.5, min(100.0, float(Decimal(value) / Decimal(top) * 100)))


def bar(value, top, cls: str = "") -> Markup:
    """A horizontal bar that fills its container's width."""
    w = _pct(value, top)
    return Markup(
        f'<svg class="bar {escape(cls)}" width="100%" height="14" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true" focusable="false">'
        f'<rect class="track" width="100" height="10"/><rect class="fill" width="{w:.2f}" height="10"/></svg>')


def progress(fraction, status: str) -> Markup:
    """How far through a reminder's interval the car is (capped at 100%)."""
    f = 0.0 if fraction is None else max(0.0, min(1.0, float(fraction)))
    return Markup(
        f'<svg class="prog {escape(status)}" width="100%" height="8" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true" focusable="false">'
        f'<rect class="track" width="100" height="6"/><rect class="fill" width="{max(f * 100, 2 if f else 0):.2f}" height="6"/></svg>')


def bar_rows(rows, top=None, href=None) -> Markup:
    """rows = [(label, value, shown_text)] -> labelled bar list."""
    top = top if top is not None else max((r[1] for r in rows if r[1] is not None), default=0)
    out = ['<ul class="bars">']
    for label, value, shown in rows:
        out.append(f'<li><span class="lab">{escape(label)}</span>{bar(value, top)}<span class="val">{escape(shown)}</span></li>')
    out.append("</ul>")
    return Markup("".join(out))


def line(values, cls: str = "") -> Markup:
    """A simple trend line (no text inside, so it scales cleanly). values = list of numbers."""
    vals = [float(v) for v in values if v is not None]
    if len(vals) < 2:
        return Markup("")
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    n = len(vals) - 1
    pts = " ".join(f"{i / n * 100:.2f},{38 - (v - lo) / span * 34:.2f}" for i, v in enumerate(vals))
    return Markup(
        f'<svg class="trend {escape(cls)}" width="100%" height="90" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true" focusable="false">'
        f'<polyline points="{pts}" fill="none" vector-effect="non-scaling-stroke"/></svg>')
