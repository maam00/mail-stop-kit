import json
import tempfile
import unittest
from pathlib import Path

from mail_stop.extract import extract_workspace
from mail_stop.ingest import ingest_path, init_workspace
from mail_stop.policy import InputError
from test_ingest import FAKE_JPEG, FAKE_JPEG_2, make_informed_delivery_eml


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ws = self.root / "ws"
        init_workspace(
            self.ws,
            address="100 Example Lane Unit 4\nExampletown, FL 00000",
            residents=["Alex Example"],
            former_residents=["Taylor Former"],
        )
        eml = self.root / "digest.eml"
        eml.write_bytes(make_informed_delivery_eml(mailpiece_bytes=(FAKE_JPEG, FAKE_JPEG_2), include_ads=False))
        ingest_path(eml, self.ws)

    def tearDown(self):
        self.temp.cleanup()

    def test_never_extracts_changed_or_external_image(self):
        path = self.ws / "sources.json"
        sources = json.loads(path.read_text())
        image = next(iter(sources["items"].values()))
        original = image["image_file"]
        for filename in ("../household.json", original):
            image["image_file"] = filename
            path.write_text(json.dumps(sources))
            if filename == original:
                (self.ws / "images" / filename).write_bytes(b"replacement content")
            with self.assertRaises(InputError):
                extract_workspace(self.ws, provider="ollama", transport=lambda *args: self.fail("image sent"))

    def test_extract_populates_candidates_never_marks_reviewed_and_protects_human_edits(self):
        # Mark piece #2 as already human-reviewed; extractor MUST NOT touch it.
        mail_path = self.ws / "mail.json"
        pieces = json.loads(mail_path.read_text(encoding="utf-8"))
        pieces[1]["sender"] = "Human Confirmed Sender"
        pieces[1]["reviewed_fields"] = ["sender"]
        mail_path.write_text(json.dumps(pieces), encoding="utf-8")

        fake_model_output = json.dumps({
            "sender": "Uline",
            "recipient": "Taylor Former",
            "address": "100 Example Lane Unit 4\nExampletown, FL 00000",
            "kind": "advertisement",
            "observation_type": "physical",
            "reviewed_fields": ["address", "sender", "recipient", "kind"],
            "mail_class": "marketing",
            "current_resident": False,
            "prescreen_notice": False,
            "forwarded": False,
            "lookalike": False,
            "endorsements": [],
            "evidence": "Promotional shipping supplies catalog",
            "is_mailpiece": True,
        })

        calls = []
        def fake_post(url, headers, payload):
            calls.append((url, headers, payload))
            return {"candidates": [{"content": {"parts": [{"text": fake_model_output}]}}]}

        res = extract_workspace(self.ws, provider="gemini", api_key="fake-test-key", transport=fake_post)
        self.assertEqual(res["extracted_count"], 1)
        self.assertEqual(res["skipped_already_reviewed"], 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("generativelanguage.googleapis.com", calls[0][0])

        updated = json.loads(mail_path.read_text(encoding="utf-8"))
        self.assertEqual(updated[0]["sender"], "Uline")
        self.assertEqual(updated[0]["recipient"], "Taylor Former")
        # CRITICAL INVARIANT: model extraction NEVER sets reviewed_fields.
        self.assertEqual(updated[0]["reviewed_fields"], [])
        self.assertEqual(updated[0]["observation_type"], "preview")
        self.assertEqual(updated[1]["sender"], "Human Confirmed Sender")
        self.assertEqual(updated[1]["reviewed_fields"], ["sender"])

        # Second run skips already-extracted piece unless force=True.
        second = extract_workspace(self.ws, provider="gemini", api_key="fake-test-key", transport=fake_post)
        self.assertEqual(second["extracted_count"], 0)
        self.assertEqual(second["skipped_already_extracted"], 1)

    def test_ollama_local_provider_without_api_key(self):
        def fake_ollama(url, headers, payload):
            self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
            return {"message": {"content": json.dumps({
                "sender": "Spectrum",
                "recipient": "Alex Example or Current Resident",
                "address": "100 Example Lane Unit 4\nExampletown, FL 00000",
                "kind": "advertisement",
                "mail_class": "marketing",
                "current_resident": True,
                "prescreen_notice": False,
                "forwarded": False,
                "lookalike": False,
                "endorsements": [],
                "evidence": "Internet offer envelope",
                "is_mailpiece": True,
            })}}

        res = extract_workspace(self.ws, provider="ollama", transport=fake_ollama)
        self.assertEqual(res["extracted_count"], 2)
        self.assertEqual(res["model"], "llama3.2-vision")

    def test_malformed_model_boolean_cannot_invent_an_occupant(self):
        mail = self.ws / "mail.json"
        before = mail.read_bytes()

        def fake_post(url, headers, payload):
            return {"message": {"content": json.dumps({"current_resident": "false"})}}

        with self.assertRaises(InputError):
            extract_workspace(self.ws, provider="ollama", transport=fake_post)
        self.assertEqual(mail.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
