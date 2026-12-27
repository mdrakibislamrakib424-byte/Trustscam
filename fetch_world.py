#!/usr/bin/env python3
"""Read every source page listed in source/world.json and save its title and short summary
to source/world_info.json, so the website can show them without leaving the page.

The statistics themselves (the numbers) are NOT changed; they stay hand-checked.
If a page cannot be read, the previously saved text is kept.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

WORLD = Path("source/world.json")
INFO = Path("source/world_info.json")


class Meta(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title" and not self.title:
            self._in_title = True
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def extract(html: str) -> dict[str, str] | None:
    p = Meta()
    p.feed(html)
    title = " ".join((p.meta.get("og:title") or p.title).split())[:160]
    summary = " ".join((p.meta.get("og:description") or p.meta.get("description") or "").split())
    if len(summary) > 300:
        summary = summary[:297].rsplit(" ", 1)[0] + "..."
    # Bot-check pages are not real content.
    if not summary or any(w in title.lower() for w in ("just a moment", "access denied", "attention required")):
        return None
    return {"title": title, "summary": summary}


def main() -> None:
    urls = sorted({r["u"] for r in json.loads(WORLD.read_text(encoding="utf-8")).get("rows", []) if r.get("u")})
    info = json.loads(INFO.read_text(encoding="utf-8")) if INFO.exists() else {}
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; TRUSTSCAN-bot/1.0)"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                if "html" not in resp.headers.get("Content-Type", ""):
                    print(f"skipped (not a web page): {url}")
                    continue
                found = extract(resp.read(1_500_000).decode("utf-8", errors="ignore"))
        except Exception as err:  # one bad source must never stop the daily update
            print(f"failed ({type(err).__name__}): {url}")
            continue
        if found:
            info[url] = {**found, "read": date.today().isoformat()}
            print(f"ok: {url}")
        else:
            print(f"no summary: {url}")
    INFO.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
