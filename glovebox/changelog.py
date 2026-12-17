"""Read the Changes section of LOG.md for the in-app "What's new" and version history."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

LOG_PATH = Path(__file__).resolve().parent.parent / "LOG.md"


def parse_changes(text: str) -> list:
    out, in_changes, cur = [], False, None
    for line in text.splitlines():
        if line.startswith("## "):
            in_changes = line[3:].strip().lower().startswith("changes")
            continue
        if not in_changes:
            continue
        m = re.match(r"###\s+v?(\d+\.\d+\.\d+)\s*(?:[—–-]\s*(.*))?", line)
        if m:
            cur = {"version": m[1], "date": (m[2] or "").strip(), "notes": []}
            out.append(cur)
        elif cur and re.match(r"\s*[-*]\s+", line):
            cur["notes"].append(re.sub(r"^\s*[-*]\s+", "", line).strip())
    return out


@lru_cache(maxsize=1)
def changes() -> list:
    try:
        return parse_changes(LOG_PATH.read_text(encoding="utf-8"))
    except OSError:
        return []


def notes_for(version: str) -> list:
    """User-facing notes for one version (the admin line about migrations is left out)."""
    notes = next((c["notes"] for c in changes() if c["version"] == version), [])
    return [n for n in notes if not n.lower().startswith("data migration")]
