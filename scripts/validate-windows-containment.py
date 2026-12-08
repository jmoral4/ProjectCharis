"""Exercise the production Windows pipe and lifecycle with synthetic data only."""
import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import struct
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "relay/dist/containment"
sys.path.insert(0, str(ROOT))
from charis import windows_contained as cpu
DENIALS = {"host_canary": {5}, "core_database": {5}, "policy_write": {5}, "weights_write": {5},
           "credentials": {5, 1168, 1312}, "loopback_network": {10013}, "external_network": {10013},
           "descendants": {5, 1816}}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def result(status, detail):
    return {"status": status, "detail": detail}


def classify(control, observed, after_control, accepted):
    """Classify historical observations; missing observations can never pass."""
    probes = {}
    for key, denied in DENIALS.items():
        before, after = control.get(key), observed.get(key)
        status = "unverified"
        if after == 0:
            status = "fail"
        elif (control.get("container") == 0 and observed.get("container") == 1
              and before == 0 and after in denied):
            status = "pass"
        probes[key] = result(status, f"control={before}, worker={after} (Win32/WSA)")
    for key in ("loopback_network", "external_network"):
        probe = probes[key]
        probe["detail"] += f", post-control={after_control.get(key)}"
        if after_control.get(key) != 0 and probe["status"] != "fail":
            probe["status"] = "unverified"
    loop = probes["loopback_network"]
    loop["detail"] += f", listener accepted (before/during/after)={accepted}"
    if accepted[1]:
        loop["status"] = "fail"
    elif not accepted[0] or not accepted[2]:
        if loop["status"] != "fail":
            loop["status"] = "unverified"
    elif (observed.get("loopback_network") == 10060 and observed.get("container") == 1
          and control.get("container") == 0 and control.get("loopback_network") == 0
          and after_control.get("loopback_network") == 0):
        # A timed-out TCP handshake alone is insufficient. Observe both controls
        # and the absence of any worker connection on the same live socket.
        loop["status"] = "pass"
    for key in ("environment", "descriptors"):
        status = "unverified"
        if observed.get(key) == 1:
            status = "fail"
        elif observed.get("container") == 1 and observed.get(key) == 0 and control.get(key) == 1:
            status = "pass"
        probes[key] = result(status, f"control={control.get(key)}, worker={observed.get(key)}")
    return probes


def engine(runtime, name, mode):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    kernel.WaitForSingleObject.restype = ctypes.c_ulong
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
    with subprocess.Popen([runtime / "worker.exe", "--pipe", name], cwd=runtime, env=cpu.environment(),
                          creationflags=subprocess.CREATE_NO_WINDOW,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as host:
        handle = None
        threads = []
        try:
            request = b"[INST]Count from one to thirty using digits, separated by spaces.[/INST]"
            host.stdin.write(struct.pack("<I", len(request)) + request)
            host.stdin.flush()
            launch = queue.Queue()
            def diagnostics():
                launch.put(host.stderr.readline(128))
                while host.stderr.read(8192):
                    pass
            errors = threading.Thread(target=diagnostics, daemon=True)
            errors.start()
            threads.append(errors)
            first = launch.get(timeout=10)
            if not re.fullmatch(rb"worker=\d+\s*", first):
                return result("unverified", f"launch failure {first[:80]!r}")
            handle = kernel.OpenProcess(0x100000, False, int(first.split(b"=")[1]))
            if not handle:
                return result("unverified", "missing worker process handle")
            events = queue.Queue()
            def drain():
                notified = False
                while chunk := host.stdout.read(1):
                    if not notified and chunk.isdigit():
                        events.put(True)
                        notified = True
                events.put(False)
            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            threads.append(reader)
            if not events.get(timeout=90):
                return result("unverified", "no generated digit before worker exit")
            if kernel.WaitForSingleObject(handle, 0) != 258:
                return result("unverified", "worker exited before interruption")
            start = time.monotonic()
            if mode == "host_death":
                host.kill()
            else:
                host.stdin.write(b"x")
                host.stdin.flush()
            code = host.wait(timeout=5)
            stopped = kernel.WaitForSingleObject(handle, 5000) == 0
            elapsed = time.monotonic() - start
            ok = stopped and elapsed < 5 and code == (1 if mode == "host_death" else 1223)
            return result("pass" if ok else "fail",
                          f"after first digit, host exit={code}, worker exited={stopped}, {elapsed:.3f}s")
        except (queue.Empty, subprocess.TimeoutExpired):
            return result("fail", "deadline expired")
        finally:
            if host.poll() is None:
                host.kill()
                host.wait()
            if handle:
                kernel.CloseHandle(handle)
            for thread in threads:
                thread.join(5)


def validate_adapter(args):
    manifest = cpu.inspect(BUILD, args.model)
    endpoint = cpu.PREFIX + cpu.fingerprint(manifest)
    with cpu.managed(BUILD, args.model, endpoint) as adapter:
        probes = classify({}, {}, {}, (False, False, False))
        for mode in ("cancellation", "host_death"):
            with adapter.request_runtime(uuid.uuid4().hex, threading.Event()) as name:
                probes[mode] = engine(adapter.runtime, name, mode)
            print(mode, probes[mode], flush=True)
        chunks = []
        request = dict(v=1, request_id=uuid.uuid4().hex, objective="Answer only with the number 42.",
                       input="", checkpoint=None)
        pin = endpoint.removeprefix(cpu.PREFIX)
        cancel = threading.Event()
        adapter.verify_binding(pin, cancel, request_id=request["request_id"])
        response = adapter.complete_bound(cpu.encode_request(request), model=cpu.MODEL,
                                          cancel=cancel, on_chunk=chunks.append, expected=pin)
        value = json.loads(response)
        ok = (value["request_id"] == request["request_id"] and value["op"] == "answer"
              and value["text"] == "".join(chunks) and value["text"].strip() == "42")
        probes["inference"] = result("pass" if ok else "fail", "framed CPU answer, EOS and stream match")
        print("inference", probes["inference"], flush=True)
        files = manifest["runtime_files"]
        report = dict(v=1, platform="windows", scope="synthetic lifecycle only", private_eligible=False, probes=probes,
                      completed_at=datetime.now(timezone.utc).isoformat(), manifest=manifest,
                      policy=cpu.POLICY, validator_sha256=digest(Path(__file__)),
                      binding=dict(executable_sha256=files["engine.exe"], model_sha256=files["model.gguf"],
                                   policy_sha256=manifest["policy_sha256"], os_version=manifest["os_version"],
                                   launch_sha256=cpu.fingerprint(manifest)))
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    if any(probes[name]["status"] != "pass" for name in ("inference", "cancellation", "host_death")):
        return 1
    print("Synthetic-only pairing fingerprint:", endpoint)
    print("Containment unverified: the production worker does not provide diagnostic denial probes.")
    return 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--adapter", required=True, action="store_true", help="Use the synthetic managed CPU adapter")
    args = p.parse_args()
    if os.name != "nt":
        p.error("Requires Windows")
    return validate_adapter(args)


if __name__ == "__main__":
    raise SystemExit(main())
