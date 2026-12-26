"""A human's erroneous 'ad' label must not leak into drafts or recurrence."""
from datetime import date
import unittest

from mail_stop.audit import audit_recurrence, has_late_ledger_ad
from mail_stop.policy import InputError, plan, require_dispatch_evidence
from test_policy import HOUSEHOLD, piece, row


MISSES = (
    "New debit card enclosed", "Notice of overdue payment", "Medical results",
    "Important tax information enclosed", "Notice of disconnection",
)
VARIANTS = (
    "Replacement ATM card", "Your new credit card is inside", "Card enclosed",
    "Payment is over-due", "Balance overdue", "Missed payment", "Payment is due",
    "Your lab results", "Laboratory report", "Results of your medical exam", "Medical information",
    "Important tax-related info", "TAX INFORMATION", "Tax statement", "Form W2",
    "Disconnect notice", "Service will be disconnected", "Final shut-off warning",
    "Notice of service suspension", "Shutoff of utilities", "Service will be suspended",
    "Service interruption notice",
)
TODAY = date(2026, 12, 5)


def submission(*later):
    first = row(piece(id="original", sender="Example Bank", received_on="2026-10-01"))
    return {
        "request": first["request"], "observations": [first["piece"], *later],
        "events": [{"kind": "submitted", "observed_on": "2026-10-01"}],
        "summary": {"state": "submission_recorded"}, "routes": [],
    }


class SensitiveNotices(unittest.TestCase):
    def test_wrong_labels_never_draft_for_any_role(self):
        for cue in MISSES + VARIANTS:
            for name, route in (("Alex Example", "review"), ("Current Resident", "review"),
                                ("Taylor Former", "return_unopened")):
                with self.subTest(cue=cue, name=name):
                    result = row(piece(recipient=name, evidence=cue))
                    self.assertTrue(result["decision"]["protected"])
                    self.assertEqual(result["decision"]["route"], route)
                    self.assertIsNone(result["request"])

    def test_staged_and_previously_saved_ads_are_rechecked(self):
        for cue in MISSES + VARIANTS:
            with self.subTest(cue=cue):
                batch = plan(HOUSEHOLD, [piece(id="later", sender="Example Bank",
                                              received_on="2026-12-05", evidence=cue)])
                later = batch["pieces"][0]["piece"]
                for entry, staged in ((submission(), batch), (submission(later), None)):
                    report = audit_recurrence([entry], plan_value=staged, today=TODAY, window_days=60)
                    case, = report["quiet_so_far"]
                    self.assertEqual(case["observations"][-1]["reason"], "protected")
                    self.assertEqual(case["later_observation_count"], 0)
                    self.assertFalse(report["top_junk_senders"])
                    self.assertFalse(has_late_ledger_ad(entry, TODAY))
                with self.assertRaises(InputError):
                    require_dispatch_evidence(dict(submission(), observations=[later]), today=TODAY)

    def test_sender_cues_and_genuine_ads(self):
        self.assertTrue(row(piece(sender="Example Medical Results"))["decision"]["protected"])
        for cue in ("Winter catalog sale", "Greeting card sale", "Tax season discounts", "Credit card offer"):
            with self.subTest(cue=cue):
                batch = plan(HOUSEHOLD, [piece(id="ad", sender="Example Bank",
                                              received_on="2026-12-05", evidence=cue)])
                report = audit_recurrence([submission()], plan_value=batch, today=TODAY, window_days=60)
                self.assertEqual(report["repeat_offenders"][0]["late_observation_count"], 1)

    def test_different_or_missing_unit_requires_printed_label_check(self):
        for replacement in ("Unit 14", ""):
            address = HOUSEHOLD["address"].replace("Unit 4", replacement)
            result = row(piece(address=address, recipient="Taylor Former"))
            self.assertIsNone(result["request"])
            self.assertEqual(result["decision"]["route"], "review")
            self.assertIsNone(result["decision"]["return_note"])
            reason = result["decision"]["reason"]
            self.assertIn("transcription", reason)
            self.assertIn("If the piece", reason)
            self.assertIn("carrier unopened and unmarked", reason)
