import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_stop.ingest import init_workspace
from mail_stop.policy import InputError
from mail_stop.ui import WorkspaceContext, create_server, dispatch_request


class UiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ws = Path(self.temp.name) / "workspace"
        init_workspace(
            self.ws,
            address="100 Example Lane Unit 4\nExampletown, FL 00000",
            residents=["Alex Example"],
            former_residents=["Taylor Former"],
        )
        (self.ws / "images" / "env-1.jpg").write_bytes(b"\xff\xd8\xff\xe0TESTJPG\xff\xd9")
        (self.ws / "sources.json").write_text(json.dumps({
            "schema_version": 1,
            "items": {"env-1": {"source_type": "informed_delivery_email", "image_file": "env-1.jpg", "digest_date": "2026-10-20"}},
        }), encoding="utf-8")
        (self.ws / "mail.json").write_text(json.dumps([{
            "id": "env-1",
            "sender": "Valpak",
            "recipient": "Alex Example",
            "address": "100 Example Lane Unit 4\nExampletown, FL 00000",
            "kind": "advertisement",
            "evidence": "Synthetic coupon envelope",
            "reviewed_fields": [],
            "received_on": "2026-10-20",
        }]), encoding="utf-8")
        self.ctx = WorkspaceContext(data_dir=self.ws)

    def tearDown(self):
        self.temp.cleanup()

    def _req(self, path, method="GET", body=None, token=None):
        headers = {}
        body_bytes = b""
        if body is not None:
            body_bytes = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["X-MailStop-Token"] = token
        with patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            return dispatch_request(self.ctx, method, path, body_bytes=body_bytes, headers=headers)

    def test_refuses_non_loopback_bind(self):
        with self.assertRaises(InputError):
            create_server(data_dir=self.ws, host="0.0.0.0", port=0)

    def test_html_security_headers_and_image_containment(self):
        status, headers, raw = self._req("/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        self.assertIn("Mail Stop Kit", html)
        self.assertIn(self.ctx.token, html)
        self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy", ""))

        status, _, img = self._req("/images/env-1.jpg")
        self.assertEqual(status, 200)
        self.assertTrue(img.startswith(b"\xff\xd8\xff"))

        status, _, _ = self._req("/images/..%2Fhousehold.json")
        self.assertEqual(status, 404)

    def test_csrf_required_and_full_review_to_ledger_flow(self):
        # Missing CSRF token is rejected.
        status, _, _ = self._req("/api/prepare", method="POST", body={})
        self.assertEqual(status, 403)

        # Save human review on env-1.
        status, _, _ = self._req("/api/piece", method="POST", token=self.ctx.token, body={
            "id": "env-1",
            "sender": "Valpak",
            "recipient": "Alex Example",
            "address": "100 Example Lane Unit 4\nExampletown, FL 00000",
            "kind": "advertisement",
            "evidence": "Synthetic coupon envelope",
            "reviewed_fields": ["sender", "recipient", "address", "kind"],
            "received_on": "2026-10-20",
        })
        self.assertEqual(status, 200)

        # Prepare eligible drafts into local ledger.
        status, _, raw = self._req("/api/prepare", method="POST", token=self.ctx.token, body={})
        self.assertEqual(status, 200)
        draft_ids = json.loads(raw)["draft_ids"]
        self.assertEqual(len(draft_ids), 1)
        draft_id = draft_ids[0]

        # Attach verified Valpak route.
        status, _, raw = self._req("/api/attach-directory-route", method="POST", token=self.ctx.token, body={
            "id": draft_id,
            "directory_id": "valpak",
            "scope_confirmed": True,
            "authority_confirmed": True,
            "steps_confirmed": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["next_step"]["next"], "ready_for_review")

        # Preview form fill plan via UI execute-preview endpoint.
        status, _, raw = self._req("/api/execute-preview", method="POST", token=self.ctx.token, body={
            "id": draft_id,
            "channel": "form",
            "contact_name": "Alex Example",
            "contact_email": "alex@example.invalid",
        })
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["url"], "https://www.valpak.com/remove-address")

        # Record submission outcome.
        status, _, raw = self._req("/api/record", method="POST", token=self.ctx.token, body={
            "id": draft_id,
            "event": "submitted",
            "source": "user_report",
            "evidence": "Submitted official Valpak opt-out form",
        })
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["summary"]["state"], "submission_recorded")

        # State, routes search, and brief exports work.
        status, _, raw = self._req("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["ledger"]), 1)

        status, _, raw = self._req("/api/routes?q=uline&channel=form")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(json.loads(raw)["count"], 1)

        status, _, ics = self._req("/api/brief/export?format=ics")
        self.assertEqual(status, 200)
        self.assertIn(b"BEGIN:VCALENDAR", ics)

        status, _, apple = self._req("/api/brief/export?format=applescript")
        self.assertEqual(status, 200)
        self.assertIn(b'tell application "Reminders"', apple)


if __name__ == "__main__":
    unittest.main()
