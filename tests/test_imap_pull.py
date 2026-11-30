import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from mail_stop.imap_pull import pull_informed_delivery, read_secret_file, resolve_imap_host
from mail_stop.policy import InputError
from test_ingest import FAKE_JPEG, make_informed_delivery_eml


class FakeImapClient:
    def __init__(self, messages_by_uid):
        self.messages_by_uid = messages_by_uid
        self.readonly_selected = None
        self.search_calls = []
        self.fetch_calls = []
        self.logged_out = False

    def login(self, user, secret):
        self.user = user
        return "OK", [b"Logged in"]

    def select(self, mailbox_name, readonly=False):
        self.readonly_selected = (mailbox_name, readonly)
        return "OK", [b"1"]

    def uid(self, command, *args):
        if command == "search":
            self.search_calls.append(args)
            return "OK", [b" ".join(self.messages_by_uid.keys())]
        if command == "fetch":
            uid, spec = args
            self.fetch_calls.append((uid, spec))
            return "OK", [(b"1 (BODY[] {100})", self.messages_by_uid[uid])]
        return "NO", []

    def logout(self):
        self.logged_out = True
        return "BYE", []


class ImapPullTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ws = self.root / "ws"

    def tearDown(self):
        self.temp.cleanup()

    def test_presets_and_secret_file_permissions(self):
        self.assertEqual(resolve_imap_host("gmail"), ("imap.gmail.com", 993))
        self.assertEqual(resolve_imap_host("fastmail"), ("imap.fastmail.com", 993))
        secret_file = self.root / "imap.key"
        secret_file.write_text("synthetic-app-password\n", encoding="utf-8")
        if os.name == "posix":
            os.chmod(secret_file, 0o644)
            with self.assertRaises(InputError):
                read_secret_file(secret_file)
            os.chmod(secret_file, 0o600)
        self.assertEqual(read_secret_file(secret_file), "synthetic-app-password")

    def test_readonly_imap_pull_uses_peek_and_ingests_digests(self):
        raw_eml = make_informed_delivery_eml(mailpiece_bytes=(FAKE_JPEG,), include_ads=True)
        fake = FakeImapClient({b"101": raw_eml})
        res = pull_informed_delivery(
            self.ws,
            host="gmail",
            username="alex@example.invalid",
            password="synthetic-password",
            days=7,
            today=date(2026, 10, 22),
            imap_factory=lambda h, p: fake,
        )
        self.assertTrue(res["readonly"])
        self.assertEqual(fake.readonly_selected, ("INBOX", True))
        self.assertTrue(fake.logged_out)
        self.assertEqual(fake.fetch_calls, [(b"101", "(BODY.PEEK[])")])
        self.assertEqual(res["digests_fetched"], 1)
        self.assertEqual(res["ingest"]["added_count"], 1)
        self.assertEqual(res["ingest"]["filtered_nonmail_images"], 3)


if __name__ == "__main__":
    unittest.main()
