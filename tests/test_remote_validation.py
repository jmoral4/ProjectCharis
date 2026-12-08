"""Exercise the remote runner through real owner IPC/TLS and a local HTTP fixture."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import unittest

from charis.provider import OutputLimitExceeded
from charis.providers import ProviderRegistry
from charis.service import prepare_socket
from tests.service_helpers import ROOT, requires_owner_socket
from tests import test_mesh as mesh_helpers


@requires_owner_socket
class RemoteValidationTests(unittest.IsolatedAsyncioTestCase):
    paired = mesh_helpers.MeshTests.paired
    start_relay = mesh_helpers.MeshTests.start_relay

    async def asyncSetUp(self):
        await mesh_helpers.MeshTests.asyncSetUp(self)
        self.fixture.config(self.state)
        self.service.registry = ProviderRegistry(self.state)
        await self.service.refresh_inventory()
        listener, _ = prepare_socket(self.service.path)
        self.owner = await asyncio.start_unix_server(self.service.handle, sock=listener)
        directory, response, _ = await self.paired()
        self.device = response["device"]
        self.relay, self.connection, _ = await self.start_relay(directory)

    async def asyncTearDown(self):
        self.owner.close()
        await self.owner.wait_closed()
        await mesh_helpers.MeshTests.asyncTearDown(self)

    async def run_script(self, phase, output, *extra):
        return await asyncio.to_thread(subprocess.run, [sys.executable, "scripts/validate-remote.py",
            "--state-dir", str(self.state), "--device", self.device, "--model", "fixture-small",
            "--main-model", "fixture-small", "--phase", phase, "--output", str(output), *extra],
            cwd=ROOT, text=True, capture_output=True, timeout=20)

    async def test_requires_confirmation_and_preserves_existing_evidence(self):
        output = self.root / "report.json"
        before = len(self.fixture.requests)
        result = await self.run_script("stream", output)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(output.exists())
        self.assertFalse(self.service.dispatch("status", {}))
        output.write_text("existing evidence")
        result = await self.run_script("stream", output, "--confirm-disposable-idle")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_text(), "existing evidence")
        self.assertFalse(self.service.dispatch("status", {}))
        self.assertFalse(any(row[0] == "POST" for row in self.fixture.requests[before:]))

    async def test_recovers_output_limit_with_reviewer_offline_without_duplicate_review(self):
        self.fixture.mode = "structured_review"
        adapter = self.service.registry.local
        complete = adapter.complete
        fail_synthesis = True

        def limited(payload, **kwargs):
            if fail_synthesis and json.loads(payload).get("work", {}).get("review_result"):
                raise OutputLimitExceeded("Synthetic synthesis cap")
            return complete(payload, **kwargs)

        adapter.complete = limited
        failed = self.root / "failed.json"
        result = await self.run_script("review", failed, "--confirm-disposable-idle")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        evidence = json.loads(failed.read_text())
        parent, child = evidence["tasks"]
        self.assertEqual(parent["requests"][-1]["outcome"], "output_limit")
        self.assertEqual(child["state"], "completed")
        self.connection.cancel()
        await asyncio.gather(self.connection, return_exceptions=True)
        # Let Core observe the closed authenticated connection.
        from tests.test_mesh import until
        await until(lambda: not self.service.mesh.devices()[0]["connected"])
        fail_synthesis = False
        recovered = self.root / "recovered.json"
        result = await self.run_script("recover", recovered, "--confirm-disposable-idle",
                                       "--task-id", str(parent["id"]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + recovered.read_text())
        report = json.loads(recovered.read_text())
        self.assertEqual(report["checks"]["explicit_recovery_without_repeating_review"], "pass")
        self.assertEqual(report["tasks"][1]["requests"], child["requests"])
        self.assertEqual(len(report["tasks"][0]["requests"]), 3)
        self.assertEqual(failed.read_text(), json.dumps(evidence, indent=2) + "\n")
