#!/usr/bin/env python3
"""Bangladesh sources bot.

1. Adds the official names in source/apps.json to the app category.
2. Reads the feeds in source/feeds.json and saves scam-related headlines to source/bd_news.json.
3. Publishes apps whose Play Store link appears in those articles as "be careful" (never
   "high risk"), with a link to the article. Well-known genuine apps are never listed.
"""
from __future__ import annotations

import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path

from add_manual import CATEGORIES
from build_data import normalize

SRC = Path("source")
KEYWORDS = re.compile(r"scam|fraud|fake|phishing|unauthori[sz]ed|illegal|loan app|প্রতারণা|ভুয়া|অবৈধ|অনুমোদনহীন", re.I)
PACKAGE = re.compile(r"play\.google\.com/store/apps/details\?id=([A-Za-z0-9_.]+)")

# Genuine apps that scam articles often mention; never list them.
SAFE = ("com.bkash.", "com.konasl.nagad", "com.dbbl.", "com.whatsapp", "com.facebook.", "com.instagram.",
        "org.telegram.", "com.google.", "com.android.", "com.imo.", "com.viber.", "com.zhiliaoapp.", "com.ss.android.",
        "com.microsoft.", "com.truecaller", "com.pathao.", "com.daraz.", "com.ibbl.", "com.thecitybank.", "com.bracbank.")


def load(name, default):
    path = SRC / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(name, data):
    (SRC / name).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; TRUSTSCAN-bot/1.0)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read(2_000_000)


def parse_feed(raw, source):
    """RSS items that mention a scam word."""
    out = []
    for item in ET.fromstring(raw).iter("item"):
        title = " ".join((item.findtext("title") or "").split())[:200]
        link = (item.findtext("link") or "").strip()
        if not link.startswith("http") or not KEYWORDS.search(title + " " + (item.findtext("description") or "")):
            continue
        try:
            day = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
        except (TypeError, ValueError):
            day = date.today().isoformat()
        text = re.sub(r"<[^>]+>", " ", html.unescape(item.findtext("description") or ""))
        text = " ".join(html.unescape(text).split())
        if len(text) > 300:
            text = text[:297].rsplit(" ", 1)[0] + "..."
        summary = "" if text.startswith(title) else text
        out.append({"title": title, "url": link, "source": source, "date": day, "summary": summary})
    return out


def merge_apps():
    reports = [r for r in load("reports.json", []) if r.get("src") != "bd_official"]
    count = 0
    for group in load("apps.json", []):
        for name in group["names"]:
            reports.append({"t": "app", "v": name, "c": CATEGORIES[group["cat"]], "d": group["note"], "s": "verified",
                            "w": 3, "src": "bd_official", "u": group["url"], "date": date.today().isoformat()})
            count += 1
    for c in load("app_candidates.json", []):
        if c["id"].lower().startswith(SAFE):
            continue
        reports.append({"t": "app", "v": c["id"], "c": CATEGORIES["other"], "d": "প্রতারণা-বিষয়ক খবরে এই অ্যাপের উল্লেখ আছে। সতর্ক থাকুন।",
                        "s": "pending", "w": 1, "src": "bd_official", "u": c["article"], "date": c["found"]})
        count += 1
    save("reports.json", reports)
    print(f"app entries: {count}")


def detect(value):
    """Same category rules as the website."""
    low = value.lower()
    digits = re.sub(r"[\s-]", "", value)
    if re.fullmatch(r"(\+?880|0)1[3-9]\d{8}", digits):
        return "phone", re.sub(r"^\+?880", "0", digits)
    if re.fullmatch(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", low):
        return "email", low
    if "play.google.com/store/apps/details" in low:
        return "app", value
    bare = re.sub(r"^https?://", "", low)
    host = re.sub(r"^(www|m|web)\.", "", bare.split("/")[0])
    if "/" in bare.rstrip("/") and host in ("facebook.com", "fb.com"):
        return "page", value
    if "/" in bare.rstrip("/") and host in ("instagram.com", "tiktok.com", "x.com", "twitter.com", "youtube.com", "t.me"):
        return "profile", value
    if re.fullmatch(r"[\w-]+(\.[\w-]+)+", host) and " " not in value:
        return "url", value
    return None


def merge_import():
    path = SRC / "import.txt"
    reports = [r for r in load("reports.json", []) if r.get("src") != "import"]
    seen = {(r["t"], normalize(r["t"], str(r["v"]))) for r in reports}
    added = 0
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        value, _, note = (part.strip() for part in line.partition("|"))
        found = detect(value)
        if not found:
            print(f"import skipped (not recognised): line starting {value[:4]}")
            continue
        key = (found[0], normalize(*found))
        if key in seen:
            continue
        seen.add(key)
        reports.append({"t": found[0], "v": found[1], "c": CATEGORIES["other"], "d": note[:300] or "অভিযোগ পাওয়া গেছে, যাচাই হয়নি।",
                        "s": "pending", "w": 1, "src": "import", "u": "", "date": date.today().isoformat()})
        added += 1
    save("reports.json", reports)
    print(f"imported entries: {added}")


def main():
    news = {n["url"]: n for n in load("bd_news.json", [])}
    candidates = {c["id"]: c for c in load("app_candidates.json", [])}
    for feed in load("feeds.json", []):
        if not feed.get("url"):
            continue
        try:
            found = parse_feed(get(feed["url"]), feed["name"])
        except Exception as err:  # one bad source must never stop the daily update
            print(f"failed ({type(err).__name__}): {feed['name']}")
            continue
        print(f"{feed['name']}: {len(found)} items")
        for item in found[:20]:
            if item["url"] in news:
                news[item["url"]] = item
                continue
            news[item["url"]] = item
            try:
                page = get(item["url"]).decode("utf-8", errors="ignore")
            except Exception:
                continue
            for package in set(PACKAGE.findall(page)):
                candidates.setdefault(package, {"id": package, "article": item["url"], "found": date.today().isoformat()})
    save("bd_news.json", sorted(news.values(), key=lambda n: n["date"], reverse=True)[:60])
    save("app_candidates.json", list(candidates.values()))
    merge_apps()
    merge_import()


if __name__ == "__main__":
    main()
