"""Separately runnable Windows/macOS Relay. No Core DB or owner socket access."""
import argparse
import asyncio
import hashlib
import hmac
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
from .provider import ProviderError, OutputLimitExceeded
from .relay_files import check, lock, read_json, save_json
from .relay_protocol import HEARTBEAT_SECONDS, message, read, send, validate
from .wire import decode, ProtocolError
from . import windows_contained as cpu


async def connect(config, tls):
    reader, writer = await asyncio.wait_for(asyncio.open_connection(config["host"], config["port"],
        ssl=tls, server_hostname="charis-core", ssl_handshake_timeout=3, ssl_shutdown_timeout=1), 5)
    cert = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    if not cert or not hmac.compare_digest(hashlib.sha256(cert).hexdigest(), config["core_fingerprint"]):
        writer.transport.abort()
        raise ProtocolError("Core certificate fingerprint does not match; no pairing data sent")
    return reader, writer


async def join(state, invitation, host, label, endpoint, model, vault=None):
    vault = vault or KeyVault()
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
    validate(message("inventory", revision=1, model=model, loaded=False, ready=False, context_tokens=None))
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
        validate(message("inventory", revision=1, model=self.config["model"], loaded=False, ready=False, context_tokens=None))
        validate(message("joined", device=self.config["device"], certificate=self.config["certificate"],
                         ca=self.config["ca"], fingerprint=self.config["core_fingerprint"]))
        endpoint = self.config["endpoint"]
        if isinstance(endpoint, str) and endpoint.startswith(cpu.PREFIX):
            cpu.validate_endpoint(endpoint, self.config["model"])
            if (not isinstance(contained, cpu.Contained) or contained.endpoint != endpoint
                    or contained.report is None):
                raise StoreError("Paired contained runtime required")
            self.adapter = contained
        elif contained is not None:
            raise StoreError("Contained runtime requires a matching pairing")
        else:
            self.adapter = LocalProvider(endpoint)
        self.tls = context(self.config, vault)
        journal = state / ("attempts-" + self.config["device"] + ".sqlite3")
        # No prompts/results in this journal; duplicate attempts are never replayed.
        if os.name == "nt":
            from .relay_files import open_windows_database
            self.db = open_windows_database(journal)
        else:
            if journal.exists():
                check(journal)
            previous = os.umask(0o077)
            try:
                self.db = sqlite3.connect(journal, isolation_level=None)
            finally:
                os.umask(previous)
        self.db.execute("PRAGMA max_page_count=4096")
        self.db.execute("CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY, state TEXT NOT NULL) STRICT")
        self.job = None
        self.cancel = None
        self.request_id = None
        self.writer = None

    def inventory(self):
        if isinstance(self.adapter, cpu.Contained):
            return self.adapter.inventory()
        connection = self.adapter.connection(3)
        try:
            connection.request("GET", "/api/ps", headers=self.adapter.headers())
            response = connection.getresponse()
            if response.status != 200: raise ProviderError("Loaded inventory unavailable")
            raw = response.read(65537)
            if len(raw) > 65536: raise ProviderError("Loaded inventory too large")
            body = decode(raw)
            models = body.get("models") if isinstance(body, dict) else None
            if not isinstance(models, list): raise ProviderError("Invalid loaded inventory")
            row = next((row for row in models if isinstance(row, dict) and row.get("name") == self.config["model"]), None)
            context_tokens = row.get("context_length") if row else None
            if type(context_tokens) is not int or not 0 < context_tokens <= 2**31: context_tokens = None
            return bool(row), context_tokens
        finally:
            connection.close()

    async def heartbeat(self):
        revision = 0
        while True:
            try: ready, capacity = await asyncio.to_thread(self.inventory)
            except (OSError, StoreError, ProviderError): ready, capacity = False, None
            loaded = ready and not isinstance(self.adapter, cpu.Contained)
            revision += 1
            await send(self.writer, message("inventory", revision=revision, model=self.config["model"],
                                           loaded=loaded, ready=ready, context_tokens=capacity))
            await send(self.writer, message("ping"))
            await asyncio.sleep(HEARTBEAT_SECONDS)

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
            asyncio.run_coroutine_threadsafe(send(self.writer, message("chunk", request_id=request_id,
                sequence=sequence, text=text)), loop).result(timeout=4)
        worker = None
        try:
            # HTTP requires a resident model. A managed CPU pairing opts into cold starts.
            ready, _ = await asyncio.to_thread(self.inventory)
            if cancel.is_set():
                raise ProviderError("Cancelled")
            if not ready:
                await send(self.writer, message("error", request_id=request_id, reason="model_unavailable")); return
            await send(self.writer, message("ack", request_id=request_id))
            worker = asyncio.create_task(asyncio.to_thread(self.adapter.complete, value["payload"].encode(),
                model=self.config["model"], cancel=cancel, on_chunk=chunk))
            raw = await asyncio.wait_for(asyncio.shield(worker), value["timeout"])
            if cancel.is_set():
                raise ProviderError("Cancelled")
            await send(self.writer, message("result", request_id=request_id, payload=raw.decode()))
        except (OSError, StoreError, ProviderError, ValueError, TimeoutError) as error:
            reason = "cancelled" if cancel.is_set() else (
                "output_limit" if isinstance(error, OutputLimitExceeded) else "provider_failed")
            try: await send(self.writer, message("error", request_id=request_id, reason=reason))
            except (OSError, TimeoutError): pass
        finally:
            cancel.set(); self.adapter.cancel(request_id)
            if worker:
                # Keep capacity occupied until the provider worker actually exits.
                await asyncio.gather(worker, return_exceptions=True)
            self.db.execute("UPDATE attempts SET state='finished_or_uncertain' WHERE id=?", (request_id,))
            self.cancel = None; self.request_id = None

    async def session(self):
        reader, writer = await connect(self.config, self.tls)
        self.writer = writer
        heartbeat = None
        try:
            await send(writer, message("hello", device=self.config["device"]))
            welcome = await read(reader, 5)
            if welcome != message("welcome", device=self.config["device"]):
                raise ProtocolError("Unexpected Core greeting")
            heartbeat = asyncio.create_task(self.heartbeat())
            while True:
                value = await read(reader)
                if value["kind"] == "pong": continue
                if value["kind"] == "cancel":
                    if value["request_id"] == self.request_id:
                        self.cancel.set(); self.adapter.cancel(self.request_id)
                    continue
                if value["kind"] != "dispatch": raise ProtocolError("Unexpected Core operation")
                request_id = value["request_id"]
                if self.db.execute("SELECT 1 FROM attempts WHERE id=?", (request_id,)).fetchone():
                    await send(writer, message("error", request_id=request_id, reason="uncertain")); continue
                if self.job and not self.job.done():
                    await send(writer, message("error", request_id=request_id, reason="busy")); continue
                if value["model"] != self.config["model"]:
                    await send(writer, message("error", request_id=request_id, reason="model_unavailable")); continue
                payload = decode(value["payload"].encode())
                if (type(payload) is not dict or not {"v", "request_id", "objective", "input", "checkpoint"} <= set(payload) <= {"v", "request_id", "objective", "input", "checkpoint", "work"}
                        or type(payload["v"]) is not int or payload["v"] != 1 or payload["request_id"] != request_id):
                    raise ProtocolError("Invalid inference envelope")
                if self.db.execute("SELECT count(*) FROM attempts").fetchone()[0] >= 10000:
                    raise StoreError("Relay deduplication journal is full; re-pair with a new identity")
                self.db.execute("INSERT INTO attempts VALUES (?,'in_flight')", (request_id,))
                self.request_id = request_id
                self.cancel = threading.Event()
                self.job = asyncio.create_task(self.execute(value))
        finally:
            if heartbeat:
                heartbeat.cancel(); await asyncio.gather(heartbeat, return_exceptions=True)
            if self.job and not self.job.done():
                if self.cancel: self.cancel.set()
                if self.request_id: self.adapter.cancel(self.request_id)
                self.job.cancel()
                await asyncio.gather(self.job, return_exceptions=True)
            writer.close()
            try: await asyncio.wait_for(writer.wait_closed(), 1)
            except (OSError, TimeoutError): writer.transport.abort()

    async def serve(self):
        try:
            while True:
                try: await self.session()
                except (OSError, StoreError, ProviderError, TimeoutError, asyncio.IncompleteReadError):
                    print('{"state":"disconnected","retry_seconds":5}', flush=True)
                await asyncio.sleep(5)
        finally:
            self.db.close()


async def supervised(relay, stop_on_eof):
    if not stop_on_eof:
        return await relay.serve()
    loop = asyncio.get_running_loop()
    stopped = asyncio.Event()
    def watch():
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            if not loop.is_closed():
                loop.call_soon_threadsafe(stopped.set)
    threading.Thread(target=watch, daemon=True).start()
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
    serving.add_argument("--report", type=Path, help="Pinned Windows CPU adapter validation report")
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
                if args.runtime or args.gguf or args.report:
                    if not args.runtime or not args.gguf or not args.report:
                        raise StoreError("Contained runtime, weights and report required")
                    config = read_json(state / "relay.json")
                    cpu.validate_endpoint(config.get("endpoint"), config.get("model"))
                    with cpu.managed(args.runtime, args.gguf, config["endpoint"], report=args.report) as adapter:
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
    except (StoreError, ProviderError, subprocess.SubprocessError, OSError, ValueError,
            sqlite3.Error, asyncio.IncompleteReadError):
        print("Relay operation failed; inspect configuration, approval, credentials and endpoint availability.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
