"""Trusted lifetime guardian. Invoked by absolute path with isolated Python.

Never import the application or accept model-controlled arguments here. The
untrusted child gets only three pipes. EOF on the separate parent lifetime pipe
kills/reaps it. The sandbox denies process-fork, including posix_spawn children.
"""
import ctypes
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time


def clean_environment():
    return {"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "TMPDIR": "/var/empty",
            "LANG": "C", "LC_ALL": "C"}


MEMORY_LIMIT = 16 * 1024**3


class _Usage(ctypes.Structure):
    # Darwin sys/resource.h, struct rusage_info_v0. No newer fields requested.
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64) for name in (
            "user", "system", "idle", "interrupts", "pageins", "wired",
            "resident", "footprint", "start", "exit")]


def memory_monitor():
    # Darwin aliases RLIMIT_AS to RLIMIT_RSS and rejects finite limits with
    # EINVAL. Check libproc before launch and fail closed on sampling errors.
    usage = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pid_rusage
    usage.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.POINTER(_Usage))
    usage.restype = ctypes.c_int

    def measure(pid):
        row = _Usage()
        if usage(pid, 0, ctypes.byref(row)) != 0:
            raise OSError(ctypes.get_errno(), "Cannot monitor worker memory")
        return max(row.footprint, row.resident)

    if not measure(os.getpid()):
        raise RuntimeError("Cannot verify memory accounting")
    return measure


def set_worker_limits():
    import resource

    for kind, requested in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0),
                            (resource.RLIMIT_NOFILE, 64), (resource.RLIMIT_CPU, 360)):
        inherited = resource.getrlimit(kind)
        limit = min([requested, *(v for v in inherited if v != resource.RLIM_INFINITY)])
        resource.setrlimit(kind, (limit, limit))


def main():
    lifetime, cwd, profile_file, deadline, *argv = sys.argv[1:]
    # Never signal a caller's group when invoked outside the owning launcher.
    if os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
        return 1
    completed = False
    try:
        status = supervise(int(lifetime), cwd, profile_file, float(deadline), argv)
        completed = status == 0
        return status
    finally:
        try:
            Path(profile_file).unlink(missing_ok=True)
        finally:
            if not completed:
                # The worker inherits our private group. After direct-child
                # teardown, sweep the group (including this guardian) on abort.
                os.killpg(os.getpid(), signal.SIGKILL)


def supervise(original_lifetime, cwd, profile_file, deadline, argv):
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
    measure = memory_monitor()
    set_worker_limits()
    if time.monotonic() >= deadline:
        return 1
    child = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", profile_file, *argv],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        close_fds=True, cwd=cwd, env=clean_environment())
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
        while time.monotonic() < deadline:
            if child.returncode is None:
                try:
                    if measure(child.pid) > MEMORY_LIMIT:
                        return 1
                except OSError:
                    # A short-lived worker can exit before its final pipe read.
                    if child.poll() is None:
                        raise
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
            if output_eof and not output:
                return child.wait(timeout=min(1, max(0, deadline - time.monotonic())))
        return 1
    finally:
        if child.returncode is None:
            child.kill()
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
