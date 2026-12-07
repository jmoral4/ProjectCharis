"""One persistent SQLite owner, with bounded owner-only Unix-socket commands."""

import asyncio
import os
import re
import signal
import socket
import sqlite3
import struct
import threading

from .core import Core
from .ipc import (IO_TIMEOUT, MAX_COMMAND_BYTES, MAX_RESPONSE_BYTES, PROTOCOL_VERSION,
                  ProtocolError, check_socket, decode, encode, frame, require_owner, socket_path)
from .provider import SCRIPT_SCENARIOS, ScriptedProvider
from .store import Store, StoreError, validate_objective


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
    }
    if command not in fields or not fields[command][0] <= set(args) <= fields[command][1]:
        raise ProtocolError("Unknown command or invalid command fields.")
    for key in ("task_id", "after", "limit"):
        if key in args:
            low, high = (0, 2**63 - 1) if key == "after" else (1, 20 if key == "limit" else 2**63 - 1)
            if type(args[key]) is not int or not low <= args[key] <= high:
                raise ProtocolError("Invalid command integer.")
    if "script" in args and (type(args["script"]) is not str or args["script"] not in SCRIPT_SCENARIOS):
        raise ProtocolError("Unknown scripted scenario.")
    if "new_turn" in args and type(args["new_turn"]) is not bool:
        raise ProtocolError("new_turn must be a boolean.")
    if "request_id" in args and (type(args["request_id"]) is not str or not re.fullmatch(r"[0-9a-f]{32}", args["request_id"])):
        raise ProtocolError("Invalid request ID.")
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
        listener.listen(MAX_CLIENTS)
        listener.setblocking(False)
        return listener, path.lstat()
    except BaseException:
        listener.close()
        raise


class CoreService:
    def __init__(self, store):
        self.core = Core(store)
        self.path = socket_path(store.path)
        self.stop = asyncio.Event()
        self.stopping = False
        self.failed = False
        self.clients = set()
        self.jobs = {}

    def dispatch(self, command, args):
        if self.stopping:
            raise StoreError("Core is stopping; reconnect after restarting it.")
        if command == "ping":
            return {"service": "charis-core", "pid": os.getpid(), "protocol": PROTOCOL_VERSION}
        if command == "shutdown":
            self.stopping = True
            return {"stopping": True}
        if command in ("run", "ask", "resume"):
            if len(self.jobs) >= MAX_ACTIVE_REQUESTS:
                raise StoreError("Core scripted capacity is busy; retry after an active request finishes.")
            task_id = args["task_id"]
            script = args.get("script", "answer")
            request_id, payload = self.core.prepare(
                task_id, command, question=args.get("question"),
                new_turn=args.get("new_turn", False), script=script,
            )
            cancel = threading.Event()
            job = asyncio.create_task(self.execute(request_id, payload, script, cancel))
            self.jobs[request_id] = (job, cancel)
            # Capture the committed admission before the job can finish.
            return self.core.status(task_id)
        if command == "cancel":
            task = self.core.status(args["task_id"])
            result = self.core.cancel(args["task_id"])
            job = self.jobs.get(task["active_request_id"])
            if job:
                job[1].set()  # Persistence precedes best-effort compute cancellation.
            return result
        if command == "new":
            return self.core.new(args["objective"])
        if command == "show":
            return self.core.show(args["task_id"])
        if command == "status":
            return self.core.status(args.get("task_id"))
        if command == "events":
            return self.core.events(args["task_id"], after=args.get("after", 0), limit=args.get("limit", 20))
        if command == "request_status":
            return self.core.request_status(args["request_id"])
        raise ProtocolError("Unknown owner command.")

    async def execute(self, request_id, payload, script, cancel):
        try:
            request = self.core.request_status(request_id)["request"]
            if request["status"] != "in_flight":
                return
            remaining = request["deadline"] - self.core.clock()
            if remaining <= 0:
                self.core.fail_request(request_id, "deadline_exceeded", "timed_out")
                return
            try:
                raw = await asyncio.wait_for(
                    asyncio.to_thread(ScriptedProvider(script).complete, payload, cancel=cancel),
                    timeout=remaining,
                )
            except TimeoutError:
                cancel.set()
                self.core.fail_request(request_id, "deadline_exceeded", "timed_out")
            except asyncio.CancelledError:
                cancel.set()
                raise
            except Exception:
                self.core.fail_request(request_id, "provider_failed", "failed")
            else:
                self.core.accept_response(request_id, raw)
        except Exception:
            self.failed = True
            self.stop.set()
        finally:
            self.jobs.pop(request_id, None)

    async def handle(self, reader, writer):
        current = asyncio.current_task()
        if len(self.clients) >= MAX_CLIENTS:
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
        listener, identity = prepare_socket(self.path)
        loop = asyncio.get_running_loop()
        server = None
        signals = []
        try:
            server = await asyncio.start_unix_server(self.handle, sock=listener, limit=MAX_COMMAND_BYTES + 4)
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, self.stop.set)
                signals.append(sig)
            print('{"ready":true,"protocol":1}', flush=True)
            await self.stop.wait()
        finally:
            self.stopping = True
            if server:
                server.close()
                await server.wait_closed()
            listener.close()
            # Persist interruption while the store is still exclusively owned.
            try:
                self.core.recover()
            finally:
                jobs = list(self.jobs.values())
                for job, cancel in jobs:
                    cancel.set()
                    job.cancel()
                await asyncio.gather(*(job for job, _ in jobs), return_exceptions=True)
                clients = list(self.clients)
                for client in clients:
                    client.cancel()
                await asyncio.gather(*clients, return_exceptions=True)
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


def serve(state_dir):
    with Store(state_dir) as store:
        asyncio.run(CoreService(store).run())
