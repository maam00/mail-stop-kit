"""Regression cases for synthetic US envelopes. Run with unittest discovery."""
import json
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from mail_stop.audit import audit_recurrence
from mail_stop.policy import InputError, office_draft, plan


FIXTURES = json.loads((Path(__file__).parent / "fixtures/mail_scenarios.json").read_text())
HOME = FIXTURES["household"]
DEFAULT = FIXTURES["default_piece"]
OFFICE = "99 Example Postal Way, Exampletown FL 00000"

# An earlier advertising request covered Alex only. These six independently
# labeled examples should prompt review if seen in isolation 65 days later.
LATE_FOR_ALEX = {
    "catalog-cover", "folded-case", "endorsed-ad", "magazine-promotion",
    "verified-address-alias", "ad-with-qr",
}
ORIGINAL = plan(HOME, [dict(DEFAULT, id="original", received_on="2026-12-31")])["pieces"][0]
SUBMISSION = {
    "request": ORIGINAL["request"],
    "observations": [ORIGINAL["piece"]],
    "events": [{"kind": "submitted", "source": "user_report", "recorded_at": "2027-01-01T12:00:00Z"}],
    "summary": {"state": "submission_recorded"},
    "routes": [],
}


class EnvelopeScenarios(unittest.TestCase):
    """Each case must pass every check, including the negative controls."""

    def check_envelope(self, case):
        piece = dict(DEFAULT, id=case["id"], **case["mail"])
        batch = plan(HOME, [piece])
        row, = batch["pieces"]
        decision = row["decision"]
        self.assertEqual(decision["recipient_role"], case["role"])
        self.assertEqual(decision["route"], case["route"])
        self.assertIs(decision["protected"], case["protected"])

        request = row["request"]
        if case["route"].startswith("draft_"):
            self.assertEqual(request["kind"], case["route"].removeprefix("draft_"))
            self.assertIsNone(request["destination"])
            self.assertEqual(request["id"], plan(HOME, [piece])["pieces"][0]["request"]["id"])
            self.assertNotIn("example.invalid", json.dumps(request))
            self.assertNotIn("QR", request["body"])
            if request["kind"] == "occupant":
                self.assertEqual(request["recipient"], "Current Resident")
                for name in HOME["residents"] + HOME["former_residents"]:
                    self.assertNotIn(name, request["body"])
            if request["kind"] == "former_resident":
                self.assertIn("not on that person's behalf", request["body"])
        else:
            self.assertIsNone(request)

        office_eligible = case["route"] in {"return_unopened", "draft_former_resident"}
        self.assertEqual(bool(decision["return_note"]), office_eligible)
        if office_eligible:
            note, observations = office_draft(batch, [piece["id"]], OFFICE)
            self.assertEqual(note["recipient"], "Taylor Former")
            self.assertEqual(observations, [row["piece"]])
        else:
            with self.assertRaises(InputError):
                office_draft(batch, [piece["id"]], OFFICE)

        audit = audit_recurrence([SUBMISSION], plan_value=batch, today=date(2027, 3, 7), window_days=60)
        self.assertFalse(audit["mail_reduction_verified"])
        late = case["id"] in LATE_FOR_ALEX
        self.assertEqual(audit["counts"]["repeat_offenders"], int(late))
        result, = audit["repeat_offenders" if late else "quiet_so_far"]
        self.assertEqual(result["later_observation_count"], int(late))
        self.assertEqual(result["late_observation_count"], int(late))


def scenario_test(case):
    # A named unittest per fixture gives a stable failure ID and individual reruns.
    def test(self):
        with patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            self.check_envelope(case)
    return test


def register_scenarios():
    cases = [case for group in FIXTURES["groups"].values() for case in group]
    ids = {case["id"] for case in cases}
    if len(cases) != 100 or len(ids) != 100 or not LATE_FOR_ALEX <= ids:
        raise ValueError("Expected 100 distinct named envelopes including all late controls.")
    for case in cases:
        setattr(EnvelopeScenarios, "test_" + case["id"].replace("-", "_"), scenario_test(case))


register_scenarios()
