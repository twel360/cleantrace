#!/usr/bin/env python3
"""
Semi-automated data broker opt-out helper.

It opens each broker in a real browser window, fills in the form fields it
recognizes, and waits for YOU to check the form, solve any CAPTCHA and click
submit. Progress is saved to tracker.csv so you can stop and resume anytime,
and it reminds you to re-check every 90 days.

Commands (run from this folder):
    python optout.py run --person me            work through pending brokers
    python optout.py run --person me --priority 1   only the crucial ones
    python optout.py run --person me --only spokeo,whitepages
    python optout.py run --person me --recheck  also redo ones due for a re-check
    python optout.py run --person me --manual   use your normal browser, no auto-fill
    python optout.py status                     progress for everyone
    python optout.py confirm --person me        tick off emailed confirmation links
    python optout.py plan --person me           list what "run" would do, no browser
    python optout.py brokers                    list the broker file

Your personal details live only in people.yaml on this computer.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import sys
import urllib.parse
import webbrowser
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("Missing dependency. Run:  pip install -r requirements.txt")

HERE = Path(__file__).resolve().parent
BROKERS_FILE = HERE / "brokers.yaml"
PEOPLE_FILE = HERE / "people.yaml"
TRACKER_FILE = HERE / "tracker.csv"
PROFILE_ROOT = HERE / ".browser-profiles"
RECHECK_DAYS = 90

TRACKER_FIELDS = ["person", "broker", "status", "date", "profile_url", "recheck_after", "notes"]
STATUS_LABELS = {
    "submitted": "Opt-out submitted",
    "awaiting_email": "Submitted, need to click the email link",
    "not_found": "Not listed",
    "manual": "Needs manual follow-up",
    "skipped": "Skipped for now",
}
RECHECKABLE = {"submitted", "awaiting_email", "not_found"}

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

# Fields every opt-out form may get. Anything else (phone, address, birth date,
# middle name, age) is only filled on brokers that list it in extra_fields.
BASE_FIELDS = ["first_name", "last_name", "full_name", "email", "city", "state",
               "state_full", "city_state", "zip", "profile_url"]
SENSITIVE_FIELDS = ["phone", "address", "birth_date", "middle_name", "age"]

# Runs inside the page. Matches inputs by autocomplete/type/name/id/label text
# and fills only empty, visible fields. It never clicks anything.
FILL_JS = r"""
(data) => {
  const filled = [];
  const setVal = (el, v) => {
    const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value');
    if (desc && desc.set) desc.set.call(el, v); else el.value = v;
    for (const t of ['input', 'change', 'blur'])
      el.dispatchEvent(new Event(t, { bubbles: true }));
  };
  const labelText = (el) => {
    const t = [];
    if (el.id) document.querySelectorAll(`label[for="${CSS.escape(el.id)}"]`)
      .forEach(l => t.push(l.innerText));
    const wrap = el.closest('label'); if (wrap) t.push(wrap.innerText);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) lb.split(/\s+/).forEach(id => { const n = document.getElementById(id); if (n) t.push(n.innerText); });
    return t.join(' ');
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const auto = {
    'given-name': 'first_name', 'family-name': 'last_name', 'additional-name': 'middle_name',
    'email': 'email', 'address-level2': 'city', 'address-level1': 'state',
    'postal-code': 'zip', 'tel': 'phone', 'tel-national': 'phone', 'street-address': 'address',
    'address-line1': 'address', 'bday': 'birth_date', 'name': 'full_name', 'url': 'profile_url'
  };
  const rules = [
    ['email', /e-?mail/],
    ['city_state', /city.{0,6}state|citystate/],
    ['profile_url', /\burl\b|link|profile|record|listing|web ?address/],
    ['birth_date', /birth|\bdob\b|bday/],
    ['first_name', /first|fname|given|forename/],
    ['last_name', /last|lname|surname|family/],
    ['middle_name', /middle|mname/],
    ['zip', /zip|postal/],
    ['city', /city|town/],
    ['state', /\bstate\b|province|region|^st$/],
    ['phone', /phone|\btel\b|mobile|cell/],
    ['address', /address|street|addr/],
    ['age', /\bage\b/],
    ['full_name', /name/],
  ];
  const skipTypes = ['hidden', 'password', 'checkbox', 'radio', 'file', 'submit',
                     'button', 'image', 'reset', 'range', 'color'];
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.type || '').toLowerCase();
    if (el.disabled || el.readOnly || skipTypes.includes(type) || !visible(el)) continue;
    if (el.tagName !== 'SELECT' && el.value) continue;
    const desc = [el.name, el.id, el.placeholder, el.getAttribute('aria-label'),
                  el.getAttribute('title'), labelText(el)]
                 .filter(Boolean).join(' ').toLowerCase();
    let key = auto[(el.getAttribute('autocomplete') || '').toLowerCase().trim()];
    if (!key) {
      if (type === 'email') key = 'email';
      else if (type === 'tel') key = 'phone';
      else if (type === 'url') key = 'profile_url';
      else if (type === 'date') key = 'birth_date';
    }
    if (!key) for (const [k, re] of rules) { if (re.test(desc)) { key = k; break; } }
    if (!key || !data[key]) continue;
    if (el.tagName === 'SELECT') {
      if (key !== 'state') continue;
      const want = [data.state.toLowerCase(), (data.state_full || '').toLowerCase()];
      const opt = [...el.options].find(o =>
        want.includes(o.value.toLowerCase().trim()) || want.includes(o.text.toLowerCase().trim()));
      if (opt && el.value !== opt.value) { setVal(el, opt.value); filled.push(key); }
      continue;
    }
    let v = String(data[key]);
    if (key === 'birth_date' && type !== 'date') {
      const m = v.match(/^(\d{4})-(\d{2})-(\d{2})$/);
      if (m) v = `${m[2]}/${m[3]}/${m[1]}`;
    }
    setVal(el, v);
    filled.push(key);
  }
  return filled;
}
"""


class Quit(Exception):
    pass


# --------------------------------------------------------------------- data

def load_yaml(path: Path, what: str):
    if not path.exists():
        hint = " Copy people.example.yaml to people.yaml and fill it in." if path == PEOPLE_FILE else ""
        sys.exit(f"Can't find {path.name}.{hint}")
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    items = data.get(what) or []
    if not isinstance(items, list):
        sys.exit(f"{path.name}: '{what}' should be a list.")
    return items


def load_brokers():
    brokers = load_yaml(BROKERS_FILE, "brokers")
    seen = set()
    for b in brokers:
        if "id" not in b or "name" not in b:
            sys.exit(f"brokers.yaml: every broker needs an id and a name ({b!r})")
        if b["id"] in seen:
            sys.exit(f"brokers.yaml: duplicate id '{b['id']}'")
        seen.add(b["id"])
        b.setdefault("priority", 3)
    return brokers


def load_people():
    people = {}
    for p in load_yaml(PEOPLE_FILE, "people"):
        pid = str(p.get("id", "")).strip()
        missing = [k for k in ("id", "first_name", "last_name", "email") if not str(p.get(k) or "").strip()]
        if missing:
            sys.exit(f"people.yaml: '{pid or '?'}' is missing {', '.join(missing)}")
        st = str(p.get("state") or "").strip().upper()
        if st and st not in STATES:
            sys.exit(f"people.yaml: '{pid}' state should be a 2-letter code like OR, not '{st}'")
        p["state"] = st
        people[pid] = p
    if not people:
        sys.exit("people.yaml has no people in it yet.")
    return people


def pick_person(people, pid):
    if pid:
        if pid not in people:
            sys.exit(f"No person '{pid}' in people.yaml. Choices: {', '.join(people)}")
        return people[pid]
    if len(people) == 1:
        return next(iter(people.values()))
    sys.exit(f"Pick who to run for with --person ({' / '.join(people)})")


def s(person, key):
    return str(person.get(key) or "").strip()


def fill_data(person, broker, profile_url="", include_email=True):
    first, last, city, st = s(person, "first_name"), s(person, "last_name"), s(person, "city"), s(person, "state")
    data = {
        "first_name": first,
        "last_name": last,
        "full_name": f"{first} {last}".strip(),
        "email": s(person, "email") if include_email else "",
        "city": city,
        "state": st,
        "state_full": STATES.get(st, ""),
        "city_state": f"{city}, {st}" if city and st else "",
        "zip": s(person, "zip"),
        "profile_url": profile_url,
    }
    extra = set(broker.get("extra_fields") or [])
    for key in SENSITIVE_FIELDS:
        data[key] = s(person, key) if key in extra else ""
    if "age" in extra and not data["age"] and s(person, "birth_date"):
        try:
            b = dt.date.fromisoformat(s(person, "birth_date"))
            t = dt.date.today()
            data["age"] = str(t.year - b.year - ((t.month, t.day) < (b.month, b.day)))
        except ValueError:
            pass
    return data


def slug(text, lower=False):
    out = "-".join(str(text).split())
    return out.lower() if lower else "-".join(w[:1].upper() + w[1:] for w in out.split("-"))


def search_url(broker, person):
    tpl = broker.get("search_template")
    if tpl and s(person, "city") and s(person, "state"):
        first, last, city, st = s(person, "first_name"), s(person, "last_name"), s(person, "city"), s(person, "state")
        ctx = {
            "first": slug(first, True), "last": slug(last, True),
            "First": slug(first), "Last": slug(last),
            "city": slug(city, True), "City": slug(city),
            "st": st.lower(), "ST": st, "State": slug(STATES.get(st, st)),
            "q_name": urllib.parse.quote(f"{first} {last}"), "q_city": urllib.parse.quote(f"{city}, {st}"),
        }
        try:
            return tpl.format(**ctx)
        except (KeyError, IndexError):
            print(f"  (search_template for {broker['id']} has an unknown placeholder; using search_url)")
    return broker.get("search_url") or ""


# ------------------------------------------------------------------ tracker

class Tracker:
    def __init__(self, path=TRACKER_FILE):
        self.path = path
        self.rows = {}
        if path.exists():
            with path.open(newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    self.rows[(r["person"], r["broker"])] = r

    def get(self, person, broker):
        return self.rows.get((person, broker))

    def set(self, person, broker, status, profile_url="", notes=""):
        today = dt.date.today()
        prev = self.rows.get((person, broker), {})
        self.rows[(person, broker)] = {
            "person": person,
            "broker": broker,
            "status": status,
            "date": today.isoformat(),
            "profile_url": profile_url or prev.get("profile_url", ""),
            "recheck_after": (today + dt.timedelta(days=RECHECK_DAYS)).isoformat() if status in RECHECKABLE else "",
            "notes": notes or prev.get("notes", ""),
        }
        self.save()

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=TRACKER_FIELDS)
            w.writeheader()
            for key in sorted(self.rows):
                w.writerow(self.rows[key])
        os.replace(tmp, self.path)


def is_due(row, recheck):
    if row is None or row["status"] == "skipped":
        return True
    if recheck and row["status"] in RECHECKABLE:
        return bool(row["recheck_after"]) and row["recheck_after"] <= dt.date.today().isoformat()
    return False


def build_queue(brokers, tracker, person_id, args):
    only = [x.strip() for x in (args.only or "").split(",") if x.strip()]
    if only:
        ids = {b["id"] for b in brokers}
        unknown = [x for x in only if x not in ids]
        if unknown:
            sys.exit(f"Unknown broker id(s): {', '.join(unknown)}. See: python optout.py brokers")
        return [b for b in brokers if b["id"] in only]
    queue = [b for b in brokers
             if int(b["priority"]) <= args.priority and is_due(tracker.get(person_id, b["id"]), args.recheck)]
    return sorted(queue, key=lambda b: int(b["priority"]))  # stable: keeps file order within a priority


# ------------------------------------------------------------------ browser

def launch(pw, person_id, bundled):
    profile = PROFILE_ROOT / person_id  # separate cookies/autofill per person
    profile.mkdir(parents=True, exist_ok=True)
    kw = dict(user_data_dir=str(profile), headless=False, no_viewport=True)
    if not bundled:
        try:
            return pw.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:
            print("Google Chrome not found, using Playwright's Chromium instead.")
    try:
        return pw.chromium.launch_persistent_context(**kw)
    except Exception as e:
        sys.exit(f"Couldn't start a browser ({e}).\nTry:  python -m playwright install chromium")


def open_in_browser(url):
    print(f"  Opening in your browser: {url}")
    if not webbrowser.open(url, new=2):
        print("  Couldn't open it automatically. Copy the link above into your browser.")


def show_details(data):
    # --manual: nothing is auto-filled, so print what to type in
    skip = {"full_name", "state_full", "city_state"}
    rows = [(k, v) for k, v in data.items() if v and k not in skip]
    if rows:
        print("  Type these in:")
        for k, v in rows:
            print(f"    {k.replace('_', ' '):<12} {v}")


def goto(page, url):
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        try:
            page.wait_for_load_state("networkidle", timeout=6_000)
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"  Couldn't load {url} ({type(e).__name__}). Open it yourself in the window.")
        return False


def autofill(page, data):
    filled = []
    for frame in page.frames:
        try:
            filled += frame.evaluate(FILL_JS, data)
        except Exception:
            pass  # cross-origin or detached frame
    return filled


def ask(prompt, choices):
    while True:
        try:
            ans = input(prompt).strip().lower()
        except EOFError:
            raise Quit
        if ans == "q":
            raise Quit
        if ans in choices:
            return ans
        print(f"  Please type one of: {', '.join(c or 'Enter' for c in choices)}")


def wrap(text, indent="  "):
    import textwrap
    return textwrap.fill(" ".join(str(text).split()), width=78, initial_indent=indent, subsequent_indent=indent)


def do_broker(page, broker, person, tracker, n, total):
    pid, bid = person["id"], broker["id"]
    print("\n" + "=" * 78)
    flags = [f for f, on in (("email link", broker.get("email_confirm")),
                             ("phone call", broker.get("phone_call"))) if on]
    print(f"[{n}/{total}] {broker['name']}  (priority {broker['priority']}"
          + (f"; verifies by {', '.join(flags)}" if flags else "") + ")")
    if broker.get("notes"):
        print(wrap(broker["notes"]))
    other = person.get("other_names") or []
    past = person.get("past_cities") or []
    if other or past:
        print(wrap("Also look for: " + ", ".join([*other, *past])))
    print("-" * 78)

    profile_url = ""
    start = search_url(broker, person)
    if start:
        print("Step 1: find your listing. If you're there, open your profile/record page.")
        if page:
            goto(page, start)
            filled = autofill(page, fill_data(person, broker, include_email=False))
            if filled:
                print(f"  Pre-filled search: {', '.join(sorted(set(filled)))}")
        else:
            open_in_browser(start)
            show_details(fill_data(person, broker, include_email=False))
        ans = ask("  [Enter] found it   [n] not listed   [s] skip   [q] quit > ", ["", "n", "s"])
        if ans == "n":
            tracker.set(pid, bid, "not_found")
            print("  Saved: not listed.")
            return
        if ans == "s":
            tracker.set(pid, bid, "skipped")
            return
        if page:
            if page.url.rstrip("/") != start.rstrip("/"):
                profile_url = page.url
            print(f"  Profile URL: {profile_url or '(none captured)'}")
            typed = input("  Paste a different URL, or press Enter to keep it > ").strip()
        else:
            typed = input("  Paste your listing's URL from the browser (or press Enter to leave it blank) > ").strip()
        if typed:
            profile_url = typed

    optout = broker.get("optout_url")
    print("Step 2: opt out. Check every field, solve any CAPTCHA and click the site's submit button yourself.")
    data = fill_data(person, broker, profile_url)
    if not page:
        if optout:
            open_in_browser(optout)
        show_details(data)
        if ask("  [Enter] I'm done here   [s] skip   [q] quit > ", ["", "s"]) == "s":
            tracker.set(pid, bid, "skipped", profile_url)
            return
    if page and optout:
        goto(page, optout)
    while page:
        filled = autofill(page, data)
        print(f"  Filled: {', '.join(sorted(set(filled))) if filled else 'nothing recognized, type it in by hand'}")
        ans = ask("  [Enter] I'm done here   [f] fill again (new page/step)   [s] skip   [q] quit > ",
                  ["", "f", "s"])
        if ans == "s":
            tracker.set(pid, bid, "skipped", profile_url)
            return
        if ans == "":
            break

    default = "2" if broker.get("email_confirm") else "1"
    print("  How did it go?  [1] submitted   [2] submitted, need to click an email link")
    print("                  [3] not listed  [4] needs manual follow-up   [5] skip for now")
    ans = ask(f"  Choice (Enter = {default}) > ", ["", "1", "2", "3", "4", "5"]) or default
    status = {"1": "submitted", "2": "awaiting_email", "3": "not_found", "4": "manual", "5": "skipped"}[ans]
    notes = input("  Note for later (optional) > ").strip() if status == "manual" else ""
    tracker.set(pid, bid, status, profile_url, notes)
    if status == "awaiting_email":
        print(f"  Check {person['email']} for a link from {broker['name']}. Run 'confirm' after clicking it.")
    print(f"  Saved: {STATUS_LABELS[status]}.")


# ----------------------------------------------------------------- commands

def work_queue(page, queue, person, tracker):
    done = 0
    try:
        for i, b in enumerate(queue, 1):
            do_broker(page, b, person, tracker, i, len(queue))
            done += 1
    except (Quit, KeyboardInterrupt):
        print("\nStopping. Progress is saved.")
    return done


def cmd_run(args):
    brokers, people, tracker = load_brokers(), load_people(), Tracker()
    person = pick_person(people, args.person)
    queue = build_queue(brokers, tracker, person["id"], args)
    if not queue:
        print(f"Nothing due for {person['id']}. Use --recheck for ones past their re-check date, "
              "or --only <id> to redo one.")
        return
    print(f"{len(queue)} broker(s) to go for {person['first_name']} {person['last_name']}. "
          "Type q at any prompt to stop; progress is saved as you go.")
    if args.manual:
        print("Manual mode: pages open in your normal browser and nothing is filled in for you.")
        done = work_queue(None, queue, person, tracker)
    else:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            sys.exit("Playwright isn't installed. Run:  pip install -r requirements.txt")
        with sync_playwright() as pw:
            ctx = launch(pw, person["id"], args.bundled)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                done = work_queue(page, queue, person, tracker)
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    print(f"Finished {done} of {len(queue)} this session.")
    cmd_status(argparse.Namespace(person=person["id"]))


def cmd_status(args):
    brokers, people, tracker = load_brokers(), load_people(), Tracker()
    names = {b["id"]: b["name"] for b in brokers}
    today = dt.date.today().isoformat()
    for pid in ([args.person] if args.person else people):
        if pid not in people:
            sys.exit(f"No person '{pid}' in people.yaml")
        rows = {b["id"]: tracker.get(pid, b["id"]) for b in brokers}
        counts = {}
        for r in rows.values():
            key = r["status"] if r else "pending"
            counts[key] = counts.get(key, 0) + 1
        print(f"\n{people[pid]['first_name']} {people[pid]['last_name']} ({pid})")
        print(f"  {counts.get('pending', 0)} not started")
        for st, label in STATUS_LABELS.items():
            if counts.get(st):
                print(f"  {counts[st]} {label.lower()}")
        waiting = [names[b] for b, r in rows.items() if r and r["status"] == "awaiting_email"]
        manual = [(names[b], r["notes"]) for b, r in rows.items() if r and r["status"] == "manual"]
        due = [names[b] for b, r in rows.items()
               if r and r["status"] in RECHECKABLE and r["recheck_after"] and r["recheck_after"] <= today]
        if waiting:
            print("  Waiting on email links: " + ", ".join(waiting))
        for name, note in manual:
            print(f"  Manual: {name}" + (f" ({note})" if note else ""))
        if due:
            print("  Due for a re-check (run with --recheck): " + ", ".join(due))
        upcoming = sorted(r["recheck_after"] for r in rows.values()
                          if r and r["status"] in RECHECKABLE and r["recheck_after"] > today)
        if upcoming:
            print(f"  Next re-check date: {upcoming[0]}")


def cmd_confirm(args):
    brokers, people, tracker = load_brokers(), load_people(), Tracker()
    person = pick_person(people, args.person)
    waiting = [b for b in brokers if (r := tracker.get(person["id"], b["id"])) and r["status"] == "awaiting_email"]
    if not waiting:
        print("Nothing waiting on an email link.")
        return
    print(f"Check {person['email']} for these. Type y once you've clicked the link.")
    try:
        for b in waiting:
            if ask(f"  {b['name']}  [y] clicked it   [Enter] not yet   [q] quit > ", ["", "y"]) == "y":
                tracker.set(person["id"], b["id"], "submitted")
    except Quit:
        pass


def cmd_plan(args):
    brokers, people, tracker = load_brokers(), load_people(), Tracker()
    person = pick_person(people, args.person)
    queue = build_queue(brokers, tracker, person["id"], args)
    print(f"{len(queue)} broker(s) for {person['id']}:")
    for b in queue:
        print(f"  P{b['priority']} {b['name']}")
        if (u := search_url(b, person)):
            print(f"      search: {u}")
        if b.get("optout_url"):
            print(f"      opt-out: {b['optout_url']}")


def cmd_brokers(args):
    for b in load_brokers():
        print(f"P{b['priority']}  {b['id']:<26} {b['name']}")


def cmd_ui(args):
    import app as web_app
    web_app.start_server(port=args.port, open_browser=not args.no_open)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Semi-automated data broker opt-outs.")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("ui", help="launch the local web dashboard in your normal browser (recommended)")
    p.add_argument("--port", type=int, default=8765, help="local port (default: 8765)")
    p.add_argument("--no-open", action="store_true", help="don't auto-open browser tab")
    p.set_defaults(func=cmd_ui)

    def queue_opts(p):
        p.add_argument("--person", help="id from people.yaml (e.g. me, wife)")
        p.add_argument("--priority", type=int, default=3, choices=[1, 2, 3],
                       help="1 = crucial only, 2 = crucial + high, 3 = all (default)")
        p.add_argument("--only", help="comma-separated broker ids to (re)do, ignoring status")
        p.add_argument("--recheck", action="store_true", help="include brokers past their 90-day re-check date")

    p = sub.add_parser("run", help="work through pending brokers in a browser")
    queue_opts(p)
    p.add_argument("--bundled", action="store_true", help="use Playwright's Chromium instead of your Chrome")
    p.add_argument("--manual", action="store_true",
                   help="open pages in your normal browser (gets past 'verifying you are not a bot' pages); no auto-fill")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("plan", help="show what 'run' would do, without a browser")
    queue_opts(p)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("status", help="progress summary")
    p.add_argument("--person")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("confirm", help="mark emailed confirmation links as clicked")
    p.add_argument("--person")
    p.set_defaults(func=cmd_confirm)

    p = sub.add_parser("brokers", help="list brokers")
    p.set_defaults(func=cmd_brokers)

    args = ap.parse_args(argv)
    if not args.cmd:
        cmd_ui(argparse.Namespace(port=8765, no_open=False))
        return
    args.func(args)


if __name__ == "__main__":
    main()
