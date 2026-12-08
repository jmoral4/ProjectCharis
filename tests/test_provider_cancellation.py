"""Portable adapter tests without importing the macOS-only Core service."""
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch

from charis.local_provider import LocalProvider
from charis.openssl_tool import openssl
from charis.provider import ProviderError


class CancellationTests(unittest.TestCase):
    def silent_peer(self, headers, *, cancel_request=True, tls=None):
        # Keep the peer open even after a FIN, as seen with Windows Ollama.
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(3)
            scheme = "https" if tls else "http"
            provider = LocalProvider(f"{scheme}://127.0.0.1:{listener.getsockname()[1]}/v1")
            def accept():
                connection, _ = listener.accept()
                connection.settimeout(3)
                return tls.wrap_socket(connection, server_side=True) if tls else connection
            cancel = threading.Event()
            done = threading.Event()
            errors = []
            chunks = []

            def complete():
                try:
                    provider.complete(json.dumps({"request_id": "test"}).encode(),
                                      model="test", cancel=cancel, on_chunk=chunks.append)
                except (ProviderError, OSError) as exc:
                    errors.append(exc)
                finally:
                    done.set()

            thread = threading.Thread(target=complete, daemon=True)
            thread.start()
            try:
                with accept() as probe:
                    probe.settimeout(3)
                    with probe.makefile("rb") as request:
                        self.assertEqual(request.readline(), b"GET /api/ps HTTP/1.1\r\n")
                        http.client.parse_headers(request)
                    probe.sendall(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{"models":[{"name":"test"}]}')
                with accept() as peer:
                    peer.settimeout(3)
                    with peer.makefile("rb") as request:
                        request.readline()
                        length = int(http.client.parse_headers(request)["Content-Length"])
                        request.read(length)
                    if headers:
                        peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                                     b"Connection: close\r\n\r\n")
                    # Give the client time to block in getresponse() or readline().
                    self.assertFalse(done.wait(0.3))
                    if cancel_request:
                        cancel.set()
                        provider.cancel("test")
                    else:
                        peer.sendall(b'data: {"model":"test","choices":[{"index":0,"delta":{"content":"ok"},'
                                     b'"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
                    self.assertTrue(done.wait(2), "Worker waited for the peer to close")
                    if cancel_request:
                        self.assertTrue(errors)
                    else:
                        self.assertFalse(errors)
                        self.assertEqual(chunks, ["ok"])
                    self.assertFalse(provider.connections)
                    self.assertFalse(provider.sockets)
            finally:
                cancel.set()
                thread.join(3)

    def test_cancel_before_response_headers(self):
        self.silent_peer(False)

    def test_cancel_during_close_delimited_stream(self):
        self.silent_peer(True)

    def test_quiet_model_can_resume_after_poll_interval(self):
        self.silent_peer(True, cancel_request=False)

    @unittest.skipUnless(os.name == "nt", "Windows HTTP and TLS socket polling")
    def test_verified_tls_preserves_quiet_reads_and_cancellation(self):
        with tempfile.TemporaryDirectory() as root:
            cert, key = Path(root) / "cert.pem", Path(root) / "key.pem"
            openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "1", "-subj", "/CN=loopback-fixture",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", key, "-out", cert)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            make_context = ssl.create_default_context
            with patch("charis.local_provider.ssl.create_default_context", side_effect=lambda: make_context(cafile=cert)):
                self.silent_peer(True, tls=tls, cancel_request=False)
                self.silent_peer(True, tls=tls)
