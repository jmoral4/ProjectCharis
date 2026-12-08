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
from charis.wire import ProtocolError

RID = "a" * 32
PAYLOAD = {"v": 1, "request_id": RID, "objective": "synthetic-test-marker",
           "input": "", "checkpoint": None}


class PipeTests(unittest.TestCase):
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
            files = {"model.gguf": cpu.WEIGHTS, "engine.exe": "initial"}
            with patch.object(cpu, "os_build", return_value="a") as os_build, \
                    patch.object(cpu, "environment", return_value={"TEMP": "x"}) as env, \
                    patch.object(cpu, "hash_files", return_value=files):
                adapter.endpoint = cpu.PREFIX + cpu.fingerprint(cpu.binding(files))
                with adapter.verified(None):
                    pass
                unexpected = adapter.runtime / "unexpected.txt"
                unexpected.touch()
                with self.assertRaisesRegex(ProviderError, "inventory"), adapter.verified(None):
                    self.fail("unexpected staged entry accepted")
                unexpected.unlink()
                for obj, key in ((files, "engine.exe"), (files, "model.gguf"),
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
    async def test_ready_is_independent_of_loaded(self):
        relay = object.__new__(Relay)
        relay.adapter = object.__new__(cpu.Contained)
        relay.config = {"model": cpu.MODEL}
        relay.send = AsyncMock(side_effect=asyncio.CancelledError)
        relay.inventory = lambda: (True, 8192)
        with self.assertRaises(asyncio.CancelledError):
            await relay.heartbeat()
        value = relay.send.call_args.args[0]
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
