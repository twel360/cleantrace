#!/usr/bin/env python3
"""
CleanTrace Exposure Scanner — checks which data brokers show public search
results for a person, flags them as "exposed" in tracker.csv with their found
profile URL, and writes a clean exposure_report.csv.

Runs 6 polite batched queries (covering all searchable brokers in brokers.yaml)
using either:
  - Brave Search API (official, free tier: 2,000 queries/mo) if BRAVE_API_KEY
    is set or passed via --brave-key, OR
  - DuckDuckGo HTML search (no API key needed; stops cleanly if rate-limited).

Usage:
    python scan.py --person me
    python scan.py --person me --no-city
    python scan.py --person me --brave-key YOUR_KEY
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import app as ct

HERE = Path(__file__).resolve().parent
REPORT_FILE = HERE / "exposure_report.csv"

NON_SEARCHABLE_IDS = {
    "donotcall_registry",
    "optoutprescreen",
    "google_results_about_you",
    "lexisnexis",
    "acxiom",
}

REPORT_FIELDS = [
    "person",
    "broker_id",
    "broker_name",
    "priority",
    "found",
    "profile_url",
    "optout_url",
    "match_title",
    "match_snippet",
    "scanned_at",
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def root_domain(url: str) -> str:
    if not url:
        return ""
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        parts = host.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else host
    except Exception:
        return ""


def broker_domain(broker: dict) -> str:
    return root_domain(broker.get("search_url") or broker.get("optout_url") or "")


def build_query(batch: list[dict], person: dict, include_city: bool = True) -> str:
    full_name = f"{person.get('first_name', '')} {person.get('last_name', '')}".strip()
    parts = [f'"{full_name}"']
    if include_city:
        city = (person.get("city") or "").strip()
        st = (person.get("state") or "").strip().upper()
        st_full = ct.STATES.get(st, "")
        if city and st_full:
            parts.append(f'("{city}" OR "{st_full}")')
        elif city:
            parts.append(f'"{city}"')
        elif st_full:
            parts.append(f'"{st_full}"')
    domains = sorted({broker_domain(b) for b in batch if broker_domain(b)})
    if domains:
        parts.append("(" + " OR ".join(f"site:{d}" for d in domains) + ")")
    return " ".join(parts)


def _strip_tags(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def search_brave(query: str, api_key: str) -> list[dict]:
    url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(
        {"q": query, "count": 20}
    )
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    results = []
    for item in (data.get("web") or {}).get("results") or []:
        results.append({
            "url": item.get("url") or "",
            "title": item.get("title") or "",
            "snippet": item.get("description") or "",
        })
    return results


def search_ddg_html(query: str) -> tuple[list[dict], str | None]:
    """Query DuckDuckGo's lightweight HTML endpoint. Stops cleanly if challenged."""
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        return [], f"Search request failed: {e}"

    lower = body.lower()
    if "anomaly-modal" in lower or "bots use duckduckgo" in lower or "captcha" in lower:
        return [], "DuckDuckGo rate-limited this automated request. Try again in a minute, use a free Brave Search API key, or use the manual Google/DuckDuckGo batch buttons."

    results = []
    # Parse result blocks from DDG HTML
    link_re = re.compile(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    snip_re = re.compile(
        r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|span)>',
        re.IGNORECASE | re.DOTALL,
    )
    links = link_re.findall(body)
    snips = snip_re.findall(body)

    for idx, (href, raw_title) in enumerate(links):
        href = html.unescape(href)
        # Unwrap DDG redirect URLs (/l/?uddg=...)
        if "uddg=" in href:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            if qs.get("uddg"):
                href = qs["uddg"][0]
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith("http"):
            continue
        title = _strip_tags(raw_title)
        snippet = _strip_tags(snips[idx]) if idx < len(snips) else ""
        results.append({"url": href, "title": title, "snippet": snippet})
    return results, None


def run_scan(
    person_id: str | None = None,
    include_city: bool = True,
    brave_api_key: str = "",
    batch_size: int = 6,
    update_tracker: bool = True,
    on_progress=None,
) -> dict:
    people = ct.load_people()
    if not people:
        raise ValueError("No profiles found in people.yaml.")
    person = (
        next((p for p in people if p["id"] == person_id), None)
        if person_id
        else people[0]
    )
    if not person:
        raise ValueError(f"Profile '{person_id}' not found in people.yaml.")

    brokers = ct.load_brokers()
    searchable = [
        b for b in brokers if b["id"] not in NON_SEARCHABLE_IDS and broker_domain(b)
    ]

    api_key = (brave_api_key or os.environ.get("BRAVE_API_KEY") or "").strip()
    engine = "brave_api" if api_key else "duckduckgo_html"

    # Map domain -> list of brokers sharing that domain
    by_domain: dict[str, list[dict]] = {}
    for b in searchable:
        by_domain.setdefault(broker_domain(b), []).append(b)

    hits: dict[str, dict] = {}
    warning = None
    batches = [searchable[i : i + batch_size] for i in range(0, len(searchable), batch_size)]

    for i, batch in enumerate(batches, 1):
        query = build_query(batch, person, include_city=include_city)
        if on_progress:
            on_progress(i, len(batches), query)

        if api_key:
            try:
                results = search_brave(query, api_key)
                err = None
            except Exception as e:
                results, err = [], f"Brave Search API error: {e}"
        else:
            results, err = search_ddg_html(query)

        if err:
            warning = err
            break

        for r in results:
            dom = root_domain(r["url"])
            if dom in by_domain:
                for b in by_domain[dom]:
                    # Keep first (most relevant) match per broker
                    if b["id"] not in hits:
                        hits[b["id"]] = r

        if i < len(batches):
            time.sleep(0.5 if api_key else 1.8)

    # Build report rows & save exposure_report.csv
    scanned_at = dt.datetime.now().isoformat(timespec="seconds")
    report_rows = []
    for b in searchable:
        hit = hits.get(b["id"])
        report_rows.append({
            "person": person["id"],
            "broker_id": b["id"],
            "broker_name": b["name"],
            "priority": b["priority"],
            "found": "yes" if hit else "no",
            "profile_url": hit["url"] if hit else "",
            "optout_url": b.get("optout_url") or "",
            "match_title": hit["title"] if hit else "",
            "match_snippet": hit["snippet"] if hit else "",
            "scanned_at": scanned_at,
        })

    tmp = REPORT_FILE.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REPORT_FIELDS)
        w.writeheader()
        for row in report_rows:
            w.writerow(row)
    os.replace(tmp, REPORT_FILE)

    # Flag matched brokers as "exposed" in tracker.csv (without overwriting submitted ones)
    newly_flagged = []
    if update_tracker and hits:
        today = dt.date.today().isoformat()
        with ct.DATA_LOCK:
            tracker = ct.load_tracker()
            for bid, hit in hits.items():
                prev = tracker.get((person["id"], bid))
                if prev and prev.get("status") in ("submitted", "awaiting_email"):
                    continue
                tracker[(person["id"], bid)] = {
                    "person": person["id"],
                    "broker": bid,
                    "status": "exposed",
                    "date": today,
                    "profile_url": hit["url"],
                    "recheck_after": "",
                    "notes": prev.get("notes", "") if prev else "Auto-found by scanner",
                }
                newly_flagged.append(bid)
            ct.save_tracker(tracker)

    return {
        "ok": True,
        "engine": engine,
        "person": person["id"],
        "scanned": len(searchable),
        "found_count": len(hits),
        "newly_flagged": newly_flagged,
        "warning": warning,
        "report_path": str(REPORT_FILE),
        "rows": report_rows,
    }


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Auto-scan data brokers and generate exposure_report.csv")
    ap.add_argument("--person", help="Profile id from people.yaml")
    ap.add_argument("--no-city", action="store_true", help="Search by name only without city/state")
    ap.add_argument("--brave-key", default="", help="Optional Brave Search API key (or set BRAVE_API_KEY)")
    ap.add_argument("--no-tracker", action="store_true", help="Only write exposure_report.csv, don't update tracker.csv")
    args = ap.parse_args(argv)

    def log(i, total, _q):
        print(f"  Scanning batch {i}/{total}...")

    print("Starting CleanTrace Exposure Scan...")
    res = run_scan(
        person_id=args.person,
        include_city=not args.no_city,
        brave_api_key=args.brave_key,
        update_tracker=not args.no_tracker,
        on_progress=log,
    )
    if res["warning"]:
        print(f"\nWarning: {res['warning']}")
    print(f"\nDone! Found {res['found_count']} exposed site(s) out of {res['scanned']} checked.")
    for r in res["rows"]:
        if r["found"] == "yes":
            print(f"  [EXPOSED] {r['broker_name']:<26} {r['profile_url']}")
    print(f"\nSaved CSV report to: {res['report_path']}")


if __name__ == "__main__":
    main()
