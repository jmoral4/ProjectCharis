"""Private child of the Windows UI. No listening socket or Relay endpoint."""
import asyncio
from pathlib import Path
import sys

from .ipc import MAX_COMMAND_BYTES, MAX_RESPONSE_BYTES, PROTOCOL_VERSION
from .service import CoreService, validate_command
from .store import Store, StoreError
from .wire import decode, encode

COMMANDS = {"ping", "status", "inventory", "events", "new", "configure", "run",
            "ask", "cancel", "resume", "fixtures", "new_demo", "demo_ask", "chat", "retry_queue"}


async def serve(service):
    inventory = asyncio.create_task(service.inventory_loop())
    try:
        while not service.failed:
            line = await asyncio.to_thread(sys.stdin.buffer.readline, MAX_COMMAND_BYTES + 2)
            if not line:
                # Detach the view. Finish admitted and queued work before releasing SQLite.
                while service.jobs and not service.failed:
                    await asyncio.gather(*(job for job, _ in list(service.jobs.values())))
                break
            if len(line) > MAX_COMMAND_BYTES + 1 or not line.endswith(b"\n"):
                raise StoreError("Invalid desktop command size.")
            try:
                request = decode(line)
                if type(request) is not dict or set(request) != {"command", "args"}:
                    raise StoreError("Invalid desktop request.")
                command, args = validate_command({"v": PROTOCOL_VERSION, **request})
                if command not in COMMANDS:
                    raise StoreError("Command unavailable in Windows Desktop.")
                result = service.dispatch(command, args)
                response = encode({"result": result}, MAX_RESPONSE_BYTES)
            except StoreError as error:
                response = encode({"error": str(error)}, MAX_RESPONSE_BYTES)
            sys.stdout.buffer.write(response + b"\n")
            sys.stdout.buffer.flush()
    finally:
        service.stopping = True
        inventory.cancel()
        await asyncio.gather(inventory, return_exceptions=True)
        service.core.recover()
        for job, cancel in list(service.jobs.values()):
            cancel.set()
            job.cancel()
        await asyncio.gather(*(job for job, _ in list(service.jobs.values())), return_exceptions=True)


if __name__ == "__main__":
    try:
        with Store(Path(sys.argv[1])) as store:
            asyncio.run(serve(CoreService(store)))
    except StoreError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
