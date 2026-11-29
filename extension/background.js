async function fetchActiveProfile() {
  for (let port = 8765; port <= 8770; port++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/api/active-profile`, {
        cache: "no-store",
      });
      if (res.ok) {
        const data = await res.json();
        return { ok: true, port, ...data };
      }
    } catch {
      // Try next port
    }
  }
  return { ok: false, error: "Dashboard is not running. Start start.bat or python app.py first." };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "GET_PROFILE") {
    fetchActiveProfile().then(sendResponse);
    return true;
  }
});
