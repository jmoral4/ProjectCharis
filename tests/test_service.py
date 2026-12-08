import concurrent.futures
import json
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

from charis.ipc import PROTOCOL_VERSION, MAX_COMMAND_BYTES, MAX_RESPONSE_BYTES, encode, frame, receive, socket_path

from tests.service_helpers import CoreProcess, ROOT, cli, requires_owner_socket


@requires_owner_socket
class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "state"
        self.service = CoreProcess(self.state)
        self.addCleanup(self.service.stop)
        self.service.start()

    def ok(self, *args, text=None):
        result = cli(self.state, *args, text=text)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def wait_state(self, task_id, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = self.ok("status", str(task_id))
            if status["state"] == expected:
                return status
            time.sleep(0.02)
        self.fail(f"Task did not reach {expected}: {status}")

    def test_two_clients_inspect_active_work_and_second_core_is_refused(self):
        self.ok("new", text="Synthetic service fixture")
        started = self.ok("run", "1", "--script", "slow", "--detach")
        self.assertEqual(started["state"], "running")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.ok("status", "1"), range(2)))
        self.assertTrue(all(result["state"] == "running" for result in results))
        other = cli(self.state, "serve")
        self.assertNotEqual(other.returncode, 0)
        self.assertIn("in use", other.stderr)
        self.assertIsNone(self.service.process.poll())
        self.wait_state(1, "waiting")

    def test_client_ctrl_c_detaches_and_other_client_can_reconnect(self):
        self.ok("new", text="Client detach fixture")
        viewer = subprocess.Popen(
            [sys.executable, "-m", "charis", "--state-dir", str(self.state), "run", "1", "--script", "slow"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT,
        )
        try:
            self.wait_state(1, "running")
            viewer.send_signal(signal.SIGINT)
            _, error = viewer.communicate(timeout=5)
            self.assertEqual(viewer.returncode, 130)
            self.assertIn("detached", error.lower())
            self.wait_state(1, "waiting")
            self.assertEqual(len(self.ok("show", "1")["requests"]), 1)
        finally:
            if viewer.poll() is None:
                viewer.kill()
            viewer.communicate(timeout=5)

    def test_cancel_selected_run_leaves_another_running(self):
        self.ok("new", text="First")
        self.ok("new", text="Second")
        self.ok("run", "1", "--script", "slow", "--detach")
        self.ok("run", "2", "--script", "slow", "--detach")
        self.assertEqual(self.ok("cancel", "1")["state"], "cancelled")
        self.assertEqual(self.ok("status", "2")["state"], "running")
        self.wait_state(2, "waiting")
        first = self.ok("show", "1")
        self.assertEqual(first["state"], "cancelled")
        self.assertFalse(any(event["kind"] == "answered" for event in first["events"]))

    def test_killed_core_recovers_checkpoint_once_without_dispatch(self):
        self.ok("new", text="Restart fixture")
        self.ok("run", "1")
        checkpoint = self.ok("show", "1")["checkpoint_event_id"]
        self.ok("ask", "1", "--script", "slow", "--detach", text="Pending follow-up")
        self.service.process.kill()
        self.service.process.wait(timeout=5)
        self.service.stop()
        self.service.start()
        saved = self.ok("show", "1")
        self.assertEqual(saved["state"], "paused")
        self.assertEqual(saved["checkpoint_event_id"], checkpoint)
        self.assertEqual(saved["turns"][-1]["remaining_calls"], 11)
        self.assertEqual(saved["requests"][-1]["status"], "invalidated")
        self.assertEqual(sum(e["kind"] == "recovered" for e in saved["events"]), 1)
        self.assertEqual(self.ok("show", "1"), saved)
        self.assertEqual(self.ok("resume", "1")["state"], "waiting")

    def test_graceful_shutdown_pauses_active_work_and_releases_socket(self):
        self.ok("new", text="Shutdown fixture")
        self.ok("run", "1", "--script", "slow", "--detach")
        self.ok("shutdown")
        self.service.process.wait(timeout=5)
        self.assertEqual(self.service.process.returncode, 0)
        self.assertFalse(socket_path(self.state).exists())
        self.service.stop()
        self.service.start()
        saved = self.ok("show", "1")
        self.assertEqual(saved["state"], "paused")
        self.assertEqual(saved["turns"][0]["remaining_calls"], 11)
        self.assertEqual(saved["requests"][0]["status"], "invalidated")

    def test_disconnect_before_acknowledgement_does_not_own_execution(self):
        self.ok("new", text="Unattached fixture")
        raw = encode({"v": PROTOCOL_VERSION, "command": "run", "args": {"task_id": 1, "script": "slow"}}, MAX_COMMAND_BYTES)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as viewer:
            viewer.connect(str(socket_path(self.state)))
            viewer.sendall(frame(raw))
        self.wait_state(1, "waiting")
        self.assertEqual(len(self.ok("show", "1")["requests"]), 1)

    def test_legacy_dispatch_is_rejected_before_any_work_is_queued(self):
        self.ok("new", text="Protocol compatibility")
        before = self.ok("show", "1")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as viewer:
            viewer.settimeout(3)
            viewer.connect(str(socket_path(self.state)))
            viewer.sendall(frame(encode({"v": 1, "command": "run", "args": {"task_id": 1}}, MAX_COMMAND_BYTES)))
            response = receive(viewer, MAX_RESPONSE_BYTES)
        self.assertFalse(response["ok"])
        self.assertIn("protocol version", response["error"])
        self.assertEqual(self.ok("show", "1"), before)

    def test_immediate_admission_failure_is_nonzero_even_when_detached(self):
        self.ok("new", text="x" * 40000)
        self.assertEqual(self.ok("run", "1")["state"], "waiting")
        for flags in ((), ("--detach",)):
            result = cli(self.state, "ask", "1", *flags, text="y" * 40000)
            self.assertNotEqual(result.returncode, 0)
            admission = json.loads(result.stdout)
            self.assertEqual(admission["admission"], "failed")
            self.assertEqual(admission["reason"], "admission_rejected")
            self.assertIsNone(admission["request_id"])
            self.assertIn(str(admission["queue_id"]), result.stderr)
        saved = self.ok("show", "1")
        self.assertEqual(len(saved["requests"]), 1)
        self.assertEqual(len(saved["turns"]), 1)

    def test_event_cursor_reconnect_has_no_duplicates_or_other_session(self):
        self.ok("new", text="First session")
        self.ok("new", text="OTHER_SESSION_MARKER")
        self.ok("run", "1")
        self.ok("run", "2")
        events, cursor = [], 0
        while True:
            page = self.ok("events", "1", "--after", str(cursor), "--limit", "2")
            events.extend(page["events"])
            cursor = page["cursor"]
            if not page["has_more"]:
                break
        self.assertEqual(events, self.ok("show", "1")["events"])
        self.assertNotIn("OTHER_SESSION_MARKER", json.dumps(events))
        self.assertEqual(self.ok("events", "1", "--after", str(cursor))["events"], [])

    def test_slow_partial_client_does_not_block_commands(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as slow:
            slow.connect(str(socket_path(self.state)))
            slow.sendall(struct.pack("!I", 100) + b"{")
            self.assertEqual(self.ok("ping")["service"], "charis-core")
            self.ok("new", text="Responsive")
            self.assertEqual(self.ok("status", "1")["state"], "ready")

    def test_invalid_frames_and_commands_do_not_mutate_state(self):
        self.ok("new", text="Protocol fixture")
        before = self.ok("show", "1")
        invalid = [
            frame(b'{"v":2,"v":1,"command":"cancel","args":{"task_id":1}}'),
            frame(b'{"v":2,"command":"cancel","args":{"task_id":true}}'),
            frame(b'{"v":2,"command":"run","args":{"task_id":1,"executable":"x"}}'),
            frame(b"\xff"), struct.pack("!I", MAX_COMMAND_BYTES + 1), struct.pack("!I", 0),
        ]
        for raw in invalid:
            with self.subTest(raw=raw[:50]), socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(5)
                connection.connect(str(socket_path(self.state)))
                connection.sendall(raw)
                self.assertFalse(receive(connection, MAX_RESPONSE_BYTES)["ok"])
        self.assertEqual(self.ok("show", "1"), before)

    def test_client_rejects_insecure_socket_and_never_starts_core_implicitly(self):
        path = socket_path(self.state)
        path.chmod(0o666)
        try:
            self.assertNotEqual(cli(self.state, "ping").returncode, 0)
        finally:
            path.chmod(0o600)
        fresh = Path(self.temp.name) / "unused"
        result = cli(fresh, "new", text="Must not start a service")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not running", result.stderr)
        self.assertFalse(fresh.exists())

    def test_unsafe_existing_socket_path_is_never_removed(self):
        self.service.stop()
        path = socket_path(self.state)
        target = self.state / "target"
        target.write_text("untouched")
        path.symlink_to(target)
        result = cli(self.state, "serve")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_text(), "untouched")
        path.unlink()
        path.write_text("also untouched")
        path.chmod(0o600)
        self.assertNotEqual(cli(self.state, "serve").returncode, 0)
        self.assertEqual(path.read_text(), "also untouched")

    def test_live_socket_is_not_replaced_even_without_store_lock(self):
        self.service.stop()
        path = socket_path(self.state)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            path.chmod(0o600)
            listener.listen(1)
            inode = path.stat().st_ino
            result = cli(self.state, "serve")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already in use", result.stderr)
            self.assertEqual(path.stat().st_ino, inode)

    def test_shutdown_does_not_remove_a_replaced_socket_path(self):
        path = socket_path(self.state)
        path.rename(self.state / "retired.sock")
        path.write_text("replacement must survive")
        self.service.stop()  # Falls back to SIGTERM when the client rejects this path.
        self.assertEqual(path.read_text(), "replacement must survive")


if __name__ == "__main__":
    unittest.main()
