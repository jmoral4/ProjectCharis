"""Validate the opt-in runner using a disposable HTTP fixture, never a real model."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.service_helpers import ROOT, requires_owner_socket
from tests.test_local_provider import FixtureServer


class LiveValidationRunnerTests(unittest.TestCase):
    def setUp(self):
        self.server = FixtureServer()
        self.addCleanup(self.server.close)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name) / "evidence.json"

    def run_script(self, *extra):
        return subprocess.run(
            [sys.executable, "scripts/validate-local-model.py", "--endpoint", self.server.endpoint,
             "--model", "fixture-small", "--output", str(self.output), *extra],
            cwd=ROOT, text=True, capture_output=True, timeout=30,
        )

    def test_requires_operator_confirmation_without_contacting_engine(self):
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.server.requests, [])
        self.assertFalse(self.output.exists())

    def test_unloaded_model_stops_before_inference_and_records_failure(self):
        self.server.loaded = False
        result = self.run_script("--confirm-idle")
        self.assertEqual(result.returncode, 1, result.stderr)
        evidence = json.loads(self.output.read_text())
        self.assertEqual(evidence["result"], "fail")
        self.assertIn("not already loaded", evidence["failure"]["reason"])
        self.assertFalse(any(method == "POST" for method, _, _ in self.server.requests))

    def test_unknown_residency_is_not_reported_as_unloaded(self):
        self.server.ps_body = b'{"models":[{}]}'
        result = self.run_script("--confirm-idle")
        self.assertEqual(result.returncode, 1, result.stderr)
        evidence = json.loads(self.output.read_text())
        self.assertIn("Cannot verify model residency", evidence["failure"]["reason"])
        self.assertFalse(any(method == "POST" for method, _, _ in self.server.requests))

    @requires_owner_socket
    def test_exercise_collects_answers_and_checks_recovery_without_reasoning(self):
        self.server.mode = "reasoning_live_validation"
        result = self.run_script("--confirm-idle")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + self.output.read_text())
        evidence = json.loads(self.output.read_text())
        self.assertEqual(evidence["result"], "pass")
        self.assertEqual(len(evidence["answers"]), 3)
        self.assertEqual(len(evidence["checks"]), 6)
        self.assertTrue(all(value == "pass" for value in evidence["checks"].values()))
        self.assertNotIn("REASONING_MUST_NOT_BE_SAVED", self.output.read_text())
        posts = [body for method, _, body in self.server.requests if method == "POST"]
        self.assertEqual(len(posts), 5)
        for marker in ("SYNTHETIC_OTHER_CHAT_MARKER", "SYNTHETIC_UNAPPROVED_INPUT"):
            self.assertNotIn(marker, json.dumps(posts))
        self.assertIn("requires human review", evidence["limits"]["answer_quality"])
        before = self.output.read_bytes()
        count = len(self.server.requests)
        repeated = self.run_script("--confirm-idle")
        self.assertNotEqual(repeated.returncode, 0)
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(len(self.server.requests), count)
