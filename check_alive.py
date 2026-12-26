#!/usr/bin/env python3
"""Remove dead feed entries: a host that no longer exists in DNS (checked twice) is deleted.

Each run checks the BATCH entries that were checked longest ago, so the whole list rotates over days.
Safety: if almost everything fails (a DNS outage on the runner), nothing is changed.
"""
from __future__ import annotations

import json
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

REPORTS: Path = Path("source/reports.json")
FEED_NAMES: set[str] = {"openphish", "phishing_database", "urlhaus", "phishtank"}
BATCH: int = 1500
WORKERS: int = 64
OUTAGE_RATIO: float = 0.8   # if more than this share fails, assume the runner's DNS is broken
REMOVE_AFTER_FAILS: int = 2


def resolves(host: str) -> bool | None:
    """True = exists, False = does not exist, None = unknown (temporary error)."""
    try:
        socket.getaddrinfo(host, None)
        return True
    except socket.gaierror as err:
        return False if err.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", -5)) else None
    except OSError:
        return None


def main() -> None:
    if not REPORTS.exists():
        print("No reports file yet")
        return
    try:
        reports: list[dict[str, Any]] = json.loads(REPORTS.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        sys.exit(f"Invalid JSON in {REPORTS}: {err}")

    candidates = [r for r in reports if r.get("src") in FEED_NAMES and r.get("t") == "url" and "/" not in str(r.get("v", ""))]
    candidates.sort(key=lambda r: str(r.get("chk", "")))
    batch = candidates[:BATCH]
    if not batch:
        print("Nothing to check")
        return

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda r: resolves(str(r["v"])), batch))
    failed = sum(1 for x in results if x is False)
    if len(batch) >= 50 and failed / len(batch) > OUTAGE_RATIO:
        print(f"Looks like a DNS outage ({failed}/{len(batch)} failed). No changes made.")
        return

    today = date.today().isoformat()
    removed = 0
    drop: set[int] = set()
    for r, ok in zip(batch, results):
        r["chk"] = today
        if ok is False:
            r["f"] = int(r.get("f", 0)) + 1
            if r["f"] >= REMOVE_AFTER_FAILS:
                drop.add(id(r)); removed += 1
        elif ok is True:
            r["f"] = 0
    reports = [r for r in reports if id(r) not in drop]
    REPORTS.write_text(json.dumps(reports, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Checked {len(batch)} | unreachable now: {failed} | removed (failed twice): {removed} | total: {len(reports)}")


if __name__ == "__main__":
    main()
