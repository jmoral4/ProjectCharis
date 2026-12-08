"""Offline evidence classification tests. No native process or model required."""
from pathlib import Path
import runpy
import unittest

module = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "scripts/validate-windows-containment.py"))


class WindowsContainmentTests(unittest.TestCase):
    def setUp(self):
        self.control = dict.fromkeys(module["DENIALS"], 0)
        self.control.update(container=0, environment=1, descriptors=1)
        self.worker = {k: min(v) for k, v in module["DENIALS"].items()}
        self.worker.update(container=1, environment=0, descriptors=0)
        self.post = self.control.copy()

    def classify(self, accepted=(True, False, True)):
        return {k: v["status"] for k, v in module["classify"](
            self.control, self.worker, self.post, accepted).items()}

    def test_positive_controls_and_expected_denials(self):
        self.assertEqual(set(self.classify().values()), {"pass"})

    def test_missing_control_or_unknown_denial_is_inconclusive(self):
        self.control.pop("credentials")
        self.worker["host_canary"] = 2
        self.post["external_network"] = 10060
        for key in ("credentials", "host_canary", "external_network"):
            self.assertEqual(self.classify()[key], "unverified")

    def test_loopback_timeout_requires_both_accepted_controls(self):
        self.worker["loopback_network"] = 10060
        self.assertEqual(self.classify()["loopback_network"], "pass")
        for observation in [(False, False, True), (True, False, False)]:
            self.assertEqual(self.classify(observation)["loopback_network"], "unverified")
        self.assertEqual(self.classify((True, True, True))["loopback_network"], "fail")

    def test_leaks_fail_even_with_broken_controls(self):
        self.control.clear()
        self.worker.update(environment=1, descriptors=1, credentials=0, descendants=0)
        for key in ("environment", "descriptors", "credentials", "descendants"):
            self.assertEqual(self.classify()[key], "fail")

    def test_missing_container_cannot_pass(self):
        self.worker.pop("container")
        self.assertNotIn("pass", self.classify().values())
