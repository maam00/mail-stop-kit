"""Local directory discovery never confers permission to attach a route."""
import unittest
from datetime import date
from unittest.mock import patch

from mail_stop.lookup import render_lookup
from mail_stop.policy import InputError
from mail_stop.routes import directory, search, template, validate


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))

    def test_punctuation_short_words_and_channel_filters(self):
        for query in ("AT&T", "ATT", "at&t", "ＡＴ＆Ｔ"):
            with self.subTest(query=query):
                self.assertEqual(search(query)["routes"], [template("att-marketing"), template("att-phone")])
                self.assertEqual(search(query, channel="phone")["routes"], [template("att-phone")])
        for query in ("at", "a", "???"):
            self.assertEqual(search(query)["count"], 0)
        self.assertEqual(search("RH")["routes"], [template("restoration-hardware")])
        self.assertEqual(search("REI")["routes"], [template("rei")])
        self.assertEqual(search("AAA")["count"], 2)

    def test_exact_senders_first_raw_templates_preserved(self):
        self.assertEqual(search("")["routes"], directory()["routes"])
        for route in directory()["routes"]:
            with self.subTest(route=route["directory_id"]):
                result = search(route["sender_exact"])
                self.assertEqual(set(result), {"count", "checked_on", "note", "routes"})
                self.assertIn(route, result["routes"])
                self.assertEqual(result["routes"][0]["sender_exact"], route["sender_exact"])
                self.assertFalse(route["authority_confirmed"])
        self.assertEqual([r["directory_id"] for r in search("L.L.Bean")["routes"]],
                         ["llbean-consumer-phone", "llbean-consumer-postal", "llbean-business"])
        self.assertNotIn("BusinessPreferences@", render_lookup("L.L.Bean"))

    def test_possible_alias_is_never_an_exact_match(self):
        for query, ident in (("Comcast", "xfinity"), ("ATT", "att-marketing")):
            with self.subTest(query=query):
                result = render_lookup(query, channel="form")
                self.assertIn("Possible alias", result)
                self.assertIn("Do not rename", result)
                self.assertIn(template(ident)["source_url"], result)
                self.assertIn(template(ident)["destination"], result)
                with self.assertRaises(InputError):
                    validate(template(ident), {"kind": "household", "sender": query}, date(2026, 12, 1))

    def test_show_source_scope_prerequisites_and_timing_for_applicable_channel(self):
        for ident in ("valpak", "xfinity", "llbean-consumer-postal", "att-phone"):
            with self.subTest(ident=ident):
                route = template(ident)
                result = render_lookup(route["sender_exact"], channel=route["channel"])
                for key in ("sender_exact", "source_url", "checked_on", "provider_scope", "destination",
                            "eligibility", "processing_window"):
                    self.assertIn(route[key], result)
                for step in route["required_steps"]:
                    self.assertIn(step, result)
                self.assertIn("Nothing was verified, saved or sent", result)
        self.assertIn("45-day fallback", render_lookup("Valpak"))
        self.assertIn("60 days", render_lookup("Xfinity"))
        self.assertIn("physical enclosure", render_lookup("L.L.Bean", channel="postal"))

    def test_invalid_missing_and_broad_terms(self):
        for query in ("  ", "???", "secret\x1b[31m"):
            with self.assertRaises(InputError):
                render_lookup(query)
        with self.assertRaises(InputError):
            render_lookup("Valpak", channel="telegraph")
        self.assertIn("No matching route", render_lookup("Valpak", channel="email"))
        self.assertNotIn("Private", render_lookup("Private Fictional Sender"))
        self.assertLess(len(render_lookup("catalog").splitlines()), 10)
