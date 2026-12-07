import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from charis.ipc import MAX_JSON_DEPTH, ProtocolError, check_socket, decode, encode, peer_uid, require_owner
from charis.service import validate_command


class ProtocolTests(unittest.TestCase):
    def test_kernel_peer_identity_and_denial(self):
        first, second = socket.socketpair(socket.AF_UNIX)
        with first, second:
            self.assertEqual(peer_uid(first), os.getuid())
            self.assertEqual(peer_uid(second), os.getuid())
            require_owner(first)
            with patch("charis.ipc.peer_uid", return_value=os.getuid() + 1):
                with self.assertRaises(ProtocolError):
                    require_owner(first)

    def test_command_fields_and_types_fail_closed(self):
        bad = [
            {"v": True, "command": "ping", "args": {}},
            {"v": 2, "command": "ping", "args": {}},
            {"v": 1, "command": {}, "args": {}},
            {"v": 1, "command": "run", "args": {"task_id": True}},
            {"v": 1, "command": "cancel", "args": {"task_id": 1.0}},
            {"v": 1, "command": "run", "args": {"task_id": 1, "environment": {}}},
            {"v": 1, "command": "run", "args": {"task_id": 1, "script": "shell"}},
            {"v": 1, "command": "resume", "args": {"task_id": 1, "new_turn": 1}},
            {"v": 1, "command": "events", "args": {"task_id": 1, "after": -1}},
            {"v": 1, "command": "events", "args": {"task_id": 1, "limit": 21}},
            {"v": 1, "command": "accept_response", "args": {}},
            {"v": 1, "command": "serve", "args": {}},
            {"v": 1, "command": "request_status", "args": {"request_id": "x"}},
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                validate_command(value)

    def test_bounded_encoding_and_strict_decoding(self):
        value = {"text": "x" * 100}
        raw = encode(value, 1000)
        self.assertEqual(decode(raw), value)
        self.assertEqual(encode(value, len(raw)), raw)
        with self.assertRaises(ProtocolError):
            encode(value, len(raw) - 1)
        for raw in (b'{"v":1,"v":1}', b"\xff", b"NaN", b"[" * 2000 + b"]" * 2000):
            with self.subTest(raw=raw[:20]), self.assertRaises(ProtocolError):
                decode(raw)

    def test_socket_check_rejects_links_and_insecure_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "core.sock"
            target = Path(directory) / "target"
            target.write_text("untouched")
            path.symlink_to(target)
            with self.assertRaises(ProtocolError):
                check_socket(path)
            self.assertEqual(target.read_text(), "untouched")

    def test_nesting_boundary_and_brackets_inside_escaped_strings(self):
        decode(b"[" * MAX_JSON_DEPTH + b"0" + b"]" * MAX_JSON_DEPTH)
        with self.assertRaises(ProtocolError):
            decode(b"[" * (MAX_JSON_DEPTH + 1) + b"0" + b"]" * (MAX_JSON_DEPTH + 1))
        value = {"text": '[{"escaped": "\\"}]' * 100}
        self.assertEqual(decode(encode(value, 10000)), value)
