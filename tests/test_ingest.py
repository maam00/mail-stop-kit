import contextlib
import io
import json
import mailbox
import os
import stat
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

from mail_stop.cli import main
from mail_stop.ingest import _write_private_bytes, _write_private_json, ingest_path, init_workspace, staged_mail
from mail_stop.ledger import Ledger
from mail_stop.policy import InputError, validate_piece

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"A" * 2048 + b"\xff\xd9"
FAKE_JPEG_2 = b"\xff\xd8\xff\xe0" + b"B" * 2048 + b"\xff\xd9"
TINY_PIXEL = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def make_informed_delivery_eml(*, subject="USPS Informed Delivery: Your Daily Digest for Tuesday, Oct 20, 2026",
                               message_id="<digest-2026-10-20@informeddelivery.usps.com>",
                               mailpiece_bytes=(FAKE_JPEG, FAKE_JPEG_2),
                               include_ads=True) -> bytes:
    msg = EmailMessage()
    msg["From"] = "USPS Informed Delivery <USPSInformeddelivery@email.informeddelivery.usps.com>"
    msg["To"] = "alex@example.invalid"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 20 Oct 2026 12:15:00 +0000"
    msg["Message-ID"] = message_id
    msg.set_content("Your USPS Informed Delivery Daily Digest is ready.")

    img_tags = []
    for i, _ in enumerate(mailpiece_bytes):
        img_tags.append(f'<img src="cid:mailpiece-{i}" alt="Mailpiece Image" width="600" height="300">')
    if include_ads:
        img_tags.append('<img src="cid:usps-logo" alt="USPS Logo" width="200" height="80">')
        img_tags.append('<img src="cid:promo-banner" alt="Special Offer" width="600" height="200">')
        img_tags.append('<img src="cid:pixel-1" alt="" width="1" height="1">')

    html = f"<html><body><h1>Daily Digest</h1>{''.join(img_tags)}</body></html>"
    msg.add_alternative(html, subtype="html")
    html_part = msg.get_payload()[1]

    for i, raw in enumerate(mailpiece_bytes):
        html_part.add_related(raw, maintype="image", subtype="jpeg", cid=f"<mailpiece-{i}>", filename=f"scan_{i}.jpg")
    if include_ads:
        html_part.add_related(FAKE_JPEG, maintype="image", subtype="png", cid="<usps-logo>", filename="usps_logo.png")
        html_part.add_related(FAKE_JPEG, maintype="image", subtype="jpeg", cid="<promo-banner>", filename="promo-banner.jpg")
        html_part.add_related(TINY_PIXEL, maintype="image", subtype="png", cid="<pixel-1>", filename="spacer.png")

    return msg.as_bytes()


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ws = self.root / "workspace"

    def tearDown(self):
        self.temp.cleanup()

    def initialize(self, workspace, *, force=False):
        return init_workspace(workspace, address="10 Example St", residents=["Example"], force=force)

    def test_renamed_scans_dedupe_across_dates_and_imports_but_not_email(self):
        scans = self.root / "scans"
        scans.mkdir()
        (scans / "2026-09-01.jpg").write_bytes(FAKE_JPEG)
        (scans / "2026-12-20-copy.jpeg").write_bytes(FAKE_JPEG)
        (scans / "another.jpg").write_bytes(FAKE_JPEG_2)
        eml = self.root / "digest.eml"
        eml.write_bytes(make_informed_delivery_eml(mailpiece_bytes=(FAKE_JPEG,), include_ads=False))
        ingest_path(eml, self.ws)
        first = ingest_path(scans, self.ws)
        self.assertEqual((first["added_count"], first["skipped_duplicates"]), (2, 1))
        self.assertEqual(first["total_staged_pieces"], 3)
        copy = self.root / "2027-03-17.jpg"
        copy.write_bytes(FAKE_JPEG)
        second = ingest_path(copy, self.ws)
        self.assertEqual((second["added_count"], second["skipped_duplicates"]), (0, 1))
        self.assertEqual(len(list((self.ws / "images").iterdir())), 3)
        mail = json.loads((self.ws / "mail.json").read_text())
        self.assertEqual(mail[0]["observation_type"], "preview")
        self.assertEqual(mail[1]["received_on"], "2026-09-01")
        other = ingest_path(copy, self.root / "other")
        self.assertEqual(other["added_ids"], [mail[1]["id"]])

    def test_old_filename_based_scan_id_preserves_review_on_copy(self):
        original = self.root / "2026-09-01.jpg"
        original.write_bytes(FAKE_JPEG)
        ident, = ingest_path(original, self.ws)["added_ids"]
        legacy = "scan-0000000000000000"
        mail_path = self.ws / "mail.json"
        sources_path = self.ws / "sources.json"
        for path in (mail_path, sources_path):
            # Emulate a legacy Windows workspace even on macOS and Linux.
            path.write_text(path.read_text(encoding="utf-8").replace(ident, legacy),
                            encoding="utf-8", newline="\r\n")
        (self.ws / "images" / (ident + ".jpg")).rename(self.ws / "images" / (legacy + ".jpg"))
        mail = json.loads(mail_path.read_text())
        mail[0].update(sender="Example", reviewed_fields=["sender"], observation_type="physical")
        mail_path.write_text(json.dumps(mail))
        sources = sources_path.read_bytes()
        copy = self.root / "2027-03-17-copy.jpg"
        copy.write_bytes(FAKE_JPEG)
        self.assertEqual(ingest_path(copy, self.ws)["skipped_duplicates"], 1)
        self.assertEqual(json.loads(mail_path.read_text()), mail)
        self.assertEqual(sources_path.read_bytes(), sources)
        self.assertEqual(len(list((self.ws / "images").iterdir())), 1)

    def test_reimport_repairs_missing_source_even_without_a_new_piece(self):
        scan = self.root / "synthetic.jpg"
        scan.write_bytes(FAKE_JPEG)
        ident, = ingest_path(scan, self.ws)["added_ids"]
        path = self.ws / "sources.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        path.write_text('{"schema_version":1,"items":{}}', encoding="utf-8")
        self.assertEqual(ingest_path(scan, self.ws)["added_count"], 0)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["items"][ident],
                         original["items"][ident])

    def test_can_initialize_from_staged_scans_and_refresh_household(self):
        source = self.root / "fictional.jpg"
        source.write_bytes(FAKE_JPEG)
        ingest_path(source, self.ws)
        before = (self.ws / "mail.json").read_bytes()
        self.initialize(self.ws)
        self.initialize(self.ws, force=True)
        self.assertEqual((self.ws / "mail.json").read_bytes(), before)

    def test_reimport_of_parent_folder_never_treats_staged_preview_as_photo(self):
        eml = self.root / "digest.eml"
        eml.write_bytes(make_informed_delivery_eml(mailpiece_bytes=(FAKE_JPEG,), include_ads=False))
        ingest_path(self.root, self.ws)
        repeat = ingest_path(self.root, self.ws)
        self.assertEqual(repeat["added_count"], 0)
        self.assertEqual(repeat["images_processed"], 0)
        self.assertEqual(repeat["total_staged_pieces"], 1)

    def test_failed_initial_scan_can_be_retried_in_the_same_workspace(self):
        source = self.root / "fictional.jpg"
        source.touch()
        with self.assertRaises(InputError):
            ingest_path(source, self.ws)
        source.write_bytes(FAKE_JPEG)
        self.assertEqual(ingest_path(source, self.ws)["added_count"], 1)

    def test_never_initialize_under_a_git_directory_or_worktree_file(self):
        for name in ("checkout", "worktree"):
            repo = self.root / name
            repo.mkdir()
            if name == "checkout":
                (repo / ".git").mkdir()
            else:
                (repo / ".git").write_text("gitdir: elsewhere")
            with self.subTest(name=name), self.assertRaises(InputError):
                self.initialize(repo / "private" / "mail", force=True)
            self.assertFalse((repo / "private").exists())

    def test_unrelated_directory_and_standalone_ledger_are_untouched_even_with_force(self):
        source = self.root / "fictional.jpg"
        source.write_bytes(FAKE_JPEG)
        for name in ("notes.txt", "household.json", "mail.json", "mail-stop.sqlite3"):
            ws = self.root / ("unrelated-" + name)
            if name == "mail-stop.sqlite3":
                Ledger(ws)
            else:
                ws.mkdir()
                (ws / name).write_text("unrelated")
            ws.chmod(0o755)
            mode = ws.stat().st_mode
            original = (ws / name).read_bytes()
            with self.subTest(name=name):
                with self.assertRaises(InputError):
                    self.initialize(ws, force=True)
                with self.assertRaises(InputError):
                    ingest_path(source, ws)
                self.assertEqual(list(ws.iterdir()), [ws / name])
                self.assertEqual((ws / name).read_bytes(), original)
                self.assertEqual(ws.stat().st_mode, mode)

    @unittest.skipUnless(os.name == "posix", "symlink and mode checks")
    def test_symlinks_in_existing_workspaces_are_rejected_before_writes(self):
        for name in ("household.json", "mail.json", "sources.json", "images", "digests",
                     "ledger", "ledger/mail-stop.sqlite3", "ledger/mail-stop.sqlite3-wal"):
            ws = self.root / name.replace("/", "-")
            self.initialize(ws)
            link, other = ws / name, self.root / ("outside-" + ws.name)
            if link.exists():
                link.rename(other)
            elif name == "digests":
                other.mkdir()
            link.symlink_to(other)
            ws.chmod(0o755)
            with self.subTest(name=name), self.assertRaises(InputError):
                self.initialize(ws, force=True)
            self.assertTrue(link.is_symlink())
            self.assertEqual(stat.S_IMODE(ws.stat().st_mode), 0o755)

    @unittest.skipUnless(os.name == "posix", "symlink and mode checks")
    def test_private_writers_never_follow_old_tmp_names_or_destination_links(self):
        target = self.root / "unrelated"
        target.write_bytes(b"original")
        target.chmod(0o644)
        for writer, value, name in ((_write_private_bytes, FAKE_JPEG, "image.jpg"),
                                    (_write_private_json, {"private": True}, "mail.json")):
            dest = self.root / name
            (self.root / (name + ".tmp")).symlink_to(target)
            writer(dest, value)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
            dest.unlink()
            dest.symlink_to(target)
            with self.assertRaises(InputError):
                writer(dest, value)
            self.assertTrue(dest.is_symlink())
            self.assertEqual(target.read_bytes(), b"original")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_atomic_write_failure_keeps_original_and_removes_temporary(self):
        dest = self.root / "mail.json"
        dest.write_bytes(b"[]")
        with patch("mail_stop.ingest.os.replace", side_effect=OSError("Simulated disk failure")):
            with self.assertRaises(OSError):
                _write_private_json(dest, [{"id": "new"}])
        self.assertEqual(dest.read_bytes(), b"[]")
        self.assertEqual(list(self.root.iterdir()), [dest])

    def test_init_workspace_creates_private_structure_and_guards_overwrite(self):
        res = init_workspace(
            self.ws,
            address="100 Example Lane Unit 4\nExampletown, FL 00000",
            residents=["Alex Example"],
            former_residents=["Taylor Former"],
        )
        self.assertTrue(Path(res["household_file"]).exists())
        self.assertTrue(Path(res["mail_file"]).exists())
        self.assertTrue((Path(res["ledger_dir"]) / "mail-stop.sqlite3").exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.ws.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(Path(res["household_file"]).stat().st_mode), 0o600)
        with self.assertRaises(InputError):
            init_workspace(self.ws, address="100 Example Lane Unit 4\nExampletown, FL 00000", residents=["Alex Example"])

    def test_ingest_eml_filters_ads_preserves_dates_and_is_idempotent(self):
        eml_path = self.root / "digest.eml"
        eml_path.write_bytes(make_informed_delivery_eml())

        first = ingest_path(eml_path, self.ws)
        self.assertEqual(first["emails_processed"], 1)
        self.assertEqual(first["added_count"], 2)
        self.assertEqual(first["filtered_nonmail_images"], 3)
        self.assertTrue(first["human_review_required"])

        mail = json.loads((self.ws / "mail.json").read_text(encoding="utf-8"))
        self.assertEqual(len(mail), 2)
        for piece in mail:
            validate_piece(piece)
            self.assertEqual(piece["reviewed_fields"], [])
            self.assertEqual(piece["kind"], "unknown")
            self.assertEqual(piece["observation_type"], "preview")
            self.assertEqual(piece["received_on"], "2026-10-20")
            self.assertIn("physical delivery unverified", piece["evidence"])

        sources = json.loads((self.ws / "sources.json").read_text(encoding="utf-8"))["items"]
        self.assertEqual(len(sources), 2)
        for meta in sources.values():
            self.assertTrue(meta["verified_usps_digest"])
            self.assertEqual(meta["digest_date"], "2026-10-20")
            self.assertTrue(Path(meta["image_path"]).is_file())

        # Simulate human editing the first staged piece, then re-ingesting the same EML.
        mail[0]["sender"] = "Valpak"
        mail[0]["reviewed_fields"] = ["sender"]
        mail[0]["observation_type"] = "physical"
        mail[0]["evidence"] = "Edited text"
        self.assertEqual(validate_piece(mail[0])["observation_type"], "preview")
        (self.ws / "mail.json").write_text(json.dumps(mail), encoding="utf-8")

        second = ingest_path(eml_path, self.ws)
        self.assertEqual(second["added_count"], 0)
        self.assertEqual(second["skipped_duplicates"], 2)
        reloaded = json.loads((self.ws / "mail.json").read_text(encoding="utf-8"))
        self.assertEqual(reloaded[0]["sender"], "Valpak")
        self.assertEqual(reloaded[0]["reviewed_fields"], ["sender"])
        self.assertEqual(reloaded[0]["observation_type"], "preview")

    def test_never_mix_demo_and_household_data(self):
        source = self.root / "fictional.jpg"
        source.write_bytes(FAKE_JPEG)
        for marker in (".mail-stop-demo-v1", "handoff.sqlite3"):
            with self.subTest(marker=marker):
                workspace = self.root / ("demo-" + marker)
                workspace.mkdir()
                (workspace / marker).touch()
                with self.assertRaises(InputError):
                    init_workspace(workspace, address="10 Example St", residents=["Example"], force=True)
                with self.assertRaises(InputError):
                    ingest_path(source, workspace)
                with self.assertRaises(InputError):
                    staged_mail(workspace, [])
                self.assertEqual(list(workspace.iterdir()), [workspace / marker])

    def test_source_record_overrides_rewritten_email_and_legacy_scan(self):
        self.ws.mkdir()
        items = {"a": {"source_type": "email_attachment"}, "b": {"source_type": "informed_delivery_email"},
                 "c": {"source_type": "local_scan_or_photo"}, "d": {"source_type": "local_scan_or_photo"}}
        source_path = self.ws / "sources.json"
        source_path.write_text(json.dumps({"schema_version": 1, "items": items}))
        records = staged_mail(self.ws, [
            {"id": "a", "observation_type": "physical"}, {"id": "b"},
            {"id": "c"}, {"id": "d", "observation_type": "physical"},
        ])
        self.assertEqual([p["observation_type"] for p in records], ["preview", "preview", "unknown", "physical"])
        for malformed in ("{", "{}", '["not an object"]', '{"schema_version":1,"items":{"a":{}}}'):
            with self.subTest(malformed=malformed):
                source_path.write_text(malformed)
                with self.assertRaises(InputError):
                    staged_mail(self.ws, [{"id": "a", "observation_type": "physical"}])

    def test_ingest_include_nonmail_retains_filtered_items_as_nonmail(self):
        eml_path = self.root / "digest.eml"
        eml_path.write_bytes(make_informed_delivery_eml())
        res = ingest_path(eml_path, self.ws, include_nonmail=True)
        self.assertEqual(res["added_count"], 5)
        mail = json.loads((self.ws / "mail.json").read_text(encoding="utf-8"))
        nonmail = [p for p in mail if not p["is_mailpiece"]]
        self.assertEqual(len(nonmail), 3)

    def test_ingest_mbox_preserves_distinct_dated_observations_for_same_image(self):
        mbox_path = self.root / "digests.mbox"
        box = mailbox.mbox(str(mbox_path))
        box.add(make_informed_delivery_eml(
            subject="USPS Informed Delivery: Your Daily Digest for Tuesday, Oct 20, 2026",
            message_id="<d1@usps.com>",
            mailpiece_bytes=(FAKE_JPEG,),
            include_ads=False,
        ))
        box.add(make_informed_delivery_eml(
            subject="USPS Informed Delivery: Your Daily Digest for Wednesday, Oct 21, 2026",
            message_id="<d2@usps.com>",
            mailpiece_bytes=(FAKE_JPEG,),
            include_ads=False,
        ))
        box.flush()
        box.close()

        res = ingest_path(mbox_path, self.ws)
        self.assertEqual(res["emails_processed"], 2)
        self.assertEqual(res["added_count"], 2)
        mail = json.loads((self.ws / "mail.json").read_text(encoding="utf-8"))
        self.assertEqual({p["received_on"] for p in mail}, {"2026-10-20", "2026-10-21"})

    def test_ingest_scanner_photo_folder_and_cli_network_free(self):
        scans = self.root / "scans"
        scans.mkdir()
        (scans / "2026-11-15-envelope-front.jpg").write_bytes(FAKE_JPEG)
        (scans / "catalog-cover.png").write_bytes(FAKE_JPEG_2)

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = main([
                "init", "--data", str(self.ws),
                "--address", "100 Example Lane Unit 4\nExampletown, FL 00000",
                "--resident", "Alex Example",
                "--former-resident", "Taylor Former",
            ])
        self.assertEqual(code, 0, err.getvalue())

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            code = main(["ingest", str(scans), "--data", str(self.ws)])
        self.assertEqual(code, 0, err.getvalue())
        summary = json.loads(out.getvalue())
        self.assertEqual(summary["images_processed"], 2)
        self.assertEqual(summary["added_count"], 2)

        mail = json.loads((self.ws / "mail.json").read_text(encoding="utf-8"))
        dated = [p for p in mail if "2026-11-15-envelope-front.jpg" in p["evidence"]][0]
        self.assertEqual(dated["received_on"], "2026-11-15")
        self.assertEqual(dated["reviewed_fields"], [])
        self.assertEqual(dated["observation_type"], "unknown")


if __name__ == "__main__":
    unittest.main()
