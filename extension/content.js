(() => {
  if (location.hostname === "127.0.0.1" || location.hostname === "localhost") return;

  function fillFields(data) {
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
        document.querySelectorAll(`label[for="${CSS.escape(el.id)}"]`).forEach((l) => t.push(l.innerText));
      }
      const wrap = el.closest("label");
      if (wrap) t.push(wrap.innerText);
      const lb = el.getAttribute("aria-labelledby");
      if (lb) {
        lb.split(/\s+/).forEach((id) => {
          const n = document.getElementById(id);
          if (n) t.push(n.innerText);
        });
      }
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
      name: "full_name",
    };
    const rules = [
      ["email", /e-?mail/],
      ["city_state", /city.{0,6}state|citystate/],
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

      const desc = [
        el.name,
        el.id,
        el.placeholder,
        el.getAttribute("aria-label"),
        el.getAttribute("title"),
        labelText(el),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();

      let key = auto[(el.getAttribute("autocomplete") || "").toLowerCase().trim()];
      if (!key && type === "email") key = "email";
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
        if (key !== "state") continue;
        const want = [data.state.toLowerCase(), (data.state_full || "").toLowerCase()];
        const opt = [...el.options].find(
          (o) => want.includes(o.value.toLowerCase().trim()) || want.includes(o.text.toLowerCase().trim())
        );
        if (opt && el.value !== opt.value) {
          setVal(el, opt.value);
          filled.push(key);
        }
        continue;
      }

      setVal(el, String(data[key]));
      filled.push(key);
    }
    return [...new Set(filled)];
  }

  function showBadge(text) {
    const existing = document.getElementById("__optout_autofill_badge");
    if (existing) existing.remove();
    const el = document.createElement("div");
    el.id = "__optout_autofill_badge";
    el.textContent = text;
    Object.assign(el.style, {
      position: "fixed",
      top: "16px",
      right: "16px",
      zIndex: "2147483647",
      background: "#0f172a",
      color: "#f8fafc",
      border: "2px solid #10b981",
      padding: "10px 14px",
      borderRadius: "10px",
      fontFamily: "system-ui, -apple-system, sans-serif",
      fontSize: "13px",
      fontWeight: "600",
      boxShadow: "0 10px 25px rgba(0,0,0,0.4)",
    });
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3500);
  }

  function hostMatches(domains) {
    const host = location.hostname.toLowerCase();
    return (domains || []).some((d) => host === d || host.endsWith("." + d));
  }

  // Auto-fill automatically ONLY on known broker domains from your local dashboard
  chrome.runtime.sendMessage({ type: "GET_PROFILE" }, (res) => {
    if (chrome.runtime.lastError || !res || !res.ok || !res.profile) return;
    if (!hostMatches(res.domains)) return;

    const tryFill = () => {
      const filled = fillFields(res.profile);
      if (filled.length) {
        showBadge(`⚡ Auto-filled (${res.profile.first_name}): ${filled.join(", ")}`);
      }
    };

    tryFill();
    // Retry once for SPA/React forms that mount slightly after load
    setTimeout(tryFill, 1200);
  });

  // Also allow manual click from extension popup on any page
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "FILL_NOW" && msg.profile) {
      const filled = fillFields(msg.profile);
      showBadge(
        filled.length
          ? `⚡ Auto-filled (${msg.profile.first_name}): ${filled.join(", ")}`
          : "No empty matching fields found on this page"
      );
      sendResponse({ filled });
    }
  });
})();
