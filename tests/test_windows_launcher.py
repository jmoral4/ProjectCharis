import importlib.util
from contextlib import nullcontext
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / "scripts/windows-relay.py"
spec = importlib.util.spec_from_file_location("windows_relay", script)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class LauncherTests(unittest.TestCase):
    def test_check_hashes_bytes_without_executing_them(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = Path(directory) / "test agent.pyz"
            data = b"synthetic inert file, not a zipapp"
            agent.write_bytes(data)
            args = [str(script), "--agent", str(agent), "check", "--model", "demo"]
            with patch.object(sys, "argv", args), patch.object(launcher, "inventory", return_value={}), \
                    patch.object(launcher, "openssl", return_value=b"test") as openssl, \
                    patch.object(launcher.subprocess, "Popen", side_effect=AssertionError("executed package")), \
                    patch.object(sys, "stdout", io.StringIO()) as output:
                self.assertEqual(launcher.main(), 0)
                openssl.assert_called_once_with("version")
                self.assertEqual(json.loads(output.getvalue())["agent_sha256"], hashlib.sha256(data).hexdigest())
                args.append("--provider-only")
                agent.unlink()
                output.seek(0)
                output.truncate()
                with patch.object(Path, "resolve", side_effect=AssertionError("resolved agent")):
                    self.assertEqual(launcher.main(), 0)
                    self.assertIsNone(json.loads(output.getvalue())["agent_sha256"])

    def test_inventory_is_exact_and_loopback_only(self):
        with patch.object(launcher.http.client, "HTTPConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({
                "models": [{"name": "demo:8b", "digest": "test", "other": "ignored"}]
            }).encode()
            info = launcher.inventory(11435, "demo:8b")
            connect.assert_called_once_with("127.0.0.1", 11435, timeout=5)
            conn.request.assert_called_once_with("GET", "/api/ps")
            self.assertEqual(info["digest"], "test")
            self.assertNotIn("other", info)
            with self.assertRaises(ValueError):
                launcher.inventory(11435, "demo")
            response.status = 302
            with self.assertRaises(ValueError):
                launcher.inventory(11435, "demo:8b")
            response.status = 200
            response.read.return_value = b" " * 1048577
            with self.assertRaisesRegex(ValueError, "exceeds"):
                launcher.inventory(11435, "demo:8b")
            self.assertEqual(conn.close.call_count, 4)

    def test_join_inherits_stdin_and_returns_agent_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = Path(directory) / "test agent.pyz"
            agent.touch()
            args = ["--state-dir", "test state", "join", "--label", "RTX desktop"]
            with patch.object(sys, "argv", [str(script), "--agent", str(agent), *args]), \
                    patch.object(launcher.runpy, "run_path", return_value={
                        "verified_archive": lambda path: nullcontext(),
                        "interpreter": lambda: str(Path(sys.executable).resolve())}), \
                    patch.object(launcher.subprocess, "call", return_value=7) as run:
                self.assertEqual(launcher.main(), 7)
                run.assert_called_once_with([str(Path(sys.executable).resolve()), "-I", "-S", str(agent.absolute()), *args])

    def test_missing_package_fails_before_join(self):
        with tempfile.TemporaryDirectory() as directory:
            args = [str(script), "--agent", str(Path(directory) / "missing.pyz"), "join"]
            with patch.object(sys, "argv", args), patch.object(sys, "stderr", io.StringIO()), \
                    self.assertRaises(SystemExit) as error:
                launcher.main()
            self.assertEqual(error.exception.code, 2)
