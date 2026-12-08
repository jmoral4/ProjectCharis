"""Offline CPU Relay checks. No Windows privileges, model or network needed."""
import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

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
            adapter.report = None
            files = {"model.gguf": cpu.WEIGHTS, "engine.exe": "initial"}
            with patch.object(cpu, "os_build", return_value="a") as os_build, \
                    patch.object(cpu, "environment", return_value={"TEMP": "x"}) as env, \
                    patch.object(cpu, "hash_files", return_value=files):
                adapter.endpoint = cpu.PREFIX + cpu.fingerprint(cpu.binding(files))
                with adapter.verified(None):
                    pass
                for obj, key in ((files, "engine.exe"), (files, "model.gguf"),
                                 (cpu.POLICY, "context"), (env.return_value, "TEMP")):
                    with patch.dict(obj, {key: "changed"}), self.assertRaises(ProviderError):
                        with adapter.verified(None):
                            self.fail("changed configuration accepted")
                os_build.return_value = "b"
                with self.assertRaises(ProviderError):
                    with adapter.verified(None):
                        self.fail("changed OS accepted")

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


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_ready_is_independent_of_loaded(self):
        relay = object.__new__(Relay)
        relay.adapter = object.__new__(cpu.Contained)
        relay.config = {"model": cpu.MODEL}
        relay.writer = None
        relay.inventory = lambda: (True, 8192)
        with patch("charis.relay.send", side_effect=asyncio.CancelledError) as send:
            with self.assertRaises(asyncio.CancelledError):
                await relay.heartbeat()
        value = send.call_args.args[1]
        self.assertTrue(value["ready"])
        self.assertFalse(value["loaded"])

    async def test_cancel_before_ack_never_starts_model(self):
        relay = object.__new__(Relay)
        relay.adapter = object.__new__(cpu.Contained)
        relay.writer = None
        relay.inventory = lambda: (True, 8192)
        relay.cancel = threading.Event()
        relay.cancel.set()
        relay.db = sqlite3.connect(":memory:")
        self.addCleanup(relay.db.close)
        relay.db.execute("CREATE TABLE attempts(id TEXT, state TEXT)")
        with patch("charis.relay.send") as send, patch.object(relay.adapter, "complete") as complete:
            await relay.execute({"request_id": RID})
            complete.assert_not_called()
            self.assertEqual(send.call_args.args[1]["reason"], "cancelled")
