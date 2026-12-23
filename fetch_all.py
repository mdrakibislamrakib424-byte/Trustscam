#!/usr/bin/env python3
"""TRUSTSCAN one-shot data fetcher.

Downloads every free feed, keeps one record per host, merges into
source/reports.json. Then run build_data.py to create the data/ files.

Usage:
    python3 fetch_all.py                 # download from the internet
    python3 fetch_all.py --offline DIR   # read DIR/<name>.txt instead (for testing)

Optional: export URLHAUS_KEY=your-auth-key   (free key from auth.abuse.ch)
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

REPORTS: Path = Path("source/reports.json")
MAX_AGE_DAYS: int = 180          # drop feed entries older than this
MAX_PER_SOURCE: int = 30000      # keeps the data folder small
FEED_WEIGHT: int = 3             # a feed-listed host counts like 3 user reports (shows as high risk)
TIMEOUT_SEC: int = 60

CATEGORY_PHISH: str = "ফিশিং / ভুয়া লগইন"
CATEGORY_OTHER: str = "অন্যান্য"
NOTE_PHISH: str = "বিশ্বস্ত থ্রেট ফিডে ফিশিং হিসেবে তালিকাভুক্ত"
NOTE_MALWARE: str = "বিশ্বস্ত থ্রেট ফিডে ক্ষতিকর লিংক হিসেবে তালিকাভুক্ত"

# Warning/research pages and shared hosting roots must never be listed as scams.
IGNORE_HOSTS: set[str] = {
    "metamask.github.io", "phishdestroy.github.io", "github.io", "pages.dev", "vercel.app",
    "blogspot.com", "netlify.app", "workers.dev", "gitbook.io", "wasmer.app", "github.com",
    # shorteners and shared file hosts (flagging the whole domain would be wrong)
    "goo.su", "g5.lu", "u.gy", "scan.page", "sharemyhtml.com", "s3.us-east-2.amazonaws.com",
}

# name, url, kind (urls | hosts | csv), category, note, needs_key
SOURCES: list[dict[str, Any]] = [
    {"name": "openphish", "url": "https://openphish.com/feed.txt", "kind": "urls",
     "cat": CATEGORY_PHISH, "note": NOTE_PHISH, "key": False},
    {"name": "phishing_database",
     "url": "https://raw.githubusercontent.com/mitchellkrogza/Phishing.Database/master/phishing-domains-ACTIVE.txt",
     "kind": "hosts", "cat": CATEGORY_PHISH, "note": NOTE_PHISH, "key": False},
    {"name": "urlhaus", "url": "https://urlhaus.abuse.ch/downloads/text_online/", "kind": "urls",
     "cat": CATEGORY_OTHER, "note": NOTE_MALWARE, "key": True},
    # PhishTank closed new sign-ups; this is best effort and is skipped if it fails.
    {"name": "phishtank", "url": "http://data.phishtank.com/data/online-valid.csv", "kind": "csv",
     "cat": CATEGORY_PHISH, "note": NOTE_PHISH, "key": False},
]


def host_of(line: str) -> str:
    """Return a normalized host (matches the website's lookup) or '' if unusable."""
    raw = line.strip()
    if not raw or raw.startswith("#"):
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    try:
        host = (urlparse(raw).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def download(source: dict[str, Any]) -> str:
    """Download one feed as text. Raises RuntimeError with a readable reason."""
    url: str = source["url"]
    headers = {"User-Agent": "TRUSTSCAN-data-builder/1.0"}
    if source["key"]:
        key = os.environ.get("URLHAUS_KEY", "")
        if not key:
            raise RuntimeError("URLHAUS_KEY is not set (free key: auth.abuse.ch)")
        headers["Auth-Key"] = key
        url += ("&" if "?" in url else "?") + "auth-key=" + key
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise RuntimeError(str(err)) from err


def extract_hosts(text: str, kind: str) -> list[str]:
    """Turn a downloaded feed into a list of hosts."""
    if kind == "csv":
        rows = csv.DictReader(io.StringIO(text))
        return [host_of(r.get("url", "")) for r in rows]
    return [host_of(line) for line in text.splitlines()]


def load_reports() -> list[dict[str, Any]]:
    if not REPORTS.exists():
        return []
    try:
        data = json.loads(REPORTS.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        sys.exit(f"Invalid JSON in {REPORTS}: {err}")
    if not isinstance(data, list):
        sys.exit(f"{REPORTS} must contain a JSON list")
    return data


def main() -> None:
    offline: Path | None = None
    if len(sys.argv) == 3 and sys.argv[1] == "--offline":
        offline = Path(sys.argv[2])

    today = date.today()
    cutoff = (today - timedelta(days=MAX_AGE_DAYS)).isoformat()
    feed_names = {s["name"] for s in SOURCES}

    reports = load_reports()
    # Drop expired feed entries; keep manual and user reports untouched.
    reports = [r for r in reports if not (r.get("src") in feed_names and str(r.get("date", "")) < cutoff)]
    known: set[str] = {str(r.get("v")) for r in reports if r.get("t") == "url"}

    for source in SOURCES:
        name: str = source["name"]
        try:
            if offline:
                text = (offline / f"{name}{'.csv' if source['kind'] == 'csv' else '.txt'}").read_text(encoding="utf-8")
            else:
                text = download(source)
        except (RuntimeError, FileNotFoundError) as err:
            print(f"[{name}] skipped: {err}")
            continue

        added = 0
        for host in extract_hosts(text, source["kind"]):
            if added >= MAX_PER_SOURCE:
                break
            if not host or "." not in host or host in IGNORE_HOSTS or host in known:
                continue
            known.add(host)
            reports.append({"t": "url", "v": host, "c": source["cat"], "d": source["note"],
                            "s": "verified", "w": FEED_WEIGHT, "src": name, "date": today.isoformat()})
            added += 1
        print(f"[{name}] new hosts added: {added}")

    REPORTS.parent.mkdir(parents=True, exist_ok=True)
    REPORTS.write_text(json.dumps(reports, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Total reports now: {len(reports)}")


if __name__ == "__main__":
    main()
