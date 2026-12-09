"""Separately runnable Windows/macOS Relay. No Core DB or owner socket access."""
import argparse
import asyncio
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from .certificates import context, fingerprint, request_key
from .errors import StoreError
from .keyvault import KeyVault
from .local_provider import LocalProvider
from .macos_menu import status_item
from .provider import ProviderError, OutputLimitExceeded
from .relay_files import lock, open_database, read_json, save_json
from .relay_protocol import (HEARTBEAT_SECONDS, WORK_ROLES, Sender, envelope_role, message,
                             peer_certificate, read, send, validate)
from .wire import decode, ProtocolError
from . import windows_contained as cpu


class JournalFull(StoreError):
    def __init__(self):
        super().__init__("Relay deduplication journal is full; revoke this device and re-pair with a new identity.")


async def connect(config, tls):
    reader, writer = await asyncio.wait_for(asyncio.open_connection(config["host"], config["port"],
        ssl=tls, server_hostname="charis-core", ssl_handshake_timeout=3, ssl_shutdown_timeout=1), 5)
    try:
        cert = peer_certificate(writer)
        if not cert or not hmac.compare_digest(hashlib.sha256(cert).hexdigest(), config["core_fingerprint"]):
            raise ProtocolError("Core certificate fingerprint does not match; no pairing data sent")
    except (OSError, ValueError, ProtocolError):
        writer.transport.abort()
        raise
    return reader, writer


async def join(state, invitation, host, label, endpoint, model, vault=None):
    vault = KeyVault() if vault is None else vault
    if (state / "relay.json").exists():
        raise StoreError("Relay is already paired; disconnect locally before pairing again")
    if endpoint.startswith(cpu.PREFIX):
        cpu.validate_endpoint(endpoint, model)
    else:
        LocalProvider(endpoint)  # Fixed loopback destination only.
    if (type(invitation) is not dict or set(invitation) != {"v", "token", "fingerprint", "expires_at", "port"}
            or type(invitation["v"]) is not int or invitation["v"] != 1
            or type(invitation["port"]) is not int or not 1 <= invitation["port"] <= 65535
            or type(invitation["expires_at"]) not in (int, float) or not time.time() < invitation["expires_at"] <= time.time() + 600):
        raise ProtocolError("Invalid or expired invitation")
    key, csr = await asyncio.to_thread(request_key)
    outgoing = validate(message("join", token=invitation["token"], label=label, csr=csr))
    # Validate pin and model shape even before opening the socket.
    validate(message("joined", device="0" * 32, certificate="validation", ca="validation", fingerprint=invitation["fingerprint"]))
    validate(message("inventory", revision=1, model=model, loaded=False, ready=False, context_tokens=None, roles=["answer"]))
    config = {"v": 1, "host": str(ipaddress.ip_address(host)), "port": invitation["port"],
              "core_fingerprint": invitation["fingerprint"], "endpoint": endpoint, "model": model}
    reader, writer = await connect(config, context({}, bootstrap=True))
    try:
        await send(writer, outgoing)
        reply = await read(reader, 30)
        if reply["kind"] != "joined" or fingerprint(reply["certificate"]) != reply["fingerprint"]:
            raise ProtocolError("Invalid pairing response")
        identity = uuid.uuid4().hex
        vault.put(identity, key)
        config.update({"device": reply["device"], "certificate": reply["certificate"], "ca": reply["ca"],
                       "fingerprint": reply["fingerprint"], "key": identity})
        try:
            # Verify certificate/private-key pairing before saving public config.
            context(config, vault)
            save_json(state / "relay.json", config)
        except BaseException:
            vault.delete(identity)
            raise
        return {"device": reply["device"], "fingerprint": reply["fingerprint"], "state": "pending_owner_approval"}
    finally:
        writer.close()
        try: await asyncio.wait_for(writer.wait_closed(), 1)
        except (OSError, TimeoutError): writer.transport.abort()


class Relay:
    def __init__(self, state, vault=None, *, contained=None):
        self.state = state
        self.config = read_json(state / "relay.json")
        required = {"v", "host", "port", "core_fingerprint", "endpoint", "model", "device", "certificate", "ca", "fingerprint", "key"}
        if (type(self.config) is not dict or set(self.config) != required
                or type(self.config["v"]) is not int or self.config["v"] != 1
                or type(self.config["port"]) is not int or not 1 <= self.config["port"] <= 65535):
            raise StoreError("Invalid Relay configuration")
        ipaddress.ip_address(self.config["host"])
        validate(message("hello", device=self.config["device"]))
        validate(message("inventory", revision=1, model=self.config["model"], loaded=False, ready=False, context_tokens=None, roles=["answer"]))
        validate(message("joined", device=self.config["device"], certificate=self.config["certificate"],
                         ca=self.config["ca"], fingerprint=self.config["core_fingerprint"]))
        endpoint = self.config["endpoint"]
        if isinstance(endpoint, str) and endpoint.startswith(cpu.PREFIX):
            cpu.validate_endpoint(endpoint, self.config["model"])
            if not isinstance(contained, cpu.Contained) or contained.endpoint != endpoint:
                raise StoreError("Paired contained runtime required")
            self.adapter = contained
        elif contained is not None:
            raise StoreError("Contained runtime requires a matching pairing")
        else:
            self.adapter = LocalProvider(endpoint)
        self.tls = context(self.config, vault)
        journal = state / ("attempts-" + self.config["device"] + ".sqlite3")
        # No prompts/results in this journal; duplicate attempts are never replayed.
        self.db = open_database(journal)
        try:
            if self.db.execute("PRAGMA max_page_count=4096").fetchone()[0] != 4096:
                raise StoreError("Relay attempt database exceeds its page limit")
            self.db.execute("CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, state TEXT NOT NULL) STRICT")
        except BaseException:
            self.db.close()
            raise
        self.job = None
        self.cancel = None
        self.request_id = None

    @property
    def roles(self):
        if isinstance(self.adapter, cpu.Contained):
            return ["answer", "reviewer"]
        if isinstance(self.adapter, LocalProvider):
            return list(WORK_ROLES)
        raise ProviderError("Unknown Relay adapter")

    def inventory(self):
        if isinstance(self.adapter, cpu.Contained):
            return self.adapter.inventory()
        row = self.adapter.resident_model(self.config["model"])
        context_tokens = row.get("context_length") if row is not None else None
        if type(context_tokens) is not int or not 0 < context_tokens <= 2**31: context_tokens = None
        return row is not None, context_tokens

    async def heartbeat(self):
        revision = 0
        while True:
            try: ready, capacity = await asyncio.to_thread(self.inventory)
            except (OSError, http.client.HTTPException, StoreError, ProviderError): ready, capacity = False, None
            loaded = ready and not isinstance(self.adapter, cpu.Contained)
            revision += 1
            report = message("inventory", revision=revision, model=self.config["model"],
                             loaded=loaded, ready=ready, context_tokens=capacity, roles=self.roles)
            if isinstance(self.adapter, cpu.Contained):
                report.update(kind="managed_inventory", runtime=self.adapter.runtime_digest())
            await self.send(report)
            await self.send(message("ping"))
            await asyncio.sleep(HEARTBEAT_SECONDS)

    def check_payload(self, value):
        payload = decode(value["payload"].encode())
        required = {"v", "request_id", "objective", "input", "checkpoint"}
        if (type(payload) is not dict or not required <= set(payload) <= required | {"work"}
                or type(payload["v"]) is not int or payload["v"] != 1
                or payload["request_id"] != value["request_id"]):
            raise ProtocolError("Invalid inference envelope")
        return envelope_role(payload)

    async def execute(self, value):
        request_id = value["request_id"]
        sequence = 0
        cancel = self.cancel
        loop = asyncio.get_running_loop()
        def chunk(text):
            nonlocal sequence
            if cancel.is_set():
                raise ProviderError("Cancelled")
            sequence += 1
            pending = asyncio.run_coroutine_threadsafe(self.send(message("chunk", request_id=request_id,
                sequence=sequence, text=text), cancel=cancel), loop)
            try: pending.result(timeout=4)
            except TimeoutError:
                pending.cancel()
                raise
        worker = None
        try:
            if cancel.is_set():
                raise ProviderError("Cancelled")
            bound = value["kind"] == "prepare"
            if bound:
                worker = asyncio.create_task(asyncio.to_thread(
                    self.adapter.verify_binding, value["runtime"], cancel, request_id=request_id))
                await asyncio.wait_for(asyncio.shield(worker), 45)
                if cancel.is_set():
                    raise ProviderError("Cancelled")
                delivery = loop.create_future()
                self.delivery = (value, delivery)
                await self.send(dict(value, kind="bound"), cancel=cancel)
                value = await asyncio.wait_for(delivery, 10)
                if value is None:
                    return  # Session teardown. Finalize without writing to the closing peer.
            # HTTP requires a resident model. A managed CPU pairing opts into cold starts.
            ready, _ = await asyncio.to_thread(self.inventory)
            if cancel.is_set():
                raise ProviderError("Cancelled")
            if not ready:
                terminal = message("error", request_id=request_id, reason="model_unavailable")
            else:
                await self.send(message("ack", request_id=request_id))
                complete = self.adapter.complete_bound if bound else self.adapter.complete
                options = {"expected": value["runtime"]} if bound else {}
                worker = asyncio.create_task(asyncio.to_thread(complete, value["payload"].encode(),
                    model=self.config["model"], cancel=cancel, on_chunk=chunk, **options))
                done, _ = await asyncio.wait((worker,), timeout=value["timeout"])
                if not done:
                    raise TimeoutError
                raw = worker.result()
                if cancel.is_set():
                    raise ProviderError("Cancelled")
                terminal = validate(message("result", request_id=request_id, payload=raw.decode()))
        except (OSError, http.client.HTTPException, StoreError, ProviderError, ValueError) as error:
            reason = "cancelled" if cancel.is_set() else (
                "output_limit" if isinstance(error, OutputLimitExceeded) else "provider_failed")
            terminal = message("error", request_id=request_id, reason=reason)
        finally:
            cancel.set()
            if worker:
                # Keep capacity occupied until the provider worker actually exits.
                if not worker.done():
                    self.adapter.cancel(request_id)
                await asyncio.gather(worker, return_exceptions=True)
            self.db.execute("UPDATE attempts SET state='finished_or_uncertain' WHERE id=?", (request_id,))
            self.delivery = None
            self.cancel = None; self.request_id = None
        # A terminal frame lets Core dispatch again. Journal and release the
        # actual worker first, not merely its asyncio waiter.
        await self.send(terminal)

    async def session(self):
        remaining = 10000 - self.db.execute("SELECT count(*) FROM attempts").fetchone()[0]
        if remaining <= 0:
            raise JournalFull()
        reader, writer = await connect(self.config, self.tls)
        self.send = Sender(writer)
        self.job = self.delivery = None
        heartbeat = None
        def finish_task(task):
            if not task.cancelled() and task.exception() is not None:
                writer.transport.abort()
            elif task is self.job and remaining == 0:
                # Flush the last attempt's terminal frame, then retire the
                # identity. A full journal is permanent, not a reconnect event.
                writer.close()
        try:
            await self.send(message("hello", device=self.config["device"]))
            welcome = await read(reader, 5)
            if welcome != message("welcome", device=self.config["device"]):
                raise ProtocolError("Unexpected Core greeting")
            heartbeat = asyncio.create_task(self.heartbeat())
            heartbeat.add_done_callback(finish_task)
            while True:
                value = await read(reader)
                if value["kind"] == "pong": continue
                if value["kind"] == "bound_dispatch":
                    if self.delivery is None:
                        raise ProtocolError("No verified runtime reservation")
                    # Validate peer input here, outside execute's provider error handler.
                    expected, delivery = self.delivery
                    if (delivery.done() or any(value[k] != expected[k]
                                               for k in ("request_id", "runtime", "role", "model"))
                            or self.check_payload(value) != expected["role"]):
                        raise ProtocolError("Managed attempt changed")
                    delivery.set_result(value)
                    continue
                managed = isinstance(self.adapter, cpu.Contained)
                if value["kind"] != ("prepare" if managed else "dispatch"):
                    raise ProtocolError("Unexpected Core operation")
                request_id = value["request_id"]
                if self.db.execute("SELECT 1 FROM attempts WHERE id=?", (request_id,)).fetchone():
                    await self.send(message("error", request_id=request_id, reason="uncertain")); continue
                if self.request_id is not None:
                    await self.send(message("error", request_id=request_id, reason="busy")); continue
                if self.job:
                    await self.job  # May still be draining its terminal frame.
                if value["model"] != self.config["model"]:
                    await self.send(message("error", request_id=request_id, reason="model_unavailable")); continue
                role = value["role"] if managed else self.check_payload(value)
                if role not in self.roles:
                    await self.send(message("error", request_id=request_id, reason="unsupported_role")); continue
                if remaining == 0:
                    raise JournalFull()
                self.db.execute("INSERT INTO attempts VALUES (?,'in_flight')", (request_id,))
                remaining -= 1
                self.request_id = request_id
                self.cancel = threading.Event()
                self.job = asyncio.create_task(self.execute(value))
                self.job.add_done_callback(finish_task)
        finally:
            if heartbeat:
                heartbeat.cancel()
            if self.delivery is not None and not self.delivery[1].done():
                # A cancelled child task would propagate CancelledError
                # through session() and stop the reconnect loop.
                self.delivery[1].set_result(None)
            if self.cancel:
                self.cancel.set(); self.adapter.cancel(self.request_id)
            writer.close()
            try:
                tasks = [task for task in (heartbeat, self.job) if task is not None]
                cleanup = asyncio.gather(*tasks, return_exceptions=True)
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    await cleanup
                    raise
                if not asyncio.current_task().cancelling():
                    for task in tasks:
                        if not task.cancelled(): task.result()
                    if remaining == 0:
                        raise JournalFull()
            finally:
                try: await asyncio.wait_for(writer.wait_closed(), 1)
                except (OSError, TimeoutError): writer.transport.abort()

    async def serve(self):
        try:
            while True:
                try: await self.session()
                except JournalFull:
                    raise
                except (OSError, StoreError, ProviderError, TimeoutError, asyncio.IncompleteReadError):
                    print('{"state":"disconnected","retry_seconds":5}', flush=True)
                await asyncio.sleep(5)
        finally:
            self.db.close()


async def supervised(relay, stop_on_eof):
    if not stop_on_eof and sys.platform not in ("win32", "darwin"):
        return await relay.serve()
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()

    def request_stop():
        try:
            loop.call_soon_threadsafe(stopped.set)
        except RuntimeError:
            pass  # The supervisor may close stdin after the loop exits.

    def watch():
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            request_stop()

    if stop_on_eof:
        threading.Thread(target=watch, daemon=True).start()
    if sys.platform == "win32":
        from .windows_tray import RelayTray
        with RelayTray(request_stop):
            return await _until_stopped(relay, stopped)
    async with status_item("Relay", stopped):
        return await _until_stopped(relay, stopped)


async def _until_stopped(relay, stopped):
    service = asyncio.create_task(relay.serve())
    waiter = asyncio.create_task(stopped.wait())
    try:
        await asyncio.wait((service, waiter), return_when=asyncio.FIRST_COMPLETED)
        if service.done():
            await service
    finally:
        service.cancel()
        waiter.cancel()
        await asyncio.gather(service, waiter, return_exceptions=True)


def main(argv=None):
    default = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "Library/Application Support"))) / "CharisRelay"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=default)
    commands = parser.add_subparsers(dest="command", required=True)
    joining = commands.add_parser("join", help="read a private invitation JSON from stdin")
    joining.add_argument("--core", required=True, type=ipaddress.ip_address)
    joining.add_argument("--label", required=True)
    joining.add_argument("--endpoint", required=True)
    joining.add_argument("--model", required=True)
    commands.add_parser("status")
    serving = commands.add_parser("serve")
    serving.add_argument("--runtime", type=Path, help="Opt-in Windows CPU build directory")
    serving.add_argument("--gguf", type=Path, help="Owner-selected local Mistral Nemo weights")
    serving.add_argument("--stop-on-eof", action="store_true", help="Stop on a supervisor stdin byte or EOF")
    commands.add_parser("disconnect", help="remove local credential; revoke at Core separately")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            config = read_json(args.state_dir / "relay.json")
            result = {key: config[key] for key in ("device", "fingerprint", "host", "port", "model")}
            result["state"] = "configured; use Core devices for current approval/connectivity"
            print(json.dumps(result, ensure_ascii=True))
            return 0
        with lock(args.state_dir) as state:
            if args.command == "join":
                raw = sys.stdin.buffer.read(65537)
                if len(raw) > 65536: raise StoreError("Invitation exceeds limit")
                result = asyncio.run(join(state, decode(raw), str(args.core), args.label, args.endpoint, args.model))
            elif args.command == "serve":
                if args.runtime or args.gguf:
                    if not args.runtime or not args.gguf:
                        raise StoreError("Contained runtime and weights required")
                    config = read_json(state / "relay.json")
                    cpu.validate_endpoint(config.get("endpoint"), config.get("model"))
                    with cpu.managed(args.runtime, args.gguf, config["endpoint"]) as adapter:
                        asyncio.run(supervised(Relay(state, contained=adapter), args.stop_on_eof))
                else:
                    asyncio.run(supervised(Relay(state), args.stop_on_eof))
                return 0
            else:
                config = read_json(state / "relay.json")
                if args.command == "disconnect":
                    KeyVault().delete(config["key"])
                    (state / "relay.json").unlink()
                    result = {"state": "disconnected", "revoke_at_core": config["device"]}
            print(json.dumps(result, ensure_ascii=True))
            return 0
    except JournalFull as error:
        print(str(error), file=sys.stderr)
        return 1
    except (StoreError, ProviderError, subprocess.SubprocessError, OSError, ValueError,
            sqlite3.Error, asyncio.IncompleteReadError):
        print("Relay operation failed; inspect configuration, approval, credentials and endpoint availability.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
