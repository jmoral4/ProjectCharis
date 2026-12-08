import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from charis.local_provider import LocalProvider
from charis.provider import ProviderError, OutputLimitExceeded, validate_answer
from charis.providers import ProviderRegistry
from charis.relay_files import directory as private_directory, save_json, write_new
from charis.service import CoreService
from charis.store import Store, StoreError


class FixtureServer:
    def __init__(self):
        self.requests = []
        self.auth_present = []
        self.mode = "answer"
        self.silent_headers = threading.Event()
        self.trickle_sent = threading.Event()
        self.release_silent = threading.Event()
        self.models = ["fixture-small"]
        self.loaded = True
        self.ps_status = 200
        self.ps_body = None
        fixture = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                fixture.requests.append(("GET", self.path, None))
                fixture.auth_present.append("Authorization" in self.headers)
                data = json.dumps({"data": [{"id": model} for model in fixture.models]}).encode()
                if self.path == "/api/version":
                    data = json.dumps({"version": "synthetic-fixture"}).encode()
                if self.path == "/api/ps":
                    data = (fixture.ps_body if fixture.ps_body is not None else json.dumps({
                        "models": [{"name": "fixture-small", "digest": "synthetic-digest"}] if fixture.loaded else []
                    }).encode())
                self.send_response(fixture.ps_status if self.path == "/api/ps" else 200)
                self.send_header("Content-Length", str(len(data) + int(fixture.mode == "short_inventory")))
                self.end_headers()
                if fixture.mode == "trickle":
                    try:
                        for byte in data:
                            time.sleep(0.02)
                            self.wfile.write(bytes([byte]))
                        fixture.trickle_sent.set()
                    except OSError:
                        pass
                    return
                self.wfile.write(data)
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.requests.append(("POST", self.path, body))
                fixture.auth_present.append("Authorization" in self.headers)
                if fixture.mode == "redirect":
                    self.send_response(302); self.send_header("Location", "http://127.0.0.1:1/forbidden"); self.end_headers(); return
                if fixture.mode == "error":
                    self.send_response(500); self.end_headers(); self.wfile.write(b"PRIVATE_DIAGNOSTIC_MUST_NOT_BE_SAVED"); return
                self.send_response(200); self.send_header("Content-Type", "application/json" if fixture.mode == "no_stream" else "text/event-stream"); self.end_headers()
                if fixture.mode == "silent":
                    self.wfile.flush()
                    fixture.silent_headers.set()
                    fixture.release_silent.wait(5)
                    return
                chunks = ["Synthetic ", "local answer."]
                if fixture.mode == "structured_review":
                    from charis.provider import ScriptedProvider
                    request = body["messages"][-1]["content"].encode()
                    operation = json.loads(ScriptedProvider().complete(request))
                    operation.pop("v"); operation.pop("request_id")
                    encoded = json.dumps(operation)
                    chunks = [encoded[:len(encoded)//2], encoded[len(encoded)//2:]]
                if fixture.mode == "slow": chunks = ["x"] * 100
                try:
                    if fixture.mode.startswith("reasoning"):
                        reasoning = "REASONING_MUST_NOT_BE_SAVED"
                        if fixture.mode == "reasoning_invalid": reasoning = {"execute": "no"}
                        parts = [reasoning]
                        if fixture.mode in ("reasoning_boundary", "reasoning_oversize"):
                            parts = ["r" * 32768, "r" * 32768]
                            if fixture.mode == "reasoning_oversize": parts.append("r")
                        for part in parts:
                            payload = {"model": "fixture-small", "choices": [{"index": 0, "delta": {"content": "", "reasoning": part}, "finish_reason": None}]}
                            self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n"); self.wfile.flush()
                    for part in chunks:
                        delta = {"content": part}
                        if fixture.mode == "tools": delta["tool_calls"] = [{"function": {"name": "shell"}}]
                        if fixture.mode == "environment": delta["environment"] = {"PRIVATE": "hostile"}
                        if fixture.mode == "reasoning_tools": delta["tool_calls"] = [{"function": {"name": "shell"}}]
                        model = "unexpected-model" if fixture.mode == "wrong_model" else "fixture-small"
                        payload = {"model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
                        if fixture.mode == "missing_model": del payload["model"]
                        if fixture.mode == "invalid_json":
                            self.wfile.write(b"data: {\n\n"); return
                        if fixture.mode == "bad_choice": payload["choices"] = [None]
                        if fixture.mode == "bool_index": payload["choices"][0]["index"] = False
                        self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n"); self.wfile.flush()
                        if fixture.mode == "slow": time.sleep(0.03)
                        if fixture.mode == "reasoning_live_validation": time.sleep(0.15)
                    if fixture.mode == "truncated": return
                    finish = "length" if fixture.mode in ("capped", "reasoning_capped") else "stop"
                    payload = {"model": "fixture-small", "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]}
                    self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
                    if fixture.mode == "reasoning_after_finish":
                        payload = {"model": "fixture-small", "choices": [{"index": 0, "delta": {"reasoning": "late"}, "finish_reason": None}]}
                        self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
                    self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}/v1"
    def close(self):
        self.release_silent.set()
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=3)
    def config(self, path, **changes):
        state = private_directory(path)
        save_json(state / "providers.json", {"endpoint": self.endpoint, "model": "fixture-small", **changes})
        return state


class LocalAdapterTests(unittest.TestCase):
    def setUp(self):
        self.server = FixtureServer(); self.addCleanup(self.server.close)
        self.adapter = LocalProvider(self.server.endpoint)
        self.payload = json.dumps({"v": 1, "request_id": "r1", "objective": "SYNTHETIC_ONLY", "input": "Question", "checkpoint": None}).encode()
    def test_inventory_stream_final_and_fixed_destinations(self):
        self.assertEqual(self.adapter.inventory(), {"fixture-small"})
        chunks = []
        raw = self.adapter.complete(self.payload, model="fixture-small", cancel=threading.Event(), on_chunk=chunks.append)
        self.assertEqual(validate_answer(raw, "r1", set())["text"], "Synthetic local answer.")
        self.assertEqual(chunks, ["Synthetic ", "local answer."])
        self.assertEqual([r[:2] for r in self.server.requests], [
            ("GET", "/v1/models"), ("GET", "/api/ps"), ("POST", "/v1/chat/completions")])
        self.assertFalse(any(self.server.auth_present))
        body = self.server.requests[-1][2]
        self.assertEqual(body["tools"], []); self.assertEqual(body["tool_choice"], "none")
    def test_redirect_tools_unknown_fields_and_incomplete_answers_fail(self):
        for mode in ("redirect", "tools", "environment", "truncated", "capped", "wrong_model", "error", "no_stream", "bad_choice", "bool_index"):
            with self.subTest(mode=mode):
                self.server.mode = mode
                with self.assertRaises(ProviderError):
                    self.adapter.complete(self.payload, model="fixture-small", cancel=threading.Event(), on_chunk=lambda _: None)
        self.assertEqual([r[:2] for r in self.server.requests],
                         [("GET", "/api/ps"), ("POST", "/v1/chat/completions")] * 10)

    def test_strict_host_configuration_and_explicit_adapter_selection(self):
        with tempfile.TemporaryDirectory() as root:
            state = private_directory(Path(root) / "state")
            registry = ProviderRegistry(state)
            for name in ("local-openai", "not-configured", "relay:another-device"):
                with self.subTest(provider=name), self.assertRaises(ProviderError):
                    registry.complete(name, "fixture-small", "answer", self.payload, threading.Event(), None)
            raw = b'{"endpoint":"http://127.0.0.1:8000/v1","model":"small","model":"larger"}'
            write_new(state / "providers.json", raw)
            with self.assertRaisesRegex(StoreError, "Invalid private providers.json"):
                ProviderRegistry(state)
    def test_reasoning_is_bounded_and_never_becomes_answer_or_stream(self):
        for mode in ("reasoning", "reasoning_boundary"):
            with self.subTest(mode=mode):
                self.server.mode = mode
                chunks = []
                raw = self.adapter.complete(self.payload, model="fixture-small", cancel=threading.Event(), on_chunk=chunks.append)
                self.assertEqual(validate_answer(raw, "r1", set())["text"], "Synthetic local answer.")
                self.assertEqual(chunks, ["Synthetic ", "local answer."])
        for mode in ("reasoning_invalid", "reasoning_oversize", "reasoning_tools", "reasoning_after_finish", "reasoning_capped"):
            with self.subTest(mode=mode):
                self.server.mode = mode
                with self.assertRaises(ProviderError):
                    self.adapter.complete(self.payload, model="fixture-small", cancel=threading.Event(), on_chunk=lambda _: None)
    def test_structured_operation_is_buffered_and_host_binds_request_identity(self):
        self.server.mode = "structured_review"
        request = json.loads(self.payload)
        request["work"] = {"role": "main", "can_delegate": True, "criteria": "Inspect the patch",
                           "excerpt": {"ref": "excerpt-1", "text": "synthetic patch"}}
        chunks = []
        raw = self.adapter.complete(json.dumps(request).encode(), model="fixture-small", cancel=threading.Event(), on_chunk=chunks.append)
        parsed = validate_answer(raw, "r1", {"excerpt-1"}, allow_delegate=True)
        self.assertEqual(parsed["op"], "delegate")
        self.assertEqual(chunks, [])
        self.assertEqual(self.server.requests[-1][2]["response_format"], {"type": "json_object"})
        self.assertEqual(self.server.requests[-1][2]["max_tokens"], 4096)
        self.server.mode = "capped"
        with self.assertRaises(OutputLimitExceeded):
            self.adapter.complete(json.dumps(request).encode(), model="fixture-small", cancel=threading.Event(), on_chunk=lambda _: None)

    def test_inventory_trickle_cannot_hold_preflight_or_start_generation(self):
        self.server.mode = "trickle"
        with patch("charis.local_provider.INVENTORY_TIMEOUT", 0.25):
            with self.assertRaises(ProviderError):
                self.adapter.complete(self.payload, model="fixture-small",
                                      cancel=threading.Event(), on_chunk=lambda _: None)
        self.assertEqual([row[:2] for row in self.server.requests], [("GET", "/api/ps")])
        self.assertFalse(self.server.trickle_sent.is_set(), "Client waited for the entire trickled body")
        self.server.mode = "answer"
        self.assertIsNotNone(self.adapter.resident_model("fixture-small"))

    def test_short_residency_response_cannot_start_generation(self):
        self.server.mode = "short_inventory"
        with self.assertRaises(ProviderError):
            self.adapter.complete(self.payload, model="fixture-small",
                                  cancel=threading.Event(), on_chunk=lambda _: None)
        self.assertEqual([row[:2] for row in self.server.requests], [("GET", "/api/ps")])

    def test_only_explicit_loopback_urls_and_safe_credentials(self):
        for endpoint in ("http://localhost:8000/v1", "http://192.0.2.1:8000/v1", "http://127.0.0.1:8000/v1?next=x", "http://user@127.0.0.1:8000/v1", "file:///tmp/v1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError): LocalProvider(endpoint)
        with self.assertRaises(ValueError): LocalProvider(self.server.endpoint, "value\r\nInjected: value")
    def test_bearer_key_requires_verified_https_even_for_discovery(self):
        https = self.server.endpoint.replace("http:", "https:", 1)
        with tempfile.TemporaryDirectory() as root:
            config = self.server.config(Path(root) / "http", api_key="synthetic-credential")
            with self.assertRaisesRegex(StoreError, "requires HTTPS"):
                ProviderRegistry(config)
            self.assertEqual(self.server.requests, [])
            registry = ProviderRegistry(self.server.config(Path(root) / "tls", endpoint=https, api_key="synthetic-credential"))
            with patch("charis.local_provider.http.client.HTTPSConnection", autospec=True) as tls:
                response = tls.return_value.getresponse.return_value
                response.status = 200
                response.length = 0
                response.read.side_effect = [b'{"data":[{"id":"fixture-small"}]}', b'{"models":[{"name":"fixture-small"}]}']
                registry.apply_inventory(registry.refresh())
                for call in tls.call_args_list:
                    context = call.kwargs["context"]
                    self.assertTrue(context.check_hostname)
                    self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertEqual([(call.args, call.kwargs["headers"].get("Authorization"))
                                  for call in tls.return_value.request.call_args_list],
                                 [(("GET", path), "Bearer synthetic-credential") for path in ("/v1/models", "/api/ps")])
            row = next(row for row in registry.inventory() if row["provider"] == "local-openai")
            self.assertTrue(row["ready"])
            self.assertNotIn("synthetic-credential", json.dumps(row))
            self.assertNotIn(https, json.dumps(row))
            with patch("charis.local_provider.http.client.HTTPSConnection.connect",
                       side_effect=ssl.SSLCertVerificationError("untrusted test certificate")):
                registry.apply_inventory(registry.refresh())
                with self.assertRaises(ProviderError):
                    registry.complete("local-openai", "fixture-small", None, self.payload,
                                      threading.Event(), lambda _: None)
            self.assertFalse(registry.entries["local-openai"]["ready"])
            self.assertEqual(self.server.requests, [])
    def test_residency_is_independent_of_discovery_and_rechecked_before_post(self):
        with tempfile.TemporaryDirectory() as root:
            registry = ProviderRegistry(self.server.config(Path(root) / "state"))
            def poll():
                registry.apply_inventory(registry.refresh())
                return next(row for row in registry.inventory() if row["provider"] == "local-openai")
            for status, body, loaded, reason in (
                (200, b'{"models":[{"name":"fixture-small:other"}]}', False, "model_not_loaded"),
                (404, b"", None, "residency_unknown"),
                (200, b'{"data":[{"id":"fixture-small"}]}', None, "residency_unknown"),
                (200, b'{"models":[null]}', None, "residency_unknown"),
                (200, b'{"models":[', None, "residency_unknown"),
            ):
                with self.subTest(status=status, body=body):
                    self.server.ps_status, self.server.ps_body = 200, None
                    ready = poll()
                    self.assertTrue(ready["ready"])
                    self.assertIs(ready["loaded"], True)
                    self.assertTrue(ready["synthetic_only"])
                    self.server.ps_status, self.server.ps_body = status, body
                    with self.assertRaises(ProviderError):
                        registry.complete("local-openai", "fixture-small", None, self.payload,
                                          threading.Event(), lambda _: None)
                    self.assertEqual(registry.local.inventory(), {"fixture-small"})
                    unavailable = poll()
                    self.assertFalse(unavailable["ready"])
                    self.assertIs(unavailable["loaded"], loaded)
                    self.assertEqual(unavailable["reason"], reason)
            self.server.ps_status, self.server.ps_body = 200, None
            with patch("charis.providers.time.monotonic", return_value=0):
                self.assertTrue(poll()["ready"])
            with patch("charis.providers.time.monotonic", return_value=31):
                stale = next(row for row in registry.inventory() if row["provider"] == "local-openai")
            self.assertEqual((stale["ready"], stale["loaded"], stale["reason"]), (False, None, "inventory_stale"))
            self.assertFalse(any(method == "POST" for method, _, _ in self.server.requests))
    def test_cancel_closes_only_the_selected_connection(self):
        self.server.mode = "slow"
        seen = threading.Event(); done = threading.Event(); cancel = threading.Event()
        def run():
            try: self.adapter.complete(self.payload, model="fixture-small", cancel=cancel, on_chunk=lambda _: seen.set())
            except Exception: pass
            finally: done.set()
        worker = threading.Thread(target=run); worker.start()
        try:
            self.assertTrue(seen.wait(2)); cancel.set(); self.adapter.cancel("r1")
            self.assertTrue(done.wait(2)); self.assertEqual(self.adapter.inventory(), {"fixture-small"})
        finally:
            cancel.set(); self.adapter.cancel("r1"); worker.join(timeout=3)


class LocalAdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_polling_recovers_from_a_transient_inventory_failure(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root, Store(server.config(Path(root) / "state")) as store:
                service = CoreService(store)
                observations = []
                async def observe(_):
                    row = service.registry.entries["local-openai"]
                    observations.append((row["ready"], row["reason"]))
                    if len(observations) == 2:
                        raise asyncio.CancelledError
                with (patch.object(service.registry, "refresh", side_effect=[OSError(), (True, None)]),
                      patch("charis.service.asyncio.sleep", new=observe),
                      patch.object(service.core, "expire_reviews", wraps=service.core.expire_reviews) as expire):
                    with self.assertRaises(asyncio.CancelledError):
                        await service.inventory_loop()
                self.assertEqual(observations, [(False, "endpoint_unavailable"), (True, None)])
                self.assertEqual(expire.call_count, 2)
                self.assertFalse(service.failed)
        finally:
            await asyncio.to_thread(server.close)

    async def test_completion_wrapper_is_bounded_before_dispatch(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root, Store(server.config(Path(root) / "state")) as store:
                service = CoreService(store)
                await service.refresh_inventory()
                fixture = {"objective": 'A"B' * 14000, "questions": []}
                with patch.dict("charis.service.SYNTHETIC_FIXTURES", {"quoted": fixture}):
                    demo = service.dispatch("new_demo", {"fixture_id": "quoted"})
                    service.dispatch("configure", dict(task_id=demo, provider="local-openai", model="fixture-small", device="local"))
                    result = service.dispatch("run", {"task_id": demo})
                self.assertEqual((result["admission"], result["reason"]), ("failed", "admission_rejected"))
                saved = service.core.show(demo)
                self.assertEqual((saved["turns"], saved["requests"]), ([], []))
                self.assertFalse(any(method == "POST" for method, _, _ in server.requests))
        finally:
            await asyncio.to_thread(server.close)

    async def test_unattributed_or_malformed_chunks_pause_only_the_request(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root, Store(server.config(Path(root) / "state")) as store:
                service = CoreService(store)
                await service.refresh_inventory()
                for mode in ("missing_model", "invalid_json"):
                    demo = service.dispatch("new_demo", {"fixture_id": "storage"})
                    service.dispatch("configure", dict(task_id=demo, provider="local-openai", model="fixture-small", device="local"))
                    server.mode = mode
                    service.dispatch("run", {"task_id": demo})
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                    saved = service.core.show(demo)
                    self.assertEqual(saved["requests"][0]["outcome"], "invalid_reply")
                    self.assertEqual(saved["requests"][0]["stream_sequence"], 0)
                    self.assertFalse(service.failed)
        finally:
            await asyncio.to_thread(server.close)

    async def test_silent_close_delimited_stream_cancel_releases_provider_slot(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root:
                directory = server.config(Path(root) / "state")
                with Store(directory) as store:
                    service = CoreService(store)
                    await service.refresh_inventory()
                    chats = [service.dispatch("new_demo", {"fixture_id": "storage"}) for _ in range(2)]
                    for task_id in chats:
                        service.dispatch("configure", {"task_id": task_id, "provider": "local-openai",
                                                       "model": "fixture-small", "device": "local"})
                    server.mode = "silent"
                    first = service.dispatch("run", {"task_id": chats[0]})
                    try:
                        self.assertTrue(await asyncio.to_thread(server.silent_headers.wait, 2))
                        # Wait for http.client to transfer ownership to the response.
                        for _ in range(100):
                            with service.registry.local.lock:
                                connection = service.registry.local.connections.get(first["request_id"])
                                detached = connection is not None and connection.sock is None
                            if detached:
                                break
                            await asyncio.sleep(0.01)
                        self.assertTrue(detached)
                        second = service.dispatch("run", {"task_id": chats[1]})
                        self.assertEqual(second["admission"], "pending")
                        server.mode = "answer"
                        service.dispatch("cancel", {"task_id": chats[0]})
                        async def drain():
                            while service.jobs:
                                await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                        await asyncio.wait_for(drain(), 2)
                        self.assertEqual(service.core.status(chats[1])["state"], "waiting")
                        self.assertFalse(server.release_silent.is_set())
                    finally:
                        server.release_silent.set()
                        for task_id in chats:
                            service.dispatch("cancel", {"task_id": task_id})
                        await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
        finally:
            await asyncio.to_thread(server.close)

    async def test_private_input_denied_bundled_demo_allowed_and_config_stays_host_only(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root:
                directory = server.config(Path(root) / "state")
                with Store(directory) as store:
                    service = CoreService(store)
                    await service.refresh_inventory()
                    regular = service.core.new("PRIVATE_CHAT_MARKER")
                    placement = {"provider": "local-openai", "model": "fixture-small", "device": "local"}
                    with self.assertRaises(StoreError): service.dispatch("configure", {"task_id": regular, **placement})
                    demo = service.dispatch("new_demo", {"fixture_id": "storage"})
                    service.dispatch("configure", {"task_id": demo, **placement})
                    server.loaded = False
                    await service.refresh_inventory()
                    with self.assertRaisesRegex(StoreError, "unavailable"):
                        service.dispatch("run", {"task_id": demo})
                    self.assertEqual(service.core.show(demo)["requests"], [])
                    server.loaded = True
                    await service.refresh_inventory()
                    for script in ("answer", "slow", "fail"):
                        with self.assertRaisesRegex(StoreError, "scripted provider"):
                            service.dispatch("run", {"task_id": demo, "script": script})
                    self.assertEqual(service.core.show(demo)["queue"], [])
                    self.assertFalse(any(method == "POST" for method, _, _ in server.requests))
                    with self.assertRaises(StoreError): service.dispatch("ask", {"task_id": demo, "question": "PRIVATE_PASTED_TEXT"})
                    server.mode = "reasoning"
                    service.dispatch("run", {"task_id": demo})
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                    self.assertEqual(service.core.status(demo)["state"], "waiting")
                    task = service.core.show(demo)
                    self.assertEqual(task["requests"][0]["provider"], "local-openai")
                    self.assertNotIn("PRIVATE_CHAT_MARKER", json.dumps(server.requests))
                    inventory = json.dumps(service.dispatch("inventory", {}))
                    self.assertNotIn(server.endpoint, inventory)
                    self.assertNotIn("REASONING_MUST_NOT_BE_SAVED", json.dumps(task))
                    self.assertIs(service.registry.entries["local-openai"]["loaded"], True)
                    server.models = []
                    await service.refresh_inventory()
                    with self.assertRaises(StoreError): service.dispatch("demo_ask", {"task_id": demo, "question_index": 0})
        finally: await asyncio.to_thread(server.close)

    async def test_failed_endpoint_diagnostics_are_not_stored(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root:
                directory = server.config(Path(root) / "state")
                with Store(directory) as store:
                    service = CoreService(store); await service.refresh_inventory()
                    demo = service.dispatch("new_demo", {"fixture_id": "review"})
                    service.dispatch("configure", {"task_id": demo, "provider": "local-openai", "model": "fixture-small", "device": "local"})
                    server.mode = "error"; service.dispatch("run", {"task_id": demo})
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                    saved = service.core.show(demo)
                    self.assertEqual(saved["state"], "paused")
                    self.assertNotIn("PRIVATE_DIAGNOSTIC", json.dumps(saved))
        finally: await asyncio.to_thread(server.close)

    async def test_unavailable_streaming_is_reported_in_inventory(self):
        server = FixtureServer()
        try:
            with tempfile.TemporaryDirectory() as root:
                directory = server.config(Path(root) / "state")
                with Store(directory) as store:
                    service = CoreService(store); await service.refresh_inventory()
                    demo = service.dispatch("new_demo", {"fixture_id": "storage"})
                    service.dispatch("configure", {"task_id": demo, "provider": "local-openai", "model": "fixture-small", "device": "local"})
                    server.mode = "no_stream"; service.dispatch("run", {"task_id": demo})
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                    await service.refresh_inventory(retry_streaming=False)
                    entry = next(row for row in service.registry.inventory() if row["provider"] == "local-openai")
                    self.assertFalse(entry["streaming"]); self.assertFalse(entry["ready"])
                    self.assertEqual(entry["reason"], "streaming_unsupported")
                    self.assertEqual(service.core.show(demo)["requests"][0]["outcome"], "streaming_unavailable")
                    server.mode = "answer"
                    await service.refresh_inventory()
                    self.assertEqual(len(service.core.show(demo)["requests"]), 1)
                    service.dispatch("resume", {"task_id": demo})
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                    self.assertEqual(service.core.status(demo)["state"], "waiting")
        finally: await asyncio.to_thread(server.close)
