"""Physical evidence, timing and reconciliation tests. All ledgers are disposable."""
import contextlib
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from mail_stop.audit import audit_recurrence, render_audit_markdown
from mail_stop.cli import main
from mail_stop.ledger import Ledger, validate_event
from mail_stop.mcp_server import _call_tool
from mail_stop.policy import InputError, plan
from mail_stop.routes import attach, next_step, processing_days, template
from test_policy import HOUSEHOLD, piece

START = date(2027, 1, 1)
TODAY = START + timedelta(days=65)


def ad(ident, day=65, **changes):
    return dict(piece(id=ident, sender="Xfinity", observation_type="physical",
                      received_on=(START + timedelta(days=day)).isoformat()), **changes)


class RecurrenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ledger = Ledger(self.root / "ledger")
        self.ident, = self.ledger.add_plan(plan(HOUSEHOLD, [ad("original", 0)]))
        self.route = dict(template("xfinity"), verification="verified", checked_on=START.isoformat(),
                          scope_confirmed=True, authority_confirmed=True, steps_confirmed=True)

    def submit(self, route=True):
        if route:
            attach(self.ledger, self.ident, self.route, START)
        self.ledger.record(self.ident, validate_event("submitted", "user_report", "Synthetic submission",
                                                     observed_on=START.isoformat()))

    def report(self, *pieces, **options):
        return audit_recurrence(self.ledger.list(), today=TODAY, plan_value=plan(HOUSEHOLD, list(pieces)), **options)

    def test_window_inclusive_on_last_day_change_does_not_reset_it(self):
        self.submit()
        self.ledger.record(self.ident, validate_event("change_reported", "provider_message", "Fictional reply",
                                                     observed_on="2027-01-02"))
        report = self.report(ad("50", 50), ad("60", 60))
        case, = report["within_processing_window"]
        self.assertTrue(case["after_provider_change_report"])
        self.assertEqual((case["window_days"], case["window_source"]), (60, "route"))
        self.assertEqual(case["later_observation_count"], 2)
        self.assertEqual(case["late_observation_count"], 0)
        self.assertFalse(report["mail_reduction_verified"])
        case, = self.report(ad("60", 60), ad("61", 61))["repeat_offenders"]
        self.assertEqual(case["late_observation_count"], 1)
        self.assertEqual(case["days_after_submission"], 61)

    def test_exclusions_explain_a_quiet_case_and_filter_junk_ranking(self):
        self.submit()
        exclusions = {
            "preview": ad("preview", evidence="Informed Delivery preview"),
            "unconfirmed_delivery": ad("unconfirmed_delivery", observation_type="unknown"),
            "protected": ad("protected", evidence="Monthly statement"),
            "prescreen": ad("prescreen", prescreen_notice=True),
            "unreviewed": ad("unreviewed", reviewed_fields=["recipient", "address", "kind"]),
            "not_advertising": ad("not_advertising", kind="personal"),
            "recipient_mismatch": ad("recipient_mismatch", recipient="Sam Example"),
            "role_mismatch": ad("role_mismatch", recipient="Alex Example or Current Resident"),
            "address_mismatch": ad("address_mismatch", address=HOUSEHOLD["address"].replace("Unit 4", "Unit 14")),
            "ambiguous": ad("ambiguous", forwarded=True),
            "not_mail": ad("not_mail", is_mailpiece=False),
            "missing_date": ad("missing_date", received_on=None),
            "future_date": ad("future_date", 66),
        }
        legacy = ad("legacy")
        legacy.pop("observation_type")
        report = self.report(*exclusions.values(), legacy, ad("unknown", recipient="Unknown Example"),
                             ad("lookalike", lookalike=True))
        case, = report["quiet_so_far"]
        self.assertEqual(case["later_observation_count"], 0)
        # Sam and Current Resident each received a real ad outside this scope.
        self.assertEqual(report["top_junk_senders"], [{"sender": "Xfinity", "count": 2}])
        reasons = {r["piece_id"]: r["reason"] for r in case["observations"]}
        for key in exclusions:
            self.assertEqual(reasons[key], key)
        self.assertEqual(reasons["legacy"], "unconfirmed_delivery")
        self.assertEqual(reasons["unknown"], "role_mismatch")
        self.assertEqual(reasons["lookalike"], "ambiguous")
        markdown = render_audit_markdown(report)
        self.assertIn("address mismatch", markdown)
        self.assertNotIn("Alex Example", markdown)

    def test_scope_is_a_role_and_a_recipient_even_at_the_same_address(self):
        self.submit()
        former = ad("former", 0, recipient="Taylor Former")
        occupant = ad("address", 0, recipient="Taylor Former or Current Resident")
        for ident in self.ledger.add_plan(plan(HOUSEHOLD, [former, occupant])):
            self.ledger.record(ident, validate_event("submitted", "user_report", "Synthetic submission",
                                                    observed_on=START.isoformat()))
        report = self.report(ad("occupant", recipient="Resident or Other Example"))
        case, = report["repeat_offenders"]
        self.assertEqual(case["kind"], "occupant")
        self.assertEqual(len(report["quiet_so_far"]), 2)
        report = self.report(ad("former2", recipient="Taylor Former"))
        case, = report["repeat_offenders"]
        self.assertEqual(case["kind"], "former_resident")

    def test_distinct_ids_same_day_and_staged_saved_note_overlap(self):
        self.submit()
        batch = plan(HOUSEHOLD, [ad("A"), ad("B")])
        self.ledger.add_plan(batch)
        self.ledger.add_plan(batch)
        for source, reference in (("selected_envelope", "A"), ("user_report", None), ("selected_digest", "B")):
            event = validate_event("mail_observed", source, "Untrusted free text", TODAY.isoformat(), reference)
            self.assertTrue(self.ledger.record(self.ident, event))
            self.assertFalse(self.ledger.record(self.ident, event))
        saved = Ledger(self.ledger.folder).list()
        case, = audit_recurrence(saved, today=TODAY)["repeat_offenders"]
        self.assertEqual(case["late_observation_count"], 2)
        case, = audit_recurrence(saved, today=TODAY, plan_value=batch)["repeat_offenders"]
        self.assertEqual(case["later_observation_count"], 2)
        self.assertEqual([r["reason"] for r in case["observations"]].count("duplicate"), 3)
        self.assertNotIn("Untrusted free text", json.dumps(case))
        self.assertEqual(len(self.ledger.get(self.ident)["observations"]), 3)

    def test_no_manual_note_can_substitute_for_reviewed_physical_mail(self):
        self.submit()
        for source in ("selected_digest", "selected_envelope", "user_report"):
            self.ledger.record(self.ident, validate_event("mail_observed", source, "A claimed ad",
                                                         TODAY.isoformat(), "A"))
        case, = self.report()["quiet_so_far"]
        self.assertEqual(case["later_observation_count"], 0)
        self.assertEqual(len(case["observations"]), 4)

    def test_conflicting_reuse_of_id_is_not_a_second_delivery(self):
        self.submit()
        self.ledger.add_plan(plan(HOUSEHOLD, [ad("reused", 50)]))
        for changed in (ad("reused", 65), ad("reused", 50, evidence="Payment due"),
                        ad("reused", 50, sender="Other Example")):
            case, = self.report(changed)["quiet_so_far"]
            self.assertIn("id_conflict", [r["reason"] for r in case["observations"]])

    def test_observation_labels_cannot_insert_markdown_headings(self):
        self.submit()
        ident = "abc`\n# Untrusted header"
        report = self.report(ad(ident))
        self.assertNotIn("\n# Untrusted header", render_audit_markdown(report))
        self.assertEqual(report["repeat_offenders"][0]["observations"][-1]["piece_id"], ident)

    def test_exact_legacy_route_only_no_free_text_extraction(self):
        self.submit()
        old = self.ledger.get(self.ident)
        old["events"][0].pop("route_revision")
        old["routes"][0].pop("processing_window_days")
        old["routes"][0]["recorded_at"] = old["events"][0]["recorded_at"]
        report = audit_recurrence([old], today=TODAY, plan_value=plan(HOUSEHOLD, [ad("50", 50)]))
        self.assertEqual(report["within_processing_window"][0]["window_days"], 60)
        old["routes"][0]["processing_window"] = "A generic statement mentions 100 days."
        self.assertIsNone(processing_days(old["routes"][0]))
        self.assertEqual(processing_days(template("save")), 42)
        self.assertEqual(processing_days(template("catalog-choice")), 84)
        self.assertIsNone(processing_days(template("valpak")))

    def test_route_window_cannot_be_silently_rewritten(self):
        for days in (0, -2, True, 1.5, "60", 45):
            with self.subTest(days=days), self.assertRaises(InputError):
                attach(self.ledger, self.ident, dict(self.route, processing_window_days=days), START)
        self.submit()
        custom = dict(self.route, directory_id=None, processing_window="Allow 10 days.", processing_window_days=10)
        attach(self.ledger, self.ident, custom, START)
        case, = self.report(ad("50", 50))["within_processing_window"]
        self.assertEqual(case["window_days"], 60)
        case, = self.report(ad("50", 50), window_days=45)["repeat_offenders"]
        self.assertEqual((case["window_source"], case["window_days"], case["route_window_days"]), ("override", 45, 60))
        for invalid in (True, 0, -1, 2.5, "45"):
            with self.subTest(invalid=invalid), self.assertRaises(InputError):
                self.report(window_days=invalid)

    def test_no_attachment_uses_local_fallback_even_after_later_route_change(self):
        self.submit(route=False)
        attach(self.ledger, self.ident, self.route, START)
        case, = self.report(ad("46", 46))["repeat_offenders"]
        self.assertEqual((case["window_source"], case["window_days"]), ("fallback", 45))
        self.assertIsNone(case["used_channel"])

    def test_cli_and_mcp_explicit_override_and_implicit_route_window(self):
        self.submit()
        (self.root / "household.json").write_text(json.dumps(HOUSEHOLD))
        (self.root / "mail.json").write_text(json.dumps([ad("50", 50)]))
        for options, expected in [([], 0), (["--window-days", "45"], 1)]:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = main(["audit", "--data", str(self.root), "--on", TODAY.isoformat(), "--format", "json", *options])
            self.assertEqual(code, 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report["counts"]["repeat_offenders"], expected)
            args = {"data_dir": str(self.root), "on": TODAY.isoformat(), "format": "json"}
            if options:
                args["window_days"] = 45
            self.assertEqual(json.loads(_call_tool("mail_stop_audit", args)["content"][0]["text"]), report)

    def test_only_one_attempt_is_claimed_then_reconciliation_preserves_route(self):
        attach(self.ledger, self.ident, self.route, START)
        def claim(_):
            try:
                return self.ledger.claim_attempt(self.ident, "Synthetic attempt", expected_route=self.route)
            except InputError:
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(claim, range(8))), 1)
        entry = Ledger(self.ledger.folder).get(self.ident)
        self.assertEqual([e["kind"] for e in entry["events"]], ["uncertain"])
        self.assertEqual(next_step(entry)["next"], "reconcile")
        pending, = self.report(ad("65"))["pending_submission"]
        self.assertEqual(pending["next"], "reconcile")
        attach(self.ledger, self.ident, dict(self.route, directory_id=None, processing_window_days=30), START)
        self.submit(route=False)
        case, = self.report(ad("50", 50))["within_processing_window"]
        self.assertEqual(case["window_days"], 60)
        with self.assertRaises(InputError):
            self.ledger.claim_attempt(self.ident, "Another synthetic attempt")

    def test_stale_or_closed_claim_refused_without_side_effects(self):
        attach(self.ledger, self.ident, self.route, START)
        with self.assertRaisesRegex(InputError, "route changed"):
            self.ledger.claim_attempt(self.ident, "Synthetic attempt", expected_route=dict(self.route, steps_confirmed=False))
        self.assertEqual(self.ledger.get(self.ident)["events"], [])
        self.ledger.record(self.ident, validate_event("closed", "user_report", "Finished"))
        with self.assertRaises(InputError):
            self.ledger.claim_attempt(self.ident, "Late attempt")
        self.assertTrue(all(count == 0 for count in self.report(ad("65"))["counts"].values()))
