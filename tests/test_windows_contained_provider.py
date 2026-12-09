"""Offline CPU Relay checks. No Windows privileges, model or network needed."""
import asyncio
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from charis import windows_contained as cpu
from charis.provider import ProviderError, OutputLimitExceeded
from charis.relay import Relay
from charis.relay_protocol import message
from charis.wire import ProtocolError, decode, encode, frame

RID = "a" * 32
PIN = "b" * 64
PAYLOAD = {"v": 1, "request_id": RID, "objective": "synthetic-test-marker",
           "input": "", "checkpoint": None}


class PipeTests(unittest.TestCase):
    def test_feature_query_uses_win32_bool_and_dword(self):
        with patch.object(cpu, "os", name="os") as platform, \
                patch.object(cpu.ctypes, "WinDLL", create=True) as dll:
            platform.name = "posix"
            self.assertFalse(cpu._has_avx2())
            dll.assert_not_called()
            platform.name = "nt"
            present = dll.return_value.IsProcessorFeaturePresent
            for result in (0, 1, 0x100):
                present.return_value = result
                self.assertEqual(cpu._has_avx2(), bool(result))
                present.assert_called_with(40)
                self.assertEqual(present.argtypes, [cpu.W.DWORD])
                self.assertIs(present.restype, cpu.W.BOOL)

    def test_one_cpu_backend_is_pinned_and_no_other_plugin_is_staged(self):
        build = Path("build")
        files = cpu.source_files(build, Path("weights"))
        expected = "ggml-cpu-haswell.dll" if cpu.AVX2 else "ggml-cpu-x64.dll"
        self.assertEqual([name for name in files if name.startswith("ggml-cpu-")], [expected])
        self.assertEqual(files[expected], build / "cpu" / expected)
        self.assertIn(expected, cpu.POLICY["backend"])
        self.assertEqual(set(files) | {"policy"}, set(cpu.RUNTIME_FILES))

    def test_direct_cancel_during_binding_is_attempt_scoped(self):
        with patch.object(cpu.Contained, "metadata", return_value=()):
            adapter = cpu.Contained(Path("fixture"), cpu.PREFIX + PIN)
        cancel = threading.Event()

        @contextmanager
        def verifying(event):
            adapter.cancel("b" * 32)
            self.assertFalse(event.is_set())
            adapter.cancel(RID)
            self.assertTrue(event.is_set())
            yield

        with patch.object(cpu, "validate_endpoint"), patch.object(adapter, "verified", verifying), \
                patch.object(cpu.subprocess, "Popen") as start:
            with self.assertRaises(ProviderError):
                adapter.verify_binding(PIN, cancel, request_id=RID)
            self.assertIsNone(adapter.active)
            start.assert_not_called()

    def test_prepare_and_launch_recheck_the_same_pin_and_environment(self):
        with patch.object(cpu.Contained, "metadata", return_value=()):
            adapter = cpu.Contained(Path("fixture"), cpu.PREFIX + PIN)
        cancel = threading.Event()
        payload = json.dumps(PAYLOAD).encode()
        def launch(expected):
            return adapter.complete_bound(payload, model=cpu.MODEL, cancel=cancel,
                                          on_chunk=None, expected=expected)
        env = {"TEMP": "verified"}
        with patch.object(cpu, "validate_endpoint"), patch.object(cpu, "environment", return_value=env), \
                patch.object(adapter, "verified", side_effect=lambda *args: nullcontext()) as verify, \
                patch.object(cpu, "profile", return_value=nullcontext("sid")) as profile, \
                patch.object(cpu, "runtime_acl"), patch.object(cpu.subprocess, "Popen") as start, \
                patch.object(cpu.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(cpu, "collect", return_value=b"42"):
            for bad in (None, PIN.upper(), PIN[:-1], "0" * 64):
                with self.assertRaises(ProviderError):
                    adapter.verify_binding(bad, cancel, request_id=RID)
                with self.assertRaises(ProviderError):
                    launch(bad)
            verify.assert_not_called()
            adapter.verify_binding(PIN, cancel, request_id=RID)
            profile.assert_not_called()
            start.assert_not_called()
            with patch.object(adapter, "verified", side_effect=ProviderError("drift")):
                with self.assertRaisesRegex(ProviderError, "drift"):
                    launch(PIN)
            self.assertIsNone(adapter.active)
            start.assert_not_called()
            self.assertEqual(json.loads(launch(PIN))["text"], "42")
            self.assertEqual(verify.call_args_list, [call(cancel), call(cancel, env)])
            self.assertIs(start.call_args.kwargs["env"], env)
            cancel.set()
            with self.assertRaises(ProviderError):
                adapter.verify_binding(PIN, cancel, request_id=RID)
            with self.assertRaises(ProviderError):
                launch(PIN)
            start.assert_called_once()

    def invoke(self, code, cancel=None, chunk=None):
        with subprocess.Popen([sys.executable, "-I", "-c", "import sys, time\n" + code],
                              stdin=-1, stdout=-1, stderr=-1) as process:
            return cpu.collect(process, b"synthetic-test-marker", cancel or threading.Event(), chunk)

    def test_frame_and_utf8_chunks_with_noisy_stderr(self):
        chunks = []
        data = self.invoke("""
n=int.from_bytes(sys.stdin.buffer.read(4),'little')
assert sys.stdin.buffer.read(n)==b'synthetic-test-marker'
assert all('synthetic-test-marker' not in arg for arg in sys.argv)
sys.stderr.buffer.write(b'x'*200000)
sys.stdout.buffer.write(bytes([226,130]))
sys.stdout.flush()
time.sleep(.05)
sys.stdout.buffer.write(bytes([172]))
""", chunk=chunks.append)
        self.assertEqual(data.decode(), "€")
        self.assertEqual("".join(chunks), "€")

    def test_limit_and_exit_fail_closed(self):
        for code in ("sys.exit(7)", "sys.stdout.buffer.write(b'x'*65537)"):
            with self.assertRaises(OutputLimitExceeded):
                self.invoke(code)
        with self.assertRaises(ProviderError):
            self.invoke("sys.exit(3)")

    def test_cancel_during_generation(self):
        cancelled = threading.Event()
        with self.assertRaises(ProviderError):
            self.invoke("print('partial',flush=True);time.sleep(20)", cancelled, lambda _: cancelled.set())
        self.assertTrue(cancelled.is_set())

    def test_reviewer_only_and_host_owned_identity(self):
        request = dict(PAYLOAD, work={"role": "reviewer", "excerpt": {"ref": "excerpt:1"}})
        cpu.prompt(json.dumps(request).encode())
        op = {"op": "answer", "text": "finding", "refs": ["excerpt:1"]}
        self.assertEqual(json.loads(cpu.answer(request, json.dumps(op).encode()))["request_id"], RID)
        for override in ({"op": "delegate"}, {"request_id": "other"}, {"refs": ["invented"]}):
            with self.assertRaises(ProviderError):
                cpu.answer(request, json.dumps({**op, **override}).encode())
        with self.assertRaises(ProtocolError):
            cpu.answer(request, b'{"op":1,"op":2}')
        with self.assertRaises(ProviderError):
            cpu.prompt(json.dumps(dict(PAYLOAD, work={"role": "main"})).encode())

    def test_binding_rejects_drift_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter = object.__new__(cpu.Contained)
            adapter.runtime = Path(tmp)
            for name in cpu.RUNTIME_FILES:
                (adapter.runtime / name).touch()
            files = {"model.gguf": cpu.WEIGHTS, "engine.exe": "initial", cpu.CPU_BACKEND: "pinned"}
            with patch.object(cpu, "os_build", return_value="a") as os_build, \
                    patch.object(cpu, "environment", return_value={"TEMP": "x"}) as env, \
                    patch.object(cpu, "hash_files", return_value=files):
                adapter.endpoint = cpu.PREFIX + cpu.fingerprint(cpu.binding(files))
                with adapter.verified(None):
                    pass
                host = {"kind": "windows-zipapp-v1", "archive_sha256": PIN, "python_sha256": PIN,
                        "python_dll_sha256": PIN}
                source = adapter.endpoint
                with patch.object(cpu, "host_binding", return_value=host), patch.object(cpu.subprocess, "Popen") as start:
                    with self.assertRaises(ProviderError), adapter.verified(None):
                        self.fail("source-only pin accepted for a package")
                    adapter.endpoint = cpu.PREFIX + cpu.fingerprint(cpu.binding(files))
                    for key in host:
                        with patch.dict(host, {key: "changed"}), self.assertRaises(ProviderError), adapter.verified(None):
                            self.fail("changed host image accepted")
                    start.assert_not_called()
                adapter.endpoint = source
                unexpected = adapter.runtime / "unexpected.txt"
                unexpected.touch()
                with self.assertRaisesRegex(ProviderError, "inventory"), adapter.verified(None):
                    self.fail("unexpected staged entry accepted")
                unexpected.unlink()
                for obj, key in ((files, "engine.exe"), (files, "model.gguf"), (files, cpu.CPU_BACKEND),
                                 (cpu.POLICY, "context"), (env.return_value, "TEMP")):
                    with patch.dict(obj, {key: "changed"}), self.assertRaises(ProviderError):
                        with adapter.verified(None):
                            self.fail("changed configuration accepted")
                os_build.return_value = "b"
                with self.assertRaises(ProviderError):
                    with adapter.verified(None):
                        self.fail("changed OS accepted")

    def test_request_profiles_are_disjoint_and_cancel_is_request_scoped(self):
        with patch.object(cpu.Contained, "metadata", return_value=()):
            adapter = cpu.Contained(Path("unused"), "")
        created, deleted = [], []
        @contextmanager
        def profile(name, invalidate):
            created.append(name)
            try: yield name
            finally: deleted.append(name)
        with patch.object(cpu, "profile", profile), patch.object(cpu, "runtime_acl") as acl, \
                patch.object(adapter, "verified", return_value=nullcontext()):
            first, second = threading.Event(), threading.Event()
            with self.assertRaisesRegex(ProviderError, "synthetic failure"):
                with adapter.request_runtime("first", first):
                    with self.assertRaisesRegex(ProviderError, "unavailable"), adapter.request_runtime("second", second):
                        self.fail("two profiles active on the same runtime")
                    adapter.cancel("first")
                    self.assertTrue(first.is_set())
                    raise ProviderError("synthetic failure")
            with adapter.request_runtime("second", second):
                adapter.cancel("first")
                self.assertFalse(second.is_set())
            self.assertEqual(len(set(created)), 2)
            self.assertEqual(deleted, created)
            self.assertEqual(acl.call_args_list, [call(adapter.paths, created[0]), call(adapter.paths),
                                                  call(adapter.paths, created[1]), call(adapter.paths)])

    def test_failed_acl_cleanup_preserves_primary_error_and_blocks_reuse(self):
        with patch.object(cpu.Contained, "metadata", return_value=()):
            adapter = cpu.Contained(Path("unused"), "")
        with patch.object(cpu, "profile", return_value=nullcontext("sid")), \
                patch.object(cpu, "runtime_acl", side_effect=[None, OSError("ACL cleanup")]), \
                patch.object(adapter, "verified", return_value=nullcontext()):
            with self.assertRaisesRegex(ProviderError, "primary") as error:
                with adapter.request_runtime("first", threading.Event()):
                    raise ProviderError("primary")
            self.assertIn("ACL cleanup", error.exception.__notes__[0])
            self.assertFalse(adapter.inventory()[0])
            with self.assertRaisesRegex(ProviderError, "unavailable"), adapter.request_runtime("second", threading.Event()):
                self.fail("runtime reused after cleanup failed")

    def test_profile_cleanup_failure_invalidates_and_preserves_original_exception(self):
        from charis import windows_security as security
        api, advapi, invalidate = Mock(), Mock(), Mock()
        api.CreateAppContainerProfile.return_value = 0
        api.DeleteAppContainerProfile.return_value = -1
        with patch.object(cpu.ctypes, "WinDLL", return_value=api, create=True), \
                patch.object(security, "api", return_value=(advapi, Mock())), \
                patch.object(security, "sid_string", return_value="S-1-15-2-1-2-3-4-5-6-7"):
            with self.assertRaisesRegex(ProviderError, "generation") as error:
                with cpu.profile("fictional", invalidate):
                    raise ProviderError("generation")
            invalidate.assert_called_once_with()
            advapi.FreeSid.assert_called_once()
            self.assertIn("Cannot remove disposable AppContainer", error.exception.__notes__[0])

    def test_rehash_does_not_trust_same_length_or_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "engine.exe"
            p.write_bytes(b"abc")
            self.assertEqual(cpu.hash_files({"engine": p})["engine"], hashlib.sha256(b"abc").hexdigest())
            p.write_bytes(b"def")
            self.assertNotEqual(cpu.hash_files({"engine": p})["engine"], hashlib.sha256(b"abc").hexdigest())
            stop = threading.Event()
            stop.set()
            with self.assertRaises(ProviderError):
                cpu.hash_files({"engine": p}, stop)

    @unittest.skipUnless(os.name == "nt", "Windows security descriptors and AppContainer profiles")
    def test_native_stage_grants_only_rx_to_owner_and_current_profile(self):
        import ctypes as c
        from ctypes import wintypes as w
        from charis import windows_security as security
        advapi, kernel = security.api()
        owner = security.user_sid(advapi, kernel)
        def grants(path):
            acl, descriptor = w.LPVOID(), w.LPVOID()
            get = advapi.GetNamedSecurityInfoW
            get.argtypes = [w.LPWSTR, c.c_int, w.DWORD, w.LPVOID, w.LPVOID, c.POINTER(w.LPVOID),
                            w.LPVOID, c.POINTER(w.LPVOID)]
            get.restype = w.DWORD
            self.assertEqual(get(str(path), 1, 4, None, None, c.byref(acl), None, c.byref(descriptor)), 0)
            try:
                grants = {}
                advapi.GetAce.argtypes = [w.LPVOID, w.DWORD, c.POINTER(w.LPVOID)]
                advapi.GetAce.restype = w.BOOL
                for i in range(c.c_uint16.from_address(acl.value + 4).value):
                    ace = w.LPVOID()
                    self.assertTrue(advapi.GetAce(acl, i, c.byref(ace)))
                    self.assertEqual(c.c_ubyte.from_address(ace.value).value, 0)  # ACCESS_ALLOWED_ACE
                    grants[security.sid_string(ace.value + 8, advapi, kernel)] = w.DWORD.from_address(ace.value + 4).value
                return grants
            finally:
                kernel.LocalFree(descriptor)
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            (build / "cpu").mkdir()
            model = build / "placeholder"
            for path in cpu.source_files(build, model).values():
                path.write_bytes(b"fixture")  # Never executed as binaries or loaded as a model.
            with patch.object(cpu, "WEIGHTS", hashlib.sha256(b"fixture").hexdigest()):
                endpoint = cpu.PREFIX + cpu.fingerprint(cpu.inspect(build, model))
                with cpu.managed(build, model, endpoint) as adapter:
                    self.assertTrue(adapter.inventory()[0])
                    pin = adapter.runtime_digest()
                    adapter.verify_binding(pin, threading.Event(), request_id=RID)
                    staged = adapter.runtime / "engine.exe"
                    # Even after restoring owner write access, the prepare-to-launch
                    # interval must not allow replacement or in-place writes.
                    cpu.runtime_acl([staged], writable=True)
                    try:
                        with self.assertRaises(OSError):
                            staged.write_bytes(b"changed")
                        with self.assertRaises(OSError):
                            staged.rename(adapter.runtime / "renamed.exe")
                        self.assertEqual(staged.read_bytes(), b"fixture")
                    finally:
                        cpu.runtime_acl([staged])
                    changed = dict(cpu.environment(), TEMP="changed")
                    with patch.object(cpu, "environment", return_value=changed), \
                            patch.object(cpu.subprocess, "Popen") as start:
                        with self.assertRaises(ProviderError):
                            adapter.verify_binding(pin, threading.Event(), request_id=RID)
                        with self.assertRaises(ProviderError):
                            adapter.complete_bound(json.dumps(PAYLOAD).encode(), model=cpu.MODEL,
                                                   expected=pin, cancel=threading.Event(), on_chunk=None)
                        start.assert_not_called()
                    ids = []
                    for _ in range(2):
                        with adapter.request_runtime(RID, threading.Event()):
                            directory = grants(adapter.runtime)
                            self.assertEqual(directory, grants(adapter.runtime / "model.gguf"))
                            self.assertEqual(set(directory.values()), {0x1200a9})  # FILE_GENERIC_READ | EXECUTE
                            self.assertIn(owner, directory)
                            sid, = directory.keys() - {owner}
                            self.assertTrue(sid.startswith("S-1-15-2-"))
                            ids.append(sid)
                        self.assertEqual(grants(adapter.runtime), {owner: 0x1200a9})
                    self.assertNotEqual(*ids)
                self.assertFalse(adapter.runtime.exists())


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_managed_handshake_rejects_drift_before_ack_or_inference(self):
        prepare = message("prepare", request_id=RID, model=cpu.MODEL, role="answer", runtime=PIN)
        for change in (None, {"role": "reviewer"}, {"runtime": "c" * 64},
                       {"model": "other"}, {"request_id": "d" * 32}, {"payload": "{"},
                       {"payload": json.dumps(dict(PAYLOAD, request_id="e" * 32))},
                       {"payload": json.dumps(dict(PAYLOAD, work={"role": "reviewer"}))}, {}):
            with self.subTest(change=change):
                relay = object.__new__(Relay)
                relay.config = {"device": RID, "model": cpu.MODEL}
                relay.tls = Mock()
                relay.cancel = relay.request_id = None
                relay.db = sqlite3.connect(":memory:")
                self.addCleanup(relay.db.close)
                relay.db.execute("CREATE TABLE attempts(id TEXT PRIMARY KEY, state TEXT)")
                relay.adapter = Mock(spec=cpu.Contained)
                relay.adapter.inventory.return_value = (True, 8192)
                relay.adapter.runtime_digest.return_value = PIN
                if change is None:
                    relay.adapter.verify_binding.side_effect = ProviderError("drift")
                relay.adapter.complete_bound.return_value = b"{}"
                reader = asyncio.StreamReader()
                writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
                sent = []
                def feed(value):
                    reader.feed_data(frame(encode(value, 4096)))
                def write(data):
                    value = decode(data[4:])
                    if value["kind"] in ("hello", "managed_inventory", "ping"):
                        return
                    sent.append(value["kind"])
                    if value["kind"] == "bound":
                        self.assertEqual(value, dict(prepare, kind="bound"))
                        feed({**prepare, "kind": "bound_dispatch", "payload": json.dumps(PAYLOAD),
                              "timeout": 10, **change})
                    elif value["kind"] in ("result", "error"):
                        reader.feed_eof()
                writer.write.side_effect = write
                feed(message("welcome", device=RID))
                feed(prepare)
                with patch("charis.relay.connect", new=AsyncMock(return_value=(reader, writer))), \
                        self.assertRaises(ProtocolError if change else asyncio.IncompleteReadError):
                    await asyncio.wait_for(relay.session(), 3)
                writer.close.assert_called_once()
                writer.wait_closed.assert_awaited_once()
                self.assertEqual(relay.db.execute("SELECT * FROM attempts").fetchall(),
                                 [(RID, "finished_or_uncertain")])
                relay.adapter.verify_binding.assert_called_once()
                self.assertEqual(relay.adapter.verify_binding.call_args.kwargs["request_id"], RID)
                relay.adapter.complete.assert_not_called()
                self.assertIsNone(relay.delivery)
                self.assertIsNone(relay.request_id)
                if change == {}:
                    self.assertEqual(sent, ["bound", "ack", "result"])
                    relay.adapter.complete_bound.assert_called_once()
                    self.assertEqual(relay.adapter.complete_bound.call_args.kwargs["expected"], PIN)
                else:
                    self.assertEqual(sent, ["error"] if change is None else ["bound"])
                    relay.adapter.complete_bound.assert_not_called()

    async def test_ready_is_independent_of_loaded(self):
        relay = object.__new__(Relay)
        relay.adapter = object.__new__(cpu.Contained)
        relay.adapter.runtime_digest = lambda: PIN
        relay.config = {"model": cpu.MODEL}
        relay.send = AsyncMock(side_effect=asyncio.CancelledError)
        relay.inventory = lambda: (True, 8192)
        with self.assertRaises(asyncio.CancelledError):
            await relay.heartbeat()
        value = relay.send.call_args.args[0]
        self.assertEqual((value["kind"], value["runtime"]), ("managed_inventory", PIN))
        self.assertTrue(value["ready"])
        self.assertFalse(value["loaded"])
        self.assertCountEqual(value["roles"], ["answer", "reviewer"])

    async def test_cancel_before_ack_never_starts_model(self):
        relay = object.__new__(Relay)
        with patch.object(cpu.Contained, "metadata", return_value=()):
            relay.adapter = cpu.Contained(Path("unused"), "")
        relay.send = AsyncMock()
        relay.inventory = lambda: (True, 8192)
        relay.cancel = threading.Event()
        relay.cancel.set()
        relay.db = sqlite3.connect(":memory:")
        self.addCleanup(relay.db.close)
        relay.db.execute("CREATE TABLE attempts(id TEXT, state TEXT)")
        with patch.object(relay.adapter, "complete") as complete:
            await relay.execute({"request_id": RID})
            complete.assert_not_called()
            self.assertEqual(relay.send.call_args.args[0]["reason"], "cancelled")
