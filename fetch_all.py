#!/usr/bin/env python3
"""TRUSTSCAN one-shot data fetcher.

Downloads every free feed, sorts each entry into the right category automatically
(url / page / profile / app / email / phone), removes duplicates, and merges only the
NEW entries into source/reports.json. Then run build_data.py.

Usage:
    python3 fetch_all.py                 # download from the internet
    python3 fetch_all.py --offline DIR   # read DIR/<name>.txt|csv instead (for testing)

Optional: export URLHAUS_KEY=your-auth-key   (free key from auth.abuse.ch)
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import urllib.error
import zipfile
import urllib.request
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

REPORTS: Path = Path("source/reports.json")
MAX_AGE_DAYS: int = 180          # drop feed entries older than this
MAX_PER_SOURCE: int = 30000      # keeps the data folder small
FEED_WEIGHT: int = 3             # a feed-listed entry counts like 3 user reports (high risk)
TIMEOUT_SEC: int = 60
TRANCO_TOP: int = 50000          # how many popular sites to protect

CATEGORY_PHISH: str = "ফিশিং / ভুয়া লগইন"
CATEGORY_OTHER: str = "অন্যান্য"
NOTE_PHISH: str = "বিশ্বস্ত থ্রেট ফিডে ফিশিং হিসেবে তালিকাভুক্ত"
NOTE_MALWARE: str = "বিশ্বস্ত থ্রেট ফিডে ক্ষতিকর লিংক হিসেবে তালিকাভুক্ত"

# Warning/research pages: never list.
FALSE_POSITIVES: set[str] = {"metamask.github.io", "phishdestroy.github.io"}
# Bare shared-hosting roots: never list (only their individual subdomains are real sites).
SHARED_ROOTS: set[str] = {
    "github.io", "pages.dev", "vercel.app", "blogspot.com", "netlify.app",
    "workers.dev", "gitbook.io", "wasmer.app",
}
# Big legitimate sites: the whole domain is NEVER listed. Only an exact bad page
# (full link with a path) is listed, e.g. docs.google.com/forms/d/e/xyz.
BIG_ROOTS: tuple[str, ...] = (
    "google.com", "googleusercontent.com", "forms.gle", "goo.gl", "facebook.com", "fb.com",
    "instagram.com", "youtube.com", "microsoft.com", "live.com", "office.com", "sharepoint.com",
    "dropbox.com", "apple.com", "icloud.com", "amazon.com", "amazonaws.com", "paypal.com",
    "linkedin.com", "twitter.com", "x.com", "t.me", "wa.me", "whatsapp.com", "bit.ly",
    "tinyurl.com", "linktr.ee", "cloudflare.com", "wikipedia.org", "canva.com", "notion.site",
    "typeform.com", "jotform.com", "airtable.com", "docusign.net", "adobe.com", "mailchimp.com",
    "tiktok.com", "threads.net", "github.com",
)
# Shorteners and file-sharing sites: only the exact link is listed.
PATH_ONLY: set[str] = {"sharemyhtml.com", "u.gy", "goo.su", "g5.lu", "scan.page"}

FACEBOOK_ROOTS: tuple[str, ...] = ("facebook.com", "fb.com")
PROFILE_ROOTS: tuple[str, ...] = ("instagram.com", "tiktok.com", "x.com", "twitter.com",
                                  "youtube.com", "t.me", "linkedin.com", "threads.net")

# name, urls (tried in order), kind (urls | hosts | csv | urlhaus_csv), category, note, needs_key
SOURCES: list[dict[str, Any]] = [
    {"name": "openphish", "urls": ["https://openphish.com/feed.txt"], "kind": "urls",
     "cat": CATEGORY_PHISH, "note": NOTE_PHISH, "key": False},
    {"name": "phishing_database", "kind": "hosts", "cat": CATEGORY_PHISH, "note": NOTE_PHISH, "key": False,
     "urls": ["https://phish.co.za/latest/phishing-domains-ACTIVE.txt",
              "https://raw.githubusercontent.com/Phishing-Database/Phishing.Database/master/phishing-domains-ACTIVE.txt",
              "https://raw.githubusercontent.com/mitchellkrogza/Phishing.Database/refs/heads/master/phishing-domains-ACTIVE.txt"]},
    # Key goes in the URL path (current abuse.ch format). Only URLs still online are used.
    {"name": "urlhaus", "urls": ["https://urlhaus-api.abuse.ch/v2/files/exports/{key}/recent.csv"],
     "kind": "urlhaus_csv", "cat": CATEGORY_OTHER, "note": NOTE_MALWARE, "key": True},
    {"name": "phishtank", "urls": ["http://data.phishtank.com/data/online-valid.csv"], "kind": "csv",
     "cat": CATEGORY_PHISH, "note": NOTE_PHISH, "key": False},
]


def match_root(host: str, roots: tuple[str, ...]) -> str:
    """Return the root domain that `host` belongs to (itself or a subdomain), else ''."""
    for r in roots:
        if host == r or host.endswith("." + r):
            return r
    return ""


def classify(raw: str) -> tuple[str, str] | None:
    """Sort one feed line into (category, normalized value), or None to skip it.

    The value format must match normalize() in build_data.py and in the website.
    """
    s = raw.strip()
    if not s or s.startswith("#"):
        return None
    low = s.lower()
    if low.startswith("mailto:"):
        addr = low[7:].split("?")[0]
        return ("email", addr) if "@" in addr else None
    if low.startswith("tel:"):
        digits = re.sub(r"^880", "0", re.sub(r"\D", "", low[4:]))
        return ("phone", digits) if len(digits) >= 8 else None
    try:
        p = urlparse(s if "://" in s else "http://" + s)
        host = (p.hostname or "").lower()
    except ValueError:
        return None
    host = re.sub(r"^(www|m|web|mobile|mbasic)\.", "", host)
    if not host or "." not in host or host in FALSE_POSITIVES or host in SHARED_ROOTS:
        return None
    path = re.sub(r"/+$", "", p.path)

    if host == "play.google.com" and path == "/store/apps/details":      # Android app
        pkg = parse_qs(p.query).get("id")
        return ("app", pkg[0].lower()) if pkg else None
    if match_root(host, FACEBOOK_ROOTS):                                  # Facebook page/profile
        if not path:
            return None
        if path.lower() == "/profile.php":
            pid = parse_qs(p.query).get("id")
            return ("page", f"facebook.com/profile.php?id={pid[0]}") if pid else None
        return ("page", f"facebook.com{path.lower()}")
    root = match_root(host, PROFILE_ROOTS)                                # other social profiles
    if root:
        return ("profile", f"{root}{path.lower()}") if path else None
    if match_root(host, BIG_ROOTS) or host in PATH_ONLY:                  # big site: exact page only
        return ("url", f"{host}{path}") if path else None
    return ("url", host)                                                  # dedicated scam host


def load_tranco(offline: Path | None) -> set[str]:
    """Top popular sites (Tranco list). A feed host that is itself in this list is never listed."""
    try:
        if offline:
            text = (offline / "tranco.csv").read_text(encoding="utf-8")
        else:
            req = urllib.request.Request("https://tranco-list.eu/top-1m.csv.zip",
                                         headers={"User-Agent": "TRUSTSCAN-data-builder/1.0"})
            with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
                raw = resp.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                text = z.read(z.namelist()[0]).decode("utf-8", errors="ignore")
    except (urllib.error.URLError, TimeoutError, OSError, zipfile.BadZipFile, FileNotFoundError, IndexError) as err:
        print(f"[tranco] skipped: {type(err).__name__}")
        return set()
    top: set[str] = set()
    for line in text.splitlines()[:TRANCO_TOP]:
        _, _, domain = line.partition(",")
        if domain:
            top.add(domain.strip().lower())
    print(f"[tranco] popular sites loaded: {len(top)}")
    return top


def is_stale(r: dict[str, Any], cutoff: str, feed_names: set[str], top: set[str]) -> bool:
    """Old feed entries, and host-only feed entries that the current rules would not allow."""
    if r.get("src") not in feed_names:
        return False
    if str(r.get("date", "")) < cutoff:
        return True
    if r.get("t") != "url":
        return False
    v = str(r.get("v", ""))
    host = v.split("/")[0]
    if host in FALSE_POSITIVES or host in SHARED_ROOTS:
        return True
    if "/" not in v and v in top:
        return True
    return "/" not in v and (bool(match_root(host, BIG_ROOTS)) or host in PATH_ONLY)


def download(source: dict[str, Any]) -> str:
    """Download one feed as text, trying each address in turn."""
    key = ""
    if source["key"]:
        key = os.environ.get("URLHAUS_KEY", "").strip()
        if not key:
            raise RuntimeError("URLHAUS_KEY is not set (free key: auth.abuse.ch)")
    last_error = "no address"
    for url in source["urls"]:
        req = urllib.request.Request(url.replace("{key}", key),
                                     headers={"User-Agent": "TRUSTSCAN-data-builder/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last_error = str(err)  # never print the URL: it may contain the key
    raise RuntimeError(last_error)


def extract_lines(text: str, kind: str) -> list[str]:
    """Turn a downloaded feed into a list of raw URLs / domains."""
    if kind == "csv":
        return [r.get("url", "") for r in csv.DictReader(io.StringIO(text))
                if (r.get("online") or "yes").lower() != "no"]
    if kind == "urlhaus_csv":
        lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
        return [row[2] for row in csv.reader(lines) if len(row) > 3 and row[3] == "online"]
    return text.splitlines()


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
    before = len(reports)
    top = load_tranco(offline)
    reports = [r for r in reports if not is_stale(r, cutoff, feed_names, top)]
    print(f"Cleanup removed {before - len(reports)} old or no-longer-allowed entries")
    # Duplicate guard: one feed entry per (category, value), across all feeds and all days.
    known: set[tuple[str, str]] = {(str(r.get("t")), str(r.get("v")))
                                   for r in reports if r.get("src") in feed_names}

    for source in SOURCES:
        name: str = source["name"]
        try:
            if offline:
                ext = ".csv" if source["kind"] in ("csv", "urlhaus_csv") else ".txt"
                text = (offline / f"{name}{ext}").read_text(encoding="utf-8")
            else:
                text = download(source)
        except (RuntimeError, FileNotFoundError) as err:
            print(f"[{name}] skipped: {err}")
            continue

        added: Counter[str] = Counter()
        for raw in extract_lines(text, source["kind"]):
            if sum(added.values()) >= MAX_PER_SOURCE:
                break
            item = classify(raw)
            if not item or item in known or (item[0] == "url" and "/" not in item[1] and item[1] in top):
                continue
            known.add(item)
            rtype, value = item
            reports.append({"t": rtype, "v": value, "c": source["cat"], "d": source["note"],
                            "s": "verified", "w": FEED_WEIGHT, "src": name, "date": today.isoformat()})
            added[rtype] += 1
        detail = ", ".join(f"{k}: {n}" for k, n in sorted(added.items())) or "none"
        print(f"[{name}] new entries added: {sum(added.values())} ({detail})")

    REPORTS.parent.mkdir(parents=True, exist_ok=True)
    REPORTS.write_text(json.dumps(reports, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Total reports now: {len(reports)}")


if __name__ == "__main__":
    main()
