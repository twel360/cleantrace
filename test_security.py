"""Checks that the local dashboard server only answers the dashboard and the
extension, and that the extension only gets the fields a page needs.

Run with:  python -m unittest discover tests
"""

from __future__ import annotations

import http.client
import json
import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402

PERSON = """
people:
  - id: me
    first_name: Jordan
    last_name: Example
    email: jordan.optout@example.com
    city: Springfield
    state: OR
    zip: "97477"
    phone: 503-555-0100
    birth_date: 1980-04-09
    middle_name: Lee
"""


class ServerSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        shutil.copy(ROOT / "brokers.yaml", cls.tmp / "brokers.yaml")
        (cls.tmp / "people.yaml").write_text(PERSON, encoding="utf-8")
        cls._orig = (app.BROKERS_FILE, app.PEOPLE_FILE, app.TRACKER_FILE)
        app.BROKERS_FILE = cls.tmp / "brokers.yaml"
        app.PEOPLE_FILE = cls.tmp / "people.yaml"
        app.TRACKER_FILE = cls.tmp / "tracker.csv"
        cls.server = app.ReusableTCPServer(("127.0.0.1", 0), app.AppHandler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        app.BROKERS_FILE, app.PEOPLE_FILE, app.TRACKER_FILE = cls._orig
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def request(self, method, path, body=None, headers=None, host=None, token=True):
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        if token:
            h["X-CleanTrace-Token"] = app.API_TOKEN
        if body is not None:
            h["Content-Type"] = "application/json"
            body = json.dumps(body)
        h.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=h)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res.status, data

    def profile(self, host, mode="auto"):
        status, data = self.request(
            "GET", f"/api/active-profile?host={host}&mode={mode}",
            headers={"Origin": "chrome-extension://abcdefghijklmnop"}, token=False)
        self.assertEqual(status, 200)
        return json.loads(data)

    # ------------------------------------------------------------ API guard

    def test_dashboard_page_carries_token(self):
        status, data = self.request("GET", "/", token=False)
        self.assertEqual(status, 200)
        m = re.search(rb'name="cleantrace-token" content="([^"]+)"', data)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1).decode(), app.API_TOKEN)

    def test_api_needs_token(self):
        self.assertEqual(self.request("GET", "/api/state", token=False)[0], 403)
        self.assertEqual(self.request("GET", "/api/state")[0], 200)

    def test_download_link_token_in_query(self):
        self.assertEqual(self.request("GET", "/api/export", token=False)[0], 403)
        self.assertEqual(self.request("GET", f"/api/export?token={app.API_TOKEN}", token=False)[0], 200)

    def test_dns_rebinding_host_rejected(self):
        self.assertEqual(self.request("GET", "/", host=f"attacker.example:{self.port}")[0], 403)
        self.assertEqual(self.request("GET", "/api/state", host=f"attacker.example:{self.port}")[0], 403)

    def test_foreign_origin_rejected_even_with_token(self):
        status, _ = self.request("POST", "/api/active-person", body={"person": "me"},
                                 headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_own_origin_allowed(self):
        status, _ = self.request("POST", "/api/active-person", body={"person": "me"},
                                 headers={"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 200)

    def test_form_post_without_json_rejected(self):
        status, _ = self.request("POST", "/api/active-person", body=None,
                                 headers={"Content-Type": "text/plain", "Content-Length": "2"})
        self.assertIn(status, (400, 415))

    def test_delete_needs_token(self):
        self.assertEqual(self.request("DELETE", "/api/people/me", token=False)[0], 403)

    def test_broker_url_must_be_http(self):
        status, _ = self.request("POST", "/api/brokers", body={
            "name": "Bad Broker", "optout_url": "javascript:alert(1)"})
        self.assertEqual(status, 400)

    # ------------------------------------------------------- extension data

    def test_extension_endpoint_rejects_websites(self):
        status, _ = self.request("GET", "/api/active-profile?host=www.spokeo.com",
                                 headers={"Origin": "https://evil.example"}, token=False)
        self.assertEqual(status, 403)

    def test_non_broker_page_gets_nothing(self):
        for host in ("mail.google.com", "www.google.com", "example.com"):
            self.assertIsNone(self.profile(host)["profile"], host)

    def test_autofill_false_broker_gets_nothing(self):
        self.assertIsNone(self.profile("myactivity.google.com")["profile"])

    def test_broker_without_extra_fields_gets_no_sensitive_data(self):
        p = self.profile("www.spokeo.com")["profile"]
        self.assertEqual(p["first_name"], "Jordan")
        for key in ("birth_date", "birth_year", "phone", "middle_name", "address"):
            self.assertEqual(p[key], "", key)

    def test_broker_extra_fields_are_sent(self):
        p = self.profile("checkpeople.com")["profile"]
        self.assertEqual(p["birth_date"], "1980-04-09")
        self.assertEqual(p["birth_month"], "4")
        self.assertEqual(p["middle_name"], "Lee")
        self.assertEqual(p["phone"], "")

    def test_search_page_gets_no_email(self):
        p = self.profile("www.ancestry.com")["profile"]
        self.assertEqual(p["email"], "")
        self.assertEqual(p["last_name"], "Example")

    def test_manual_fill_on_unknown_page_gets_base_fields_only(self):
        p = self.profile("example.com", mode="manual")["profile"]
        self.assertEqual(p["email"], "jordan.optout@example.com")
        self.assertEqual(p["birth_date"], "")

    def test_sites_are_full_hosts(self):
        sites = self.profile("example.com")["sites"]
        self.assertIn("spokeo.com", sites)
        self.assertNotIn("google.com", sites)
        self.assertNotIn("myactivity.google.com", sites)


if __name__ == "__main__":
    unittest.main()
