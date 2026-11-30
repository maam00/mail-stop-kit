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
from mail_stop.ingest import ingest_path, init_workspace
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
        (self.ws / "mail.json").write_text(json.dumps(mail), encoding="utf-8")

        second = ingest_path(eml_path, self.ws)
        self.assertEqual(second["added_count"], 0)
        self.assertEqual(second["skipped_duplicates"], 2)
        reloaded = json.loads((self.ws / "mail.json").read_text(encoding="utf-8"))
        self.assertEqual(reloaded[0]["sender"], "Valpak")
        self.assertEqual(reloaded[0]["reviewed_fields"], ["sender"])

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


if __name__ == "__main__":
    unittest.main()
