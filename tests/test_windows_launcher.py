import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipapp


script = Path(__file__).resolve().parents[1] / "scripts/windows-relay.py"
spec = importlib.util.spec_from_file_location("windows_relay", script)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class LauncherTests(unittest.TestCase):
    def test_check_runs_packaged_help_and_reports_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "source"
            folder.mkdir()
            (folder / "__main__.py").write_text(
                "import sys\nraise SystemExit(sys.argv[1:] != ['--help'])\n")
            agent = Path(directory) / "test agent.pyz"
            zipapp.create_archive(folder, agent)
            args = [str(script), "--agent", str(agent), "check", "--model", "demo"]
            with patch.object(sys, "argv", args), patch.object(launcher, "inventory", return_value={}), \
                    patch.object(launcher.shutil, "which", return_value=sys.executable), \
                    patch.object(launcher.subprocess, "check_output", return_value="test"), \
                    patch.object(sys, "stdout", io.StringIO()) as output:
                self.assertEqual(launcher.main(), 0)
                self.assertEqual(len(json.loads(output.getvalue())["agent_sha256"]), 64)
                args.append("--provider-only")
                agent.unlink()
                output.seek(0)
                output.truncate()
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
                    patch.object(launcher.subprocess, "call", return_value=7) as run:
                self.assertEqual(launcher.main(), 7)
                self.assertEqual(run.call_args.args[0], [sys.executable, "-I", str(agent.resolve()), *args])
                self.assertEqual(set(run.call_args.kwargs), {"env"})

    def test_missing_package_fails_before_join(self):
        with tempfile.TemporaryDirectory() as directory:
            args = [str(script), "--agent", str(Path(directory) / "missing.pyz"), "join"]
            with patch.object(sys, "argv", args), patch.object(sys, "stderr", io.StringIO()), \
                    self.assertRaises(SystemExit) as error:
                launcher.main()
            self.assertEqual(error.exception.code, 2)
