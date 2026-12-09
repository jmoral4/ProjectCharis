"""One persistent SQLite owner, with bounded owner-only Unix-socket commands."""

import asyncio
import http.client
import json
import os
import re
import signal
import socket
import sqlite3
import struct
import threading

from .fixtures import DEVELOPMENT_FIXTURE
from .core import Core
from .ipc import (IO_TIMEOUT, MAX_COMMAND_BYTES, MAX_RESPONSE_BYTES, PROTOCOL_VERSION,
                  ProtocolError, check_socket, decode, encode, frame, require_owner, require_owner_transport, socket_path)
from .provider import SCRIPT_SCENARIOS, CapabilityUnavailable, InvalidReply, OutputLimitExceeded, ProviderError
from .providers import PlacementUnavailable, ProviderRegistry, SYNTHETIC_FIXTURES, UnsupportedRole
from .store import Store, StoreError, validate_objective
from .mesh import Mesh
from .macos_menu import status_item
from .windows_contained import MODEL as MANAGED_MODEL


MAX_CLIENTS = 64
MAX_ACTIVE_REQUESTS = 4


def validate_command(message):
    if (type(message) is not dict or set(message) != {"v", "command", "args"}
            or type(message["v"]) is not int or message["v"] != PROTOCOL_VERSION
            or type(message["command"]) is not str or type(message["args"]) is not dict):
        raise ProtocolError("Invalid owner command envelope or protocol version.")
    command, args = message["command"], message["args"]
    fields = {
        "ping": (set(), set()), "shutdown": (set(), set()),
        "new": ({"objective"}, {"objective"}),
        "show": ({"task_id"}, {"task_id"}), "status": (set(), {"task_id"}),
        "cancel": ({"task_id"}, {"task_id"}),
        "run": ({"task_id"}, {"task_id", "script"}),
        "ask": ({"task_id", "question"}, {"task_id", "question", "script"}),
        "resume": ({"task_id"}, {"task_id", "script", "new_turn"}),
        "events": ({"task_id"}, {"task_id", "after", "limit"}),
        "request_status": ({"request_id"}, {"request_id"}),
        "inventory": (set(), {"refresh"}), "fixtures": (set(), set()),
        "new_demo": ({"fixture_id"}, {"fixture_id"}),
        "development_ask": ({"task_id", "question"}, {"task_id", "question"}),
        "demo_ask": ({"task_id", "question_index"}, {"task_id", "question_index", "script"}),
        "configure": ({"task_id", "provider", "model", "device"}, {"task_id", "provider", "model", "device"}),
        "chat": ({"task_id"}, {"task_id"}),
        "queue_status": ({"queue_id"}, {"queue_id"}), "retry_queue": ({"queue_id"}, {"queue_id"}),
        "withdraw_queue": ({"queue_id"}, {"queue_id"}),
        "invite": (set(), set()), "devices": (set(), set()),
        "approve_device": ({"device", "fingerprint"}, {"device", "fingerprint"}),
        "revoke_device": ({"device"}, {"device"}),
        "review": ({"task_id"}, {"task_id"}),
        "clear_reviewer": ({"task_id"}, {"task_id"}),
        "configure_reviewer": ({"task_id", "provider", "model", "device"}, {"task_id", "provider", "model", "device", "material"}),
        "review_decision": ({"task_id", "delegation_id", "revision", "decision"}, {"task_id", "delegation_id", "revision", "decision", "provider", "model", "device"}),
    }
    for name, keys in (("new_development", {"device", "model", "fingerprint", "runtime", "objective", "store_id"}),
                       ("trust_host", {"device", "fingerprint", "runtime"}),
                       ("pin_private", {"device", "fingerprint", "runtime", "host_decision", "report"}),
                       ("approve_private", {"request_id", "scope"}),
                       ("host_status", {"device"}),
                       ("untrust_host", {"device"}),
                       ("pin_runtime", {"device", "fingerprint", "runtime", "role"}),
                       ("disclosure", {"request_id"}), ("approve_disclosure", {"request_id", "scope"})):
        fields[name] = (keys, keys)
    if command not in fields or not fields[command][0] <= set(args) <= fields[command][1]:
        raise ProtocolError("Unknown command or invalid command fields.")
    for key in ("task_id", "after", "limit", "queue_id", "question_index", "revision"):
        if key in args:
            low, high = (0, 2**63 - 1) if key in ("after", "question_index") else (1, 20 if key == "limit" else 2**63 - 1)
            if type(args[key]) is not int or not low <= args[key] <= high:
                raise ProtocolError("Invalid command integer.")
    if "script" in args and (type(args["script"]) is not str or args["script"] not in SCRIPT_SCENARIOS):
        raise ProtocolError("Unknown scripted scenario.")
    if "new_turn" in args and type(args["new_turn"]) is not bool:
        raise ProtocolError("new_turn must be a boolean.")
    if "refresh" in args and type(args["refresh"]) is not bool:
        raise ProtocolError("refresh must be a boolean.")
    for key in ("provider", "model", "device", "fixture_id"):
        if key in args and (type(args[key]) is not str or not re.fullmatch(r"[^\x00-\x1f\x7f]{1,256}", args[key])):
            raise ProtocolError("Invalid placement or fixture identifier.")
    if "store_id" in args and (type(args["store_id"]) is not str or not re.fullmatch("[0-9a-f]{32}", args["store_id"])):
        raise ProtocolError("Invalid development workspace")
    if "request_id" in args and (type(args["request_id"]) is not str or not re.fullmatch(r"[0-9a-f]{32}", args["request_id"])):
        raise ProtocolError("Invalid request ID.")
    if "fingerprint" in args and (type(args["fingerprint"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", args["fingerprint"])):
        raise ProtocolError("Invalid certificate fingerprint.")
    if "host_decision" in args and (type(args["host_decision"]) is not str
                                    or not re.fullmatch("[0-9a-f]{32}", args["host_decision"])):
        raise ProtocolError("Invalid host trust decision")
    for field in ("runtime", "scope", "report"):
        if field in args and (type(args[field]) is not str or not re.fullmatch("[0-9a-f]{64}", args[field])):
            raise ProtocolError("Invalid disclosure digest")
    if "role" in args and args["role"] not in ("answer", "reviewer"):
        raise ProtocolError("Invalid managed role")
    if "delegation_id" in args and (type(args["delegation_id"]) is not str or not re.fullmatch(r"[0-9a-f]{32}", args["delegation_id"])):
        raise ProtocolError("Invalid delegation ID")
    if "decision" in args:
        if args["decision"] not in ("approve", "retry", "reassign", "skip"):
            raise ProtocolError("Unknown review decision")
        placement = {"provider", "model", "device"} & set(args)
        if placement != ({"provider", "model", "device"} if args["decision"] == "reassign" else set()):
            raise ProtocolError("Only reassignment takes a complete placement")
    for key in ("objective", "question"):
        if key in args:
            validate_objective(args[key])
    return command, args


def prepare_socket(path):
    # Keep paths compatible with macOS's shorter sockaddr_un.sun_path.
    if len(os.fsencode(path)) >= 104:
        raise StoreError("State path is too long for a Unix socket; choose a shorter --state-dir.")
    try:
        previous = check_socket(path)
    except FileNotFoundError:
        previous = None
    if previous is not None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(IO_TIMEOUT)
            try:
                probe.connect(str(path))
            except ConnectionRefusedError:
                current = check_socket(path)
                if (current.st_dev, current.st_ino) != (previous.st_dev, previous.st_ino):
                    raise ProtocolError("Core socket changed during startup.")
                path.unlink()
            else:
                raise ProtocolError("Core socket is already in use; refusing to replace it.")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(str(path))
        path.chmod(0o600)
        identity = check_socket(path)
        listener.listen(MAX_CLIENTS)
        listener.setblocking(False)
        return listener, identity
    except BaseException:
        listener.close()
        raise


class CoreService:
    def __init__(self, store, *, relay_bind=None, vault=None):
        self.core = Core(store)
        self.path = socket_path(store.path)
        self.stop = asyncio.Event()
        self.stopping = False
        self.failed = False
        self.clients = set()
        self.jobs = {}
        self.registry = ProviderRegistry(store.path)
        self.inventory_lock = asyncio.Lock()
        self.relay_bind = relay_bind
        self.mesh = Mesh(self, vault)

    def resolve_placement(self, chat, placement, *, role=None, require_ready=False):
        if role is None:
            role = ("reviewer" if chat["task"]["parent_task_id"] is not None
                    else "main" if chat["review"]["settings"] is not None else "answer")
        mode = chat["session"]["mode"]
        managed = (placement["provider"] == "relay:" + placement["device"]
                   and placement["model"] == MANAGED_MODEL)

        if chat["session"]["fixture_id"] == DEVELOPMENT_FIXTURE:
            if mode != "synthetic" or not managed or role != "answer" or placement["device"] != chat["session"]["device"]:
                raise StoreError("Development chats are locked to their original answer model")
            self.mesh.disclosures.check_development(self.mesh.peers.get(placement["device"]),
                {**placement, "task_id": chat["task"]["id"]}, role)
            return self.registry.resolve(placement["provider"], placement["model"], placement["device"],
                                         mode, role=role, require_ready=require_ready)

        def check_managed():
            peer = self.mesh.peers.get(placement["device"])
            if peer is None:
                raise PlacementUnavailable("Managed Relay disconnected")
            self.mesh.disclosures.check(peer, placement, role, mode=mode)

        entry = self.registry.resolve(placement["provider"], placement["model"], placement["device"],
                                      mode, role=role, require_ready=require_ready,
                                      private_check=check_managed if managed else None)
        if require_ready and managed and mode == "synthetic":
            check_managed()
        return entry

    def dispatch(self, command, args):
        if self.failed:
            raise StoreError("Core stopped after an internal or storage failure; restart before issuing commands.")
        if self.stopping:
            raise StoreError("Core is stopping; reconnect after restarting it.")
        if command == "ping":
            store_id = self.core.db.execute("SELECT value FROM metadata WHERE key='store_id'").fetchone()[0]
            return {"service": "charis-core", "pid": os.getpid(), "protocol": PROTOCOL_VERSION, "store_id": store_id}
        if command == "shutdown":
            self.stopping = True
            return {"stopping": True}
        if command == "inventory":
            return self.registry.inventory()
        if command == "trust_host":
            return self.mesh.disclosures.trust_host(**args)
        if command == "host_status":
            return self.mesh.disclosures.host_status(**args)
        if command == "untrust_host":
            return self.mesh.untrust_host(**args)
        if command == "pin_private":
            return self.mesh.disclosures.pin_private(**args)
        if command == "approve_private":
            return self.mesh.disclosures.approve(**args, private=True)
        if command == "pin_runtime":
            return self.mesh.disclosures.pin(**args)
        if command == "disclosure":
            return self.mesh.disclosures.preview(**args)
        if command == "approve_disclosure":
            return self.mesh.disclosures.approve(**args)
        if command == "invite":
            return self.mesh.invite()
        if command == "devices":
            return self.mesh.devices()
        if command == "approve_device":
            return self.mesh.approve(args["device"], args["fingerprint"])
        if command == "revoke_device":
            return self.mesh.revoke(args["device"])
        if command == "fixtures":
            return [{"id": key, **value} for key, value in SYNTHETIC_FIXTURES.items()]
        if command == "new_development":
            if args["store_id"] != self.dispatch("ping", {})["store_id"]:
                raise StoreError("Development workspace changed")
            if args["model"] != MANAGED_MODEL:
                raise StoreError("Unsupported development model")
            device = args["device"]
            self.registry.resolve("relay:" + device, MANAGED_MODEL, device, "synthetic",
                                  role="answer", require_ready=True)
            return self.mesh.disclosures.start_development(device, args["fingerprint"], args["runtime"], args["objective"])
        if command == "new_demo":
            fixture = SYNTHETIC_FIXTURES.get(args["fixture_id"])
            if fixture is None:
                raise StoreError("Unknown demo fixture.")
            return self.core.store.new(fixture["objective"], mode="synthetic", fixture_id=args["fixture_id"])
        if command == "configure":
            self.resolve_placement(self.core.chat(args["task_id"]), args)
            return self.core.configure(args["task_id"], args["provider"], args["model"], args["device"])
        if command == "review":
            return self.core.reviews(args["task_id"])
        if command == "clear_reviewer":
            return self.core.clear_reviewer(args["task_id"])
        if command == "configure_reviewer":
            chat = self.core.chat(args["task_id"])
            self.resolve_placement(chat, chat["session"], role="main")
            self.resolve_placement(chat, args, role="reviewer")
            return self.core.configure_reviewer(args["task_id"], args["provider"], args["model"], args["device"], args.get("material"))
        if command == "review_decision":
            delegation = self.core.review_parent(args["task_id"])
            if delegation is None or delegation["id"] != args["delegation_id"]:
                raise StoreError("Unknown current review")
            placement = None
            if args["decision"] in ("approve", "retry", "reassign"):
                chosen = args if args["decision"] == "reassign" else delegation
                self.resolve_placement(self.core.chat(args["task_id"]), chosen, role="reviewer",
                                       require_ready=args["decision"] != "reassign")
                if args["decision"] == "reassign": placement = (args["provider"], args["model"], args["device"])
            result = self.core.review_action(args["task_id"], args["delegation_id"], args["revision"], args["decision"], placement)
            self.pump()
            return result
        if command == "withdraw_queue":
            result = self.core.withdraw_queue(args["queue_id"])
            self.pump()
            return result
        if command == "retry_queue":
            row = self.core.queue_status(args["queue_id"])["queue"]
            if row["state"] not in ("interrupted", "failed"):
                raise StoreError("Only interrupted or failed queued work can be retried.")
            delegation = self.core.db.execute("SELECT parent_turn_id FROM delegations WHERE continuation_queue_id=?", (row["id"],)).fetchone()
            if delegation and delegation["parent_turn_id"] != self.core.store.task(row["task_id"])["active_turn_id"]:
                raise StoreError("This review continuation belongs to an older turn")
            current_provider = self.core.chat(row["task_id"])["session"]["provider"]
            return self.enqueue(row["task_id"], row["command"], row["question"], bool(row["new_turn"]), (row["script"] if current_provider in ("scripted", "scripted-b") else None), retry=True, retry_of=row["id"])
        if command == "development_ask":
            return self.enqueue(args["task_id"], "ask", args["question"], False, None, development=True)
        if command == "demo_ask":
            session = self.core.chat(args["task_id"])["session"]
            fixture = SYNTHETIC_FIXTURES.get(session["fixture_id"])
            if session["mode"] != "synthetic" or fixture is None or args["question_index"] >= len(fixture["questions"]):
                raise StoreError("Unknown demo follow-up.")
            return self.enqueue(args["task_id"], "ask", fixture["questions"][args["question_index"]], False, args.get("script"), retry=True)
        if command in ("run", "ask", "resume"):
            task_id = args["task_id"]
            return self.enqueue(task_id, command, args.get("question"), args.get("new_turn", False), args.get("script"))
        if command == "cancel":
            result = self.core.cancel(args["task_id"])
            peer = self.mesh.peers.get(result["device"])
            if peer:
                peer.development.pop(args["task_id"], None)
            self.pump()
            return result
        if command == "new":
            return self.core.new(args["objective"])
        if command == "show":
            return self.core.show(args["task_id"])
        if command == "chat":
            chat = self.core.chat(args["task_id"])
            if chat["session"]["fixture_id"] == DEVELOPMENT_FIXTURE:
                try:
                    self.resolve_placement(chat, chat["session"])
                    chat["development_active"] = True
                except StoreError:
                    chat["development_active"] = False
            return chat
        if command == "queue_status":
            return self.core.queue_status(args["queue_id"])
        if command == "status":
            return self.core.status(args.get("task_id"))
        if command == "events":
            return self.core.events(args["task_id"], after=args.get("after", 0), limit=args.get("limit", 20))
        if command == "request_status":
            return self.core.request_status(args["request_id"])
        raise ProtocolError("Unknown owner command.")

    def enqueue(self, task_id, command, question, new_turn, script, *, retry=False, retry_of=None, development=False):
        chat = self.core.chat(task_id)
        session = chat["session"]
        if command == "ask" and not retry and development != (session["fixture_id"] == DEVELOPMENT_FIXTURE):
            raise StoreError("Use the matching chat composer for this task")
        if session["mode"] == "synthetic" and session["fixture_id"] != DEVELOPMENT_FIXTURE and command == "ask":
            fixture = SYNTHETIC_FIXTURES.get(session["fixture_id"])
            if not retry or fixture is None or question not in fixture["questions"]:
                raise StoreError("Demo chats accept only bundled follow-ups.")
        self.resolve_placement(chat, session, require_ready=True)
        if script is not None and session["provider"] not in ("scripted", "scripted-b"):
            raise StoreError("Explicit --script fixtures require a scripted provider; no work was queued.")
        queue_id = self.core.enqueue(task_id, command, question=question, new_turn=new_turn, script=script or "answer", retry_of=retry_of)
        self.pump()
        row = self.core.queue_status(queue_id)["queue"]
        return {**self.core.status(task_id), "queue_id": queue_id,
                "admission": row["state"], "request_id": row["request_id"], "reason": row["reason"]}

    def pump(self):
        if self.stopping or self.failed:
            return
        self.core.expire_reviews()
        for request_id, (_, cancel) in list(self.jobs.items()):
            request = self.core.request_status(request_id)["request"]
            if request["status"] != "in_flight":
                cancel.set()
                self.registry.cancel(request["provider"], request_id)
                self.mesh.cancel(request["device"], request_id)
        rows = self.core.db.execute("SELECT * FROM queue_items WHERE state='pending' ORDER BY CASE WHEN command IN ('run','resume') THEN 0 ELSE 1 END,id").fetchall()
        seen = set()
        for row in rows:
            task_id = row["task_id"]
            if task_id in seen:
                continue
            seen.add(task_id)
            task = self.core.store.task(task_id)
            expected = {"run": "ready", "ask": "waiting", "resume": "paused"}[row["command"]]
            if task["state"] != expected:
                continue
            busy = sum(self.core.request_status(request_id)["request"]["provider"] == row["provider"] for request_id in self.jobs)
            chat = self.core.chat(task_id)
            try:
                if any(row[key] != chat["session"][key] for key in ("provider", "model", "device")):
                    raise StoreError("Queued placement does not match the chat.")
                entry = self.resolve_placement(chat, row, require_ready=True)
                if len(self.jobs) >= MAX_ACTIVE_REQUESTS or busy >= entry["capacity"]:
                    continue
                request_id, payload = self.core.prepare(task_id, row["command"], question=row["question"],
                    new_turn=bool(row["new_turn"]), script=row["script"], queue_id=row["id"],
                    preflight=self.registry.preflight)
            except PlacementUnavailable:
                if not self.mesh.awaiting_cancel_cleanup(row["device"]):
                    self.core.fail_queue(row["id"], "provider_unavailable")
                continue
            except UnsupportedRole:
                self.core.fail_queue(row["id"], "unsupported_role")
                continue
            except StoreError:
                self.core.fail_queue(row["id"], "admission_rejected")
                continue
            cancel = threading.Event()
            job = asyncio.create_task(self.execute(request_id, payload, row["script"], cancel))
            self.jobs[request_id] = (job, cancel)

    async def refresh_inventory(self, *, retry_streaming=True):
        async with self.inventory_lock:
            entry = self.registry.entries.get("local-openai")
            retry = retry_streaming and entry is not None and not entry["streaming"]
            try:
                result = await asyncio.to_thread(self.registry.refresh)
            except (OSError, ProviderError, http.client.HTTPException):
                result = (None, "endpoint_unavailable") if entry is not None else None
            self.registry.apply_inventory(result, retry_streaming=retry)
            self.pump()

    async def inventory_loop(self):
        try:
            while True:
                await self.refresh_inventory(retry_streaming=False)
                await asyncio.sleep(5)
        except Exception:
            # An invariant or storage failure must not silently disable the scheduler.
            self.failed = True
            self.stop.set()

    async def record_stream(self, request_id, sequence, text):
        return self.core.stream(request_id, sequence, text)

    async def execute(self, request_id, payload, script, cancel):
        worker = None
        try:
            request = self.core.request_status(request_id)["request"]
            if request["status"] != "in_flight":
                return
            remaining = request["deadline"] - self.core.clock()
            if remaining <= 0:
                self.core.fail_request(request_id, "deadline_exceeded", "timed_out")
                return
            try:
                loop = asyncio.get_running_loop()
                sequence = 0
                def on_chunk(text):
                    nonlocal sequence
                    sequence += 1
                    accepted = asyncio.run_coroutine_threadsafe(self.record_stream(request_id, sequence, text), loop).result(timeout=IO_TIMEOUT)
                    if not accepted:
                        raise StoreError("Stream is no longer active.")
                if request["provider"].startswith("relay:"):
                    raw = await asyncio.wait_for(self.mesh.complete(request, payload), timeout=remaining)
                else:
                    worker = asyncio.create_task(asyncio.to_thread(self.registry.complete, request["provider"],
                        request["model"], script, payload, cancel, on_chunk))
                    done, _ = await asyncio.wait((worker,), timeout=remaining)
                    if not done:
                        raise TimeoutError
                    raw = worker.result()
            except TimeoutError:
                cancel.set()
                self.registry.cancel(request["provider"], request_id)
                self.mesh.cancel(request["device"], request_id)
                self.core.fail_request(request_id, "deadline_exceeded", "timed_out")
            except asyncio.CancelledError:
                cancel.set()
                self.registry.cancel(request["provider"], request_id)
                self.mesh.cancel(request["device"], request_id)
                raise
            except OutputLimitExceeded:
                self.core.fail_request(request_id, "output_limit", "failed")
            except InvalidReply:
                self.core.fail_request(request_id, "invalid_reply", "rejected")
            except CapabilityUnavailable:
                self.registry.entries[request["provider"]].update(streaming=False, ready=False, reason="streaming_unsupported")
                self.core.fail_request(request_id, "streaming_unavailable", "failed")
            except sqlite3.Error:
                raise  # Shared storage integrity is uncertain. Stop and recover.
            except Exception:
                self.core.fail_request(request_id, "provider_failed", "failed")
            else:
                self.core.accept_response(request_id, raw)
        except Exception:
            self.failed = True
            self.stop.set()
        finally:
            try:
                if worker is not None:
                    # A cancelled asyncio waiter cannot stop a running thread.
                    # Keep its slot (and the event loop for callbacks) until it exits.
                    drained = asyncio.gather(worker, return_exceptions=True)
                    try:
                        await asyncio.shield(drained)
                    except asyncio.CancelledError:
                        await drained
                        raise
            finally:
                self.jobs.pop(request_id, None)
                self.pump()

    async def handle(self, reader, writer):
        current = asyncio.current_task()
        if self.stopping or len(self.clients) >= MAX_CLIENTS:
            writer.transport.abort()
            return
        self.clients.add(current)
        shutdown = False
        try:
            # Verify the kernel-reported peer before reading or executing commands.
            require_owner(writer.get_extra_info("socket"))
            header = await asyncio.wait_for(reader.readexactly(4), IO_TIMEOUT)
            size = struct.unpack("!I", header)[0]
            if not 0 < size <= MAX_COMMAND_BYTES:
                raise ProtocolError("Invalid command size.")
            raw = await asyncio.wait_for(reader.readexactly(size), IO_TIMEOUT)
            command, args = validate_command(decode(raw))
            if command == "inventory" and args.get("refresh"):
                await self.refresh_inventory()
            result = self.dispatch(command, args)
            shutdown = command == "shutdown"
            response = {"v": PROTOCOL_VERSION, "ok": True, "result": result}
            await self.respond(writer, response)
        except (StoreError, sqlite3.Error) as error:
            if isinstance(error, sqlite3.Error):
                self.failed = True
                shutdown = True
                message = "Core storage failed; inspect status after restarting."
            else:
                message = str(error)
            try:
                await self.respond(writer, {"v": PROTOCOL_VERSION, "ok": False, "error": message})
            except (OSError, TimeoutError):
                pass
        except (OSError, TimeoutError, asyncio.IncompleteReadError):
            # A disconnected viewer owns no execution tasks.
            pass
        finally:
            if shutdown:
                self.stop.set()
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), IO_TIMEOUT)
            except (OSError, TimeoutError, asyncio.CancelledError):
                writer.transport.abort()
            finally:
                self.clients.discard(current)

    async def respond(self, writer, response):
        raw = encode(response, MAX_RESPONSE_BYTES)
        writer.write(frame(raw))
        await asyncio.wait_for(writer.drain(), IO_TIMEOUT)

    async def run(self):
        async with status_item("Core", self.stop):
            await self._run()

    async def _run(self):
        listener, identity = prepare_socket(self.path)
        loop = asyncio.get_running_loop()
        server = None
        signals = []
        inventory_task = None
        try:
            if self.relay_bind is not None:
                await self.mesh.start(*self.relay_bind)
            server = await asyncio.start_unix_server(self.handle, sock=listener, limit=MAX_COMMAND_BYTES + 4)
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, self.stop.set)
                signals.append(sig)
            print(json.dumps({"ready": True, "protocol": PROTOCOL_VERSION}, separators=(",", ":")), flush=True)
            inventory_task = asyncio.create_task(self.inventory_loop())
            await self.stop.wait()
        finally:
            self.stopping = True
            if server:
                server.close()
            clients = list(self.clients)
            for client in clients:
                client.cancel()
            await asyncio.gather(*clients, return_exceptions=True)
            if server:
                await server.wait_closed()
            listener.close()
            await self.mesh.close()
            if inventory_task:
                inventory_task.cancel()
                await asyncio.gather(inventory_task, return_exceptions=True)
            # Persist interruption while the store is still exclusively owned.
            try:
                self.core.recover()
            finally:
                jobs = list(self.jobs.values())
                for job, cancel in jobs:
                    cancel.set()
                    job.cancel()
                await asyncio.gather(*(job for job, _ in jobs), return_exceptions=True)
                for sig in signals:
                    loop.remove_signal_handler(sig)
                try:
                    current = self.path.lstat()
                    if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                        self.path.unlink()
                except FileNotFoundError:
                    pass
        if self.failed:
            raise StoreError("Core stopped after an internal or storage failure; committed work remains recoverable.")


def serve(state_dir, *, relay_bind=None):
    require_owner_transport()
    with Store(state_dir) as store:
        asyncio.run(CoreService(store, relay_bind=relay_bind).run())
