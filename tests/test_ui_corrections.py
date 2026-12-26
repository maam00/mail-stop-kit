"""In-process local UI requests with synthetic observations and no server."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_stop.ingest import init_workspace
from mail_stop.ui import WorkspaceContext, dispatch_request
from test_policy import HOUSEHOLD, piece


class UiCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("No network")))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "workspace"
        init_workspace(self.folder, **HOUSEHOLD)
        self.ctx = WorkspaceContext(data_dir=self.folder)
        self.first = piece(sender="Valpak", id="paper", received_on="2025-01-01")
        self.post("piece", self.first)
        self.created = self.post("prepare", {})
        self.case, = self.created["draft_ids"]
        self.correction = {"id": self.case, "piece_id": "paper", "confirmed": True}

    def post(self, path, body, *, expected=200, token=True):
        status, _, raw = dispatch_request(
            self.ctx, "POST", "/api/" + path, body_bytes=json.dumps(body).encode(),
            headers={"X-MailStop-Token": self.ctx.token} if token else {})
        self.assertEqual(status, expected, raw)
        return json.loads(raw)

    def state(self):
        status, _, raw = dispatch_request(self.ctx, "GET", "/api/state")
        self.assertEqual(status, 200, raw)
        return json.loads(raw)

    def test_confirmation_and_csrf_are_required_with_no_shortcut(self):
        self.assertEqual(dispatch_request(self.ctx, "GET", "/api/correct")[0], 404)
        self.post("correct", self.correction, token=False, expected=403)
        self.post("correct", {"id": self.case, "piece_id": "paper"}, expected=400)
        for invalid in (False, 1, None, "true", []):
            self.post("correct", dict(self.correction, confirmed=invalid), expected=400)
        self.post("correct", dict(self.correction, piece_id="another"), expected=400)
        self.post("correct", dict(self.correction, id="another"), expected=400)
        self.post("record", dict(self.correction, event="observation_corrected",
                                 evidence="Generic event", source="user_report"), expected=400)
        self.assertFalse(self.state()["ledger"][0]["events"])
        html = dispatch_request(self.ctx, "GET", "/")[2].decode()
        self.assertLess(html.index("if (!window.confirm("), html.index('api("/api/correct"'))
        self.assertIn("res.draft_ids.length - res.created.length", html)

    def test_archived_case_survives_reopen_without_route_or_draft_actions(self):
        self.assertEqual(self.created["created"], [self.case])
        matched = self.post("prepare", {})
        self.assertEqual((matched["created"], matched["draft_ids"]), ([], [self.case]))
        route = {"id": self.case, "directory_id": "valpak", "scope_confirmed": True,
                 "authority_confirmed": True, "steps_confirmed": True}
        self.post("attach-directory-route", route)
        previous = self.state()["ledger"][0]
        self.assertEqual(previous["next_step"]["next"], "ready_for_review")
        staged = self.ctx.mail_path.read_bytes()
        self.assertEqual(self.post("correct", self.correction), {"correction_added": True, "external_actions": 0})
        self.ctx = WorkspaceContext(data_dir=self.folder)
        self.assertFalse(self.post("correct", self.correction)["correction_added"])
        self.assertEqual(self.ctx.mail_path.read_bytes(), staged)
        db = self.ctx.ledger().path
        snapshot = db.read_bytes()
        state = self.state()
        self.assertEqual(db.read_bytes(), snapshot)
        entry, = state["ledger"]
        self.assertTrue(entry["archived"])
        self.assertEqual(entry["next_step"]["next"], "no_active_ads")
        self.assertEqual(entry["observations"], [])
        self.assertEqual(entry["excluded_observations"], previous["observations"])
        self.assertEqual(entry["directory_matches"], [])
        self.assertEqual(state["conflicts"], [1])
        self.assertIsNone(state["plan"]["pieces"][0]["request"])
        self.assertEqual(state["suggestions"]["paper"], [])
        self.assertEqual(state["brief"]["counts"]["junk_opt_outs"], 0)
        self.post("prepare", {}, expected=400)
        self.post("attach-directory-route", route, expected=400)
        self.post("execute-preview", {"id": self.case, "channel": "form", "contact_name": "Alex Example",
                                      "contact_email": "alex@example.invalid"}, expected=400)
        self.assertEqual(self.state()["ledger"], [entry])

    def test_corrected_staging_and_followup_preserve_receipt_and_review_day(self):
        receipt = {"id": self.case, "event": "submitted", "source": "user_report",
                   "evidence": "Synthetic receipt", "observed_on": "2025-01-01", "review_on": "2025-03-01"}
        self.post("record", dict(receipt, review_on="2024-12-31"), expected=400)
        self.post("record", receipt)
        later = dict(self.first, id="second", received_on="2025-03-02")
        self.post("piece", later)
        self.post("prepare", {})
        self.assertEqual(self.state()["audit"]["counts"]["repeat_offenders"], 1)
        self.post("piece", dict(later, kind="potentially_important"))
        self.assertEqual(self.state()["conflicts"], [2])
        self.post("correct", dict(self.correction, piece_id="second"))
        self.assertEqual(self.post("prepare", {})["created"], [])
        state = self.state()
        self.assertEqual(state["conflicts"], [])
        self.assertEqual(state["audit"]["counts"]["repeat_offenders"], 0)
        self.assertTrue(state["plan"]["pieces"][1]["decision"]["protected"])
        entry, = state["ledger"]
        self.assertFalse(entry["archived"])
        self.assertEqual(entry["next_step"]["review_on"], receipt["review_on"])
        self.assertEqual(entry["summary"]["state"], "submission_recorded")
        self.assertEqual(entry["excluded_observations"][0]["id"], "second")
        self.assertEqual(entry["observations"][0]["id"], "paper")

    def test_uncertain_attempt_stays_locked_and_reconcilable(self):
        self.post("record", {"id": self.case, "event": "uncertain", "source": "user_report",
                             "evidence": "Synthetic timeout"})
        self.post("correct", self.correction)
        self.assertEqual(self.state()["ledger"][0]["next_step"]["next"], "reconcile")
        self.post("record", {"id": self.case, "event": "submitted", "source": "provider_message",
                             "evidence": "Found original receipt"})
        self.assertEqual(self.state()["ledger"][0]["summary"]["state"], "submission_recorded")
