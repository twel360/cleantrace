let cachedProfile = null;
let missingPatterns = [];

const statusEl = document.getElementById("status");
const pageEl = document.getElementById("page");
const fillBtn = document.getElementById("fillBtn");
const enableBtn = document.getElementById("enableBtn");
const sitesEl = document.getElementById("sites");
const dashLink = document.getElementById("dashLink");

function send(msg) {
  return new Promise((resolve) => chrome.runtime.sendMessage(msg, resolve));
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

function hostOf(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

function showSites(sync) {
  if (!sync || sync.error) {
    sitesEl.textContent = "";
    return;
  }
  missingPatterns = sync.missing || [];
  const total = (sync.granted || []).length + missingPatterns.length;
  if (!total) {
    sitesEl.textContent = "";
    enableBtn.classList.add("hidden");
    return;
  }
  sitesEl.textContent = `Auto-fill is on for ${(sync.granted || []).length} of ${total} broker sites.`;
  enableBtn.classList.toggle("hidden", missingPatterns.length === 0);
}

async function init() {
  const tab = await activeTab();
  const res = await send({ type: "POPUP_PROFILE", host: hostOf(tab && tab.url) });

  if (!res || !res.ok || !res.profile) {
    statusEl.className = "status err";
    statusEl.textContent = (res && res.error) || "Dashboard not running. Start start.bat first.";
    return;
  }

  cachedProfile = res.profile;
  statusEl.className = "status ok";
  statusEl.textContent = `Connected: ${res.profile.full_name} (${res.profile.email})`;
  pageEl.textContent =
    res.matched && res.matched.length
      ? `This page: ${res.matched.join(", ")}`
      : "This page isn't a known broker, so only your name, email, city, state and ZIP will be filled.";
  dashLink.href = `http://127.0.0.1:${res.port}`;
  fillBtn.disabled = false;

  showSites(await send({ type: "SYNC" }));
}

enableBtn.addEventListener("click", async () => {
  // Must be called straight from the click: Chrome only shows the permission
  // prompt in response to a user action.
  const granted = await chrome.permissions.request({ origins: missingPatterns });
  if (granted) showSites(await send({ type: "SYNC" }));
});

fillBtn.addEventListener("click", async () => {
  if (!cachedProfile) return;
  const tab = await activeTab();
  if (!tab || !tab.id) return;
  try {
    // activeTab lets us run on this one page because you clicked the button.
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content.js"] });
  } catch (e) {
    statusEl.className = "status err";
    statusEl.textContent = "Can't fill this page (browser pages and the web store are off limits).";
    return;
  }
  chrome.tabs.sendMessage(tab.id, { type: "FILL_NOW", profile: cachedProfile }, () => {
    void chrome.runtime.lastError;
    window.close();
  });
});

init();
