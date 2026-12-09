import asyncio
import json
import os
from pathlib import Path
import shutil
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

    def test_isolated_bootstrap_binds_only_the_bundled_package(self):
        source = Path(__file__).resolve().parents[1]
        bundle = self.state.parent / "Desktop build"
        bundle.mkdir()
        entry = bundle / "core_bootstrap.py"
        shutil.copyfile(source / "desktop/windows/core_bootstrap.py", entry)
        # A real checkout is present in both ambient locations. Missing bundle
        # files must fail, never silently select that checkout.
        options = dict(cwd=source, env={**os.environ, "PYTHONPATH": str(source)},
                       input="", capture_output=True, text=True, timeout=15)
        isolated = [sys.executable, "-I", "-S", "-B"]
        missing = subprocess.run([*isolated, entry, self.state], **options)
        self.assertNotEqual(missing.returncode, 0)
        self.assertFalse(self.state.exists())
        shutil.copytree(source / "charis", bundle / "charis", ignore=shutil.ignore_patterns("__pycache__"))
        probe = ("import runpy, sys\n"
                 "search = sys.path.copy()\n"
                 "runpy.run_path(sys.argv.pop(1), run_name='__main__')\n"
                 "assert sys.path == search\n"
                 "print(sys.modules['charis'].__file__)\n")
        result = subprocess.run([*isolated, "-c", probe, entry, self.state], check=True, **options)
        # The runner may expose TEMP through an 8.3 alias. Match the bootstrap's
        # canonical bundle root while still requiring this exact package path.
        self.assertEqual(Path(result.stdout.strip()), bundle.resolve(strict=True) / "charis" / "__init__.py")
        self.assertTrue((self.state / "core.lock").is_file())

    def test_quit_pauses_work_and_ignores_later_commands(self):
        bad, created, running, stopped = self.batch(
            ("shutdown", {"pid": 123}), ("new", {"objective": "Synthetic"}),
            ("run", {"task_id": 1, "script": "slow"}), ("shutdown", {}),
            ("new", {"objective": "Must never run"}))
        self.assertIn("error", bad)
        self.assertEqual(created["result"], 1)
        self.assertEqual(running["result"]["state"], "running")
        self.assertEqual(stopped["result"], {"stopping": True})
        status, events = self.batch(("status", {}), ("events", {"task_id": 1}))
        self.assertEqual([row["state"] for row in status["result"]], ["paused"])
        self.assertNotIn("answered", [event["kind"] for event in events["result"]["events"]])

    def test_detach_complete_and_reopen(self):
        self.batch(("new", {"objective": "Scripted test"}), ("run", {"task_id": 1, "script": "slow"}))
        status, history = self.batch(("status", {}), ("events", {"task_id": 1}))
        self.assertEqual(status["result"][0]["state"], "waiting")
        kinds = [event["kind"] for event in history["result"]["events"]]
        self.assertIn("stream", kinds)
        self.assertEqual(kinds.count("answered"), 1)

    def test_internal_failure_closes_owner_channel_without_success(self):
        from io import BytesIO
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock, patch
        from charis.store import StoreError
        from charis import windows_desktop

        for stage in ("read", "dispatch"):
            with self.subTest(stage=stage):
                service = SimpleNamespace(failed=False, jobs={}, core=Mock(), inventory_loop=AsyncMock(),
                                          mesh=SimpleNamespace(close=AsyncMock()))
                def read(limit):
                    service.failed = stage == "read"
                    return b'{"command":"desktop_status","args":{}}\n'
                def dispatch(*args):
                    service.failed = True
                    return {"working": False}
                stdin = SimpleNamespace(buffer=SimpleNamespace(readline=read))
                stdout = SimpleNamespace(buffer=BytesIO())
                with patch.object(windows_desktop.sys, "stdin", stdin), patch.object(windows_desktop.sys, "stdout", stdout), \
                     patch.object(windows_desktop, "dispatch", new_callable=AsyncMock, side_effect=dispatch) as command:
                    with self.assertRaisesRegex(StoreError, "internal or storage failure"):
                        asyncio.run(windows_desktop.serve(service))
                self.assertEqual(command.await_count, int(stage == "dispatch"))
                self.assertEqual(stdout.buffer.getvalue(), b"")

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

    def test_withdraw_from_desktop_preserves_active_turn(self):
        created, run, pending, withdrawn, denied = self.batch(
            ("new", {"objective": "Keep the active turn"}),
            ("run", {"task_id": 1, "script": "slow"}),
            ("ask", {"task_id": 1, "question": "Withdraw this question"}),
            ("withdraw_queue", {"queue_id": 2}), ("withdraw_queue", {"queue_id": 1}))
        self.assertEqual(pending["result"]["admission"], "pending")
        self.assertEqual(withdrawn["result"]["queue"]["state"], "cancelled")
        self.assertIn("pending follow-up", denied["error"])
        status = self.batch(("status", {"task_id": created["result"]}))[0]["result"]
        self.assertEqual((status["state"], status["remaining_calls"], status["queued_count"]), ("waiting", 11, 0))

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
