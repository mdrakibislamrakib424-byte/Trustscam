#!/usr/bin/env python3
"""TRUSTSCAN data builder.

Reads  source/reports.json  (one big list of verified reports) and writes
the small sharded files the website loads:

    data/<type>/<key>.json   -> reports for that shard
    data/meta.json           -> {"updated": "YYYY-MM-DD", "total": N}
    data/trending.json       -> top categories

Usage:  python3 build_data.py
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

SOURCE: Path = Path("source/reports.json")
OUT: Path = Path("data")

VALID_TYPES: set[str] = {"phone", "email", "url", "profile", "page", "app"}
VALID_STATUS: set[str] = {"verified", "pending", "disputed"}

# Bangla category -> English (used for the trending list).
CAT_EN: dict[str, str] = {
    "ভুয়া অনলাইন শপ": "Fake online shop",
    "ফিশিং / ভুয়া লগইন": "Phishing / fake login",
    "লোন বা চাকরির প্রতারণা": "Loan or job scam",
    "ভুয়া পেমেন্ট / বিকাশ-নগদ": "Fake payment / bKash-Nagad",
    "অন্যান্য": "Other",
}
CAT_BN: dict[str, str] = {en: bn for bn, en in CAT_EN.items()}


def normalize(rtype: str, raw: str) -> str:
    """Must match normalize() in the website exactly."""
    if rtype == "url":
        # host (lower case) + path (case kept); no scheme, www, query, fragment or trailing slash
        r = re.sub(r"^https?://", "", raw.strip(), flags=re.I)
        r = re.sub(r"^www\.", "", r, flags=re.I)
        r = r.split("#")[0].split("?")[0]
        host, sep, path = r.partition("/")
        return host.lower() + re.sub(r"/+$", "", sep + path)
    s: str = raw.strip().lower()
    if rtype == "phone":
        s = re.sub(r"\D", "", s)
        s = re.sub(r"^880", "0", s)
    elif rtype in ("profile", "page"):
        s = re.sub(r"^https?://(www\.|m\.|web\.|mobile\.|mbasic\.)?", "", s).split("#")[0]
        if "/profile.php" not in s:
            s = s.split("?")[0]
        s = re.sub(r"/+$", "", s)
        s = re.sub(r"^fb\.com/", "facebook.com/", s)
    elif rtype == "app":
        m = re.search(r"[?&]id=([a-z0-9._]+)", s)
        if m:
            s = m.group(1)
    return s


def shard_key(rtype: str, value: str) -> str:
    """Must match shardKey() in the website exactly."""
    return value[:3] if rtype == "phone" else value[:2]


def mask(rtype: str, v: str) -> str:
    """Phone numbers and emails are only shown partly in the public browse lists."""
    if rtype == "phone" and len(v) > 6:
        return v[:3] + "*" * (len(v) - 6) + v[-3:]
    if rtype == "email" and "@" in v:
        local, _, domain = v.partition("@")
        return local[:1] + "***@" + domain
    return v


def load_reports(path: Path) -> list[dict[str, Any]]:
    """Load and validate the source list; bad rows are skipped with a warning."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.exit(f"Missing file: {path}")
    except json.JSONDecodeError as err:
        sys.exit(f"Invalid JSON in {path}: {err}")
    if not isinstance(data, list):
        sys.exit("source/reports.json must contain a JSON list")

    clean: list[dict[str, Any]] = []
    for i, row in enumerate(data):
        try:
            rtype = str(row["t"])
            if rtype not in VALID_TYPES:
                raise ValueError(f"unknown type '{rtype}'")
            value = normalize(rtype, str(row["v"]))
            if not value:
                raise ValueError("empty value")
            status = str(row.get("s", "verified"))
            if status not in VALID_STATUS:
                raise ValueError(f"unknown status '{status}'")
            clean.append({
                "t": rtype,
                "v": value,
                "c": str(row.get("c", "")).strip()[:80],
                "d": str(row.get("d", "")).strip()[:500],
                "s": status,
                "w": max(1, int(row.get("w", 1))),
            })
        except (KeyError, ValueError, TypeError) as err:
            print(f"  skipped row {i}: {err}")
    return clean


def main() -> None:
    reports = load_reports(SOURCE)

    # Remove exact duplicates (same item, category and text).
    seen: set[tuple[str, str, str, str]] = set()
    unique: list[dict[str, Any]] = []
    for r in reports:
        sig = (r["t"], r["v"], r["c"], r["d"])
        if sig not in seen:
            seen.add(sig)
            unique.append(r)

    # Group into shards.
    shards: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in unique:
        row_out = {k: r[k] for k in ("v", "c", "d", "s")}
        if r["w"] > 1:
            row_out["w"] = r["w"]
        shards[(r["t"], shard_key(r["t"], r["v"]))].append(row_out)

    # Rebuild the data folder from scratch so deleted reports disappear.
    if OUT.exists():
        shutil.rmtree(OUT)
    for (rtype, key), rows in shards.items():
        folder = OUT / rtype
        folder.mkdir(parents=True, exist_ok=True)
        # File name = URL-encoded key, exactly like encodeURIComponent in the site.
        target = folder / f"{quote(key, safe='')}.json"
        target.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Trending: top categories (verified only).
    counts: Counter[str] = Counter(
        CAT_EN.get(r["c"], r["c"]) for r in unique if r["s"] == "verified" and r["c"]
    )
    trending = [
        {"bn": CAT_BN.get(en, en), "en": en, "n": n} for en, n in counts.most_common(6)
    ]
    # Browse lists: one compact file per category -> [[value, weight], ...] sorted A-Z.
    weights: dict[tuple[str, str], int] = defaultdict(int)
    for r in unique:
        weights[(r["t"], r["v"])] += r["w"]
    counts: dict[str, int] = {}
    for rtype in sorted(VALID_TYPES):
        items = sorted((mask(rtype, v), w) for (t, v), w in weights.items() if t == rtype)
        if not items:
            continue
        counts[rtype] = len(items)
        folder = OUT / rtype
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "list.json").write_text(
            json.dumps([[v, w] for v, w in items], ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    OUT.mkdir(exist_ok=True)
    (OUT / "trending.json").write_text(json.dumps(trending, ensure_ascii=False), encoding="utf-8")
    (OUT / "meta.json").write_text(
        json.dumps({"updated": date.today().isoformat(), "total": len(unique), "counts": counts}), encoding="utf-8"
    )
    print(f"Done: {len(unique)} reports, {len(shards)} shard files, {len(trending)} trending items.")


if __name__ == "__main__":
    main()
