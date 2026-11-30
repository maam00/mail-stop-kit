import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from mail_stop.audit import audit_recurrence, render_audit_markdown
from mail_stop.cli import main
from mail_stop.ingest import init_workspace
from mail_stop.ledger import Ledger, validate_event
from mail_stop.policy import plan
from mail_stop.routes import attach, template
from test_policy import HOUSEHOLD, piece


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_audit_detects_repeat_offender_and_recommends_alternate_route(self):
        ledger = Ledger(self.root / "ledger")
        # Uline opted out via form on 2026-09-01; another catalog arrives 60 days later on 2026-10-31.
        uline_old = piece(id="u-1", sender="Uline", received_on="2026-08-25")
        spec_old = piece(id="s-1", sender="Spectrum", received_on="2026-10-15")
        ids = ledger.add_plan(plan(HOUSEHOLD, [uline_old, spec_old]))
        by_sender = {ledger.get(i)["request"]["sender"]: i for i in ids}

        uline_route = dict(
            template("uline"),
            checked_on="2026-09-01",
            verification="verified",
            scope_confirmed=True,
            authority_confirmed=True,
            steps_confirmed=True,
        )
        attach(ledger, by_sender["Uline"], uline_route, date(2026, 9, 1))
        with patch("mail_stop.ledger.now", return_value="2026-09-01T12:00:00+00:00"):
            ledger.record(by_sender["Uline"], validate_event("submitted", "user_report", "Submitted Uline web form"))

        with patch("mail_stop.ledger.now", return_value="2026-10-15T12:00:00+00:00"):
            ledger.record(by_sender["Spectrum"], validate_event("submitted", "user_report", "Submitted Spectrum form"))

        # Later batch: Uline arrives 60 days later (repeat offender!), Spectrum arrives 15 days later (within lag).
        new_batch = plan(HOUSEHOLD, [
            piece(id="u-2", sender="Uline", received_on="2026-10-31"),
            piece(id="s-2", sender="Spectrum", received_on="2026-10-30"),
        ])
        report = audit_recurrence(ledger.list(), plan_value=new_batch, today=date(2026, 11, 1), window_days=45)
        self.assertFalse(report["mail_reduction_verified"])
        self.assertEqual(report["counts"]["repeat_offenders"], 1)
        self.assertEqual(report["counts"]["within_processing_window"], 1)

        offender = report["repeat_offenders"][0]
        self.assertEqual(offender["sender"], "Uline")
        self.assertEqual(offender["days_after_submission"], 60)
        # Should recommend uline-email as alternate channel since form was used!
        self.assertEqual(offender["alternate_routes"][0]["directory_id"], "uline-email")

        md = render_audit_markdown(report)
        self.assertIn("Repeat Offenders — Escalation Recommended", md)
        self.assertIn("uline-email", md)

    def test_cli_run_and_audit_offline(self):
        ws = self.root / "ws"
        init_workspace(
            ws,
            address=HOUSEHOLD["address"],
            residents=HOUSEHOLD["residents"],
            former_residents=HOUSEHOLD["former_residents"],
        )
        (ws / "mail.json").write_text(json.dumps([piece(id="p1", sender="Valpak")]), encoding="utf-8")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = main(["run", "--data", str(ws)])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("# Physical Mail Brief", out.getvalue())

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = main(["audit", "--data", str(ws), "--format", "json"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["counts"]["repeat_offenders"], 0)


if __name__ == "__main__":
    unittest.main()
