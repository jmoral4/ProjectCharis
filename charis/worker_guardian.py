"""Trusted lifetime guardian. Invoked by absolute path with isolated Python.

Never import the application or accept model-controlled arguments here. The
untrusted child gets only three pipes. EOF on the separate parent lifetime pipe
kills/reaps it. The sandbox denies process-fork, including posix_spawn children.
"""
import os
import resource
import selectors
import signal
import subprocess
import sys
import time


def main():
    lifetime, cwd, profile, *argv = sys.argv[1:]
    original_lifetime = int(lifetime)
    # A busy Core may hand us fd 100+. Move it below our hard descriptor cap
    # before creating the selector. dup also makes it non-inheritable, providing
    # a second barrier independent of Popen(close_fds=True).
    lifetime = os.dup(original_lifetime)
    os.close(original_lifetime)
    if lifetime >= 64:
        os.close(lifetime)
        return 1
    # A cancelled launch must not create a worker after the owner has gone away.
    os.set_blocking(lifetime, False)
    try:
        if os.read(lifetime, 1) == b"":
            return 1
    except BlockingIOError:
        pass
    # Hard limits are inherited and cannot be raised by the model process.
    # No core dumps may retain prompts after an engine crash.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CPU, (360, 360))
    child = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", profile, *argv],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        close_fds=True, cwd=cwd, env=dict(os.environ), start_new_session=True)
    selector = None
    try:
        selector = selectors.DefaultSelector()
        # Every operation after spawn is covered by teardown, including failed
        # selector registration under host resource pressure.
        selector.register(lifetime, selectors.EVENT_READ, "lifetime")
        selector.register(0, selectors.EVENT_READ, "input")
        selector.register(child.stdout, selectors.EVENT_READ, "output")
        os.set_blocking(child.stdin.fileno(), False)
        os.set_blocking(1, False)
        pending = bytearray()
        output = bytearray()
        received = emitted = 0
        input_eof = output_eof = False
        deadline = time.monotonic() + 95
        while time.monotonic() < deadline:
            for key, _ in selector.select(0.02):
                if key.data == "lifetime":
                    return 1
                if key.data == "input":
                    data = os.read(0, 8192)
                    received += len(data)
                    if received > 65540:  # 64 KiB prompt plus native length prefix
                        return 1
                    pending.extend(data)
                    if not data:
                        selector.unregister(0)
                        input_eof = True
                if key.data == "output":
                    data = os.read(child.stdout.fileno(), 8192)
                    emitted += len(data)
                    if emitted > 65536:
                        return 1
                    output.extend(data)
                    if not data:
                        selector.unregister(child.stdout)
                        output_eof = True
            if pending:
                try:
                    count = os.write(child.stdin.fileno(), pending)
                    del pending[:count]
                except BlockingIOError:
                    pass
                except BrokenPipeError:
                    return 1
            if input_eof and not pending and not child.stdin.closed:
                child.stdin.close()
            if output:
                try:
                    count = os.write(1, output)
                    del output[:count]
                except BlockingIOError:
                    pass
            # Reap only after the last kill: the owned PID cannot be recycled
            # between checking exit and teardown.
            if output_eof and not output:
                return child.wait(timeout=1)
        return 1
    finally:
        if child.returncode is None:
            try:
                os.kill(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=3)
        child.stdin.close()
        child.stdout.close()
        if selector is not None:
            selector.close()
        os.close(lifetime)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(1)
