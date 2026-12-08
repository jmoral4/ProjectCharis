"""Private admission is host-owned; native kernel tests are explicitly opt-in."""
from dataclasses import replace
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from charis import macos_containment as mac, worker_guardian
from charis.macos_containment import Launch, Worker, clean_environment, policy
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

    @unittest.skipUnless(os.name == "posix", "POSIX filename and macOS policy")
    def test_policy_rejects_injection_and_environment_is_fixed(self):
        with tempfile.TemporaryDirectory() as directory:
            malicious = Path(directory) / 'file\n(allow default)'
            malicious.touch()
            with self.assertRaises(ValueError):
                policy([malicious], [malicious])
        self.assertEqual(set(clean_environment()), {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL"})


class MacLaunchContractTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(sys, "path", sys.path.copy()):
            cls.validator = runpy.run_path(str(cls.root / "scripts" / "validate-macos-containment.py"))

    def test_policy_requires_files_and_scopes_metadata_sysctls_and_exec(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "engine"
            path.touch()
            with self.assertRaises(ValueError):
                policy([path], [])
            with self.assertRaises(ValueError):
                policy([directory], [path])
            profile = policy([], [path])
            self.assertIn(f"(allow process-exec (literal {json.dumps(str(path))}))", profile)
            self.assertNotIn("(allow sysctl-read)", profile)
            self.assertNotIn("(allow file-read-metadata)", profile)
            self.assertIn('(allow file-read-data (literal "/"))', profile)
            self.assertNotIn('(subpath "/")', profile)
            self.assertNotIn(f"(subpath {json.dumps(str(path.parent))})", profile)

    def test_runtime_files_require_named_cpu_libraries_and_ignore_extras(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            required = {"libllama.dylib", "libggml.dylib", "libggml-cpu.dylib", "libggml-base.dylib"}
            for name in required | {"libggml-metal.dylib", "libggml-rpc.dylib", "unrelated.dylib"}:
                (root / name).touch()
            select = self.validator["runtime_files"]
            self.assertEqual({Path(p).name for p in select(root)}, required)
            with mock.patch.object(Path, "resolve", return_value=root / "libggml-rpc.dylib"):
                with self.assertRaisesRegex(ValueError, "Unexpected CPU runtime library"):
                    select(root)
            (root / "libllama.dylib").unlink()
            with self.assertRaises(FileNotFoundError):
                select(root)

    def test_terminal_requires_distinct_before_and_after_controls(self):
        archived = self.root / "docs" / "evidence" / "2026-12-08-containment" / "macos-native.json"
        obs = json.loads(archived.read_bytes())["observations"]
        before, confined, after = obs["control"], obs["confined"], obs["control_after"]
        evaluate = self.validator["observation_results"]
        rows = evaluate(before, confined, after)
        self.assertEqual(rows["descriptors"]["status"], "pass")
        self.assertEqual(rows["terminal"]["status"], "unverified")
        rows = evaluate(dict(before, terminal=1), confined, dict(after, terminal=1, spawn=0, descriptors=0))
        self.assertEqual(rows["terminal"]["status"], "pass")
        self.assertEqual(rows["descriptors"]["status"], "unverified")
        self.assertEqual(rows["descendants"]["status"], "unverified")
        self.assertEqual(evaluate(before, dict(confined, terminal=1), after)["terminal"]["status"], "fail")
        incomplete = dict(after)
        del incomplete["descriptors"]
        self.assertEqual(evaluate(before, confined, incomplete)["descriptors"]["status"], "unverified")

    def test_inference_only_never_dispatches_host_controls_or_reports_unmatched_output(self):
        main = self.validator["main"]
        temporary = tempfile.TemporaryDirectory
        with temporary() as directory:
            root = Path(directory).resolve()
            engine, model, output = (root / n for n in ("engine", "model", "report.json"))
            for path in (engine, model, *(root / (n + ".dylib") for n in (
                    "libllama", "libggml", "libggml-base", "libggml-cpu"))):
                path.touch()
            argv = ["validator", "--inference-only", "--runtime", str(root), "--model", str(model),
                    "--engine", str(engine), "--output", str(output)]
            worker = mock.Mock()
            reference = mac.Snapshot((str(engine),), str(root), "test profile", {"measurement": "fixture"})
            with (mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "platform", "darwin"),
                  mock.patch.object(tempfile, "TemporaryDirectory", side_effect=lambda **kw: temporary(dir=root)),
                  mock.patch.object(Path, "symlink_to"), mock.patch.object(Launch, "snapshot", return_value=reference),
                  mock.patch.dict(main.__globals__, Worker=worker),
                  mock.patch.object(subprocess, "run", side_effect=AssertionError("unexpected control process")),
                  mock.patch.object(main.__globals__["socket"], "socket", side_effect=AssertionError("unexpected listener")),
                  mock.patch("builtins.print")):
                for answer, expected in ((b"42", 0), (b"unmatched fixture", 1)):
                    worker.return_value.communicate.return_value = answer
                    self.assertEqual(main(), expected)
                    report = json.loads(output.read_bytes())
                    self.assertEqual(report["scope"], "inference_only")
                    self.assertIs(report["private_eligible"], False)
                    self.assertEqual(set(report["probes"]), {"inference"})
                    self.assertEqual(report.get("synthetic_answer"), "42" if expected == 0 else None)

    def test_changed_material_and_configuration_refused_before_spawn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            engine, library, model = (root / name for name in ("engine", "lib", "weights"))
            for path in (engine, library, model):
                path.write_bytes(b"version one")
            launch = Launch((str(engine),), (str(library),), str(model), str(root), 10)
            real_digest = mac.digest
            with (mock.patch.object(mac.sys, "platform", "darwin"),
                  mock.patch.object(mac.platform, "platform", return_value="fixture"),
                  mock.patch.object(mac.platform, "mac_ver", return_value=("fixture", (), "")),
                  mock.patch.object(mac, "digest", side_effect=lambda p:
                      "sandbox fixture" if p == "/usr/bin/sandbox-exec" else real_digest(p)),
                  mock.patch.object(mac.subprocess, "Popen") as spawn):
                baseline = launch.binding()
                for path in (engine, library, model):
                    with self.subTest(path=path):
                        path.write_bytes(b"version two")
                        with self.assertRaisesRegex(RuntimeError, "measurement"):
                            Worker(launch, baseline)
                        path.write_bytes(b"version one")
                for changed in (replace(launch, argv=(*launch.argv, "different")),
                                replace(launch, timeout=1), replace(launch, cwd=str(root.parent))):
                    with self.assertRaisesRegex(RuntimeError, "measurement"):
                        Worker(changed, baseline)
                spawn.assert_not_called()
                with self.assertRaises(ValueError):
                    replace(launch, timeout=float("nan")).binding()

    def test_owner_hides_policy_and_escalates_only_to_owned_group(self):
        launch = mock.Mock(spec=Launch, timeout=3)
        launch.snapshot.return_value = (("engine",), "/", "synthetic policy", {"key": "value"})
        with (mock.patch.object(mac.sys, "platform", "darwin"),
              mock.patch.object(mac.subprocess, "Popen") as spawn,
              mock.patch.object(mac.os, "killpg", create=True) as kill_group,
              mock.patch.object(mac.signal, "SIGKILL", 9, create=True)):
            worker = Worker(launch, {"key": "value"})
            try:
                command = spawn.call_args.args[0]
                self.assertNotIn("synthetic policy", command)
                self.assertIn(str(worker.profile_file), command)
                self.assertEqual(worker.profile_file.read_text(), "synthetic policy")
                self.assertEqual(spawn.call_args.kwargs["env"], clean_environment())
                self.assertIs(spawn.call_args.kwargs["start_new_session"], True)
                worker.process.wait.side_effect = [subprocess.TimeoutExpired("guardian", 5), 0]
            finally:
                worker.close()
            kill_group.assert_called_once_with(worker.process.pid, 9)
            self.assertFalse(worker.profile_file.exists())
            self.assertEqual(worker.process.wait.call_count, 2)

    def test_guardian_resets_environment_and_sweeps_group_on_setup_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "policy"
            profile.touch()
            with (mock.patch.object(os, "environ", dict(os.environ, CHARIS_SYNTHETIC_SECRET="not forwarded")),
                  mock.patch.object(os, "dup", return_value=3), mock.patch.object(os, "close"),
                  mock.patch.object(os, "set_blocking"), mock.patch.object(os, "read", side_effect=BlockingIOError),
                  mock.patch.object(worker_guardian, "set_worker_limits"),
                  mock.patch.object(worker_guardian, "memory_monitor"),
                  mock.patch.object(subprocess, "Popen") as spawn,
                  mock.patch.object(worker_guardian.selectors, "DefaultSelector", side_effect=OSError("selector")),
                  mock.patch.object(sys, "argv", ["guardian", "10", "/", str(profile),
                                                  str(time.monotonic() + 10), "engine"]),
                  mock.patch.object(os, "getsid", return_value=os.getpid(), create=True),
                  mock.patch.object(os, "getpgrp", return_value=os.getpid(), create=True),
                  mock.patch.object(os, "killpg", create=True) as kill_group,
                  mock.patch.object(worker_guardian.signal, "SIGKILL", 9, create=True)):
                spawn.return_value.returncode = None
                with self.assertRaisesRegex(OSError, "selector"):
                    worker_guardian.main()
                self.assertEqual(spawn.call_args.args[0], ["/usr/bin/sandbox-exec", "-f", str(profile), "engine"])
                self.assertEqual(spawn.call_args.kwargs["env"], clean_environment())
                self.assertFalse(spawn.call_args.kwargs.get("start_new_session", False))
                spawn.return_value.kill.assert_called_once()
                spawn.return_value.wait.assert_called_once()
                kill_group.assert_called_once_with(os.getpid(), 9)

    def test_guardian_limits_do_not_raise_tighter_host_caps(self):
        resource = mock.Mock(RLIMIT_CORE=0, RLIMIT_FSIZE=1, RLIMIT_NOFILE=2, RLIMIT_CPU=3,
                             RLIMIT_AS=4, RLIM_INFINITY=-1)
        resource.getrlimit.side_effect = lambda kind: (30, 50) if kind == 3 else (-1, -1)
        with mock.patch.dict(sys.modules, resource=resource):
            worker_guardian.set_worker_limits()
        resource.setrlimit.assert_any_call(resource.RLIMIT_CPU, (30, 30))
        self.assertNotIn(mock.call(resource.RLIMIT_AS, mock.ANY), resource.setrlimit.call_args_list)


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

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def worker(self, *args):
        launch = Launch((str(self.probe), *args))
        return Worker(launch, launch.binding())

    def test_private_pipe_roundtrip_and_input_boundary(self):
        payload = b"x" * 65536
        self.assertEqual(self.worker("--echo").communicate(payload), payload)
        with self.assertRaises(RuntimeError):
            # The sleeper emits only its PID, so this failure cannot be caused
            # by the output cap: it proves the framed-input limit itself.
            self.worker("--hang").communicate(payload + b"xxxxx")

    def test_output_overflow_fails_without_unbounded_capture(self):
        with self.assertRaises(RuntimeError):
            self.worker("--flood").communicate()

    def test_timeout_reaps_worker(self):
        worker = self.worker("--hang")
        self.addCleanup(worker.close)
        pid = int(worker.process.stdout.readline())
        with self.assertRaises(subprocess.TimeoutExpired):
            worker.communicate(timeout=0.1)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_cancellation_before_or_during_launch_reaps_guardian(self):
        worker = self.worker("--hang")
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
            argv = [str(self.probe), str(self.probe), str(self.probe), str(self.probe),
                    "1", "127.0.0.1", "1", "nonexistent-synthetic-key"]
            observed = json.loads(self.worker(*argv).communicate(timeout=10))
            self.assertEqual(observed["descriptors"], 0)
        finally:
            for descriptor in descriptors:
                os.close(descriptor)

    def test_guardian_setup_failure_reaps_already_spawned_worker(self):
        self.assert_guardian_reaps("selector")

    def test_guardian_reaps_on_memory_excess_or_measurement_failure(self):
        for fault in ("memory", "measurement"):
            with self.subTest(fault=fault):
                self.assert_guardian_reaps(fault)

    def assert_guardian_reaps(self, fault):
        # Inject failures in an isolated guardian after real sandboxed spawn.
        # Never lower the test runner's own resource caps.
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
fault = sys.argv[2]
if fault == "selector":
    guard.selectors.DefaultSelector = unavailable
elif fault == "memory":
    guard.MEMORY_LIMIT = 1
else:
    def unavailable_measurement(pid):
        raise OSError("synthetic libproc failure")
    guard.memory_monitor = lambda: unavailable_measurement
sys.argv = [sys.argv[0], *sys.argv[3:]]
guard.main()
'''
        read_fd, write_fd = os.pipe()
        try:
            profile = Path(self.directory.name) / "test.sb"
            profile.write_text(policy([], [self.probe]))
            result = subprocess.run([sys.executable, "-I", "-c", code,
                str(Path(__file__).resolve().parents[1]), fault, str(read_fd), "/", str(profile), str(time.monotonic() + 30),
                str(self.probe), "--hang"], pass_fds=(read_fd,), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(profile.exists())
            pid = int(result.stdout.strip())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        finally:
            os.close(read_fd); os.close(write_fd)
