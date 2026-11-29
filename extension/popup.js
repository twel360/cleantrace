let cachedProfile = null;

chrome.runtime.sendMessage({ type: "GET_PROFILE" }, (res) => {
  const statusEl = document.getElementById("status");
  const fillBtn = document.getElementById("fillBtn");
  const dashLink = document.getElementById("dashLink");

  if (!res || !res.ok || !res.profile) {
    statusEl.className = "status err";
    statusEl.textContent = (res && res.error) || "Dashboard not running. Start start.bat first.";
    return;
  }

  cachedProfile = res.profile;
  statusEl.className = "status ok";
  statusEl.textContent = `Connected: ${res.profile.full_name} (${res.profile.email})`;
  dashLink.href = `http://127.0.0.1:${res.port}`;
  fillBtn.disabled = false;
});

document.getElementById("fillBtn").addEventListener("click", async () => {
  if (!cachedProfile) return;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.id) return;
  chrome.tabs.sendMessage(tab.id, { type: "FILL_NOW", profile: cachedProfile }, () => {
    window.close();
  });
});
