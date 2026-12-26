"""One-piece answers and optional local tracking, with fictional mail only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_stop import guided, policy
from mail_stop.ingest import init_workspace
from mail_stop.ledger import Ledger, validate_event
from mail_stop.workspace import handoff


AD = ["y", "m", "o", "a", "Winter coupon sale", "y"]
TRACK = ["y", "y", "2025-01-02"]


class GuidedTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("Offline only")))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "private folder"
        init_workspace(self.folder, address="100 Example Lane Unit 4\nExampletown FL 00000",
                       residents=["Alex Example"], former_residents=["Taylor Former"])
        self.ledger = Ledger(self.folder / "ledger", read_only=True)
        self.mail = self.folder / "mail.json"

    def answer(self, *answers, sender="Valpak", anonymous=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("builtins.input", side_effect=answers):
            guided.check(None if anonymous else self.folder, sender)
        return out.getvalue()

    def test_no_setup_or_personal_fields_for_anonymous_ad(self):
        with patch.object(guided, "Ledger", side_effect=AssertionError("No ledger")):
            result = self.answer(*AD[:4], "Valpak", *AD[4:], sender=None, anonymous=True)
        self.assertIn("valpak.com", result)
        self.assertIn("[your full mailing address", result)
        self.assertIn("Nothing saved. Nothing sent.", result)
        self.assertNotIn("Example", result)

    def test_invalid_choice_reprompts_without_assuming_a_match(self):
        result = self.answer("y", "y", "m", "x", "o", "y", "a", "Holiday sale", "y", anonymous=True)
        self.assertEqual(result.count("Choose a listed letter"), 3)
        self.assertIn("Holiday sale", result)
        self.assertIn("Draft only", result)
        self.assertIn("unmarked", self.answer("y", "y", "d", anonymous=True))
        self.assertEqual(self.ledger.list(), [])

    def test_non_ads_and_ambiguous_labels_stop_before_tracking(self):
        self.enterContext(patch.object(guided, "render_lookup", side_effect=AssertionError("No route lookup")))
        for answers, note in [
            ([""], "preview"), (["y", "d"], "unmarked"), (["y", "?"], "carrier"),
            (["y", "m", "f"], "Not at this address"), (["y", "m", "?"], "unfamiliar"),
            (["y", "m", "m", "?"], "out of ad removals"),
            (AD[:4] + [""], "words you can see"),
            (AD[:4] + ["Service bill", "y"], "out of advertising"),
            (AD[:4] + ["Notice of disconnection", "y"], "out of advertising"),
            (AD[:4] + ["Pre-screened offer", "y"], "named consumer"),
            (AD[:4] + ["Informed Delivery preview", "y"], "preview"),
        ]:
            with self.subTest(answers=answers):
                output = self.answer(*answers)
                self.assertIn(note, output)
                for forbidden in ("valpak.com", "Draft only", "Example", "Saved locally"):
                    self.assertNotIn(forbidden, output)
        self.assertEqual([], self.ledger.list())

    def test_bad_inputs_and_demo_do_not_touch_household_files(self):
        with self.assertRaises(policy.InputError):
            self.answer(*AD[:4], sender="Fake\x1b[2J")
        (self.folder / ".mail-stop-demo-v1").touch()
        self.assertIn("Nothing saved", self.answer(*AD, "n"))
        with self.assertRaises(policy.InputError):
            self.answer(*AD, "y")
        self.assertEqual([], self.ledger.list())

    def test_no_write_without_explicit_checks_including_final_confirmation(self):
        before = self.ledger.path.read_bytes()
        for answers in [AD[:-1] + ["n"], AD + [""], AD + ["y", "n"], AD + ["y", "y", ""],
                        AD + TRACK + ["y"], AD + TRACK + [EOFError]]:
            self.answer(*answers)
        for bad_day in ("next Monday", "2025-02-31", "9999-01-01"):
            with self.assertRaises(policy.InputError):
                self.answer(*AD, "y", "y", bad_day)
        self.assertEqual(before, self.ledger.path.read_bytes())

    def test_named_label_requires_own_current_roster_match(self):
        named = [*AD[:2], "m", *AD[3:], "y", "y"]
        for name in ("", "Another Example", "Taylor Former"):
            self.assertIn("No exact match", self.answer(*named, name))
        self.assertEqual([], self.ledger.list())
        self.answer(*named, "Alex Example", TRACK[2], "SAVE")
        entry, = self.ledger.list()
        self.assertEqual("household", entry["request"]["kind"])
        self.assertEqual("Alex Example", entry["request"]["recipient"])

    def test_new_and_later_ads_preserve_original_case_and_uncertain_attempt(self):
        first = self.answer(*AD, *TRACK, "SAVE")
        self.assertIn("New case", first)
        self.assertIn("python3 -m mail_stop track --data", first)
        self.assertNotIn("Taylor Former", first)
        entry, = self.ledger.list()
        observation, = entry["observations"]
        self.assertEqual("occupant", entry["request"]["kind"])
        self.assertEqual("", observation["recipient"])
        self.assertEqual("physical", observation["observation_type"])
        self.assertEqual(TRACK[2], observation["received_on"])
        self.assertEqual(AD[4], observation["evidence"])
        self.assertEqual({"kind", "sender", "address", "recipient", "evidence"}, set(observation["reviewed_fields"]))
        self.assertNotIn("[your", json.dumps(entry))
        Ledger(self.folder / "ledger").record(entry["request"]["id"], validate_event("uncertain", "user_report", "Test"))
        self.assertIn("Possible duplicate", self.answer(*AD, *TRACK, "n"))
        self.assertEqual([observation], self.ledger.list()[0]["observations"])
        later = self.answer(*AD, "y", "y", "2025-01-20", "SAVE", sender="VALPAK")
        self.assertIn("Existing case", later)
        same, = self.ledger.list()
        self.assertEqual(entry["request"], same["request"])
        self.assertEqual("submission_uncertain", same["summary"]["state"])
        self.assertEqual(2, len({p["id"] for p in same["observations"]}))

    def test_staged_and_corrected_same_day_pieces_trigger_duplicate_check(self):
        staged = json.dumps([{"id": "piece-a", "sender": "VALPAK", "received_on": TRACK[2]}])
        self.mail.write_text(staged, encoding="utf-8")
        self.assertIn("Possible duplicate", self.answer(*AD, *TRACK, "n"))
        self.assertEqual([], self.ledger.list())
        self.answer(*AD, *TRACK, "y", "SAVE")
        self.assertEqual(staged, self.mail.read_text(encoding="utf-8"))
        self.mail.write_text("[]", encoding="utf-8")
        entry, = self.ledger.list()
        Ledger(self.folder / "ledger").correct_observation(entry["request"]["id"], entry["observations"][0]["id"])
        self.assertIn("Possible duplicate", self.answer(*AD, *TRACK, "n"))
        self.assertEqual([], self.ledger.list()[0]["observations"])

    def test_later_physical_piece_counts_and_correction_survives_resume(self):
        self.answer(*AD, *TRACK, "SAVE")
        case = self.ledger.list()[0]["request"]["id"]
        writer = Ledger(self.folder / "ledger")
        writer.record(case, validate_event("submitted", "user_report", "Synthetic receipt", "2025-01-03"))
        self.answer(*AD, "y", "y", "2025-05-01", "SAVE")
        self.assertEqual(1, handoff(self.folder)["cases"][0]["late_ads"])
        later, = [p for p in self.ledger.get(case)["observations"] if p["received_on"] == "2025-05-01"]
        writer.correct_observation(case, later["id"])
        self.assertEqual(0, handoff(self.folder)["cases"][0]["late_ads"])
