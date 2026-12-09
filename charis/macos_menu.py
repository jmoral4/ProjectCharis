"""One macOS status item per foreground service, connected by private pipes."""

import asyncio
from contextlib import asynccontextmanager
import os
import pkgutil
import sys


async def _launch(role):
    source = pkgutil.get_data("charis", "macos_menu.js")
    if not source:
        raise OSError("Missing menu resource")
    script = source.decode("utf-8")
    return await asyncio.create_subprocess_exec(
        "/usr/bin/osascript", "-l", "JavaScript", "-e", script, role, str(os.getpid()),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=64, cwd="/", env={"PATH": "/usr/bin:/bin"},
        start_new_session=True, close_fds=True,
    )


async def _watch(role, stop):
    process = None
    try:
        # A fast shutdown can race asyncio's pipe setup. Take ownership of
        # the child before propagating cancellation so we always reap it.
        launch = asyncio.create_task(_launch(role))
        try:
            process = await asyncio.shield(launch)
        except asyncio.CancelledError:
            process = await launch
            raise
        if await asyncio.wait_for(process.stdout.read(1), 5) != b"R":
            raise OSError("Menu did not start")
        if await process.stdout.read(1) != b"Q":
            raise OSError("Menu closed")
        stop.set()
        # Keep the item until the service leaves its run loop.
        await asyncio.Future()
    except (OSError, TimeoutError):
        print(f"Charis {role} menu bar unavailable. Use Ctrl-C in this terminal to quit.",
              file=sys.stderr, flush=True)
    finally:
        if process is not None:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 1)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()


@asynccontextmanager
async def status_item(role, stop):
    if role not in ("Core", "Relay"):
        raise ValueError("Unknown service")
    try:
        interactive = sys.platform == "darwin" and os.stat("/dev/console").st_uid == os.getuid()
    except OSError:
        interactive = False
    if not interactive:
        yield
        return
    watcher = asyncio.create_task(_watch(role, stop))
    try:
        yield
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
