// Talks to the local CleanTrace dashboard and decides where the auto-fill
// script may run.
//
// The extension has no access to websites by default. From the popup you
// grant it access to the broker sites listed in your dashboard, and only
// those sites get the auto-fill script.

const FIRST_PORT = 8765;
const LAST_PORT = 8784; // app.py tries 20 ports
const SCRIPT_ID = "cleantrace-autofill";
let lastPort = null;

async function callDashboard(params) {
  const ports = [];
  if (lastPort) ports.push(lastPort);
  for (let p = FIRST_PORT; p <= LAST_PORT; p++) if (p !== lastPort) ports.push(p);
  const qs = new URLSearchParams(params).toString();
  for (const port of ports) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/api/active-profile?${qs}`, {
        cache: "no-store",
        credentials: "omit",
      });
      if (!res.ok) continue;
      const data = await res.json();
      lastPort = port;
      if (Array.isArray(data.sites)) await chrome.storage.local.set({ sites: data.sites });
      return { ok: true, port, ...data };
    } catch {
      // Try next port
    }
  }
  return { ok: false, error: "Dashboard is not running. Start start.bat or python app.py first." };
}

// "*.example.com" matches example.com itself and all of its subdomains.
function patternsFor(sites) {
  return (sites || []).map((h) => `https://*.${h}/*`);
}

// Register the auto-fill script on the broker sites you have granted, and
// nowhere else. Returns the patterns still waiting for your permission.
async function syncContentScripts() {
  const { sites = [] } = await chrome.storage.local.get("sites");
  const granted = [];
  const missing = [];
  for (const pattern of patternsFor(sites)) {
    (await chrome.permissions.contains({ origins: [pattern] }) ? granted : missing).push(pattern);
  }
  const existing = await chrome.scripting.getRegisteredContentScripts({ ids: [SCRIPT_ID] });
  if (existing.length) await chrome.scripting.unregisterContentScripts({ ids: [SCRIPT_ID] });
  if (granted.length) {
    await chrome.scripting.registerContentScripts([
      { id: SCRIPT_ID, matches: granted, js: ["content.js"], runAt: "document_idle" },
    ]);
  }
  return { sites: sites.length, granted, missing };
}

async function refreshAndSync() {
  await callDashboard({ host: "", mode: "auto" }); // updates the stored site list
  return syncContentScripts();
}

chrome.runtime.onInstalled.addListener(() => refreshAndSync().catch(() => {}));
chrome.runtime.onStartup.addListener(() => refreshAndSync().catch(() => {}));
chrome.permissions.onAdded.addListener(() => syncContentScripts().catch(() => {}));
chrome.permissions.onRemoved.addListener(() => syncContentScripts().catch(() => {}));

function hostOf(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;
  if (msg.type === "GET_PROFILE") {
    // From the auto-fill script: trust the browser's record of the page,
    // not anything the page could influence.
    callDashboard({ host: hostOf(sender.url || (sender.tab && sender.tab.url)), mode: "auto" }).then(sendResponse);
    return true;
  }
  if (msg.type === "POPUP_PROFILE") {
    // From the popup, after you click the extension: a manual fill.
    callDashboard({ host: msg.host || "", mode: "manual" }).then(sendResponse);
    return true;
  }
  if (msg.type === "SYNC") {
    syncContentScripts().then(sendResponse, (e) => sendResponse({ error: String(e) }));
    return true;
  }
});
