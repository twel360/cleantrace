# CleanTrace

A free, **100% local** web dashboard and browser auto-fill companion for removing your personal information from data brokers and people-search sites — built to actually work in your **normal browser** without triggering automated-browser security loops.

## Why CleanTrace?

Most open-source opt-out scripts drive headless/Playwright browsers, which immediately get trapped in Cloudflare / "Performing security verification" loops on almost every major data broker.

CleanTrace takes a simpler, more reliable approach:
- **Normal browser tabs:** Opens each broker in your regular browser so pages load cleanly and CAPTCHAs can actually be solved.
- **Guided walkthrough mode:** Steps through 38+ verified, high-impact brokers (covering 60–80+ people-search sites via parent networks like PeopleConnect, BeenVerified, and PeopleFinders), plus the National Do Not Call Registry and OptOutPrescreen.
- **Local Chrome / Edge auto-fill extension + zero-install bookmarklet:** Automatically fills your name, email, city, state, and ZIP on known broker opt-out forms while staying synced with whichever family member you select in the dashboard. Never clicks submit and never touches CAPTCHAs.
- **One-click copy chips & removal email templates:** Copy any field in one click, or generate a ready-to-send formal removal email for brokers that accept email opt-outs.
- **Multi-person & 90-day re-check tracking:** Track progress for yourself and family members in `tracker.csv` with automatic 90-day re-check flags.

---

## Quick Start

### 1. Install Python dependency
Requires Python 3.10+.
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Launch the Dashboard
- **Windows:** Double-click **`start.bat`**
- **Any OS:**
  ```bash
  python app.py
  ```
Your browser will open automatically to `http://127.0.0.1:8765`. Create your profile right in the UI (saved locally to `people.yaml`) and click **▶ Start Guided Session**.

> **Tip:** Use a dedicated free email address (like Proton Mail or an email alias) for opt-outs instead of your primary everyday inbox.

### 3. Optional: Install the Local Auto-Fill Extension (Chrome / Edge)
1. Open `chrome://extensions` (or `edge://extensions`).
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select the `extension/` folder in this repo.
4. With the dashboard running, click the extension's icon and then **Enable auto-fill on broker sites**. Chrome asks you to allow the extension on the broker sites in your list, and nowhere else.

Now whenever you open a data broker's opt-out form while CleanTrace is running, your basic details auto-fill immediately. On any other page, click the extension's icon and then **Fill This Page Now** to fill your name, email, city, state and ZIP.

If you add brokers later, open the popup again and click **Enable auto-fill on broker sites** to approve the new sites. If you're updating from an older version, click **Reload** on the extension in `chrome://extensions`.

---

## Recommended Workflow

1. **Set up a dedicated opt-out email:** Create a free separate inbox (such as Proton Mail or an email alias) and add it to your profile in CleanTrace.
2. **Scan for exposure:** Click **🔍 Find Exposed Sites → ⚡ Run Auto-Scan & Export CSV** (or run `python scan.py --person me`). CleanTrace searches your brokers, flags matches as **⚠️ Exposed** with their profile URLs, writes `exposure_report.csv`, and appends to `exposure_history.csv`.
3. **Opt out at your own pace:** Click **⚠️ Opt Out Exposed** to work through only the sites that actually have your data. Progress saves to `tracker.csv` after every site so you can spread it across multiple days.
4. **Confirm email links:** Click **✓ Email Clicked** on any **Awaiting Email** sites once you verify them in your inbox.
5. **Rescan in 2–3 weeks & every 90 days:**
   - Sites submitted **< 14 days ago** stay marked `Submitted` (`still_processing`) while search engines de-index them.
   - Sites that still appear or **re-list after 14+ days** are automatically re-flagged as **⚠️ Exposed** so they jump back to the top of your queue.

---

## Privacy & Security

- **100% local:** The server binds strictly to `127.0.0.1` and never sends your data anywhere.
- **Other websites can't reach it:** Websites open in your browser can't read or change your CleanTrace data through the local server. It only answers its own dashboard page, which carries a random key that changes each time the server starts, and your CleanTrace browser extension.
- **The extension only runs where you allow it:** It has no access to websites until you approve your broker sites from its popup. It only auto-fills on those exact sites, and you can turn auto-fill off for a single broker with `autofill: false` in `brokers.yaml`.
- **No personal data in git:** `people.yaml` and `tracker.csv` are git-ignored by default.
- **Minimal sharing:** Sensitive fields (phone, street address, birth date, middle name) are hidden by default and only surfaced for sites that specifically require them, in the dashboard and the extension alike.

## Running the tests

```bash
python -m unittest discover tests
```

## Contributing

Data brokers change their opt-out URLs frequently! If you spot a broken link or want to add a verified broker, PRs updating `brokers.yaml` are always welcome.

## License

MIT License — see [LICENSE](LICENSE) for details.
