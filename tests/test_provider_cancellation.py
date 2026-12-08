"""Portable adapter tests without importing the macOS-only Core service."""
import http.client
import json
import socket
import threading
import unittest

from charis.local_provider import LocalProvider
from charis.provider import ProviderError


class CancellationTests(unittest.TestCase):
    def silent_peer(self, headers, *, cancel_request=True):
        # Keep the peer open even after a FIN, as seen with Windows Ollama.
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(3)
            provider = LocalProvider(f"http://127.0.0.1:{listener.getsockname()[1]}/v1")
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
                with listener.accept()[0] as peer:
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
                        peer.sendall(b'data: {"choices":[{"index":0,"delta":{"content":"ok"},'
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
