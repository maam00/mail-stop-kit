import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from mail_stop.brief import build_brief, render_ics, render_markdown, render_reminders_applescript
from mail_stop.cli import main
from mail_stop.ledger import Ledger, validate_event
from mail_stop.policy import plan
from mail_stop.routes import attach, template
from test_policy import EXAMPLES, HOUSEHOLD, ROOT, piece


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_brief_separates_attention_junk_returns_and_followups(self):
        ledger = Ledger(self.folder / "ledger")
        valpak_piece = piece(id="p-valpak", sender="Valpak", received_on="2026-10-18")
        eob_piece = piece(
            id="p-eob",
            sender="Example Health Plan",
            kind="advertisement",
            evidence="Envelope shows Explanation of Benefits; response date 2026-11-05",
            received_on="2026-10-19",
        )
        unreviewed_piece = piece(id="p-raw", sender="", recipient="", reviewed_fields=[], kind="unknown")
        former_sealed = piece(
            id="p-former",
            sender="Example Bank",
            recipient="Taylor Former",
            kind="unknown",
            reviewed_fields=["recipient", "address"],
        )

        plan_val = plan(HOUSEHOLD, [valpak_piece, eob_piece, unreviewed_piece, former_sealed])
        draft_id = ledger.add_plan(plan_val)[0]
        route = dict(
            template("valpak"),
            verification="verified",
            scope_confirmed=True,
            authority_confirmed=True,
            steps_confirmed=True,
            review_on="2026-10-19",
        )
        attach(ledger, draft_id, route, date(2026, 10, 19))
        ledger.record(draft_id, validate_event("submitted", "user_report", "Submitted official Valpak form"))

        brief = build_brief(plan_val, ledger_entries=ledger.list(), today=date(2026, 10, 19))
        self.assertEqual(brief["counts"]["needs_attention"], 1)
        self.assertEqual(brief["counts"]["junk_opt_outs"], 0)
        self.assertEqual(brief["counts"]["tracked"], 1)
        self.assertEqual(brief["tracked"][0]["state"], "submission_recorded")
        self.assertEqual(brief["counts"]["return_to_sender"], 1)
        self.assertEqual(brief["counts"]["awaiting_review"], 1)
        self.assertEqual(brief["counts"]["ledger_followups"], 1)

        # Observed cue date extracted literally, with explicit verification note.
        attn = brief["needs_attention"][0]
        self.assertEqual(attn["observed_cue_date"], "2026-11-05")
        self.assertIn("inspect the physical piece", attn["date_note"])

        # Valpak matched as unverified directory suggestion.
        junk = build_brief(plan_val)["junk_opt_outs"][0]
        self.assertEqual(junk["suggested_directory_routes"][0]["directory_id"], "valpak")
        self.assertEqual(junk["suggested_directory_routes"][0]["verification"], "researched")

        md = render_markdown(brief)
        self.assertIn("# Physical Mail Brief — 2026-10-19", md)
        self.assertIn("Example Health Plan", md)
        self.assertIn("Valpak", md)
        self.assertIn("Ledger Follow-Ups", md)

        ics = render_ics(brief)
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertIn("DTSTART;VALUE=DATE:20261105", ics)
        self.assertIn("Mail: Review Example Health Plan", ics)
        self.assertIn("Mail Follow-up: Valpak", ics)

        script = render_reminders_applescript(brief, list_name='My "Mail" List')
        self.assertIn('tell application "Reminders"', script)
        self.assertIn('My \\"Mail\\" List', script)
        self.assertIn("Review mail from Example Health Plan", script)

    def test_cli_brief_formats_and_out_file(self):
        out_ics = self.folder / "brief.ics"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = main([
                "brief",
                "--household", str(ROOT / "examples/household.json"),
                "--mail", str(ROOT / "examples/mail.json"),
                "--format", "ics",
                "--on", "2026-10-19",
                "--out", str(out_ics),
            ])
        self.assertEqual(code, 0, err.getvalue())
        self.assertTrue(out_ics.exists())
        self.assertIn("BEGIN:VCALENDAR", out_ics.read_text(encoding="utf-8"))

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = main([
                "brief",
                "--household", str(ROOT / "examples/household.json"),
                "--mail", str(ROOT / "examples/mail.json"),
                "--format", "json",
            ])
        self.assertEqual(code, 0, err.getvalue())
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["counts"]["total_pieces"], len(EXAMPLES))


if __name__ == "__main__":
    unittest.main()
