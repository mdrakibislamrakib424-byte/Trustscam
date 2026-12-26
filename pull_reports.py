#!/usr/bin/env python3
"""Pull new user reports from the Cloudflare Worker and merge them into source/reports.json.

User reports are always PENDING with weight 1, and at most MAX_PER_ITEM reports per item are
kept, so unverified reports can show "be careful" but never "high risk" on their own.
To mark something as high risk, verify it and add it to source/manual.txt.

Needs the secrets WORKER_URL and ADMIN_TOKEN (optional: without them only stored reports are merged).
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from add_manual import CATEGORIES
from build_data import VALID_TYPES, normalize

STORE: Path = Path("source/user_reports.json")
REPORTS: Path = Path("source/reports.json")
KEEP_DAYS: int = 60        # unverified user reports expire after this many days
MAX_PER_ITEM: int = 2      # max pending user reports counted per item
PURGE_AFTER_DAYS: int = 7  # reports older than this are deleted from the cloud (already imported)
TIMEOUT: int = 30


def text(value: Any, limit: int) -> str:
    """Strip control characters and cut to a safe length."""
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "")).strip()[:limit]


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        sys.exit(f"Invalid JSON in {path}: {err}")


def call(base: str, token: str, path: str, method: str = "GET") -> Any:
    req = urllib.request.Request(base.rstrip("/") + path, method=method,
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "TRUSTSCAN-bot/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def clean_entry(row: dict[str, Any]) -> dict[str, Any] | None:
    """Validate one report from the cloud. Returns None if unusable."""
    rtype = text(row.get("t"), 20)
    value = text(row.get("v"), 300)
    cat = text(row.get("c"), 20)
    if rtype not in VALID_TYPES or not value or not text(row.get("id"), 80):
        return None
    evidence = text(row.get("e"), 300)
    return {"id": text(row.get("id"), 80), "t": rtype, "v": value,
            "c": cat if cat in CATEGORIES else "other", "d": text(row.get("d"), 300),
            "e": evidence if evidence.lower().startswith("http") else "",
            "date": text(row.get("ts"), 10) or date.today().isoformat()}


def main() -> None:
    store: list[dict[str, Any]] = read_json(STORE, [])
    known_ids = {s.get("id") for s in store}
    base, token = os.environ.get("WORKER_URL", "").strip(), os.environ.get("ADMIN_TOKEN", "").strip()

    if base and token:
        try:
            rows = call(base, token, "/admin/pending")
            new = 0
            for row in rows if isinstance(rows, list) else []:
                entry = clean_entry(row)
                if entry and entry["id"] not in known_ids:
                    store.append(entry); known_ids.add(entry["id"]); new += 1
            print(f"Pulled {new} new user reports")
            call(base, token, f"/admin/purge?days={PURGE_AFTER_DAYS}", "POST")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
            print(f"Worker not reachable, using stored reports only: {type(err).__name__}")
    else:
        print("WORKER_URL / ADMIN_TOKEN not set: merging stored reports only")

    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    store = [s for s in store if str(s.get("date", "")) >= cutoff]
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(store, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    reports: list[dict[str, Any]] = [r for r in read_json(REPORTS, []) if r.get("src") != "user"]
    per_item: Counter[tuple[str, str]] = Counter()
    added = 0
    for s in store:
        key = (s["t"], normalize(s["t"], s["v"]))
        if not key[1] or per_item[key] >= MAX_PER_ITEM:
            continue
        per_item[key] += 1
        reports.append({"t": s["t"], "v": s["v"], "c": CATEGORIES[s["c"]], "d": s["d"], "s": "pending",
                        "w": 1, "src": "user", "u": "", "date": s["date"]})  # user links stay out of the public data
        added += 1
    REPORTS.write_text(json.dumps(reports, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"User reports in data: {added} | stored: {len(store)} | total reports: {len(reports)}")


if __name__ == "__main__":
    main()
