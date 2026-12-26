"""Cold-start CLI and receipt round trips, no network or actual household data."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_stop.brief import build_brief
from mail_stop.cli import main
from mail_stop.ledger import Ledger, validate_event
from mail_stop.policy import InputError, plan
from mail_stop.routes import attach, ready, submission_route, template
from test_policy import HOUSEHOLD, piece


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("offline")))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "synthetic workspace"
        self.data = ["--data", str(self.folder)]

    def cli(self, *args, answers=(), code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch(
                "sys.stdin", io.StringIO("".join(x + "\n" for x in answers))):
            actual = main(args)
        self.assertEqual(actual, code, (out.getvalue(), err.getvalue()))
        return out.getvalue() if code == 0 else err.getvalue()

    def setup_address(self):
        self.cli("setup", *self.data, answers=["100 Fictional Road Unit 2", "Example, OR 97000", "Casey Example", "", "SAVE"])

    def ad(self, day="2025-09-25", sender="Xfinity"):
        return self.cli("check", "--sender", sender, *self.data,
                        answers=["y", "m", "o", "a", "Winter sale", "y", "y", "y", day, "SAVE"])

    def entry(self):
        return Ledger(self.folder / "ledger", read_only=True).list()[0]

    def status(self):
        return json.loads(self.cli("status", *self.data, "--json"))["cases"][0]

    def test_setup_rejects_shifted_paste_cancel_and_interrupt(self):
        for answers in [["10 Fictional", "Example", "OR", "97000", "SAVE"],
                        ["10 Fictional", "Example, OR 97000", "Casey Example", "", ""],
                        ["10 Fictional", "Example, OR 97000"]]:
            self.cli("setup", *self.data, answers=answers, code=2)
            self.assertFalse(self.folder.exists())

    def test_no_setup_lookup_and_untrusted_input(self):
        self.assertIn("Exact sender label", self.cli("lookup", "AT&T", "--channel", "phone"))
        self.assertIn("alias", self.cli("lookup", "Comcast"))
        self.assertIn("No matching route", self.cli("lookup", "Fictional", "Unlisted", "Co"))
        self.assertIn("unmarked", self.cli("check", answers=["y", "d"]))
        self.assertFalse(self.folder.exists())

    def test_no_ids_through_save_receipt_late_arrival_and_exclusion(self):
        self.setup_address()
        self.assertIn("New case", self.ad())
        private = self.cli("track", *self.data, "--case", "1", answers=["d"])
        self.assertIn("100 Fictional Road Unit 2", private)
        self.assertIn("60 days", private)
        self.assertEqual(self.entry()["events"], [])
        self.cli("track", *self.data, answers=["s", "2025-10-01", "1", "2025-12-10", "RECORD"])
        entry = self.entry()
        self.assertEqual(entry["routes"], [])
        self.assertFalse(ready(submission_route(entry)))
        self.assertEqual(submission_route(entry)["directory_id"], "xfinity")
        self.assertIn("Existing case", self.ad("2025-11-20"))
        case = self.status()
        self.assertEqual((case["window_source"], case["window_days"], case["late_ads"]), ("route", 60, 0))
        self.assertEqual(case["review_on"], "2025-12-10")
        self.ad("2025-12-05")
        self.assertEqual(self.status()["late_ads"], 1)
        text = self.cli("status", *self.data)
        self.assertIn("Case 1", text)
        for value in [case["id"], "Xfinity", "Fictional", "Winter sale"]:
            self.assertNotIn(value, text)
        self.cli("correct", *self.data, "--case", "1", answers=["3", "EXCLUDE"])
        self.assertEqual(self.status()["late_ads"], 0)
        self.assertEqual(self.entry()["events"][0], entry["events"][0])
        self.assertEqual(json.loads(self.cli("followup", *self.data, "--format", "json"))["repeat_offenders"], [])
        self.assertNotIn("log an outside", self.cli("track", *self.data, answers=[""]))

    def test_bad_or_declined_receipts_corrections_and_numbers_do_not_write(self):
        self.setup_address()
        self.ad()
        for answers, code in [(["s", "9999-12-31"], 2), (["s", "2025-10-01", "2"], 2),
                              (["s", "2025-10-01", "1", "2025-09-30"], 2),
                              (["s", "2025-10-01", "1", "", "no"], 0),
                              (["u", "no"], 0), (["c", "1", "no"], 0), (["s"], 2)]:
            self.cli("track", *self.data, answers=answers, code=code)
        self.cli("track", *self.data, "--case", "0", code=2)
        self.assertEqual(self.entry()["events"], [])
        self.cli("track", *self.data, answers=["c", "1", "EXCLUDE"])
        self.assertEqual(self.status()["next"], "no_active_ads")
        self.assertIn("archived", self.cli("export", *self.data, self.status()["id"], code=2))
        self.assertNotIn("preview draft", self.cli("track", *self.data))
        self.ad("2025-10-03")
        self.assertIn("Private draft", self.cli("track", *self.data, answers=["d"]))

    def test_timeout_keeps_the_original_attempt_and_unknown_fallback(self):
        self.setup_address()
        self.ad(sender="Fictional Catalog")
        self.cli("track", *self.data, answers=["u", "RECORD"])
        self.assertEqual(self.status()["next"], "reconcile")
        self.assertNotIn("preview draft", self.cli("track", *self.data, answers=[""]))
        self.cli("track", *self.data, answers=["s", "2025-10-01", "", "RECORD"])
        self.ad("2025-11-20", sender="Fictional Catalog")
        self.assertEqual(self.status()["window_source"], "fallback")
        text = self.cli("status", *self.data)
        self.assertIn("45-day fallback", text)
        self.assertNotIn("1 late", text)

    def test_receipt_timing_requires_same_label_and_cannot_override_a_bound_attempt(self):
        self.setup_address()
        self.ad()
        ledger = Ledger(self.folder / "ledger")
        case = self.status()["id"]
        event = validate_event("submitted", "user_report", "Synthetic", "2025-10-01")
        with self.assertRaises(InputError):
            ledger.record(case, event, receipt_route_id="valpak")
        with self.assertRaises(InputError):
            ledger.record(case, validate_event("uncertain", "user_report", "Synthetic"), review_on="2025-10-01")
        attach(ledger, case, template("xfinity"))
        ledger.claim_attempt(case, "Synthetic uncertain attempt")
        with self.assertRaises(InputError):
            ledger.record(case, event, receipt_route_id="xfinity")
        self.cli("record", case, *self.data, "--event", "submitted", "--source", "user_report",
                 "--evidence", "Synthetic", "--observed-on", "2025-10-01", "--review-on", "2025-12-30")
        self.assertEqual(self.status()["review_on"], "2025-12-30")
        self.assertEqual(self.status()["window_days"], 60)

    def test_batch_first_save_then_reopen_and_hold_changed_excluded_sender(self):
        self.cli("setup", *self.data, "--address", HOUSEHOLD["address"], "--resident", HOUSEHOLD["residents"][0])
        ad = piece()
        (self.folder / "mail.json").write_text(json.dumps([ad]), encoding="utf-8")
        self.assertIn("created  Case 1", self.cli("review", *self.data, "--save"))
        self.assertIn("previously saved", self.cli("review", *self.data, "--save"))
        self.cli("correct", *self.data, answers=["1", "EXCLUDE"])
        changed = plan(HOUSEHOLD, [dict(ad, sender="Other Catalog")])
        brief = build_brief(changed, ledger_entries=[self.entry()])
        self.assertEqual(brief["junk_opt_outs"], [])
        self.assertIn("excluded", brief["awaiting_review"][0]["reason"])
