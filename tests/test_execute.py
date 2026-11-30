import tempfile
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
        ident = self.ledger.add_plan(plan(HOUSEHOLD, [piece(sender=sender)]))[0]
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
