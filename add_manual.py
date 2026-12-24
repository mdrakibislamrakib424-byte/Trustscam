#!/usr/bin/env python3
"""Merge hand-written entries from source/manual.txt into source/reports.json.

One line per entry, fields separated by  |  :
    type | value | category | note | status | source link

type     : phone, email, url, profile, page, app
category : shop (fake shop), phish (phishing/fake login), loan (loan or job scam),
           pay (fake payment / bKash-Nagad), other
status   : verified (you checked the source) or pending (not fully checked yet)
source   : a link proving the claim (mandatory; kept in reports.json for your records)

Every run removes the old manual entries and re-adds the file, so deleting a line removes it.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

from build_data import normalize  # same cleaning rules as the website

MANUAL: Path = Path("source/manual.txt")
REPORTS: Path = Path("source/reports.json")

TYPES: set[str] = {"phone", "email", "url", "profile", "page", "app"}
CATEGORIES: dict[str, str] = {
    "shop": "ভুয়া অনলাইন শপ",
    "phish": "ফিশিং / ভুয়া লগইন",
    "loan": "লোন বা চাকরির প্রতারণা",
    "pay": "ভুয়া পেমেন্ট / বিকাশ-নগদ",
    "other": "অন্যান্য",
}
WEIGHT: dict[str, int] = {"verified": 3, "pending": 1}  # a checked official source counts like 3 reports


def parse_line(line: str) -> dict[str, Any]:
    """Convert one line into a report. Raises ValueError with a readable reason."""
    parts = [p.strip() for p in line.split("|")]
    if len(parts) != 6:
        raise ValueError("needs exactly 6 fields separated by |")
    rtype, value, cat, note, status, source = parts
    rtype, cat, status = rtype.lower(), cat.lower(), status.lower()
    if rtype not in TYPES:
        raise ValueError(f"type must be one of {sorted(TYPES)}")
    if not value:
        raise ValueError("value is empty")
    if cat not in CATEGORIES:
        raise ValueError(f"category must be one of {sorted(CATEGORIES)}")
    if status not in WEIGHT:
        raise ValueError("status must be verified or pending")
    if not source.lower().startswith("http"):
        raise ValueError("source link is required (must start with http)")
    return {"t": rtype, "v": value, "c": CATEGORIES[cat], "d": note[:300], "s": status,
            "w": WEIGHT[status], "src": "manual", "u": source, "date": date.today().isoformat()}


def main() -> None:
    reports: list[dict[str, Any]] = []
    if REPORTS.exists():
        try:
            reports = json.loads(REPORTS.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            sys.exit(f"Invalid JSON in {REPORTS}: {err}")
    reports = [r for r in reports if r.get("src") != "manual"]

    added, bad = 0, 0
    seen: set[tuple[str, str, str]] = set()
    if MANUAL.exists():
        for n, raw in enumerate(MANUAL.read_text(encoding="utf-8").splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            try:
                entry = parse_line(line)
            except ValueError as err:
                bad += 1
                print(f"line {n} skipped: {err}")
                continue
            sig = (entry["t"], normalize(entry["t"], entry["v"]), entry["c"])
            if sig in seen:          # same item and category twice in the file: keep one
                continue
            seen.add(sig)
            reports.append(entry)
            added += 1
    REPORTS.parent.mkdir(parents=True, exist_ok=True)
    REPORTS.write_text(json.dumps(reports, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Manual entries added: {added} | skipped lines: {bad} | total reports: {len(reports)}")


if __name__ == "__main__":
    main()
