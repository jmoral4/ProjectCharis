import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from charis.client import call
from charis.ipc import PROTOCOL_VERSION, MAX_JSON_DEPTH, ProtocolError, check_socket, decode, encode, peer_uid, require_owner
from charis.service import serve, validate_command
from tests.service_helpers import requires_owner_socket


class ProtocolTests(unittest.TestCase):
    def test_windows_owner_cli_refuses_before_creating_state(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "unused"
            with patch("charis.ipc.os.name", "nt"):
                with self.assertRaisesRegex(ProtocolError, "Windows Desktop"):
                    serve(path)
                with self.assertRaisesRegex(ProtocolError, "Windows Desktop"):
                    call(path, "ping", {})
            self.assertFalse(path.exists())

    def test_owner_requires_socket_and_preserves_unsigned_linux_uid(self):
        with patch("charis.ipc.peer_uid") as inspect_uid, self.assertRaises(ProtocolError):
            require_owner(None)
        inspect_uid.assert_not_called()
        peer = Mock()
        high_uid = 2**31 + 1
        peer.getsockopt.return_value = struct.pack("iII", 20, high_uid, 10)
        with patch.object(socket, "SO_PEERCRED", 17, create=True):
            self.assertEqual(peer_uid(peer), high_uid)

    @requires_owner_socket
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
            {"v": PROTOCOL_VERSION + 1, "command": "ping", "args": {}},
            {"v": PROTOCOL_VERSION, "command": {}, "args": {}},
            {"v": PROTOCOL_VERSION, "command": "run", "args": {"task_id": True}},
            {"v": PROTOCOL_VERSION, "command": "cancel", "args": {"task_id": 1.0}},
            {"v": PROTOCOL_VERSION, "command": "run", "args": {"task_id": 1, "environment": {}}},
            {"v": PROTOCOL_VERSION, "command": "run", "args": {"task_id": 1, "script": "shell"}},
            {"v": PROTOCOL_VERSION, "command": "resume", "args": {"task_id": 1, "new_turn": 1}},
            {"v": PROTOCOL_VERSION, "command": "events", "args": {"task_id": 1, "after": -1}},
            {"v": PROTOCOL_VERSION, "command": "events", "args": {"task_id": 1, "limit": 21}},
            {"v": PROTOCOL_VERSION, "command": "accept_response", "args": {}},
            {"v": PROTOCOL_VERSION, "command": "serve", "args": {}},
            {"v": PROTOCOL_VERSION, "command": "request_status", "args": {"request_id": "x"}},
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
        self.assertEqual(decode(b"1e2"), 100.0)
        self.assertEqual(decode(br'"\ud83d\ude03"'), "\U0001f603")
        for raw in (b'{"v":2,"v":1}', b"\xff", b"NaN", b"-1e500", br'{"label":"\ud800"}',
                    b"[" * 2000 + b"]" * 2000):
            with self.subTest(raw=raw[:20]), self.assertRaises(ProtocolError):
                decode(raw)

    @requires_owner_socket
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
