"""Denial classification and optional MSVC fixtures. No model or LAN required."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from charis import windows_contained as cpu

ROOT = Path(__file__).resolve().parents[1]
module = runpy.run_path(str(ROOT / "scripts/validate-windows-containment.py"))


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

    def test_missing_control_identity_cannot_pass(self):
        self.control.pop("container")
        self.assertEqual(set(self.classify().values()), {"unverified"})

    def test_diagnostic_record_is_exact(self):
        raw = json.dumps(self.worker)
        parse = module["parse_observation"]
        self.assertEqual(parse(raw), self.worker)
        for bad in (raw[:-1] + ', "container": 1}', "[]", "{}", raw + raw,
                    json.dumps(dict(self.worker, unexpected=0)),
                    json.dumps(dict(self.worker, container=True)),
                    json.dumps(dict(self.worker, credentials=-1))):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_peer_requires_explicit_private_ipv4_and_port(self):
        parse = module["lan_peer"]
        self.assertEqual(parse("10.0.0.2:4321"), ("10.0.0.2", 4321))
        for bad in ("localhost:80", "127.0.0.1:22", "8.8.8.8:443", "10.0.0.2:65536",
                    "10.0.0.2:0", "10.0.0.2", "169.254.169.254:80"):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_existing_report_prevents_execution(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cpu, "inspect") as inspect:
            path = Path(tmp) / "previous.json"
            path.write_bytes(b"previous")
            with self.assertRaises(FileExistsError):
                module["validate_adapter"](type("Args", (), {"report": path})())
            inspect.assert_not_called()
            self.assertEqual(path.read_bytes(), b"previous")

    @unittest.skipUnless(os.name == "nt", "Windows startup handles")
    def test_stalled_control_killed_before_reading_output(self):
        with patch.object(subprocess, "Popen") as launch, patch.object(cpu, "environment", return_value={}):
            host = launch.return_value.__enter__.return_value
            host.wait.side_effect = [subprocess.TimeoutExpired("fixture", 60), 1]
            host.poll.return_value = None
            with self.assertRaises(subprocess.TimeoutExpired):
                module["observe"](ROOT, None, b"fixture", [])
            host.kill.assert_called_once_with()
            host.stdout.read.assert_not_called()
            self.assertEqual(host.wait.call_count, 2)

    def test_instruction_tokenization_contract(self):
        windows = os.name == "nt"
        compiler = shutil.which("cl" if windows else "c++")
        if not compiler or (windows and os.environ.get("VSCMD_ARG_TGT_ARCH") != "x64"):
            self.skipTest("requires a configured C++17 compiler")
        source = str(ROOT / "tests/fixtures/instruction_test.cpp")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / ("instruction-test.exe" if windows else "instruction-test")
            args = (["/nologo", "/std:c++17", "/W4", "/WX", "/EHsc", source, f"/Fe:{exe}"]
                    if windows else ["-std=c++17", "-Wall", "-Werror", source, "-o", str(exe)])
            subprocess.run([compiler, *args], cwd=tmp, check=True, timeout=60)
            subprocess.run([exe], cwd=tmp, check=True, timeout=5)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("VSCMD_ARG_TGT_ARCH") == "x64" and shutil.which("cl"),
                         "requires x64 MSVC developer prompt")
    def test_confined_max_frame_and_job_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            for name, source in [("worker", ROOT / "windows/worker.cpp"),
                                 ("engine", ROOT / "tests/fixtures/windows_pipe_engine.cpp")]:
                subprocess.run([shutil.which("cl"), "/nologo", "/std:c++17", "/W4", "/WX", "/O2", "/MT", "/EHsc",
                                str(source), f"/Fe:{name}.exe", "/link", "/DEPENDENTLOADFLAG:0x800", "advapi32.lib"],
                               cwd=build, check=True, timeout=60)
            (build / "cpu").mkdir()
            model = build / "placeholder"
            for path in cpu.source_files(build, model).values():
                if path.suffix != ".exe":
                    path.write_bytes(b"fixture")
            with patch.object(cpu, "WEIGHTS", hashlib.sha256(b"fixture").hexdigest()):
                endpoint = cpu.PREFIX + cpu.fingerprint(cpu.inspect(build, model))
                with cpu.managed(build, model, endpoint) as adapter:
                    cancel = threading.Event()
                    with adapter.request_runtime("max-frame", cancel) as name, subprocess.Popen(
                            [adapter.runtime / "worker.exe", "--pipe", name], cwd=adapter.runtime,
                            env=cpu.environment(), stdin=-1, stdout=-1, stderr=-1) as host:
                        try:
                            host.stdin.write((65536).to_bytes(4, "little") + b"x" * 65536)
                            host.stdin.flush()
                            code = host.wait(timeout=10)
                            self.assertEqual(code, 0, host.stderr.read(512))
                            self.assertEqual(host.stdout.read(3), b"42")
                        finally:
                            if host.poll() is None:
                                host.kill()
                                host.wait()
                    for mode in ("cancellation", "host_death"):
                        with adapter.request_runtime(mode, cancel) as name:
                            observed = module["engine"](adapter.runtime, name, mode)
                            self.assertEqual(observed["status"], "pass", observed["detail"])
