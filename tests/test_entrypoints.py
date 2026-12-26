"""Smoke checks for the agent entry points shipped in a checkout."""
import json
import re
import tomllib
import unittest
from pathlib import Path

from mail_stop import __version__
from mail_stop.cli import parser

ROOT = Path(__file__).resolve().parents[1]


class ProjectSkills(unittest.TestCase):
    def test_one_shared_workflow_resolves_for_both_clients(self):
        shared = ROOT / "SKILL.md"
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for directory, trigger in ((".agents", "$"), (".claude", "/")):
            entry = ROOT / directory / "skills" / "mail-stop-kit" / "SKILL.md"
            text = entry.read_text(encoding="utf-8")
            meta, body = text.split("---\n")[1:]
            self.assertIn("name: mail-stop-kit\n", meta)
            description, = re.findall(r"^description: (.+)$", meta, re.M)
            self.assertTrue(json.loads(description))
            path, = re.findall(r"\]\(([^)]+SKILL\.md)\)", body)
            self.assertEqual(shared, (entry.parent / path).resolve())
            self.assertIn(trigger + "mail-stop-kit demo", readme)
            self.assertIn("offline demo", body)
        procedure = shared.read_text(encoding="utf-8")
        for mode in ("demo", "setup", "review", "status", "followup"):
            self.assertIn(f"python3 -m mail_stop {mode}", procedure)
            args = [mode] if mode == "demo" else [mode, "--data", "synthetic"]
            self.assertEqual(mode, parser().parse_args(args).command)

    def test_packaged_version_and_readme_links(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(__version__, config["project"]["version"])
        self.assertEqual([], config["project"]["dependencies"])
        for doc in (ROOT / "README.md", ROOT / "SKILL.md", *(ROOT / "docs").glob("*.md")):
            body = doc.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)]+)\)", body):
                if target.startswith(("https://", "http://", "#", "mailto:")):
                    continue
                self.assertTrue((doc.parent / target.split("#")[0]).exists(), (doc.name, target))
