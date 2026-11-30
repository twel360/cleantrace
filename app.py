#!/usr/bin/env python3
"""
Local Web Dashboard server for Data Broker Opt-Out Helper.

Runs strictly on 127.0.0.1 (your computer only) and opens in your normal
browser so sites don't block you with automated-browser security loops.

Usage:
    python app.py              # start server and open browser
    python app.py --port 8765  # custom port
    python app.py --no-open    # don't auto-open browser tab
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import http.server
import json
import mimetypes
import os
import re
import socketserver
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("Missing dependency PyYAML. Run:  pip install -r requirements.txt")

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE / "web"
BROKERS_FILE = HERE / "brokers.yaml"
PEOPLE_FILE = HERE / "people.yaml"
TRACKER_FILE = HERE / "tracker.csv"
RECHECK_DAYS = 90

TRACKER_FIELDS = ["person", "broker", "status", "date", "profile_url", "recheck_after", "notes"]
VALID_STATUSES = {"pending", "exposed", "submitted", "verified_removed", "awaiting_email", "not_found", "manual", "skipped"}
RECHECKABLE = {"submitted", "verified_removed", "awaiting_email", "not_found"}

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

DATA_LOCK = threading.Lock()
ACTIVE_PERSON_ID: str | None = None


# ------------------------------------------------------------------ storage

def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def load_brokers() -> list[dict]:
    if not BROKERS_FILE.exists():
        return []
    with BROKERS_FILE.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    items = data.get("brokers") or []
    result = []
    for b in items:
        if not isinstance(b, dict) or not b.get("id") or not b.get("name"):
            continue
        item = dict(b)
        item["priority"] = int(item.get("priority", 3))
        item["email_confirm"] = bool(item.get("email_confirm", False))
        item["phone_call"] = bool(item.get("phone_call", False))
        item["extra_fields"] = list(item.get("extra_fields") or [])
        item["notes"] = " ".join(str(item.get("notes") or "").split())
        item["search_url"] = str(item.get("search_url") or "").strip()
        item["search_template"] = str(item.get("search_template") or "").strip()
        item["optout_url"] = str(item.get("optout_url") or "").strip()
        item["optout_email"] = str(item.get("optout_email") or "").strip()
        result.append(item)
    return result


def save_brokers(brokers: list[dict]) -> None:
    cleaned = []
    for b in brokers:
        entry = {
            "id": b["id"],
            "name": b["name"],
            "priority": int(b.get("priority", 3)),
        }
        if b.get("search_template"):
            entry["search_template"] = b["search_template"]
        if b.get("search_url"):
            entry["search_url"] = b["search_url"]
        if b.get("optout_url"):
            entry["optout_url"] = b["optout_url"]
        if b.get("optout_email"):
            entry["optout_email"] = b["optout_email"]
        if b.get("email_confirm"):
            entry["email_confirm"] = True
        if b.get("phone_call"):
            entry["phone_call"] = True
        if b.get("extra_fields"):
            entry["extra_fields"] = list(b["extra_fields"])
        if b.get("notes"):
            entry["notes"] = b["notes"]
        cleaned.append(entry)
    text = yaml.safe_dump({"brokers": cleaned}, sort_keys=False, allow_unicode=True, width=100)
    _atomic_write_text(BROKERS_FILE, text)


def load_people() -> list[dict]:
    if not PEOPLE_FILE.exists():
        return []
    with PEOPLE_FILE.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    items = data.get("people") or []
    result = []
    for p in items:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        item = {
            "id": str(p.get("id", "")).strip(),
            "first_name": str(p.get("first_name") or "").strip(),
            "last_name": str(p.get("last_name") or "").strip(),
            "middle_name": str(p.get("middle_name") or "").strip(),
            "email": str(p.get("email") or "").strip(),
            "city": str(p.get("city") or "").strip(),
            "state": str(p.get("state") or "").strip().upper(),
            "zip": str(p.get("zip") or "").strip(),
            "phone": str(p.get("phone") or "").strip(),
            "address": str(p.get("address") or "").strip(),
            "birth_date": str(p.get("birth_date") or "").strip(),
            "other_names": [str(x).strip() for x in (p.get("other_names") or []) if str(x).strip()],
            "past_cities": [str(x).strip() for x in (p.get("past_cities") or []) if str(x).strip()],
        }
        result.append(item)
    return result


def save_people(people: list[dict]) -> None:
    text = yaml.safe_dump({"people": people}, sort_keys=False, allow_unicode=True, width=100)
    _atomic_write_text(PEOPLE_FILE, text)


def load_tracker() -> dict[tuple[str, str], dict]:
    rows: dict[tuple[str, str], dict] = {}
    if TRACKER_FILE.exists():
        with TRACKER_FILE.open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("person") and r.get("broker"):
                    rows[(r["person"], r["broker"])] = {
                        k: r.get(k, "") for k in TRACKER_FIELDS
                    }
    return rows


def save_tracker(rows: dict[tuple[str, str], dict]) -> None:
    tmp = TRACKER_FILE.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRACKER_FIELDS)
        w.writeheader()
        for key in sorted(rows):
            w.writerow(rows[key])
    os.replace(tmp, TRACKER_FILE)


def tracker_as_nested(rows: dict[tuple[str, str], dict]) -> dict[str, dict[str, dict]]:
    nested: dict[str, dict[str, dict]] = {}
    for (person, broker), row in rows.items():
        nested.setdefault(person, {})[broker] = row
    return nested


def slugify_id(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s or "item"


# ------------------------------------------------------------------ HTTP API

class ReusableTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class AppHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        # Keep terminal clean unless an error occurs
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self._send_json({"error": "Not found"}, 404)
            return
        ctype, _ = mimetypes.guess_type(str(path))
        if path.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif path.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif path.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/state":
            with DATA_LOCK:
                people = load_people()
                brokers = load_brokers()
                tracker = tracker_as_nested(load_tracker())
            self._send_json({
                "people": people,
                "brokers": brokers,
                "tracker": tracker,
                "states": STATES,
                "recheck_days": RECHECK_DAYS,
                "today": dt.date.today().isoformat(),
            })
            return

        if path == "/api/active-profile":
            with DATA_LOCK:
                people = load_people()
                brokers = load_brokers()
                chosen = next((p for p in people if p["id"] == ACTIVE_PERSON_ID), None) or (people[0] if people else None)
            if not chosen:
                self._send_json({"profile": None, "domains": []})
                return
            st = (chosen.get("state") or "").upper()
            domains = set()
            for b in brokers:
                for key in ("optout_url", "search_url"):
                    u = b.get(key) or ""
                    if u:
                        host = urllib.parse.urlparse(u).hostname or ""
                        if host:
                            parts = host.lower().split(".")
                            if len(parts) >= 2:
                                domains.add(".".join(parts[-2:]))
            dob = chosen.get("birth_date", "")
            dob_parts = dob.split("-") if len(dob.split("-")) == 3 else ["", "", ""]
            profile = {
                "id": chosen["id"],
                "first_name": chosen.get("first_name", ""),
                "middle_name": chosen.get("middle_name", ""),
                "last_name": chosen.get("last_name", ""),
                "full_name": f"{chosen.get('first_name', '')} {chosen.get('last_name', '')}".strip(),
                "email": chosen.get("email", ""),
                "city": chosen.get("city", ""),
                "state": st,
                "state_full": STATES.get(st, ""),
                "city_state": f"{chosen.get('city', '')}, {st}" if chosen.get("city") and st else "",
                "zip": chosen.get("zip", ""),
                "birth_date": dob,
                "birth_year": dob_parts[0],
                "birth_month": str(int(dob_parts[1])) if dob_parts[1].isdigit() else "",
                "birth_day": str(int(dob_parts[2])) if dob_parts[2].isdigit() else "",
            }
            self._send_json({"profile": profile, "domains": sorted(domains)})
            return

        if path == "/api/exposure-csv":
            report = HERE / "exposure_report.csv"
            if not report.exists():
                self._send_json({"error": "No exposure_report.csv yet. Run an Auto-Scan first."}, 404)
                return
            data = report.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="exposure_report.csv"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/export":
            if TRACKER_FILE.exists():
                data = TRACKER_FILE.read_bytes()
            else:
                data = (",".join(TRACKER_FIELDS) + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="tracker.csv"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        # Serve static frontend files
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())):
            self._send_json({"error": "Forbidden"}, 403)
            return
        self._send_file(target)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json()
        except Exception as e:
            self._send_json({"error": f"Invalid JSON: {e}"}, 400)
            return

        if path == "/api/scan":
            import scan as scanner_mod
            person = str(body.get("person") or "").strip() or None
            include_city = bool(body.get("include_city", True))
            brave_key = str(body.get("brave_api_key") or "").strip()
            try:
                res = scanner_mod.run_scan(
                    person_id=person,
                    include_city=include_city,
                    brave_api_key=brave_key,
                    update_tracker=True,
                )
                self._send_json(res)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/active-person":
            global ACTIVE_PERSON_ID
            pid = str(body.get("person") or "").strip()
            if pid:
                ACTIVE_PERSON_ID = pid
            self._send_json({"ok": True, "active_person": ACTIVE_PERSON_ID})
            return

        if path == "/api/tracker/bulk":
            person = str(body.get("person") or "").strip()
            updates = body.get("updates") or []
            if not person or not isinstance(updates, list):
                self._send_json({"error": "Invalid bulk update payload"}, 400)
                return
            today = dt.date.today()
            changed = {}
            with DATA_LOCK:
                rows = load_tracker()
                for item in updates:
                    broker = str(item.get("broker") or "").strip()
                    status = str(item.get("status") or "").strip()
                    if not broker or status not in VALID_STATUSES:
                        continue
                    if status == "pending":
                        rows.pop((person, broker), None)
                        changed[broker] = None
                    else:
                        prev = rows.get((person, broker), {})
                        row = {
                            "person": person,
                            "broker": broker,
                            "status": status,
                            "date": today.isoformat(),
                            "profile_url": item.get("profile_url", prev.get("profile_url", "")),
                            "recheck_after": (today + dt.timedelta(days=RECHECK_DAYS)).isoformat() if status in RECHECKABLE else "",
                            "notes": item.get("notes", prev.get("notes", "")),
                        }
                        rows[(person, broker)] = row
                        changed[broker] = row
                save_tracker(rows)
            self._send_json({"ok": True, "changed": changed})
            return

        if path == "/api/tracker":
            person = str(body.get("person") or "").strip()
            broker = str(body.get("broker") or "").strip()
            status = str(body.get("status") or "").strip()
            profile_url = str(body.get("profile_url") or "").strip()
            notes = str(body.get("notes") or "").strip()

            if not person or not broker or status not in VALID_STATUSES:
                self._send_json({"error": "Invalid person, broker, or status"}, 400)
                return

            with DATA_LOCK:
                rows = load_tracker()
                if status == "pending":
                    rows.pop((person, broker), None)
                    row = None
                else:
                    today = dt.date.today()
                    prev = rows.get((person, broker), {})
                    row = {
                        "person": person,
                        "broker": broker,
                        "status": status,
                        "date": today.isoformat(),
                        "profile_url": profile_url if "profile_url" in body else prev.get("profile_url", ""),
                        "recheck_after": (today + dt.timedelta(days=RECHECK_DAYS)).isoformat() if status in RECHECKABLE else "",
                        "notes": notes if "notes" in body else prev.get("notes", ""),
                    }
                    rows[(person, broker)] = row
                save_tracker(rows)
            self._send_json({"ok": True, "row": row})
            return

        if path == "/api/people":
            first_name = str(body.get("first_name") or "").strip()
            last_name = str(body.get("last_name") or "").strip()
            email = str(body.get("email") or "").strip()
            if not first_name or not last_name or not email:
                self._send_json({"error": "First name, last name, and email are required."}, 400)
                return
            state = str(body.get("state") or "").strip().upper()
            if state and state not in STATES:
                self._send_json({"error": f"State must be a 2-letter US code (e.g. OR), got '{state}'."}, 400)
                return

            pid = str(body.get("id") or "").strip() or slugify_id(first_name)
            orig_id = str(body.get("original_id") or "").strip()
            other_names = body.get("other_names") or []
            if isinstance(other_names, str):
                other_names = [x.strip() for x in other_names.split(",") if x.strip()]
            past_cities = body.get("past_cities") or []
            if isinstance(past_cities, str):
                past_cities = [x.strip() for x in past_cities.split(";") if x.strip()]

            person_obj = {
                "id": pid,
                "first_name": first_name,
                "last_name": last_name,
                "middle_name": str(body.get("middle_name") or "").strip(),
                "email": email,
                "city": str(body.get("city") or "").strip(),
                "state": state,
                "zip": str(body.get("zip") or "").strip(),
                "phone": str(body.get("phone") or "").strip(),
                "address": str(body.get("address") or "").strip(),
                "birth_date": str(body.get("birth_date") or "").strip(),
                "other_names": other_names,
                "past_cities": past_cities,
            }

            with DATA_LOCK:
                people = load_people()
                match_id = orig_id or pid
                replaced = False
                for i, p in enumerate(people):
                    if p["id"] == match_id:
                        people[i] = person_obj
                        replaced = True
                        break
                if not replaced:
                    if any(p["id"] == pid for p in people):
                        self._send_json({"error": f"Person id '{pid}' already exists."}, 400)
                        return
                    people.append(person_obj)
                save_people(people)
            self._send_json({"ok": True, "person": person_obj})
            return

        if path == "/api/brokers":
            name = str(body.get("name") or "").strip()
            if not name:
                self._send_json({"error": "Broker name is required."}, 400)
                return
            bid = str(body.get("id") or "").strip() or slugify_id(name)
            orig_id = str(body.get("original_id") or "").strip()
            try:
                priority = int(body.get("priority", 2))
                if priority not in (1, 2, 3):
                    priority = 2
            except (TypeError, ValueError):
                priority = 2

            extra = body.get("extra_fields") or []
            if isinstance(extra, str):
                extra = [x.strip() for x in extra.split(",") if x.strip()]

            broker_obj = {
                "id": bid,
                "name": name,
                "priority": priority,
                "search_url": str(body.get("search_url") or "").strip(),
                "search_template": str(body.get("search_template") or "").strip(),
                "optout_url": str(body.get("optout_url") or "").strip(),
                "optout_email": str(body.get("optout_email") or "").strip(),
                "email_confirm": bool(body.get("email_confirm", False)),
                "phone_call": bool(body.get("phone_call", False)),
                "extra_fields": extra,
                "notes": str(body.get("notes") or "").strip(),
            }

            with DATA_LOCK:
                brokers = load_brokers()
                match_id = orig_id or bid
                replaced = False
                for i, b in enumerate(brokers):
                    if b["id"] == match_id:
                        brokers[i] = broker_obj
                        replaced = True
                        break
                if not replaced:
                    if any(b["id"] == bid for b in brokers):
                        self._send_json({"error": f"Broker id '{bid}' already exists."}, 400)
                        return
                    brokers.append(broker_obj)
                save_brokers(brokers)
            self._send_json({"ok": True, "broker": broker_obj})
            return

        self._send_json({"error": "Unknown endpoint"}, 404)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/brokers/"):
            bid = urllib.parse.unquote(path[len("/api/brokers/"):]).strip()
            with DATA_LOCK:
                brokers = load_brokers()
                new_brokers = [b for b in brokers if b["id"] != bid]
                if len(new_brokers) == len(brokers):
                    self._send_json({"error": "Broker not found"}, 404)
                    return
                save_brokers(new_brokers)
            self._send_json({"ok": True})
            return

        if path.startswith("/api/people/"):
            pid = urllib.parse.unquote(path[len("/api/people/"):]).strip()
            with DATA_LOCK:
                people = load_people()
                new_people = [p for p in people if p["id"] != pid]
                if len(new_people) == len(people):
                    self._send_json({"error": "Person not found"}, 404)
                    return
                save_people(new_people)
            self._send_json({"ok": True})
            return

        self._send_json({"error": "Unknown endpoint"}, 404)


def start_server(port: int = 8765, open_browser: bool = True) -> None:
    if not WEB_DIR.exists():
        sys.exit(f"Missing web UI folder at {WEB_DIR}")

    server = None
    chosen_port = port
    for candidate in range(port, port + 20):
        try:
            server = ReusableTCPServer(("127.0.0.1", candidate), AppHandler)
            chosen_port = candidate
            break
        except OSError:
            continue

    if server is None:
        sys.exit(f"Could not bind to any port in range {port}-{port + 19}.")

    url = f"http://127.0.0.1:{chosen_port}"
    print("=" * 64)
    print(f"  CleanTrace Dashboard running at:  {url}")
    print("  100% local (only accessible from this computer).")
    print("  Press Ctrl+C in this window to stop.")
    print("=" * 64)

    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down. All progress is saved.")
    finally:
        server.server_close()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Local Web Dashboard for Data Broker Opt-Outs.")
    ap.add_argument("--port", type=int, default=8765, help="Local port (default: 8765)")
    ap.add_argument("--no-open", action="store_true", help="Don't automatically open a browser tab")
    args = ap.parse_args(argv)
    start_server(port=args.port, open_browser=not args.no_open)


if __name__ == "__main__":
    main()
