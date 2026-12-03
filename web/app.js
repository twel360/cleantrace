(() => {
  const state = {
    people: [],
    brokers: [],
    tracker: {},
    states: {},
    today: "",
    activePersonId: localStorage.getItem("optout_person") || "",
    priorityFilter: "all",
    statusFilter: "all",
    searchQuery: "",
    focusQueue: [],
    focusIndex: -1,
    showAllSensitive: false,
  };

  const STATUS_META = {
    pending: { label: "Not Started", cls: "st-pending" },
    exposed: { label: "⚠️ Exposed", cls: "st-exposed" },
    submitted: { label: "Submitted", cls: "st-submitted" },
    verified_removed: { label: "✓ Verified Gone", cls: "st-verified" },
    awaiting_email: { label: "Awaiting Email", cls: "st-awaiting_email" },
    not_found: { label: "Not Listed", cls: "st-not_found" },
    manual: { label: "Manual", cls: "st-manual" },
    skipped: { label: "Skipped", cls: "st-skipped" },
  };

  const NON_SEARCHABLE_IDS = new Set([
    "donotcall_registry",
    "optoutprescreen",
    "google_results_about_you",
    "lexisnexis",
    "acxiom",
  ]);

  const $ = (id) => document.getElementById(id);

  // ---------------------------------------------------------------- helpers

  let toastTimer = null;
  function showToast(msg, opts = {}) {
    const el = $("toast");
    el.innerHTML = "";
    const span = document.createElement("span");
    span.textContent = msg;
    el.appendChild(span);
    if (opts.undo) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toast-undo";
      btn.textContent = "Undo";
      btn.addEventListener("click", () => {
        el.classList.add("hidden");
        clearTimeout(toastTimer);
        opts.undo();
      });
      el.appendChild(btn);
    }
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), opts.undo ? 6000 : 2400);
  }

  // Per-run secret the local server puts in the page; required on API calls.
  const API_TOKEN = (document.querySelector('meta[name="cleantrace-token"]') || {}).content || "";

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: {
        "Content-Type": "application/json",
        "X-CleanTrace-Token": API_TOKEN,
        ...(opts.headers || {}),
      },
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Request failed");
    return data;
  }

  function activePerson() {
    return state.people.find((p) => p.id === state.activePersonId) || state.people[0] || null;
  }

  function getRow(brokerId) {
    const p = activePerson();
    if (!p) return null;
    return (state.tracker[p.id] && state.tracker[p.id][brokerId]) || null;
  }

  function getStatus(brokerId) {
    const r = getRow(brokerId);
    return r ? r.status : "pending";
  }

  function isRecheckDue(row) {
    if (!row || !row.recheck_after) return false;
    return ["submitted", "verified_removed", "awaiting_email", "not_found"].includes(row.status) && row.recheck_after <= state.today;
  }

  function slug(text, lower = false) {
    const out = String(text || "").trim().split(/\s+/).join("-");
    if (!out) return "";
    if (lower) return out.toLowerCase();
    return out.split("-").map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join("-");
  }

  function buildSearchUrl(broker, person) {
    if (broker.search_template && person && person.city && person.state) {
      const st = person.state.toUpperCase();
      const ctx = {
        first: slug(person.first_name, true),
        last: slug(person.last_name, true),
        First: slug(person.first_name),
        Last: slug(person.last_name),
        city: slug(person.city, true),
        City: slug(person.city),
        st: st.toLowerCase(),
        ST: st,
        State: slug(state.states[st] || st),
        q_name: encodeURIComponent(`${person.first_name} ${person.last_name}`.trim()),
        q_city: encodeURIComponent(`${person.city}, ${st}`),
      };
      return broker.search_template.replace(/\{(\w+)\}/g, (_, k) => (k in ctx ? ctx[k] : ""));
    }
    return broker.search_url || "";
  }

  function calcAge(birthDate) {
    if (!birthDate) return "";
    const m = birthDate.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return "";
    const now = new Date();
    let age = now.getFullYear() - Number(m[1]);
    const mo = now.getMonth() + 1;
    const da = now.getDate();
    if (mo < Number(m[2]) || (mo === Number(m[2]) && da < Number(m[3]))) age--;
    return age > 0 ? String(age) : "";
  }

  // Build self-contained auto-fill bookmarklet for the active person
  function buildBookmarkletHref(person) {
    if (!person) return "#";
    const st = (person.state || "").toUpperCase();
    const dob = person.birth_date || "";
    const dobMatch = dob.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    const payload = {
      first_name: person.first_name || "",
      middle_name: person.middle_name || "",
      last_name: person.last_name || "",
      full_name: `${person.first_name || ""} ${person.last_name || ""}`.trim(),
      email: person.email || "",
      city: person.city || "",
      state: st,
      state_full: state.states[st] || "",
      city_state: person.city && st ? `${person.city}, ${st}` : "",
      zip: person.zip || "",
      birth_date: dob,
      birth_year: dobMatch ? dobMatch[1] : "",
      birth_month: dobMatch ? String(Number(dobMatch[2])) : "",
      birth_day: dobMatch ? String(Number(dobMatch[3])) : "",
      age: calcAge(dob),
    };

    const fn = function (data) {
      const filled = [];
      const setVal = (el, v) => {
        const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value");
        if (desc && desc.set) desc.set.call(el, v);
        else el.value = v;
        for (const t of ["input", "change", "blur"]) {
          el.dispatchEvent(new Event(t, { bubbles: true }));
        }
      };
      const labelText = (el) => {
        const t = [];
        if (el.id) {
          document.querySelectorAll('label[for="' + CSS.escape(el.id) + '"]').forEach((l) => t.push(l.innerText));
        }
        const wrap = el.closest("label");
        if (wrap) t.push(wrap.innerText);
        return t.join(" ");
      };
      const visible = (el) => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
      };
      const auto = {
        "given-name": "first_name",
        "additional-name": "middle_name",
        "family-name": "last_name",
        email: "email",
        "address-level2": "city",
        "address-level1": "state",
        "postal-code": "zip",
        bday: "birth_date",
        "bday-year": "birth_year",
        "bday-month": "birth_month",
        "bday-day": "birth_day",
        name: "full_name",
      };
      const rules = [
        ["email", /e-?mail/],
        ["city_state", /city.{0,6}state|citystate/],
        ["birth_month", /birth.{0,8}month|dob.{0,6}month|\bbmonth\b/],
        ["birth_day", /birth.{0,8}day|dob.{0,6}day|\bbday_?day\b/],
        ["birth_year", /birth.{0,8}year|dob.{0,6}year|\bbyear\b/],
        ["birth_date", /birth|\bdob\b|bday|date.?of.?birth/],
        ["age", /\bage\b/],
        ["first_name", /first|fname|given|forename/],
        ["middle_name", /middle|mname|\bmi\b/],
        ["last_name", /last|lname|surname|family/],
        ["zip", /zip|postal/],
        ["city", /city|town/],
        ["state", /\bstate\b|province|region|^st$/],
        ["full_name", /name/],
      ];
      const skip = ["hidden", "password", "checkbox", "radio", "file", "submit", "button", "image", "reset"];
      for (const el of document.querySelectorAll("input, textarea, select")) {
        const type = (el.type || "").toLowerCase();
        if (el.disabled || el.readOnly || skip.includes(type) || !visible(el)) continue;
        if (el.tagName !== "SELECT" && el.value) continue;
        const desc = [el.name, el.id, el.placeholder, el.getAttribute("aria-label"), labelText(el)]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        let key = auto[(el.getAttribute("autocomplete") || "").toLowerCase().trim()];
        if (!key && type === "email") key = "email";
        if (!key && type === "date") key = "birth_date";
        if (!key) {
          for (const [k, re] of rules) {
            if (re.test(desc)) {
              key = k;
              break;
            }
          }
        }
        if (!key || !data[key]) continue;
        if (el.tagName === "SELECT") {
          let want = [];
          if (key === "state") {
            want = [data.state.toLowerCase(), (data.state_full || "").toLowerCase()];
          } else if (key === "birth_month") {
            const months = ["", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];
            const m = Number(data.birth_month);
            const pad = String(m).padStart(2, "0");
            want = [String(m), pad, months[m] || "", (months[m] || "").slice(0, 3)];
          } else if (key === "birth_day" || key === "birth_year") {
            want = [String(data[key]), String(data[key]).padStart(2, "0")];
          } else {
            continue;
          }
          const opt = [...el.options].find(
            (o) => want.includes(o.value.toLowerCase().trim()) || want.includes(o.text.toLowerCase().trim())
          );
          if (opt && el.value !== opt.value) {
            setVal(el, opt.value);
            filled.push(key);
          }
          continue;
        }
        let val = String(data[key]);
        if (key === "birth_date" && type !== "date") {
          const m = val.match(/^(\d{4})-(\d{2})-(\d{2})$/);
          if (m) val = `${m[2]}/${m[3]}/${m[1]}`;
        }
        setVal(el, val);
        filled.push(key);
      }
      const badge = document.createElement("div");
      badge.textContent = filled.length
        ? "✓ Auto-filled: " + [...new Set(filled)].join(", ")
        : "No matching empty fields found on this page";
      Object.assign(badge.style, {
        position: "fixed",
        top: "16px",
        right: "16px",
        zIndex: "2147483647",
        background: "#0f172a",
        color: "#f8fafc",
        border: "2px solid #10b981",
        padding: "10px 16px",
        borderRadius: "10px",
        fontFamily: "system-ui, sans-serif",
        fontSize: "14px",
        fontWeight: "600",
        boxShadow: "0 10px 25px rgba(0,0,0,0.4)",
      });
      document.body.appendChild(badge);
      setTimeout(() => badge.remove(), 3500);
    };

    return `javascript:(${fn.toString()})(${JSON.stringify(payload)});`;
  }

  function updateBookmarklets() {
    const p = activePerson();
    const label = p ? `⚡ Fill Opt-Out (${p.first_name})` : "⚡ Fill Opt-Out";
    const href = buildBookmarkletHref(p);
    for (const id of ["sidebarBookmarklet", "modalBookmarklet"]) {
      const el = $(id);
      if (el) {
        el.href = href;
        el.textContent = label;
      }
    }
  }

  async function copyText(text, label, chipEl) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    showToast(`Copied ${label}`);
    if (chipEl) {
      chipEl.classList.add("copied");
      const act = chipEl.querySelector(".chip-action");
      if (act) act.textContent = "✓ Copied";
      setTimeout(() => {
        chipEl.classList.remove("copied");
        if (act) act.textContent = "Copy";
      }, 1400);
    }
  }

  // ---------------------------------------------------------------- filtering

  function filteredBrokers() {
    const q = state.searchQuery.trim().toLowerCase();
    const list = state.brokers.filter((b) => {
      if (state.priorityFilter !== "all" && String(b.priority) !== state.priorityFilter) return false;
      const row = getRow(b.id);
      const st = row ? row.status : "pending";
      if (state.statusFilter === "todo") {
        if (st !== "pending" && st !== "skipped" && st !== "exposed") return false;
      } else if (state.statusFilter === "recheck") {
        if (!isRecheckDue(row)) return false;
      } else if (state.statusFilter !== "all") {
        if (st !== state.statusFilter) return false;
      }
      if (q) {
        const hay = `${b.name} ${b.id} ${b.notes || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    // Float confirmed "exposed" sites to the top
    return list.sort((a, b) => {
      const ae = getStatus(a.id) === "exposed" ? 0 : 1;
      const be = getStatus(b.id) === "exposed" ? 0 : 1;
      return ae - be;
    });
  }

  // ---------------------------------------------------------------- render

  function renderPersonSelect() {
    const sel = $("personSelect");
    sel.innerHTML = "";
    if (!state.people.length) {
      const opt = document.createElement("option");
      opt.textContent = "No profile yet";
      sel.appendChild(opt);
      $("editPersonBtn").classList.add("hidden");
      $("setupBanner").classList.remove("hidden");
      return;
    }
    $("editPersonBtn").classList.remove("hidden");
    $("setupBanner").classList.add("hidden");

    if (!state.people.some((p) => p.id === state.activePersonId)) {
      state.activePersonId = state.people[0].id;
    }
    localStorage.setItem("optout_person", state.activePersonId);
    api("/api/active-person", {
      method: "POST",
      body: JSON.stringify({ person: state.activePersonId }),
    }).catch(() => {});

    for (const p of state.people) {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = `${p.first_name} ${p.last_name} (${p.id})`;
      if (p.id === state.activePersonId) opt.selected = true;
      sel.appendChild(opt);
    }
    updateBookmarklets();
  }

  function renderSummary() {
    const p = activePerson();
    const total = state.brokers.length;
    const counts = { exposed: 0, todo: 0, awaiting_email: 0, submitted: 0, verified_removed: 0, not_found: 0, manual: 0, recheck: 0 };

    for (const b of state.brokers) {
      const row = getRow(b.id);
      const st = row ? row.status : "pending";
      if (st === "pending" || st === "skipped" || st === "exposed") counts.todo++;
      if (st in counts) counts[st]++;
      if (isRecheckDue(row)) counts.recheck++;
    }

    const done = counts.submitted + counts.verified_removed + counts.not_found;
    const pct = total ? Math.round((done / total) * 100) : 0;

    $("summaryHeading").textContent = p
      ? `${p.first_name}'s Opt-Out Progress`
      : "Your Opt-Out Progress";
    $("summarySub").textContent = `${done} of ${total} sites completed (${pct}%) · ${counts.verified_removed} verified gone · ${counts.exposed} exposed`;
    $("progressFill").style.width = `${pct}%`;

    const exposedBtn = $("startExposedBtn");
    if (counts.exposed > 0) {
      exposedBtn.classList.remove("hidden");
      exposedBtn.textContent = `⚠️ Opt Out Exposed (${counts.exposed})`;
    } else {
      exposedBtn.classList.add("hidden");
    }

    const tiles = [
      { key: "exposed", label: "⚠️ Exposed", val: counts.exposed, color: "#fda4af" },
      { key: "todo", label: "To Do", val: counts.todo, color: "#93c5fd" },
      { key: "awaiting_email", label: "Awaiting Email", val: counts.awaiting_email, color: "#fcd34d" },
      { key: "submitted", label: "Submitted", val: counts.submitted, color: "#6ee7b7" },
      { key: "verified_removed", label: "✓ Verified Gone", val: counts.verified_removed, color: "#5eead4" },
      { key: "not_found", label: "Not Listed", val: counts.not_found, color: "#7dd3fc" },
      { key: "manual", label: "Manual", val: counts.manual, color: "#ddd6fe" },
      { key: "recheck", label: "Due for Recheck", val: counts.recheck, color: "#fb923c" },
    ];

    const grid = $("statGrid");
    grid.innerHTML = "";
    for (const t of tiles) {
      const btn = document.createElement("button");
      btn.className = "stat-tile" + (state.statusFilter === t.key ? " active" : "");
      btn.innerHTML = `<div class="stat-num" style="color:${t.color}">${t.val}</div><div class="stat-label">${t.label}</div>`;
      btn.addEventListener("click", () => {
        state.statusFilter = state.statusFilter === t.key ? "all" : t.key;
        $("statusFilter").value = state.statusFilter;
        renderDashboard();
      });
      grid.appendChild(btn);
    }

    $("startSessionBtn").disabled = !p || total === 0;
  }

  function renderBrokerList() {
    const list = $("brokerList");
    const items = filteredBrokers();
    const p = activePerson();
    list.innerHTML = "";

    if (!items.length) {
      list.innerHTML = `<div class="card empty-state">No data brokers match these filters. Try clearing your search or switching status to "All Statuses".</div>`;
      return;
    }

    for (const b of items) {
      const row = getRow(b.id);
      const st = row ? row.status : "pending";
      const meta = STATUS_META[st] || STATUS_META.pending;
      const due = isRecheckDue(row);
      const openUrl = b.optout_url || buildSearchUrl(b, p);

      const div = document.createElement("div");
      div.className = "broker-row";

      const flags = [];
      if (b.email_confirm) flags.push(`<span class="tag tag-flag">✉️ Email link</span>`);
      if (b.phone_call) flags.push(`<span class="tag tag-flag">📞 Phone call</span>`);
      if (due) flags.push(`<span class="tag tag-p1">↻ Recheck due</span>`);

      const dateInfo = row && row.date ? `Updated ${row.date}` : "Not started yet";
      const recheckInfo = row && row.recheck_after ? ` · Recheck ${row.recheck_after}` : "";
      const noteInfo = row && row.notes ? ` · Note: ${escapeHtml(row.notes)}` : "";

      div.innerHTML = `
        <div class="broker-info">
          <div class="broker-title-row">
            <span class="tag tag-p${b.priority}">P${b.priority}</span>
            <span class="broker-name" data-action="focus">${escapeHtml(b.name)}</span>
            <span class="status-badge ${meta.cls}">${meta.label}</span>
            ${flags.join("")}
          </div>
          <div class="broker-meta">
            <span>${dateInfo}${recheckInfo}${noteInfo}</span>
          </div>
        </div>
        <div class="broker-actions">
          ${st === "awaiting_email" ? `<button class="btn btn-emerald btn-sm" data-action="confirm">✓ Email Clicked</button>` : ""}
          ${openUrl ? `<a class="btn btn-secondary btn-sm" href="${escapeAttr(openUrl)}" target="_blank" rel="noopener noreferrer">Open ↗</a>` : ""}
          <button class="btn btn-primary btn-sm" data-action="focus">Work on this</button>
          <button class="btn btn-ghost btn-sm" data-action="edit" title="Edit broker">✎</button>
        </div>
      `;

      div.querySelectorAll('[data-action="focus"]').forEach((el) => {
        el.addEventListener("click", () => openFocusFor(b.id, items));
      });
      const confirmBtn = div.querySelector('[data-action="confirm"]');
      if (confirmBtn) {
        confirmBtn.addEventListener("click", () => saveTrackerStatus(b.id, "submitted"));
      }
      div.querySelector('[data-action="edit"]').addEventListener("click", () => openBrokerModal(b));

      list.appendChild(div);
    }
  }

  function renderDashboard() {
    renderSummary();
    renderBrokerList();
  }

  // ---------------------------------------------------------------- focus mode

  // ---------------------------------------------------------------- exposure scanner

  function extractDomain(broker) {
    const raw = broker.search_url || broker.optout_url || "";
    try {
      const host = new URL(raw).hostname.toLowerCase().replace(/^www\./, "");
      const parts = host.split(".");
      return parts.length >= 2 ? parts.slice(-2).join(".") : host;
    } catch {
      return "";
    }
  }

  function buildBatchQuery(brokers, person, includeCity) {
    const name = `${person.first_name || ""} ${person.last_name || ""}`.trim();
    const parts = [`"${name}"`];
    if (includeCity) {
      const st = (person.state || "").toUpperCase();
      const stFull = state.states[st] || "";
      if (person.city && stFull) parts.push(`("${person.city}" OR "${stFull}")`);
      else if (person.city) parts.push(`"${person.city}"`);
      else if (stFull) parts.push(`"${stFull}"`);
    }
    const domains = [...new Set(brokers.map(extractDomain).filter(Boolean))];
    if (domains.length) {
      parts.push("(" + domains.map((d) => `site:${d}`).join(" OR ") + ")");
    }
    return parts.join(" ");
  }

  function openScanner() {
    if (!activePerson()) {
      openPersonModal(null);
      return;
    }
    $("dashboardView").classList.add("hidden");
    $("focusView").classList.add("hidden");
    $("scannerView").classList.remove("hidden");
    renderScanner();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function closeScanner() {
    $("scannerView").classList.add("hidden");
    $("dashboardView").classList.remove("hidden");
    renderDashboard();
  }

  async function bulkUpdateTracker(updates) {
    const p = activePerson();
    if (!p || !updates.length) return;
    const res = await api("/api/tracker/bulk", {
      method: "POST",
      body: JSON.stringify({ person: p.id, updates }),
    });
    if (!state.tracker[p.id]) state.tracker[p.id] = {};
    for (const [bid, row] of Object.entries(res.changed || {})) {
      if (row) state.tracker[p.id][bid] = row;
      else delete state.tracker[p.id][bid];
    }
  }

  function renderScanner() {
    const person = activePerson();
    if (!person) return;
    const includeCity = $("scanIncludeCity").checked;
    const exposedCount = state.brokers.filter((b) => getStatus(b.id) === "exposed").length;
    $("scannerSummary").textContent = `${exposedCount} site(s) flagged as Exposed`;
    $("scannerStartExposedBtn").disabled = exposedCount === 0;
    $("scannerStartExposedBtn").textContent = exposedCount
      ? `▶ Opt Out Exposed (${exposedCount})`
      : "▶ Opt Out Exposed Sites";

    const searchable = state.brokers.filter((b) => !NON_SEARCHABLE_IDS.has(b.id) && extractDomain(b));
    const batchSize = 6;
    const container = $("scannerBatches");
    container.innerHTML = "";

    for (let i = 0; i < searchable.length; i += batchSize) {
      const batch = searchable.slice(i, i + batchSize);
      const batchNum = Math.floor(i / batchSize) + 1;
      const query = buildBatchQuery(batch, person, includeCity);
      const googleUrl = `https://www.google.com/search?q=${encodeURIComponent(query)}`;
      const ddgUrl = `https://duckduckgo.com/?q=${encodeURIComponent(query)}`;

      const card = document.createElement("div");
      card.className = "batch-card";
      card.innerHTML = `
        <div class="batch-header">
          <div class="batch-title">Batch ${batchNum} (${batch.length} sites)</div>
          <div class="batch-search-btns">
            <a class="btn btn-primary btn-sm" href="${escapeAttr(googleUrl)}" target="_blank" rel="noopener noreferrer">🔍 Search Google ↗</a>
            <a class="btn btn-secondary btn-sm" href="${escapeAttr(ddgUrl)}" target="_blank" rel="noopener noreferrer">🦆 DuckDuckGo ↗</a>
          </div>
        </div>
        <div class="batch-chips"></div>
        <div class="batch-footer">
          <span class="muted small">Click any site that appeared in search results to flag it Exposed.</span>
          <button type="button" class="btn btn-ghost btn-sm" data-action="clear-batch">Mark remaining as Not Listed</button>
        </div>
      `;

      const chipsBox = card.querySelector(".batch-chips");
      for (const b of batch) {
        const st = getStatus(b.id);
        const btn = document.createElement("button");
        btn.type = "button";
        let cls = "scan-toggle";
        let prefix = "○ ";
        if (st === "exposed") {
          cls += " is-exposed";
          prefix = "⚠️ ";
        } else if (st === "submitted" || st === "awaiting_email" || st === "verified_removed") {
          cls += " is-done";
          prefix = st === "verified_removed" ? "✓✓ " : "✓ ";
        } else if (st === "not_found") {
          cls += " is-notfound";
          prefix = "— ";
        }
        btn.className = cls;
        btn.textContent = `${prefix}${b.name}`;
        btn.title = `Current: ${(STATUS_META[st] || {}).label || st} — click to toggle Exposed`;
        btn.addEventListener("click", async () => {
          const next = st === "exposed" ? "pending" : "exposed";
          await bulkUpdateTracker([{ broker: b.id, status: next }]);
          renderScanner();
          showToast(next === "exposed" ? `Flagged ${b.name} as Exposed` : `Cleared ${b.name}`);
        });
        chipsBox.appendChild(btn);
      }

      card.querySelector('[data-action="clear-batch"]').addEventListener("click", async () => {
        const toMark = batch
          .filter((b) => {
            const st = getStatus(b.id);
            return st === "pending" || st === "skipped";
          })
          .map((b) => ({ broker: b.id, status: "not_found" }));
        if (!toMark.length) {
          showToast("No unchecked sites left in this batch");
          return;
        }
        await bulkUpdateTracker(toMark);
        renderScanner();
        showToast(`Marked ${toMark.length} site(s) as Not Listed`);
      });

      container.appendChild(card);
    }
  }

  function openFocusFor(brokerId, queueList) {
    if (!activePerson()) {
      openPersonModal(null);
      return;
    }
    state.focusQueue = queueList.map((b) => b.id);
    state.focusIndex = Math.max(0, state.focusQueue.indexOf(brokerId));
    state.showAllSensitive = false;
    $("dashboardView").classList.add("hidden");
    $("scannerView").classList.add("hidden");
    $("focusView").classList.remove("hidden");
    renderFocus();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function closeFocus() {
    $("focusView").classList.add("hidden");
    $("dashboardView").classList.remove("hidden");
    renderDashboard();
  }

  function renderFocus() {
    const bid = state.focusQueue[state.focusIndex];
    const broker = state.brokers.find((b) => b.id === bid);
    const person = activePerson();
    if (!broker || !person) {
      closeFocus();
      return;
    }
    const row = getRow(broker.id);
    const st = row ? row.status : "pending";
    const meta = STATUS_META[st] || STATUS_META.pending;

    $("focusCounter").textContent = `Site ${state.focusIndex + 1} of ${state.focusQueue.length}`;
    $("prevBrokerBtn").disabled = state.focusIndex <= 0;
    $("nextBrokerBtn").disabled = state.focusIndex >= state.focusQueue.length - 1;

    $("focusName").textContent = broker.name;

    const badges = [
      `<span class="tag tag-p${broker.priority}">P${broker.priority}</span>`,
      `<span class="status-badge ${meta.cls}">${meta.label}</span>`,
    ];
    if (broker.email_confirm) badges.push(`<span class="tag tag-flag">✉️ Email confirmation required</span>`);
    if (broker.phone_call) badges.push(`<span class="tag tag-flag">📞 Phone call verification</span>`);
    $("focusBadges").innerHTML = badges.join("");

    $("focusNotes").textContent = broker.notes || "Search for your listing, then submit the opt-out form.";

    const extras = [...(person.other_names || []), ...(person.past_cities || [])];
    if (extras.length) {
      $("focusAliases").textContent = `Also check for: ${extras.join(" · ")}`;
      $("focusAliases").classList.remove("hidden");
    } else {
      $("focusAliases").classList.add("hidden");
    }

    // Open buttons
    const openBox = $("focusOpenButtons");
    openBox.innerHTML = "";
    const sUrl = buildSearchUrl(broker, person);
    if (sUrl) {
      const a = document.createElement("a");
      a.className = "btn btn-secondary btn-lg";
      a.href = sUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "🔍 1. Open Search Page ↗";
      openBox.appendChild(a);
    }
    if (broker.optout_url) {
      const a = document.createElement("a");
      a.className = "btn btn-primary btn-lg";
      a.href = broker.optout_url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = sUrl ? "🛡️ 2. Open Opt-Out Form ↗" : "🛡️ Open Opt-Out Page ↗";
      openBox.appendChild(a);
    }
    if (broker.optout_email) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-lg";
      btn.textContent = `✉️ Copy Removal Email (${broker.optout_email})`;
      btn.addEventListener("click", () => {
        const profileUrl = $("focusProfileUrl").value.trim();
        const fullName = `${person.first_name} ${person.last_name}`.trim();
        const loc = person.city && person.state ? `${person.city}, ${person.state}` : "";
        const emailText = [
          `To: ${broker.optout_email}`,
          `Subject: Data Deletion & Opt-Out Request - ${fullName}`,
          "",
          `Hello ${broker.name} Privacy Team,`,
          "",
          "I am writing to formally request the immediate removal and suppression of my personal information from your website and databases, as well as to opt out of the sale or sharing of my personal data.",
          "",
          `Full Name: ${fullName}`,
          loc ? `Location: ${loc}` : "",
          profileUrl ? `Profile URL: ${profileUrl}` : "",
          `Contact Email: ${person.email}`,
          "",
          "Please confirm once my record has been removed.",
          "",
          "Thank you,",
          fullName,
        ]
          .filter((line, idx, arr) => !(line === "" && arr[idx - 1] === ""))
          .join("\n");
        copyText(emailText, `Removal email for ${broker.name}`);
      });
      openBox.appendChild(btn);
    }

    $("focusProfileUrl").value = (row && row.profile_url) || "";
    $("focusUserNotes").value = (row && row.notes) || "";

    // Highlight recommended outcome & current saved status
    document.querySelectorAll("#outcomeButtons .outcome-btn").forEach((btn) => {
      btn.classList.remove("recommended", "is-active-status");
      if (btn.dataset.status === st) btn.classList.add("is-active-status");
      if (broker.email_confirm && btn.dataset.status === "awaiting_email") btn.classList.add("recommended");
      if (!broker.email_confirm && btn.dataset.status === "submitted") btn.classList.add("recommended");
    });

    // Copy chips
    renderCopyChips(person, broker);
  }

  function renderCopyChips(person, broker) {
    const st = (person.state || "").toUpperCase();
    const base = [
      { label: "Full Name", val: `${person.first_name} ${person.last_name}`.trim() },
      { label: "Email", val: person.email },
      { label: "First Name", val: person.first_name },
      { label: "Last Name", val: person.last_name },
      { label: "City, State", val: person.city && st ? `${person.city}, ${st}` : "" },
      { label: "City", val: person.city },
      { label: "State", val: state.states[st] ? `${st} (${state.states[st]})` : st, copyVal: state.states[st] || st },
      { label: "ZIP", val: person.zip },
    ].filter((x) => x.val);

    const extraSet = new Set(broker.extra_fields || []);
    const allSensitive = [
      { key: "phone", label: "Phone", val: person.phone },
      { key: "address", label: "Street Address", val: person.address },
      { key: "birth_date", label: "Birth Date", val: person.birth_date },
      { key: "age", label: "Age", val: calcAge(person.birth_date) },
      { key: "middle_name", label: "Middle Name", val: person.middle_name },
    ].filter((x) => x.val);

    const neededSensitive = allSensitive.filter((x) => extraSet.has(x.key));
    const hiddenSensitive = allSensitive.filter((x) => !extraSet.has(x.key));

    const makeChip = (item, isSensitive) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "copy-chip" + (isSensitive ? " sensitive" : "");
      btn.innerHTML = `
        <div>
          <span class="chip-label">${isSensitive ? "🔒 " : ""}${escapeHtml(item.label)}</span>
          <span class="chip-val">${escapeHtml(item.val)}</span>
        </div>
        <span class="chip-action">Copy</span>
      `;
      btn.addEventListener("click", () => copyText(item.copyVal || item.val, item.label, btn));
      return btn;
    };

    const mainBox = $("copyChips");
    mainBox.innerHTML = "";
    for (const item of base) mainBox.appendChild(makeChip(item, false));
    for (const item of neededSensitive) mainBox.appendChild(makeChip(item, true));

    const sensBox = $("sensitiveChips");
    sensBox.innerHTML = "";
    for (const item of hiddenSensitive) sensBox.appendChild(makeChip(item, true));

    const toggleBtn = $("toggleSensitiveBtn");
    if (hiddenSensitive.length) {
      toggleBtn.classList.remove("hidden");
      toggleBtn.textContent = state.showAllSensitive
        ? "Hide extra sensitive fields"
        : `Show ${hiddenSensitive.length} more sensitive field(s)`;
      sensBox.classList.toggle("hidden", !state.showAllSensitive);
    } else {
      toggleBtn.classList.add("hidden");
      sensBox.classList.add("hidden");
    }
  }

  let outcomeLockedUntil = 0;

  function lockOutcomeButtons(ms = 750) {
    outcomeLockedUntil = Date.now() + ms;
    const btns = document.querySelectorAll("#outcomeButtons .outcome-btn");
    btns.forEach((b) => (b.disabled = true));
    setTimeout(() => {
      btns.forEach((b) => (b.disabled = false));
    }, ms);
  }

  function animateFocusCard() {
    const card = document.querySelector(".focus-main");
    if (!card) return;
    card.classList.remove("card-advance");
    void card.offsetWidth;
    card.classList.add("card-advance");
  }

  async function saveTrackerStatus(brokerId, status, extra = {}) {
    const p = activePerson();
    if (!p) return;
    const prevRow = getRow(brokerId) ? { ...getRow(brokerId) } : null;
    const prevIndex = state.focusIndex;
    const brokerObj = state.brokers.find((b) => b.id === brokerId);
    const brokerName = brokerObj ? brokerObj.name : brokerId;

    try {
      const res = await api("/api/tracker", {
        method: "POST",
        body: JSON.stringify({
          person: p.id,
          broker: brokerId,
          status,
          ...extra,
        }),
      });
      if (!state.tracker[p.id]) state.tracker[p.id] = {};
      if (res.row) state.tracker[p.id][brokerId] = res.row;
      else delete state.tracker[p.id][brokerId];

      const label = (STATUS_META[status] || {}).label || status;
      const undoFn = async () => {
        await api("/api/tracker", {
          method: "POST",
          body: JSON.stringify({
            person: p.id,
            broker: brokerId,
            status: prevRow ? prevRow.status : "pending",
            profile_url: prevRow ? prevRow.profile_url : "",
            notes: prevRow ? prevRow.notes : "",
          }),
        });
        if (prevRow) state.tracker[p.id][brokerId] = prevRow;
        else delete state.tracker[p.id][brokerId];
        if (!$("focusView").classList.contains("hidden")) {
          state.focusIndex = prevIndex;
          renderFocus();
          animateFocusCard();
        } else {
          renderDashboard();
        }
        showToast(`Undid ${brokerName}`);
      };

      if (!$("focusView").classList.contains("hidden")) {
        const autoAdvance = $("autoAdvanceToggle") ? $("autoAdvanceToggle").checked : true;
        if (autoAdvance && state.focusIndex < state.focusQueue.length - 1) {
          state.focusIndex++;
          state.showAllSensitive = false;
          renderFocus();
          animateFocusCard();
          lockOutcomeButtons(800);
          window.scrollTo({ top: 0, behavior: "smooth" });
          const nextBroker = state.brokers.find((b) => b.id === state.focusQueue[state.focusIndex]);
          showToast(
            `Saved ${brokerName} (${label}) → Next: ${nextBroker ? nextBroker.name : ""}`,
            { undo: undoFn }
          );
        } else if (autoAdvance) {
          showToast("🎉 You finished this queue!", { undo: undoFn });
          closeFocus();
        } else {
          renderFocus();
          showToast(`Saved ${brokerName} as ${label}`, { undo: undoFn });
        }
      } else {
        showToast(`Saved ${brokerName} as ${label}`, { undo: undoFn });
        renderDashboard();
      }
    } catch (err) {
      showToast(`Error: ${err.message}`);
    }
  }

  // ---------------------------------------------------------------- modals

  function openModal(id) {
    $(id).classList.remove("hidden");
  }
  function closeModal(id) {
    $(id).classList.add("hidden");
  }

  function openPersonModal(person) {
    $("personModalTitle").textContent = person ? `Edit Profile: ${person.first_name}` : "Add New Profile";
    $("pOrigId").value = person ? person.id : "";
    $("pId").value = person ? person.id : "";
    $("pFirst").value = person ? person.first_name : "";
    $("pLast").value = person ? person.last_name : "";
    $("pMiddle").value = person ? person.middle_name : "";
    $("pEmail").value = person ? person.email : "";
    $("pCity").value = person ? person.city : "";
    $("pState").value = person ? person.state : "";
    $("pZip").value = person ? person.zip : "";
    $("pPhone").value = person ? person.phone : "";
    $("pAddress").value = person ? person.address : "";
    $("pDob").value = person ? person.birth_date : "";
    $("pOtherNames").value = person ? (person.other_names || []).join(", ") : "";
    $("pPastCities").value = person ? (person.past_cities || []).join("; ") : "";
    $("deletePersonBtn").classList.toggle("hidden", !person || state.people.length <= 1);
    openModal("personModal");
  }

  function openBrokerModal(broker) {
    $("brokerModalTitle").textContent = broker ? `Edit: ${broker.name}` : "Add Data Broker";
    $("bOrigId").value = broker ? broker.id : "";
    $("bName").value = broker ? broker.name : "";
    $("bPriority").value = broker ? String(broker.priority) : "2";
    $("bOptoutUrl").value = broker ? broker.optout_url || "" : "";
    $("bOptoutEmail").value = broker ? broker.optout_email || "" : "";
    $("bSearchUrl").value = broker ? broker.search_url || "" : "";
    $("bSearchTemplate").value = broker ? broker.search_template || "" : "";
    $("bEmailConfirm").checked = broker ? !!broker.email_confirm : false;
    $("bPhoneCall").checked = broker ? !!broker.phone_call : false;
    $("bNotes").value = broker ? broker.notes || "" : "";
    $("deleteBrokerBtn").classList.toggle("hidden", !broker);
    openModal("brokerModal");
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
  function escapeAttr(s) {
    return escapeHtml(s).replace(/'/g, "&#39;");
  }

  // ---------------------------------------------------------------- events

  async function reloadState() {
    const data = await api("/api/state");
    state.people = data.people || [];
    state.brokers = data.brokers || [];
    state.tracker = data.tracker || {};
    state.states = data.states || {};
    state.today = data.today || "";
    renderPersonSelect();
    renderDashboard();
    if (!$("focusView").classList.contains("hidden")) {
      renderFocus();
    }
  }

  function wireEvents() {
    $("personSelect").addEventListener("change", (e) => {
      state.activePersonId = e.target.value;
      localStorage.setItem("optout_person", state.activePersonId);
      api("/api/active-person", {
        method: "POST",
        body: JSON.stringify({ person: state.activePersonId }),
      }).catch(() => {});
      updateBookmarklets();
      renderDashboard();
      if (!$("focusView").classList.contains("hidden")) renderFocus();
      if (!$("scannerView").classList.contains("hidden")) renderScanner();
    });

    $("editPersonBtn").addEventListener("click", () => openPersonModal(activePerson()));
    $("addPersonBtn").addEventListener("click", () => openPersonModal(null));
    $("setupAddPersonBtn").addEventListener("click", () => openPersonModal(null));
    $("addBrokerBtn").addEventListener("click", () => openBrokerModal(null));
    $("bookmarkletModalBtn").addEventListener("click", () => openModal("bookmarkletModal"));
    $("helpModalBtn").addEventListener("click", () => openModal("helpModal"));
    $("scannerViewBtn").addEventListener("click", openScanner);
    $("openScannerBtn").addEventListener("click", openScanner);
    $("scannerBackBtn").addEventListener("click", closeScanner);
    $("scanIncludeCity").addEventListener("change", renderScanner);

    const savedBraveKey = localStorage.getItem("cleantrace_brave_key") || "";
    if (savedBraveKey) $("braveApiKeyInput").value = savedBraveKey;
    $("braveApiKeyInput").addEventListener("input", (e) => {
      localStorage.setItem("cleantrace_brave_key", e.target.value.trim());
    });

    $("runAutoScanBtn").addEventListener("click", async () => {
      const p = activePerson();
      if (!p) return;
      const btn = $("runAutoScanBtn");
      const statusBox = $("autoScanStatus");
      const dlBtn = $("downloadReportBtn");
      btn.disabled = true;
      btn.textContent = "⏳ Scanning brokers (~10s)...";
      statusBox.classList.remove("hidden");
      statusBox.textContent = `Scanning ${state.brokers.length} brokers for ${p.first_name} ${p.last_name}...`;

      try {
        const res = await api("/api/scan", {
          method: "POST",
          body: JSON.stringify({
            person: p.id,
            include_city: $("scanIncludeCity").checked,
            brave_api_key: $("braveApiKeyInput").value.trim(),
          }),
        });
        await reloadState();
        renderScanner();
        dlBtn.classList.remove("hidden");

        const byId = Object.fromEntries(state.brokers.map((b) => [b.id, b.name]));
        const parts = [`Scan complete (${res.scanned} checked):`];
        if ((res.newly_flagged || []).length) {
          parts.push(`⚠️ ${res.newly_flagged.length} new exposure(s): ${res.newly_flagged.map((id) => byId[id] || id).join(", ")}.`);
        }
        if ((res.relisted || []).length) {
          parts.push(`🔁 ${res.relisted.length} RE-LISTED (came back after ${res.grace_days || 14}d): ${res.relisted.map((id) => byId[id] || id).join(", ")}.`);
        }
        if ((res.still_processing || []).length) {
          parts.push(`⏳ ${res.still_processing.length} still processing (<${res.grace_days || 14}d since opt-out): ${res.still_processing.map((id) => byId[id] || id).join(", ")}.`);
        }
        if ((res.verified_clear || []).length) {
          parts.push(`✓ ${res.verified_clear.length} verified gone!`);
        }
        if (parts.length === 1) {
          parts.push("No new exposures found.");
        }
        parts.push("Saved exposure_report.csv & appended to exposure_history.csv.");
        if (res.warning) parts.push(`Note: ${res.warning}`);
        statusBox.textContent = parts.join(" ");
        showToast(`Scan done: ${res.found_count} found (${(res.relisted || []).length} re-listed)`);
      } catch (err) {
        statusBox.textContent = `Scan failed: ${err.message}`;
        showToast(`Scan error: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "⚡ Run Auto-Scan & Export CSV";
      }
    });

    const launchExposedSession = () => {
      const exposed = state.brokers.filter((b) => getStatus(b.id) === "exposed");
      if (!exposed.length) {
        showToast("No sites flagged as Exposed yet — run the scanner first!");
        return;
      }
      openFocusFor(exposed[0].id, exposed);
    };
    $("startExposedBtn").addEventListener("click", launchExposedSession);
    $("scannerStartExposedBtn").addEventListener("click", launchExposedSession);

    $("importExposedBtn").addEventListener("click", async () => {
      const raw = $("importExposedInput").value.trim();
      if (!raw) return;
      const tokens = raw
        .split(/[\n,;]+/)
        .map((t) => t.trim().toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0])
        .filter(Boolean);
      const matched = [];
      const unmatched = [];
      for (const tok of tokens) {
        const hit = state.brokers.find((b) => {
          const dom = extractDomain(b);
          return (
            b.id.toLowerCase() === tok ||
            b.name.toLowerCase().includes(tok) ||
            tok.includes(b.name.toLowerCase()) ||
            (dom && (dom === tok || dom.includes(tok) || tok.includes(dom)))
          );
        });
        if (hit && !matched.some((m) => m.id === hit.id)) matched.push(hit);
        else if (!hit) unmatched.push(tok);
      }
      if (matched.length) {
        await bulkUpdateTracker(matched.map((b) => ({ broker: b.id, status: "exposed" })));
        renderScanner();
      }
      const msg =
        `Flagged ${matched.length} site(s) as Exposed.` +
        (unmatched.length ? ` Not in list yet: ${unmatched.slice(0, 6).join(", ")}` : "");
      $("importResult").textContent = msg;
      showToast(`Flagged ${matched.length} exposed site(s)`);
    });

    $("searchInput").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      renderBrokerList();
    });

    $("statusFilter").addEventListener("change", (e) => {
      state.statusFilter = e.target.value;
      renderDashboard();
    });

    document.querySelectorAll("#priorityPills .pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        document.querySelectorAll("#priorityPills .pill").forEach((p) => p.classList.remove("active"));
        pill.classList.add("active");
        state.priorityFilter = pill.dataset.priority;
        renderBrokerList();
      });
    });

    $("startSessionBtn").addEventListener("click", () => {
      const exposed = state.brokers.filter((b) => getStatus(b.id) === "exposed");
      const pending = state.brokers.filter((b) => {
        const st = getStatus(b.id);
        return st === "pending" || st === "skipped";
      });
      const combined = [...exposed, ...pending];
      const queue = combined.length ? combined : filteredBrokers();
      if (!queue.length) {
        showToast("All sites are completed!");
        return;
      }
      openFocusFor(queue[0].id, queue);
    });

    $("backToListBtn").addEventListener("click", closeFocus);
    $("prevBrokerBtn").addEventListener("click", () => {
      if (state.focusIndex > 0) {
        state.focusIndex--;
        state.showAllSensitive = false;
        renderFocus();
      }
    });
    $("nextBrokerBtn").addEventListener("click", () => {
      if (state.focusIndex < state.focusQueue.length - 1) {
        state.focusIndex++;
        state.showAllSensitive = false;
        renderFocus();
      }
    });

    $("focusEditBrokerBtn").addEventListener("click", () => {
      const b = state.brokers.find((x) => x.id === state.focusQueue[state.focusIndex]);
      if (b) openBrokerModal(b);
    });

    $("copyProfileUrlBtn").addEventListener("click", () => {
      const val = $("focusProfileUrl").value.trim();
      if (val) copyText(val, "Profile URL");
      else showToast("No Profile URL entered yet");
    });

    $("toggleSensitiveBtn").addEventListener("click", () => {
      state.showAllSensitive = !state.showAllSensitive;
      const b = state.brokers.find((x) => x.id === state.focusQueue[state.focusIndex]);
      if (b && activePerson()) renderCopyChips(activePerson(), b);
    });

    const savedAutoAdv = localStorage.getItem("cleantrace_auto_advance");
    if (savedAutoAdv !== null) $("autoAdvanceToggle").checked = savedAutoAdv === "true";
    $("autoAdvanceToggle").addEventListener("change", (e) => {
      localStorage.setItem("cleantrace_auto_advance", String(e.target.checked));
    });

    document.querySelectorAll("#outcomeButtons .outcome-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (Date.now() < outcomeLockedUntil) return;
        const bid = state.focusQueue[state.focusIndex];
        saveTrackerStatus(bid, btn.dataset.status, {
          profile_url: $("focusProfileUrl").value.trim(),
          notes: $("focusUserNotes").value.trim(),
        });
      });
    });

    // Close modals
    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });
    document.querySelectorAll(".modal-backdrop").forEach((bg) => {
      bg.addEventListener("click", (e) => {
        if (e.target === bg) bg.classList.add("hidden");
      });
    });

    // Save person form
    $("personForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/people", {
          method: "POST",
          body: JSON.stringify({
            original_id: $("pOrigId").value,
            id: $("pId").value.trim(),
            first_name: $("pFirst").value.trim(),
            last_name: $("pLast").value.trim(),
            middle_name: $("pMiddle").value.trim(),
            email: $("pEmail").value.trim(),
            city: $("pCity").value.trim(),
            state: $("pState").value.trim().toUpperCase(),
            zip: $("pZip").value.trim(),
            phone: $("pPhone").value.trim(),
            address: $("pAddress").value.trim(),
            birth_date: $("pDob").value.trim(),
            other_names: $("pOtherNames").value,
            past_cities: $("pPastCities").value,
          }),
        });
        state.activePersonId = res.person.id;
        localStorage.setItem("optout_person", state.activePersonId);
        closeModal("personModal");
        await reloadState();
        showToast("Profile saved!");
      } catch (err) {
        showToast(`Error: ${err.message}`);
      }
    });

    $("deletePersonBtn").addEventListener("click", async () => {
      const id = $("pOrigId").value;
      if (!id || !confirm(`Delete profile "${id}"?`)) return;
      try {
        await api(`/api/people/${encodeURIComponent(id)}`, { method: "DELETE" });
        closeModal("personModal");
        await reloadState();
        showToast("Profile deleted");
      } catch (err) {
        showToast(`Error: ${err.message}`);
      }
    });

    // Save broker form
    $("brokerForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/brokers", {
          method: "POST",
          body: JSON.stringify({
            original_id: $("bOrigId").value,
            id: $("bOrigId").value || undefined,
            name: $("bName").value.trim(),
            priority: Number($("bPriority").value),
            optout_url: $("bOptoutUrl").value.trim(),
            optout_email: $("bOptoutEmail").value.trim(),
            search_url: $("bSearchUrl").value.trim(),
            search_template: $("bSearchTemplate").value.trim(),
            email_confirm: $("bEmailConfirm").checked,
            phone_call: $("bPhoneCall").checked,
            notes: $("bNotes").value.trim(),
          }),
        });
        closeModal("brokerModal");
        await reloadState();
        showToast("Broker saved!");
      } catch (err) {
        showToast(`Error: ${err.message}`);
      }
    });

    $("deleteBrokerBtn").addEventListener("click", async () => {
      const id = $("bOrigId").value;
      if (!id || !confirm("Remove this site from your list?")) return;
      try {
        await api(`/api/brokers/${encodeURIComponent(id)}`, { method: "DELETE" });
        closeModal("brokerModal");
        await reloadState();
        showToast("Site removed");
      } catch (err) {
        showToast(`Error: ${err.message}`);
      }
    });

    // Prevent accidental click on bookmarklet inside dashboard
    for (const id of ["sidebarBookmarklet", "modalBookmarklet"]) {
      $(id).addEventListener("click", (e) => {
        e.preventDefault();
        showToast("Drag this button to your browser's Bookmarks Bar!");
      });
    }
  }

  // Plain download links can't send headers, so they carry the token instead.
  for (const a of document.querySelectorAll('a[href^="/api/"]')) {
    a.href = `${a.getAttribute("href")}?token=${encodeURIComponent(API_TOKEN)}`;
  }

  wireEvents();
  reloadState().catch((err) => showToast(`Failed to load: ${err.message}`));
})();
