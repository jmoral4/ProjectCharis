"""Private Windows owner channel. Only explicit Mesh opt-in opens a TLS listener."""
import asyncio
from pathlib import Path
import sys

from .ipc import MAX_COMMAND_BYTES, MAX_RESPONSE_BYTES, PROTOCOL_VERSION
from .service import CoreService, validate_command
from .store import Store, StoreError
from .wire import decode, encode
from .windows_controls import control

COMMANDS = {"ping", "shutdown", "status", "inventory", "events", "new", "configure", "run",
            "ask", "cancel", "resume", "fixtures", "new_demo", "demo_ask", "chat", "retry_queue", "withdraw_queue",
            "configure_reviewer", "clear_reviewer", "review_decision", "devices",
            "approve_device", "revoke_device", "request_status"}


async def dispatch(service, request):
    if (type(request) is not dict or set(request) != {"command", "args"}
            or type(request["command"]) is not str or type(request["args"]) is not dict):
        raise StoreError("Invalid desktop request.")
    if request["command"] not in COMMANDS:
        return await control(service, request["command"], request["args"])
    command, args = validate_command({"v": PROTOCOL_VERSION, **request})
    if command == "inventory" and args.get("refresh"):
        await service.refresh_inventory()
    return service.dispatch(command, args)


async def serve(service):
    inventory = asyncio.create_task(service.inventory_loop())
    try:
        while not service.failed:
            line = await asyncio.to_thread(sys.stdin.buffer.readline, MAX_COMMAND_BYTES + 2)
            if service.failed:
                break
            if not line:
                # Detach the view. Finish admitted and queued work before releasing SQLite.
                while service.jobs and not service.failed:
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                break
            if len(line) > MAX_COMMAND_BYTES + 1 or not line.endswith(b"\n"):
                raise StoreError("Invalid desktop command size.")
            try:
                result = await dispatch(service, decode(line))
                response = encode({"result": result}, MAX_RESPONSE_BYTES)
            except StoreError as error:
                response = encode({"error": str(error)}, MAX_RESPONSE_BYTES)
            if service.failed:
                break
            sys.stdout.buffer.write(response + b"\n")
            sys.stdout.buffer.flush()
            if service.stopping:
                break
    finally:
        service.stopping = True
        inventory.cancel()
        await asyncio.gather(inventory, return_exceptions=True)
        await service.mesh.close()
        try:
            service.core.recover()
        finally:
            jobs = list(service.jobs.values())
            for job, cancel in jobs:
                cancel.set()
                job.cancel()
            await asyncio.gather(*(job for job, _ in jobs), return_exceptions=True)
    if service.failed:
        raise StoreError("Core stopped after an internal or storage failure; restart before issuing commands.")


if __name__ == "__main__":
    try:
        with Store(Path(sys.argv[1])) as store:
            asyncio.run(serve(CoreService(store)))
    except StoreError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
