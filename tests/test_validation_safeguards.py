import asyncio
from contextlib import ExitStack, closing
import importlib.util
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from charis.errors import StoreError
from charis.relay_files import directory, save_json
from scripts.validation_support import review_state


def load(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


class ValidationSafeguards(unittest.TestCase):
    def test_changed_disclosure_stops_without_sending_a_decision(self):
        command = Mock(side_effect=[{"state": "blocked"},
            {"delegation": {"state": "approval", "criteria": "changed synthetic criteria"}}])
        with self.assertRaisesRegex(RuntimeError, "explicit disclosure approval"):
            review_state(command, 7)
        self.assertEqual(command.call_args_list, [call("status", task_id=7), call("review", task_id=7)])

    def test_local_runners_stop_core_and_attempt_every_key_on_cleanup_error(self):
        for name in ("validate-delegation", "validate-relay"):
            with self.subTest(name=name), TemporaryDirectory() as temp, ExitStack() as patches:
                runner = load(name)
                patches.enter_context(patch.object(runner.tempfile, "TemporaryDirectory",
                    side_effect=lambda **_: TemporaryDirectory(dir=temp)))
                patches.enter_context(patch.object(runner.runpy, "run_path", return_value={"engine_info": Mock()}))
                patches.enter_context(patch.object(runner, "LocalProvider"))
                vault = patches.enter_context(patch.object(runner, "KeyVault")).return_value
                core = patches.enter_context(patch.object(runner, "CoreProcess")).return_value
                core.process = None
                core.stop.side_effect = RuntimeError("synthetic stop failure")
                patches.enter_context(patch.object(runner, "initialize", return_value={"key": "server", "ca_key": "ca"}))
                patches.enter_context(patch.object(runner, "join", new=AsyncMock(return_value={
                    "device": "synthetic", "fingerprint": "synthetic"})))
                patches.enter_context(patch.object(runner, "read_json", return_value={"key": "relay"}))

                def command(_, name, fields):
                    if name == "inventory":
                        return [{"provider": "local-openai", "ready": True, "roles": ["main"]}]
                    if name == "invite":
                        return {}
                    raise RuntimeError("synthetic stop before approval")

                patches.enter_context(patch.object(runner, "call", side_effect=command))
                vault.delete.side_effect = [StoreError("cannot remove fixture key"), None, None]
                with self.assertRaisesRegex(StoreError, "cannot remove fixture key"):
                    runner.exercise(SimpleNamespace(model="fixture", endpoint="synthetic"), {})
                core.stop.assert_called_once_with()
                self.assertEqual(vault.delete.call_args_list, [call("relay"), call("ca"), call("server")])


class SmokeCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_reaps_process_closes_mesh_and_retires_test_pairing(self):
        runner = load("smoke-windows-relay")
        with TemporaryDirectory() as temp, closing(sqlite3.connect(":memory:")) as db, ExitStack() as patches:
            root = Path(temp)
            state = directory(root / "agent")
            server = Mock(returncode=None)
            server.wait = AsyncMock(side_effect=[TimeoutError(), 0])
            mesh = Mock(start=AsyncMock(), close=AsyncMock())
            mesh.devices.side_effect = [[], [{"state": "pending"}], [{"connected": False}]]
            def synthetic_mesh(service, vault):
                self.assertIsInstance(vault, runner.MemoryVault)
                service.registry.entries["relay:fixture"] = {"model": "fixture", "loaded": False,
                    "roles": ["answer", "main", "reviewer"], "synthetic_only": True, "context_tokens": 0}
                service.pump()
                return mesh
            mesh.invite.return_value = {"fingerprint": "fixture"}
            patches.enter_context(patch.object(runner, "Mesh", side_effect=synthetic_mesh))
            patches.enter_context(patch.object(runner.shutil, "copyfile"))
            patches.enter_context(patch.object(runner, "initialize"))
            patches.enter_context(patch("builtins.print"))
            vault = patches.enter_context(patch.object(runner, "KeyVault"))
            actions = []
            def spawn(*argv, **kwargs):
                action = argv[5]
                actions.append(action)
                if action == "serve":
                    return server
                rejected = actions == ["join"]
                if action == "join" and not rejected:
                    save_json(state / "relay.json", {"key": "synthetic-test-id"})
                if action == "disconnect":
                    (state / "relay.json").unlink()
                return Mock(returncode=int(rejected),
                    communicate=AsyncMock(return_value=(b'{"device":"fixture","fingerprint":"fixture"}', None)))
            patches.enter_context(patch.object(asyncio, "create_subprocess_exec", AsyncMock(side_effect=spawn)))
            with self.assertRaises(TimeoutError):
                await runner.smoke(root, db, SimpleNamespace(contained=None, port=11434, model="fixture", loaded=False))
            server.kill.assert_called_once_with()
            self.assertEqual(server.wait.await_count, 2)
            mesh.close.assert_awaited_once()
            self.assertEqual(actions, ["join", "join", "status", "serve", "disconnect"])
            self.assertFalse((state / "relay.json").exists())
            vault.assert_not_called()
