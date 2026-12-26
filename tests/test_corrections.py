"""Append-only ad corrections. All workspaces, pieces and attempts are fictional."""
import importlib.util
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

from mail_stop import lob
from mail_stop.audit import audit_recurrence, has_late_ledger_ad
from mail_stop.ledger import Ledger, validate_event
from mail_stop.policy import InputError, office_draft, plan, require_dispatch_evidence
from mail_stop.routes import attach, next_step
from mail_stop.workspace import handoff
from test_lob import ADDRESSES, CLOCK, FakeTransport
from test_policy import HOUSEHOLD, piece


TODAY = date(2026, 12, 10)


def batch(*items):
    return plan(HOUSEHOLD, list(items))


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("Network forbidden")))
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ledger"
        self.ledger = Ledger(self.directory)
        self.original = piece(id="original", received_on="2026-10-01")
        self.late = piece(id="late", received_on="2026-12-05")
        self.case, = self.ledger.add_plan(batch(self.original))

    def test_corrected_piece_is_never_counted_on_resume_or_stale_replay(self):
        receipt = validate_event("submitted", "user_report", "Synthetic receipt", "2026-10-01")
        self.ledger.record(self.case, receipt)
        self.ledger.add_plan(batch(self.late))
        self.ledger.add_plan(batch(dict(self.late, evidence="Second reading")))
        before = self.ledger.get(self.case)
        self.assertEqual(len(before["observations"]), 3)
        self.assertTrue(has_late_ledger_ad(before, TODAY))
        protected = batch(dict(self.late, kind="potentially_important"))
        self.assertEqual(self.ledger.conflicts(protected), [1])
        self.assertTrue(self.ledger.correct_observation(self.case, "late"))
        self.assertFalse(Ledger(self.directory).correct_observation(self.case, "late"))
        db = self.ledger.path
        snapshot = db.read_bytes()
        reopened = Ledger(self.directory, read_only=True)
        entry = reopened.get(self.case)
        self.assertEqual(entry["events"][:-1], before["events"])
        self.assertEqual(entry["events"][-1]["piece_id"], "late")
        self.assertEqual(entry["summary"], before["summary"])
        self.assertEqual(entry["observations"], before["observations"][:1])
        self.assertEqual(entry["excluded_observations"], before["observations"][1:])
        self.assertFalse(has_late_ledger_ad(entry, TODAY))
        self.assertEqual(next_step(entry, TODAY)["next"], "waiting")
        for staged in (None, batch(self.late), protected):
            report = audit_recurrence(reopened.list(), plan_value=staged, today=TODAY)
            case, = report["quiet_so_far"]
            self.assertEqual(case["later_observation_count"], 0)
            self.assertEqual(report["top_junk_senders"], [])
            self.assertIn("corrected", {r["reason"] for r in case["observations"]})
            view = handoff(self.directory, plan_value=staged, today=TODAY)
            self.assertEqual(view["cases"][0]["late_ads"], 0)
            self.assertEqual(view["external_actions"], 0)
        self.assertEqual(db.read_bytes(), snapshot)
        self.assertEqual(self.ledger.add_plan(protected), [])
        self.assertEqual(self.ledger.get(self.case), entry)

    def test_reserved_id_cannot_move_to_another_case_or_date(self):
        self.ledger.correct_observation(self.case, "original")
        for stale in (self.original, dict(self.original, sender="Other Example"),
                      dict(self.original, received_on="2026-12-04")):
            staged = batch(self.late, stale)
            self.assertEqual(self.ledger.conflicts(staged), [2])
            with self.assertRaises(InputError):
                self.ledger.add_plan(staged)
            row = staged["pieces"][1]
            with self.assertRaises(InputError):
                self.ledger.add(row["request"], [row["piece"]])
        self.assertEqual(len(self.ledger.list()), 1)
        self.assertEqual(self.ledger.get(self.case)["observations"], [])

    def test_draft_loses_eligibility_until_a_different_valid_piece_arrives(self):
        self.ledger.correct_observation(self.case, "original")
        entry = self.ledger.get(self.case)
        self.assertEqual(entry["summary"]["state"], "draft")
        self.assertEqual(next_step(entry, TODAY)["next"], "no_active_ads")
        with self.assertRaises(InputError):
            require_dispatch_evidence(entry, today=TODAY)
        with self.assertRaises(InputError):
            self.ledger.claim_attempt(self.case, "Stale preview")
        self.assertEqual(self.ledger.add_plan(batch(self.late)), [self.case])
        require_dispatch_evidence(self.ledger.get(self.case), today=TODAY)
        self.assertEqual(len(self.ledger.get(self.case)["events"]), 1)

    def test_relabeling_a_corrected_id_cannot_flag_another_sender_or_scope(self):
        self.ledger.add_plan(batch(self.late))
        self.ledger.correct_observation(self.case, "late")
        for name in ("Taylor Former", "Current Resident"):
            other = piece(sender="Other Example", recipient=name, id="other-" + name, received_on="2026-10-01")
            ident, = self.ledger.add_plan(batch(other))
            self.ledger.record(ident, validate_event("submitted", "user_report", "Synthetic receipt", "2026-10-01"))
            stale = batch(dict(self.late, sender=other["sender"], recipient=name))
            report = audit_recurrence(self.ledger.list(), today=TODAY, plan_value=stale)
            self.assertEqual(report["repeat_offenders"], [])
            self.assertEqual(report["top_junk_senders"], [])
            self.assertEqual(report["top_former_resident_senders"], [])
            self.assertEqual(self.ledger.conflicts(stale), [1])
            self.assertTrue(self.ledger.correct_observation(ident, other["id"]))

    def test_fresh_late_ad_after_correction_counts_once(self):
        self.ledger.record(self.case, validate_event("submitted", "user_report", "Receipt", "2026-10-01"))
        self.ledger.add_plan(batch(self.late))
        self.ledger.correct_observation(self.case, "late")
        new = dict(self.late, id="second-piece")
        self.ledger.add_plan(batch(new))
        report = audit_recurrence(self.ledger.list(), today=TODAY, plan_value=batch(self.late, new))
        case, = report["repeat_offenders"]
        self.assertEqual([row["piece_id"] for row in case["observations"] if row["late"]], ["second-piece"])
        self.assertEqual(report["top_junk_senders"], [{"sender": self.late["sender"], "count": 1}])

    def test_uncertainty_and_closure_survive_correction(self):
        self.ledger.claim_attempt(self.case, "Uncertain attempt")
        self.ledger.correct_observation(self.case, "original")
        self.assertEqual(next_step(self.ledger.get(self.case), TODAY)["next"], "reconcile")
        self.ledger.add_plan(batch(self.late))
        with self.assertRaises(InputError):
            self.ledger.claim_attempt(self.case, "Must not retry")
        self.ledger.record(self.case, validate_event("submitted", "provider_message", "Located receipt"))
        self.ledger.record(self.case, validate_event("closed", "user_report", "Finished"))
        self.ledger.correct_observation(self.case, "late")
        self.assertEqual(next_step(self.ledger.get(self.case), TODAY)["next"], "closed")
        with self.assertRaises(InputError):
            self.ledger.claim_attempt(self.case, "Must not reopen")

    def test_only_explicit_correction_of_a_saved_ad_is_allowed(self):
        with self.assertRaises(InputError):
            self.ledger.record(self.case, {"kind": "observation_corrected", "source": "user_report",
                                           "piece_id": "original", "evidence": "Generic event"})
        with self.assertRaises(InputError):
            Ledger(self.directory, read_only=True).correct_observation(self.case, "original")
        request, observations = office_draft(batch(piece(id="former", recipient="Taylor Former")),
                                             ["former"], "Fictional Office")
        office = self.ledger.add(request, observations)
        for case, ident in (("missing", "original"), (self.case, "unknown"), (office, "former"), (self.case, "")):
            with self.assertRaises(InputError):
                self.ledger.correct_observation(case, ident)
        self.assertEqual(self.ledger.get(self.case)["events"], [])
        self.assertEqual(self.ledger.get(office)["observations"], observations)

    def test_concurrent_correction_is_idempotent(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.ledger.correct_observation(self.case, "original"), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.ledger.get(self.case)["events"]), 1)

    @unittest.skipUnless(importlib.util.find_spec("reportlab"), "Optional PDF tests require .[lob]")
    def test_correction_between_preview_and_claim_blocks_even_test_dispatch(self):
        route = {"sender_exact": self.original["sender"], "provider_scope": "Fictional postal advertising",
                 "purpose": "promotional_postal_mail", "channel": "postal",
                 "destination": "99 Example Postal Way Exampletown FL 00000",
                 "source_url": "https://example.invalid/postal", "checked_on": CLOCK.date().isoformat(),
                 "verification": "verified", "scope_confirmed": True, "authority_confirmed": True,
                 "eligibility": "Fictional occupant", "required_steps": ["Review fictional label."],
                 "steps_confirmed": True, "confirmation_required": False, "requires_physical_enclosure": False}
        attach(self.ledger, self.case, route, CLOCK.date())
        job = lob.prepare(self.ledger, self.case, ADDRESSES, clock=CLOCK)
        lob.approve(self.ledger, job["id"], job["digest"], reviewed=True, clock=CLOCK)
        transport = FakeTransport()

        def correct_before_claim(*args):
            self.ledger.correct_observation(self.case, "original")
            return "test_FICTIONAL"

        with patch.object(lob, "read_key", side_effect=correct_before_claim), self.assertRaises(InputError):
            lob.send(self.ledger, job["id"], None, transport=transport, clock=CLOCK)
        self.assertEqual(transport.calls, [])
        self.assertEqual(lob.status(self.ledger, job["id"])["state"], "approved")
        with patch.object(lob, "read_key", side_effect=AssertionError("No key access")), self.assertRaises(InputError):
            lob.send(self.ledger, job["id"], None, transport=transport, clock=CLOCK)
