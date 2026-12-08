"""Own every test service process and its pipes, including on assertion failure."""

import json
import os
from pathlib import Path
import select
import subprocess
import sys
import unittest

from charis.store import StoreError


ROOT = Path(__file__).resolve().parents[1]
requires_owner_socket = unittest.skipUnless(os.name == "posix", "Core CLI requires a POSIX owner socket")


class MemoryVault:
    def __init__(self):
        self.keys = {}

    def put(self, identity, secret):
        if identity in self.keys:
            raise StoreError("Duplicate key")
        self.keys[identity] = secret

    def get(self, identity):
        return self.keys[identity]

    def delete(self, identity):
        del self.keys[identity]


class CoreProcess:
    def __init__(self, state, *serve_args):
        self.state = state
        self.serve_args = serve_args
        self.process = None

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "charis", "--state-dir", str(self.state), "serve", *self.serve_args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            cwd=ROOT, start_new_session=True,
        )
        if not select.select([self.process.stdout], [], [], 5)[0]:
            self.stop()
            raise RuntimeError("Core did not report readiness.")
        line = self.process.stdout.readline()
        if not line:
            _, error = self.process.communicate(timeout=5)
            raise RuntimeError(error)
        if not json.loads(line).get("ready"):
            self.stop()
            raise RuntimeError("Unexpected readiness response.")
        return self

    def stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            try:
                from charis.client import call
                call(self.state, "shutdown", {})
            except (OSError, StoreError):
                self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.process.stdout.close()
        self.process.stderr.close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.stop()


def cli(state, *args, text=None):
    return subprocess.run(
        [sys.executable, "-m", "charis", "--state-dir", str(state), *args],
        input=text, text=True, capture_output=True, cwd=ROOT, timeout=10,
    )


def restarted_cli(state, *args, text=None):
    """Legacy restart tests deliberately use a fresh Core for each CLI command."""
    service = CoreProcess(state)
    try:
        service.start()
        return cli(state, *args, text=text)
    except RuntimeError as error:
        return subprocess.CompletedProcess(args, 1, "", str(error))
    finally:
        service.stop()
