"""Private admission is host-owned; native kernel tests are explicitly opt-in."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from charis.macos_containment import Worker, clean_environment, policy
from charis.service import CoreService
from charis.store import Store, StoreError


class PrivateAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_inventory_claims_cannot_authorize_main_or_reviewer(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task = service.core.new("PRIVATE_CANARY")
            for name in ("local-openai", "relay:unverified-device", "unknown-adapter"):
                service.registry.entries[name] = {**service.registry.entries["scripted"],
                    "provider": name, "synthetic_only": False, "containment": "verified"}
                placement = dict(provider=name, model="scripted-v1", device="local")
                for command in ("configure", "configure_reviewer"):
                    with self.subTest(provider=name, command=command), self.assertRaises(StoreError):
                        service.dispatch(command, dict(task_id=task, **placement))
                inventory = next(row for row in service.registry.inventory() if row["provider"] == name)
                self.assertTrue(inventory["synthetic_only"])
                self.assertEqual(inventory["containment"], "unverified")
            self.assertEqual(service.core.chat(task)["session"]["provider"], "scripted")

    async def test_dispatch_rechecks_private_gate_before_charge_or_network(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            service = CoreService(store)
            task = service.core.new("PRIVATE_CANARY")
            # Simulate an old placement persisted by a future/older client.
            service.core.configure(task, "local-openai", "fixture", "local")
            service.registry.entries["local-openai"] = {**service.registry.entries["scripted"],
                "provider": "local-openai", "model": "fixture", "synthetic_only": False}
            with self.assertRaises(StoreError):
                service.dispatch("run", {"task_id": task})
            self.assertEqual(service.core.show(task)["requests"], [])
            self.assertEqual(service.core.show(task)["queue"], [])
            queue_id = service.core.enqueue(task, "run")
            service.pump()
            self.assertEqual(service.core.queue_status(queue_id)["queue"]["reason"], "admission_rejected")
            self.assertEqual(service.core.show(task)["requests"], [])
            self.assertFalse(service.jobs)

    @unittest.skipIf(os.name == "nt", "Windows filenames cannot contain newlines")
    def test_policy_rejects_injection_and_environment_is_fixed(self):
        with tempfile.TemporaryDirectory() as directory:
            malicious = Path(directory) / 'file\n(allow default)'
            malicious.touch()
            with self.assertRaises(ValueError):
                policy([malicious], [malicious])
        self.assertEqual(set(clean_environment()), {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL"})


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("CHARIS_NATIVE_CONTAINMENT_TESTS") == "1",
                     "Opt-in macOS kernel containment tests")
class NativeWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="charis-native-tests-", dir="/private/tmp")
        cls.probe = Path(cls.directory.name) / "probe"
        source = Path(__file__).resolve().parents[1] / "scripts/containment-probe.c"
        subprocess.run(["/usr/bin/clang", "-Wno-deprecated-declarations", str(source), "-framework", "Security",
                        "-framework", "CoreFoundation", "-o", str(cls.probe)], check=True)
        cls.profile = policy([cls.probe], [cls.probe])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_private_pipe_roundtrip_and_input_boundary(self):
        payload = b"x" * 65536
        self.assertEqual(Worker(self.profile, [str(self.probe), "--echo"]).communicate(payload), payload)
        with self.assertRaises(RuntimeError):
            # The sleeper emits only its PID, so this failure cannot be caused
            # by the output cap: it proves the framed-input limit itself.
            Worker(self.profile, [str(self.probe), "--hang"]).communicate(payload + b"xxxxx")

    def test_output_overflow_fails_without_unbounded_capture(self):
        with self.assertRaises(RuntimeError):
            Worker(self.profile, [str(self.probe), "--flood"]).communicate()

    def test_timeout_reaps_worker(self):
        worker = Worker(self.profile, [str(self.probe), "--hang"])
        pid = int(worker.process.stdout.readline())
        with self.assertRaises(subprocess.TimeoutExpired):
            worker.communicate(timeout=0.1)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_cancellation_before_or_during_launch_reaps_guardian(self):
        worker = Worker(self.profile, [str(self.probe), "--hang"])
        worker.close()
        self.assertIsNotNone(worker.process.returncode)

    def test_lifetime_pipe_above_worker_descriptor_limit_is_not_inherited(self):
        import json
        descriptors = []
        try:
            for _ in range(80):
                descriptor = os.open(self.probe, os.O_RDONLY)
                os.set_inheritable(descriptor, True)
                descriptors.append(descriptor)
            argv = [str(self.probe), str(self.probe), str(self.probe), str(self.probe), str(self.probe),
                    "1", "127.0.0.1", "1", "nonexistent-synthetic-key"]
            observed = json.loads(Worker(self.profile, argv).communicate(timeout=10))
            self.assertEqual(observed["descriptors"], 0)
        finally:
            for descriptor in descriptors:
                os.close(descriptor)

    def test_guardian_setup_failure_reaps_already_spawned_worker(self):
        # Inject a host selector failure in an isolated guardian process, after
        # real sandboxed spawn. Never lower the test runner's own resource caps.
        code = '''
import sys
sys.path.insert(0, sys.argv[1])
from charis import worker_guardian as guard
original = guard.subprocess.Popen
def record(*args, **kwargs):
    child = original(*args, **kwargs)
    print(child.pid, flush=True)
    return child
def unavailable():
    raise OSError("synthetic selector exhaustion")
guard.subprocess.Popen = record
guard.selectors.DefaultSelector = unavailable
sys.argv = [sys.argv[0], *sys.argv[2:]]
guard.main()
'''
        read_fd, write_fd = os.pipe()
        try:
            result = subprocess.run([sys.executable, "-I", "-c", code,
                str(Path(__file__).resolve().parents[1]), str(read_fd), "/", self.profile,
                str(self.probe), "--hang"], pass_fds=(read_fd,), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            pid = int(result.stdout.strip())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        finally:
            os.close(read_fd); os.close(write_fd)
