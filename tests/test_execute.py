import io
import json
import tempfile
from contextlib import redirect_stderr
from unittest.mock import Mock, patch
import unittest
from datetime import date
from pathlib import Path

from mail_stop.brief import build_brief
from mail_stop.execute import apply_reminders, execute_email, execute_form, parse_address_parts
from mail_stop.ledger import Ledger
from mail_stop.policy import InputError, plan
from mail_stop.routes import attach, template
from test_policy import HOUSEHOLD, piece


class FakeSmtp:
    def __init__(self, fail_on_send=False):
        self.fail_on_send = fail_on_send
        self.sent = []
        self.quit_called = False

    def login(self, user, secret):
        self.user = user

    def send_message(self, msg):
        if self.fail_on_send:
            raise OSError("Simulated mid-send socket drop")
        self.sent.append(msg)

    def quit(self):
        self.quit_called = True


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.temp.name) / "ledger")
        self.today = date(2026, 11, 29)

    def tearDown(self):
        self.temp.cleanup()

    def _prepare_with_route(self, sender, route_id):
        ident = self.ledger.add_plan(plan(HOUSEHOLD, [piece(id=route_id, sender=sender)]))[0]
        route = dict(
            template(route_id),
            checked_on=self.today.isoformat(),
            verification="verified",
            scope_confirmed=True,
            authority_confirmed=True,
            steps_confirmed=True,
        )
        attach(self.ledger, ident, route, self.today)
        return ident

    def test_parse_address_parts_preserves_unit_and_zip(self):
        parts = parse_address_parts("100 Example Lane Unit 4\nExampletown, FL 00000")
        self.assertEqual(parts["address_line1"], "100 Example Lane")
        self.assertEqual(parts["address_line2"], "Unit 4")
        self.assertEqual(parts["city"], "Exampletown")
        self.assertEqual(parts["state"], "FL")
        self.assertEqual(parts["zip"], "00000")

    def test_execute_email_dry_run_then_live_send_prevents_duplicates(self):
        ident = self._prepare_with_route("Uline", "uline-email")

        # Dry run touches no network and does not mutate ledger state.
        dry = execute_email(self.ledger, ident, from_email="alex@example.invalid", send=False, today=self.today)
        self.assertEqual(dry["mode"], "dry_run")
        self.assertFalse(dry["submitted"])
        self.assertEqual(dry["to"], "customer.service@uline.com")
        self.assertEqual(self.ledger.get(ident)["summary"]["state"], "draft")

        # Live send dispatches via SMTP and records submitted + Message-ID.
        fake = FakeSmtp()
        live = execute_email(
            self.ledger,
            ident,
            from_email="alex@example.invalid",
            password="synthetic-app-password",
            send=True,
            today=self.today,
            smtp_factory=lambda h, p, s: fake,
        )
        self.assertTrue(live["submitted"])
        self.assertEqual(len(fake.sent), 1)
        self.assertTrue(fake.quit_called)
        self.assertEqual(self.ledger.get(ident)["summary"]["state"], "submission_recorded")

        # Second attempt is strictly refused (no duplicate sends).
        with self.assertRaises(InputError):
            execute_email(
                self.ledger, ident, from_email="alex@example.invalid",
                password="synthetic-app-password", send=True, today=self.today,
                smtp_factory=lambda h, p, s: fake,
            )

    def test_stale_evidence_blocks_dispatch_before_any_credential_lookup(self):
        ident = self._prepare_with_route("Uline", "uline-email")
        for change in ({"observation_type": "preview"}, {"evidence": "Prescreened credit offer"},
                       {"evidence": "Service bill"}, {"received_on": None}, {"received_on": "2090-01-01"}, {}):
            old = piece(sender="Uline", id="uline-email")
            old.pop("observation_type")
            old.update(change)
            # Simulate an upgrade from a policy which accepted this record.
            with self.ledger.db() as db:
                db.execute("UPDATE observations SET payload=? WHERE request_id=?", (json.dumps(old), ident))
            with patch("mail_stop.execute.read_secret_file", side_effect=AssertionError("credential lookup")):
                with self.assertRaisesRegex(InputError, "reviewed physical"):
                    execute_email(self.ledger, ident, from_email="alex@example.invalid", password_file="unused",
                                  send=True, today=self.today, smtp_factory=lambda *_: self.fail("connected"))
        self.assertEqual([], self.ledger.get(ident)["events"])

    def test_interrupted_attempt_cannot_be_retried(self):
        ident = self._prepare_with_route("Uline", "uline-email")
        smtp = Mock()
        smtp.send_message.side_effect = KeyboardInterrupt()
        kwargs = dict(from_email="test@example.invalid", send=True, password="fake",
                      today=self.today, smtp_factory=lambda *_: smtp)
        with self.assertRaises(KeyboardInterrupt):
            execute_email(self.ledger, ident, **kwargs)
        self.assertEqual("submission_uncertain", self.ledger.get(ident)["summary"]["state"])
        with self.assertRaises(InputError):
            execute_email(Ledger(self.ledger.folder), ident, **kwargs)
        self.assertEqual(1, smtp.send_message.call_count)

    def test_form_attempt_locks_before_prefill_and_requires_positive_confirmation(self):
        ident = self._prepare_with_route("Valpak", "valpak")
        def fill(*args):
            self.assertEqual("submission_uncertain", self.ledger.get(ident)["summary"]["state"])
            return []
        module = Mock()
        module.sync_playwright.return_value.__enter__ = Mock(return_value=Mock())
        module.sync_playwright.return_value.__exit__ = Mock(return_value=False)
        with (patch.dict("sys.modules", {"playwright": Mock(), "playwright.sync_api": module}),
              patch("mail_stop.execute._autofill_visible_inputs", side_effect=fill),
              patch("mail_stop.execute._detect_captcha_in_page", return_value=True),
              patch("builtins.input", return_value=""), redirect_stderr(io.StringIO())):
            result = execute_form(self.ledger, ident, launch=True, record_submitted=True, today=self.today)
        self.assertFalse(result["submitted"])
        self.assertEqual("submission_uncertain", result["summary"]["state"])
        with self.assertRaises(InputError):
            execute_form(self.ledger, ident, launch=True, today=self.today)

    def test_former_resident_cannot_be_the_form_contact(self):
        ident = self.ledger.add_plan(plan(HOUSEHOLD, [piece(sender="Valpak", recipient="Taylor Former")]))[0]
        route = dict(template("valpak"), checked_on=self.today.isoformat(), verification="verified",
                     scope_confirmed=True, authority_confirmed=True, steps_confirmed=True)
        attach(self.ledger, ident, route, self.today)
        self.assertEqual("", execute_form(self.ledger, ident, today=self.today)["fields"]["full_name"])
        with self.assertRaisesRegex(InputError, "Former-resident"):
            execute_form(self.ledger, ident, today=self.today, launch=True)

    def test_mid_send_smtp_failure_locks_case_as_uncertain(self):
        ident = self._prepare_with_route("Uline", "uline-email")
        fake = FakeSmtp(fail_on_send=True)
        with self.assertRaises(InputError):
            execute_email(
                self.ledger, ident, from_email="alex@example.invalid",
                password="synthetic-app-password", send=True, today=self.today,
                smtp_factory=lambda h, p, s: fake,
            )
        self.assertEqual(self.ledger.get(ident)["summary"]["state"], "submission_uncertain")

    def test_execute_form_dry_run_builds_fill_plan_and_rejects_wrong_channel(self):
        valpak_id = self._prepare_with_route("Valpak", "valpak")
        res = execute_form(
            self.ledger,
            valpak_id,
            contact_name="Alex Example",
            contact_email="alex@example.invalid",
            launch=False,
            today=self.today,
        )
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["url"], "https://www.valpak.com/remove-address")
        self.assertEqual(res["fields"]["first_name"], "Alex")
        self.assertEqual(res["fields"]["last_name"], "Example")
        self.assertEqual(res["fields"]["address_line2"], "Unit 4")

        # Email route cannot be executed via execute_form.
        uline_id = self._prepare_with_route("Uline", "uline-email")
        with self.assertRaises(InputError):
            execute_form(self.ledger, uline_id, launch=False, today=self.today)

    def test_apply_reminders_dry_run_and_injected_runner(self):
        eob = piece(id="eob-1", sender="Health Plan", kind="advertisement", evidence="Explanation of Benefits due 2026-12-15")
        brief = build_brief(plan(HOUSEHOLD, [eob]), today=self.today)
        dry = apply_reminders(brief, apply=False)
        self.assertFalse(dry["applied"])
        self.assertEqual(dry["items_count"], 1)

        executed_scripts = []
        live = apply_reminders(brief, apply=True, runner=lambda s: executed_scripts.append(s))
        self.assertTrue(live["applied"])
        self.assertEqual(len(executed_scripts), 1)
        self.assertIn("Health Plan", executed_scripts[0])


if __name__ == "__main__":
    unittest.main()
