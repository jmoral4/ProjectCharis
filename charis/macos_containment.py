"""Experimental macOS process containment, not private-workload authorization.

The policy has no network, writes, fork, IPC or credential-service grants.
Inference is CPU-only. A separate trusted guardian owns the worker and kills it
when its Core-owned lifetime pipe closes, including abrupt parent death.
"""
import hashlib
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import NamedTuple

from .worker_guardian import clean_environment


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def policy(read_files, executables):
    profile, _ = _resolve_policy(read_files, executables)
    return profile


def _resolve_policy(read_files, executables):
    # JSON string escaping is compatible with these SBPL path strings; reject
    # control/non-ASCII characters rather than introduce another escape syntax.
    def literal(path):
        path = str(path)
        if any(ord(c) < 32 or ord(c) > 126 for c in path):
            raise ValueError("Unsupported sandbox path")
        return "(literal " + json.dumps(path) + ")"

    requested_exec = {Path(p).absolute() for p in executables}
    if not requested_exec:
        raise ValueError("At least one executable is required")
    requested = requested_exec | {Path(p).absolute() for p in read_files}
    targets = {p: p.resolve(strict=True) for p in requested}
    files = set(targets.values())
    if not all(p.is_file() for p in files):
        raise ValueError("Only regular files may be granted")
    reads = " ".join(literal(path) for path in sorted(files))
    executes = " ".join(literal(path) for path in sorted({targets[p] for p in requested_exec}))
    metadata = (requested - files) | {p for f in requested | files for p in f.parents}
    parents = " ".join(literal(path) for path in sorted(metadata))
    return f'''(version 1)
(deny default)
(allow process-exec {executes})
(allow sysctl-read (sysctl-name "hw.ncpu") (sysctl-name "hw.physicalcpu")
 (sysctl-name "hw.logicalcpu") (sysctl-name "hw.memsize") (sysctl-name "hw.pagesize"))
(allow file-read-metadata {parents})
(allow file-read-data (literal "/"))
(allow file-read* (subpath "/System/Library/Frameworks") (subpath "/System/Library/PrivateFrameworks")
 (subpath "/System/Library/dyld") (subpath "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld")
 (subpath "/System/Volumes/Preboot/Cryptexes/OS/usr/lib") (subpath "/usr/lib")
 (literal "/dev/null") (literal "/dev/random") (literal "/dev/urandom")
 (literal "/dev/fd/0") {reads})
''', targets


class Snapshot(NamedTuple):
    argv: tuple[str, ...]
    cwd: str
    profile: str
    binding: dict[str, str | None]


@dataclass(frozen=True)
class Launch:
    """Host-specified synthetic launch; a measurement is not a trusted approval."""
    argv: tuple[str, ...]
    files: tuple[str, ...] = ()
    model: str | None = None
    cwd: str = "/"
    timeout: float = 95

    def snapshot(self):
        if not self.argv or not Path(self.argv[0]).is_absolute():
            raise ValueError("An absolute executable is required")
        if not math.isfinite(self.timeout) or not 0 < self.timeout <= 95:
            raise ValueError("Worker timeout must be greater than zero and at most 95 seconds")
        inputs = tuple(self.files) + ((self.model,) if self.model is not None else ())
        if not all(Path(p).is_absolute() for p in (self.cwd, *inputs)):
            raise ValueError("Absolute launch paths are required")
        cwd = Path(self.cwd).resolve(strict=True)
        if not cwd.is_dir():
            raise ValueError("A working directory is required")
        profile, targets = _resolve_policy(inputs, [self.argv[0]])
        hashes = {str(p): digest(p) for p in sorted(set(targets.values()))}
        arguments = tuple(self.argv)
        measurement = {
            "executable_sha256": hashes[str(targets[Path(self.argv[0])])],
            "policy_sha256": hashlib.sha256(profile.encode()).hexdigest(),
            "os_version": platform.platform() + ":" + platform.mac_ver()[0],
            "model_sha256": hashes[str(targets[Path(self.model)])] if self.model is not None else None,
            "launch_sha256": hashlib.sha256(canonical({
                "argv": arguments, "env": clean_environment(), "cwd": str(cwd), "files": hashes,
                "targets": {str(p): str(v) for p, v in targets.items()}, "model": self.model,
                "timeout": self.timeout, "launcher": digest(__file__),
                "guardian": digest(Path(__file__).with_name("worker_guardian.py")),
                "python": digest(sys.executable), "sandbox_exec": digest("/usr/bin/sandbox-exec")
            })).hexdigest(),
        }
        return Snapshot(arguments, str(cwd), profile, measurement)

    def binding(self):
        return self.snapshot().binding


class Worker:
    """One bounded, pipe-only worker; close/cancel do not touch other services."""
    def __init__(self, launch, expected):
        if sys.platform != "darwin":
            raise RuntimeError("macOS containment is unavailable")
        argv, cwd, profile, actual = launch.snapshot()
        if actual != expected:
            raise RuntimeError("Confined launch differs from its expected measurement")
        self.deadline = time.monotonic() + launch.timeout
        self.cancel_lock = threading.Lock()
        self.wait_lock = threading.Lock()
        read_fd, self.lifetime = os.pipe()
        self.profile_file = None
        try:
            # sandbox-exec opens the mode-0600 file itself; neither its contents
            # nor an inherited profile descriptor are given to the model.
            with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", delete=False) as stream:
                self.profile_file = Path(stream.name)
                stream.write(profile)
            self.process = subprocess.Popen(
                [sys.executable, "-I", str(Path(__file__).with_name("worker_guardian.py")),
                 str(read_fd), cwd, str(self.profile_file), str(self.deadline), *argv],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=clean_environment(), cwd="/", close_fds=True, pass_fds=(read_fd,),
                start_new_session=True)
        except BaseException:
            os.close(self.lifetime)
            self.lifetime = None
            if self.profile_file is not None:
                self.profile_file.unlink(missing_ok=True)
            raise
        finally:
            os.close(read_fd)

    def cancel(self):
        with self.cancel_lock:
            if self.lifetime is not None:
                os.close(self.lifetime)
                self.lifetime = None

    def communicate(self, payload=b"", timeout=90):
        try:
            with self.wait_lock:
                remaining = max(0, self.deadline - time.monotonic())
                out, _ = self.process.communicate(payload, timeout=min(timeout, remaining))
            if self.process.returncode:
                raise RuntimeError("Confined worker failed")
            if len(out) > 65536:
                raise RuntimeError("Confined output exceeds limit")
            return out
        finally:
            self.close()

    def close(self):
        self.cancel()
        try:
            with self.wait_lock:
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    # The unreaped session leader's PID pins this private group.
                    try:
                        os.killpg(self.process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    self.process.wait(timeout=5)
        finally:
            for stream in (self.process.stdin, self.process.stdout):
                if stream is not None:
                    stream.close()
            self.profile_file.unlink(missing_ok=True)
