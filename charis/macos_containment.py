"""Experimental macOS process containment, not private-workload authorization.

The policy has no network, writes, fork, IPC or credential-service grants.
Inference is CPU-only. A separate trusted guardian owns the worker and kills it
when its Core-owned lifetime pipe closes, including abrupt parent death.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import threading


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def policy(read_files, executables):
    # JSON string escaping is compatible with these SBPL path strings; reject
    # control/non-ASCII characters rather than introduce another escape syntax.
    def literal(path):
        path = str(Path(path).resolve(strict=True))
        if any(ord(c) < 32 or ord(c) > 126 for c in path):
            raise ValueError("Unsupported sandbox path")
        return "(literal " + json.dumps(path) + ")"
    reads = " ".join(literal(path) for path in sorted(set(map(str, read_files))))
    executes = " ".join(literal(path) for path in sorted(set(map(str, executables))))
    return f'''(version 1)
(deny default)
(allow process-exec {executes})
(allow sysctl-read)
(allow file-read-metadata)
(allow file-read* (literal "/") (subpath "/System/Library")
 (subpath "/System/Volumes/Preboot/Cryptexes/OS") (subpath "/usr/lib")
 (literal "/dev/null") (literal "/dev/random") (literal "/dev/urandom")
 (literal "/dev/fd/0") {reads})
'''


def clean_environment():
    return {"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "TMPDIR": "/var/empty",
            "LANG": "C", "LC_ALL": "C"}


class Worker:
    """One bounded, pipe-only worker; close/cancel do not touch other services."""
    def __init__(self, profile, argv, *, cwd="/"):
        if sys.platform != "darwin":
            raise RuntimeError("macOS containment is unavailable")
        if not argv or not Path(argv[0]).is_absolute():
            raise ValueError("An absolute executable is required")
        cwd = str(Path(cwd).resolve(strict=True))
        self.cancel_lock = threading.Lock()
        read_fd, self.lifetime = os.pipe()
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-I", str(Path(__file__).with_name("worker_guardian.py")),
                 str(read_fd), cwd, profile, *argv],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=clean_environment(), cwd="/", close_fds=True, pass_fds=(read_fd,),
                start_new_session=True)
        except BaseException:
            os.close(self.lifetime)
            self.lifetime = None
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
            out, _ = self.process.communicate(payload, timeout=timeout)
            if self.process.returncode:
                raise RuntimeError("Confined worker failed")
            if len(out) > 65536:
                raise RuntimeError("Confined output exceeds limit")
            return out
        finally:
            self.close()

    def close(self):
        self.cancel()
        self.process.wait(timeout=5)
        for stream in (self.process.stdin, self.process.stdout):
            if stream is not None:
                stream.close()


def binding(executable, files, profile, argv, model, *, cwd="/"):
    return {
        "executable_sha256": digest(executable),
        "policy_sha256": hashlib.sha256(profile.encode()).hexdigest(),
        "os_version": platform.platform() + ":" + platform.mac_ver()[0],
        "model_sha256": digest(model),
        "launch_sha256": hashlib.sha256(canonical({"argv": argv, "env": clean_environment(),
            "cwd": cwd, "files": {str(p): digest(p) for p in sorted(files)},
            "launcher": digest(__file__),
            "guardian": digest(Path(__file__).with_name("worker_guardian.py")),
            "python": digest(sys.executable), "sandbox_exec": digest("/usr/bin/sandbox-exec")})).hexdigest(),
    }
