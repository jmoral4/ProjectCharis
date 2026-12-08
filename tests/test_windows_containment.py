"""Historical classification and optional confined MSVC lifecycle fixture; no model or network."""
import hashlib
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
