import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.name == "nt", "Windows Desktop")
class WindowsDesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "Desktop"
        self.command = [sys.executable, "-m", "charis.windows_desktop", str(self.state)]

    def batch(self, *commands):
        lines = "".join(json.dumps({"command": name, "args": args}) + "\n" for name, args in commands)
        result = subprocess.run(self.command, input=lines, capture_output=True, text=True,
                                timeout=15, check=True)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_detach_complete_and_reopen(self):
        self.batch(("new", {"objective": "Scripted test"}), ("run", {"task_id": 1, "script": "slow"}))
        status, history = self.batch(("status", {}), ("events", {"task_id": 1}))
        self.assertEqual(status["result"][0]["state"], "waiting")
        kinds = [event["kind"] for event in history["result"]["events"]]
        self.assertIn("stream", kinds)
        self.assertEqual(kinds.count("answered"), 1)

    def test_cancel_and_restrict_commands(self):
        created, run, cancelled, forbidden = self.batch(
            ("new", {"objective": "Scripted test"}), ("run", {"task_id": 1, "script": "slow"}),
            ("cancel", {"task_id": 1}), ("invite", {}))
        self.assertEqual(created["result"], 1)
        self.assertEqual(run["result"]["state"], "running")
        self.assertEqual(cancelled["result"]["state"], "cancelled")
        self.assertIn("error", forbidden)
        events = self.batch(("events", {"task_id": 1}))[0]["result"]["events"]
        self.assertNotIn("answered", [event["kind"] for event in events])

    def test_exclusive_writer_and_link_rejection(self):
        from charis.store import Store, StoreError
        with Store(self.state):
            result = subprocess.run(self.command, input="", capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Another Charis Core", result.stderr)
        os.link(self.state / "charis.sqlite3", self.state / "alias")
        with self.assertRaises(StoreError), Store(self.state):
            self.fail("Hard-linked database accepted")

    def test_local_setup_and_placement_boundary(self):
        from tests.test_local_provider import FixtureServer
        engine = FixtureServer()
        self.addCleanup(engine.close)
        config = {"endpoint": engine.endpoint, "model": "fixture-small"}
        blocked, configured, duplicate, created, denied, demo, selected, run = self.batch(
            ("local_models", {"endpoint": "http://192.0.2.1:8080/v1"}),
            ("local_setup", config), ("local_setup", config),
            ("new", {"objective": "Never send this text to a demo adapter"}),
            ("configure", {"task_id": 1, "provider": "local-openai", "device": "local", "model": "fixture-small"}),
            ("new_demo", {"fixture_id": "storage"}),
            ("configure", {"task_id": 2, "provider": "local-openai", "device": "local", "model": "fixture-small"}),
            ("run", {"task_id": 2}))
        self.assertIn("error", blocked)
        self.assertTrue(configured["result"]["configured"])
        self.assertIn("error", duplicate)
        self.assertIn("error", denied)
        self.assertEqual(selected["result"]["provider"], "local-openai")
        self.assertEqual(run["result"]["admission"], "dispatched")
        self.assertEqual(len([r for r in engine.requests if r[0] == "POST"]), 1)
        self.assertNotIn("Never send", str(engine.requests))

    def test_private_export_and_stop_with_connected_relay(self):
        from charis.relay import Relay, join
        from charis.relay_files import directory, read_json
        from charis.service import CoreService
        from charis.store import Store, StoreError
        from charis.windows_desktop import dispatch
        from tests.test_mesh import MemoryVault, until
        from tests.test_local_provider import FixtureServer

        async def exercise(service):
            async def call(command, **args):
                return await dispatch(service, {"command": command, "args": args})

            self.assertFalse((await call("mesh_status"))["active"])
            with self.assertRaises(StoreError):
                await call("mesh_start", host="0.0.0.0", port=0)
            await call("mesh_start", host="127.0.0.1", port=0)
            invite = self.state.parent / "invite.json"
            exported = await call("export_invite", path=str(invite))
            self.assertEqual(set(exported), {"expires_at"})
            with self.assertRaises(StoreError):
                await call("export_invite", path=str(invite))
            with self.assertRaises(StoreError):
                await call("export_invite", path=r"\\server\share\invite.json")
            state = directory(self.state.parent / "Relay")
            peer = await join(state, read_json(invite), "127.0.0.1", "Test", engine.endpoint,
                              "fixture-small", service.mesh.vault)
            with self.assertRaises(StoreError):
                await call("approve_device", device=peer["device"], fingerprint="0" * 64)
            await call("approve_device", device=peer["device"], fingerprint=peer["fingerprint"])
            relay = Relay(state, service.mesh.vault)
            task = asyncio.create_task(relay.session())
            try:
                await until(lambda: service.mesh.peers)
                self.assertTrue((await call("desktop_status"))["listening"])
                result = await asyncio.wait_for(call("mesh_stop"), 5)
                self.assertFalse(result["active"])
                self.assertFalse((await call("devices"))[0]["connected"])
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                relay.db.close()
                await service.mesh.close()

        engine = FixtureServer()
        self.addCleanup(engine.close)
        with Store(self.state) as store:
            asyncio.run(exercise(CoreService(store, vault=MemoryVault())))
