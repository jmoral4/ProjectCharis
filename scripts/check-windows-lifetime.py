"""Interrupt synthetic generation on the packaged CPU adapter, outside a debugger."""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "relay/dist"
OBSERVER = ROOT / "scripts/observe-windows-runtime.py"
obs = runpy.run_path(str(OBSERVER))
require = obs["require"]
MODES = ("cancel", "pipe_loss", "launcher_death")


def tree(kernel):
    entry = obs["Entry"]()
    entry.size = C.sizeof(entry)
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    require(snap != W.HANDLE(-1).value, "Snapshot failed")
    try:
        ok = kernel.Process32FirstW(snap, C.byref(entry))
        found = {}
        for _ in range(32768):
            if not ok:
                require(C.get_last_error() == 18, "Incomplete process tree")
                return found
            found.setdefault(entry.parent, []).append((entry.pid, entry.name.lower()))
            ok = kernel.Process32NextW(snap, C.byref(entry))
        raise RuntimeError("Process tree exceeds limit")
    finally:
        kernel.CloseHandle(snap)


def verify_stop(mode, code, elapsed, stopped, children, rejected, late):
    require(mode in MODES and code == (1223 if mode == "pipe_loss" else 1),
            "Wrong launcher termination")
    require(0 <= elapsed < 5 and stopped and not children and rejected and not late,
            "Incomplete or late interruption")
    return dict(mode=mode, launcher_exit=code, elapsed_ms=round(elapsed * 1000, 2),
                engine_exited=True, surviving_children=0, accepted_answers=0, late_chunks=0)


def interrupt(cpu, adapter, mode):
    from charis import windows_security
    from charis.provider import ProviderError
    _, kernel = windows_security.api()
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    for fn in (kernel.Process32FirstW, kernel.Process32NextW):
        fn.argtypes = [W.HANDLE, C.POINTER(obs["Entry"])]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    rid = uuid.uuid4().hex
    payload = cpu.encode_request(dict(v=1, request_id=rid, input="", checkpoint=None,
                                      objective="Count from one to thirty using digits separated by spaces."))
    cancel = threading.Event()
    pin = adapter.runtime_digest()
    adapter.verify_binding(pin, cancel, request_id=rid)
    original = cpu.collect
    host = engine = started = descendants = None
    late = rejected = False
    with ExitStack() as stack:
        def capture(process, *args):
            nonlocal host
            require(host is None, "Repeated launch")
            host = process
            return original(process, *args)

        def chunk(text):
            nonlocal engine, started, late, descendants
            if started is not None:
                late = True
                return
            if not any(c.isdigit() for c in text):
                return
            before = tree(kernel)
            pid, = [p for p, name in before[host.pid] if name == "engine.exe"]
            descendants = {p for p, _ in before.get(pid, [])}
            engine = kernel.OpenProcess(0x101000, False, pid)
            require(engine, "Cannot observe engine")
            stack.callback(kernel.CloseHandle, engine)
            buf = C.create_unicode_buffer(32768)
            size = W.DWORD(len(buf))
            require(kernel.QueryFullProcessImageNameW(engine, 0, buf, C.byref(size))
                    and Path(buf.value) == adapter.runtime / "engine.exe"
                    and kernel.WaitForSingleObject(engine, 0) == 258 and host.poll() is None,
                    "Wrong engine or already stopped")
            started = time.monotonic()
            if mode == "cancel":
                adapter.cancel(rid)
            elif mode == "pipe_loss":
                host.stdin.close()
            elif mode == "launcher_death":
                host.kill()
            else:
                raise RuntimeError("Unknown interruption")

        # Retain the real Popen and collect implementation. Only observe the
        # adapter's single live Popen object so the test can interrupt its pipe.
        cpu.collect = capture
        try:
            adapter.complete_bound(payload, model=cpu.MODEL, cancel=cancel, on_chunk=chunk, expected=pin)
        except ProviderError as exc:
            rejected = host is not None and str(exc) == ("Generation interrupted" if mode == "cancel"
                                    else f"Contained generation failed (exit {host.returncode})")
        finally:
            cpu.collect = original
        require(started is not None and host.returncode is not None, "Missed active generation")
        remaining = max(0, int((started + 5 - time.monotonic()) * 1000))
        stopped = kernel.WaitForSingleObject(engine, remaining) == 0
        kernel.GetProcessId.argtypes = [W.HANDLE]
        pid = kernel.GetProcessId(engine)
        require(pid and adapter.usable and adapter.active is None, "Incomplete cleanup")
        after = tree(kernel)
        def survivors():
            return (after.get(host.pid) or after.get(pid)
                    or any(p in descendants for group in after.values() for p, _ in group))
        while survivors() and time.monotonic() < started + 5:
            time.sleep(.025)
            after = tree(kernel)
        return verify_stop(mode, host.returncode, time.monotonic() - started, stopped,
                           survivors(), rejected, late)


def run():
    from charis import windows_contained as cpu
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    require(not args.report.exists(), "Choose a new report")
    raw = (ROOT / "docs/evidence/2026-12-08-containment/windows-bound.json").read_bytes()
    pin = json.loads(raw)["binding"]["launch_sha256"]
    results = []
    with cpu.managed(DIST / "containment", args.model, cpu.PREFIX + pin) as adapter:
        for mode in MODES:
            results.append(interrupt(cpu, adapter, mode))
            print(results[-1], flush=True)
    require(not adapter.runtime.exists(), "Staging remained")
    report = dict(v=1, private_eligible=False, launch_sha256=pin, interruptions=results,
                  completed_at=datetime.now(timezone.utc).isoformat(), staging_removed=True,
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  observer_sha256=hashlib.sha256(OBSERVER.read_bytes()).hexdigest())
    with args.report.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, sort_keys=True)
        out.write("\n")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    builder = runpy.run_path(str(ROOT / "scripts/build-relay.py"))
    archive = DIST / "charis-relay.pyz"
    with builder["verified_archive"](archive):
        raise SystemExit(subprocess.call([builder["interpreter"](), "-I", "-S", "-c",
            "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); sys.argv.pop(0); "
            "runpy.run_path(sys.argv[0],run_name='__lifetime__')",
            str(archive), str(Path(__file__).resolve()), *sys.argv[1:]]))
elif __name__ == "__lifetime__":
    run()
