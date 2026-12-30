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
from datetime import date, timedelta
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


OFFICIAL_SRC: Path = Path("source/official.txt")
WORLD_SRC: Path = Path("source/world.json")


def build_official() -> int:
    """source/official.txt -> data/official.json.  Line: name | type | value | source link | watch(yes/no)"""
    rows: list[dict[str, Any]] = []
    if OFFICIAL_SRC.exists():
        for n, raw in enumerate(OFFICIAL_SRC.read_text(encoding="utf-8").splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            p = [x.strip() for x in line.split("|")]
            if len(p) < 4 or p[1] not in VALID_TYPES or not p[2] or not p[3].lower().startswith("http"):
                print(f"official.txt line {n} skipped (needs: name | type | value | http source)")
                continue
            rows.append({"n": p[0][:60], "t": p[1], "v": normalize(p[1], p[2]), "u": p[3][:300],
                         "k": len(p) > 4 and p[4].lower() == "yes"})
    (OUT / "official.json").write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(rows)


def build_week(unique: list[dict[str, Any]], official: list[dict[str, Any]]) -> None:
    """Weekly summary. It is only 'ready' once the data is at least 7 days old, so the first
    bulk import is never shown as 'new this week'."""
    today = date.today()
    dated = [r for r in unique if r.get("date")]
    first = min((r["date"] for r in dated), default=today.isoformat())
    ready = (today - date.fromisoformat(first)).days >= 7
    since = (today - timedelta(days=7)).isoformat()
    recent = [r for r in dated if r["date"] >= since] if ready else []
    brands: Counter[str] = Counter()
    for o in official:
        label = o["v"].split(".")[0]
        if o["t"] == "url" and len(label) >= 4:
            brands[o["n"]] = sum(1 for r in recent if label in r["v"].lower())
    out = {"since": since, "ready": ready, "new_total": len(recent),
           "by_type": dict(Counter(r["t"] for r in recent)), "by_cat": dict(Counter(r["c"] for r in recent)),
           "brands": [[n, c] for n, c in brands.most_common(5) if c > 0]}
    (OUT / "week.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def build_world() -> int:
    """source/world.json (hand-maintained, sourced statistics) -> data/world.json, World first then A-Z."""
    if not WORLD_SRC.exists():
        return 0
    try:
        data = json.loads(WORLD_SRC.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        print(f"world.json is invalid: {err}")
        return 0
    rows = [r for r in data.get("rows", []) if isinstance(r, dict) and r.get("c") and r.get("v")
            and str(r.get("u", "")).lower().startswith("http")]

    def order(r: dict[str, Any]) -> tuple[int, str, int]:
        try:
            year = -int(r.get("y", 0))
        except (TypeError, ValueError):
            year = 0
        return (0 if r["c"].get("en") == "World" else 1, str(r["c"].get("en", "")), year)

    rows.sort(key=order)
    news_file = WORLD_SRC.with_name("bd_news.json")        # written by fetch_bd.py
    if news_file.exists():
        Path("data").mkdir(exist_ok=True)
        Path("data/bd_news.json").write_text(news_file.read_text(encoding="utf-8"), encoding="utf-8")
    info_file = WORLD_SRC.with_name("world_info.json")     # written by fetch_world.py
    info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
    for r in rows:
        if r["u"] in info:
            r["i"] = info[r["u"]]
    out = {"updated": data.get("updated", ""), "note": data.get("note", {}), "rows": rows}
    (OUT / "world.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(rows)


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
                "u": str(row.get("u", ""))[:300] if str(row.get("u", "")).lower().startswith("http") else "",
                "date": str(row.get("date", ""))[:10],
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
        if r["u"]:
            row_out["u"] = r["u"]          # source link (only verified manual entries carry one)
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
        # Admin-verified phone numbers are listed in full; every other number stays partly hidden.
        verified = {(r["t"], r["v"]) for r in unique if r.get("s") == "verified"}
        items = sorted((v if t == "phone" and (t, v) in verified else mask(t, v), w)
                       for (t, v), w in weights.items() if t == rtype)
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
    n_official = build_official()
    official_rows = json.loads((OUT / "official.json").read_text(encoding="utf-8"))
    build_week(unique, official_rows)
    n_world = build_world()
    print(f"Official entries: {n_official} | world statistics rows: {n_world}")
    print(f"Done: {len(unique)} reports, {len(shards)} shard files, {len(trending)} trending items.")


if __name__ == "__main__":
    main()
