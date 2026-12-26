import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mail_stop.cli import main
from mail_stop.demo import render_demo, run_demo
from mail_stop.ledger import Ledger
from mail_stop.policy import InputError


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.root / "handoff"
        for target in ("socket.socket", "socket.create_connection", "subprocess.Popen", "webbrowser.open"):
            self.enterContext(patch(target, side_effect=AssertionError(f"Forbidden in offline demo: {target}")))

    def cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(["demo", *args]), status, err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        return out.getvalue() if status == 0 else err.getvalue()

    def test_demo_no_setup_no_network_no_cwd_state(self):
        with contextlib.chdir(self.root), patch.object(tempfile, "tempdir", str(self.root)):
            result = json.loads(self.cli("--json"))
            text = self.cli()
            self.assertEqual(result, run_demo())
            self.assertEqual(text.strip(), render_demo(result).strip())
            self.assertEqual([], list(self.root.iterdir()))
        self.assertTrue(result["synthetic"])
        self.assertEqual(0, result["external_actions"])
        self.assertFalse(result["audit"]["mail_reduction_verified"])
        self.assertIn("Nothing sent", text)
        self.assertIn("Mail reduction remains unverified", text)
        self.assertLessEqual(max(map(len, text.splitlines())), 85)
        decisions = {item["id"]: item for item in result["day_zero"]}
        self.assertEqual("return_unopened", decisions["letter"]["route"])
        self.assertEqual("draft_occupant", decisions["X0"]["route"])
        self.assertTrue(decisions["benefits"]["protected"])
        self.assertEqual("unknown", decisions["unknown"]["recipient_role"])
        self.assertEqual("review", decisions["unknown"]["route"])

    def test_explains_every_record_and_only_flags_the_late_ad(self):
        result = run_demo()
        by_sender = {case["sender"]: case for case in result["cases"]}
        self.assertEqual({"Valpak", "Xfinity"}, set(by_sender))
        self.assertEqual(["uncertain"], by_sender["Valpak"]["events"])
        self.assertEqual("reconcile", by_sender["Valpak"]["next"])
        self.assertEqual(["submitted", "acknowledged"], by_sender["Xfinity"]["events"])
        self.assertEqual("provider_acknowledged", by_sender["Xfinity"]["state"])
        self.assertEqual("review_new_observation", by_sender["Xfinity"]["next"])
        report, = result["audit"]["repeat_offenders"]
        self.assertEqual(60, report["window_days"])
        self.assertEqual(2, report["later_observation_count"])
        self.assertEqual(1, report["late_observation_count"])
        observations = report["observations"]
        self.assertEqual(["X5"], [row["piece_id"] for row in observations if row["late"]])
        self.assertCountEqual(
            [("X1", "within_window"), ("X1", "duplicate"), ("X2", "protected"),
             ("X3", "address_mismatch"), ("X4", "preview"), ("X5", "past_window")],
            [(row["piece_id"], row["reason"]) for row in observations if row["piece_id"] != "X0"],
        )
        self.assertIn("2 matching ads  /  1 late  /  1 follow-up", render_demo(result))

    def test_replay_actual_handoff_and_remove_one_ad_without_changing_history(self):
        args = ["--data", str(self.data), "--json", "--stage"]
        start = json.loads(self.cli(*args, "start"))
        self.assertEqual("saved", start["handoff"])
        self.assertEqual([], start["audit"]["repeat_offenders"])
        early, = start["audit"]["within_processing_window"]
        self.assertEqual(1, early["later_observation_count"])
        snapshot = {path: path.read_bytes() for path in self.data.iterdir()}
        with patch("mail_stop.demo._seed", side_effect=AssertionError("Rebuilt instead of reopened")):
            self.assertEqual(dict(start, handoff="reopened"), run_demo(self.data, stage="start"))
            self.assertIn("Original handoff unchanged", self.cli("--data", str(self.data)))
            resumed = json.loads(self.cli(*args, "resume"))
            control = json.loads(self.cli(*args, "resume", "--without-late"))
            self.assertEqual(resumed, run_demo(self.data, stage="resume"))
        self.assertEqual(snapshot, {path: path.read_bytes() for path in self.data.iterdir()})
        self.assertEqual(run_demo()["audit"], resumed["audit"])
        self.assertEqual(run_demo(without_late=True)["audit"], control["audit"])
        self.assertEqual([], control["audit"]["repeat_offenders"])
        self.assertEqual("waiting", next(case["next"] for case in control["cases"] if case["sender"] == "Xfinity"))
        self.assertIn("1 matching ad  /  0 late  /  0 follow-ups", render_demo(control))
        self.assertNotIn("X5", render_demo(control))
        self.assertEqual([case["id"] for case in start["cases"]], [case["id"] for case in resumed["cases"]])
        with self.assertRaises(InputError):
            Ledger(self.data)  # No real commands can use the handoff as an ordinary ledger.

    def test_rejects_unrelated_or_mixed_workspaces(self):
        folder = Ledger(self.data).folder
        before = {path: path.read_bytes() for path in folder.iterdir()}
        for stage in ("all", "start", "resume"):
            self.cli("--stage", stage, "--data", str(folder), status=2)
        self.assertEqual(before, {path: path.read_bytes() for path in folder.iterdir()})
        empty = self.root / "empty"
        empty.mkdir()
        run_demo(empty, "start")
        (empty / "household.json").write_text("never-echo-this")
        error = self.cli("--stage", "resume", "--data", str(empty), status=2)
        self.assertNotIn("never-echo-this", error)

    def test_full_run_can_also_freeze_a_private_day_fifty_handoff(self):
        full = run_demo(self.data)
        self.assertEqual("saved", full["handoff"])
        if os.name == "posix":
            self.assertEqual(0, self.data.stat().st_mode & 0o077)
            for path in self.data.iterdir():
                self.assertEqual(0, path.stat().st_mode & 0o077)
        self.assertEqual(full["audit"], run_demo(self.data, "resume")["audit"])
        self.assertEqual([], run_demo(self.data, "resume", without_late=True)["audit"]["repeat_offenders"])
        marker = self.data / ".mail-stop-demo-v1"
        marker.write_bytes(b"unrelated")
        with self.assertRaisesRegex(InputError, "marker"):
            run_demo(self.data, "resume")

    def test_refuses_damaged_or_linked_handoffs(self):
        run_demo(self.data, "start")
        db = self.data / "handoff.sqlite3"
        db.write_bytes(b"unrelated")
        with self.assertRaisesRegex(InputError, "changed"):
            run_demo(self.data, "resume")
        if os.name == "posix":
            other = self.root / "other"
            db.rename(other)
            db.symlink_to(other)
            with self.assertRaisesRegex(InputError, "Unsafe"):
                run_demo(self.data, "resume")
            alias = self.root / "alias"
            alias.symlink_to(self.data, target_is_directory=True)
            with self.assertRaisesRegex(InputError, "symlink"):
                run_demo(alias, "start")
            self.assertEqual(b"unrelated", other.read_bytes())

    def test_stage_errors_never_create_a_handoff(self):
        self.cli("--stage", "start", status=2)
        self.cli("--stage", "resume", status=2)
        self.cli("--stage", "resume", "--data", str(self.data), status=2)
        self.cli("--stage", "start", "--data", str(self.data), "--without-late", status=2)
        self.assertFalse(self.data.exists())
