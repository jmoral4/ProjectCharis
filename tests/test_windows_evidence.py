"""Synthetic report fixtures exercise the Relay gate without authorizing a host."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from charis import windows_contained as cpu
from charis.provider import ProviderError


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "report.json"
        fixture = Path(__file__).resolve().parents[1] / "docs/evidence/2026-12-08-windows-contained-adapter.json"
        self.report = json.loads(fixture.read_bytes())
        self.enterContext(patch.object(cpu, "os_build", return_value="synthetic-os"))
        self.enterContext(patch.object(cpu, "environment", return_value={"TEMP": "synthetic"}))
        self.files = self.report["manifest"]["runtime_files"]
        self.report["manifest"] = cpu.binding(self.files)
        self.report["binding"] = cpu.report_binding(self.report["manifest"])
        self.report["completed_at"] = datetime.now(timezone.utc).isoformat()
        self.endpoint = self.pin()

    def pin(self, raw=None):
        if raw is None:
            raw = json.dumps(self.report).encode()
        self.path.write_bytes(raw)
        return cpu.PREFIX + cpu.fingerprint(self.report["manifest"]) + ":" + hashlib.sha256(raw).hexdigest()

    def test_exact_report_and_launch_required(self):
        cpu.check_report(self.path, self.endpoint)
        launch, digest = self.endpoint.rsplit(":", 1)
        with patch.object(cpu.os, "name", "nt"):
            cpu.validate_endpoint(self.endpoint, cpu.MODEL)
            with self.assertRaises(ProviderError):
                cpu.validate_endpoint(launch, cpu.MODEL)
        with self.assertRaises(ProviderError):
            cpu.check_report(self.path, cpu.PREFIX + "0" * 64 + ":" + digest)
        self.path.write_bytes(self.path.read_bytes() + b" ")
        with self.assertRaises(ProviderError):
            cpu.check_report(self.path, self.endpoint)
        self.path.unlink()
        with self.assertRaises(ProviderError):
            cpu.check_report(self.path, self.endpoint)

    def test_repinned_invalid_evidence_is_still_denied(self):
        now = datetime.now(timezone.utc)
        for key, value in (("completed_at", (now - cpu.MAX_AGE).isoformat()),
                           ("completed_at", (now + timedelta(minutes=1)).isoformat()),
                           ("completed_at", "2026-12-08"), ("v", True), ("private_eligible", True),
                           ("platform", "other"), ("policy", {}), ("binding", {}), ("probes", {})):
            with self.subTest(key=key), patch.dict(self.report, {key: value}), self.assertRaises(ProviderError):
                cpu.check_report(self.path, self.pin())
        for name in cpu.PROBES:
            for status in ("fail", "unverified", None):
                with self.subTest(probe=name, status=status), patch.dict(self.report["probes"]) as probes:
                    if status is None:
                        del probes[name]
                    else:
                        probes[name] = {"status": status}
                    with self.assertRaises(ProviderError):
                        cpu.check_report(self.path, self.pin())
        for raw in (b'{"v":1,' + json.dumps(self.report).encode()[1:],
                    json.dumps(self.report).encode() + b" " * 65536, b"null", b"\xff"):
            with self.assertRaises(ProviderError):
                cpu.check_report(self.path, self.pin(raw))

    def test_drift_blocks_inventory_and_launch_after_successful_check(self):
        adapter = object.__new__(cpu.Contained)
        adapter.runtime = self.path.parent
        adapter.endpoint, adapter.report = self.endpoint, self.path
        adapter.snapshot = {}
        self.enterContext(patch.object(adapter, "metadata", return_value={}))
        self.enterContext(patch.object(cpu, "validate_endpoint"))
        self.enterContext(patch.object(cpu, "hash_files", return_value=self.files))
        start = self.enterContext(patch.object(cpu.subprocess, "Popen"))
        self.assertTrue(adapter.inventory()[0])
        with adapter.verified(None):
            pass
        with patch.dict(self.files, {"worker.exe": "0" * 64}), self.assertRaises(ProviderError):
            with adapter.verified(None):
                self.fail("changed launcher accepted")
        with patch.object(cpu, "os_build", return_value="updated"), self.assertRaises(ProviderError):
            adapter.inventory()
        self.path.unlink()
        with self.assertRaises(ProviderError):
            adapter.inventory()
        with self.assertRaises(ProviderError):
            adapter.complete(b'{"request_id":"synthetic"}', model=cpu.MODEL,
                             cancel=threading.Event(), on_chunk=None)
        start.assert_not_called()

    def test_report_loss_before_input_or_before_final_result(self):
        adapter = object.__new__(cpu.Contained)
        adapter.runtime, adapter.name = self.path.parent, "synthetic"
        adapter.endpoint, adapter.report = self.endpoint, self.path
        self.enterContext(patch.object(cpu, "validate_endpoint"))
        self.enterContext(patch.object(cpu, "hash_files", return_value=self.files))
        self.enterContext(patch.object(cpu.subprocess, "CREATE_NO_WINDOW", 0, create=True))
        start = self.enterContext(patch.object(cpu.subprocess, "Popen"))
        collect = self.enterContext(patch.object(cpu, "collect"))

        def run():
            adapter.complete(b'{"request_id":"synthetic"}', model=cpu.MODEL,
                             cancel=threading.Event(), on_chunk=None)

        host = start.return_value.__enter__.return_value
        host.poll.return_value = None
        start.return_value.__enter__.side_effect = lambda: self.path.unlink() or host
        with self.assertRaisesRegex(ProviderError, "evidence"):
            run()
        collect.assert_not_called()
        host.kill.assert_called_once()
        host.wait.assert_called_once()
        start.return_value.__enter__.side_effect = None
        self.pin()
        collect.side_effect = lambda *_: self.path.unlink() or b"synthetic result"
        with self.assertRaisesRegex(ProviderError, "evidence"):
            run()
        collect.assert_called_once()
