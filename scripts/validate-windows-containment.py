"""Exercise the Windows launcher with separate diagnostic and synthetic CPU engines."""
import argparse
from contextlib import ExitStack
import ctypes
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import runpy
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "relay/dist/containment"
if __name__ != "__qualified__":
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
    """Missing controls and unexpected errors are inconclusive."""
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
        elif (control.get("container") == 0 and observed.get("container") == 1
              and observed.get(key) == 0 and control.get(key) == 1):
            status = "pass"
        probes[key] = result(status, f"control={control.get(key)}, worker={observed.get(key)}")
    return probes


def parse_observation(raw):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate diagnostic field")
        return dict(pairs)
    value = json.loads(raw, object_pairs_hook=unique)
    if (type(value) is not dict or set(value) != set(DENIALS) | {"container", "environment", "descriptors"}
            or any(type(v) is not int or not 0 <= v <= 0xffffffff for v in value.values())):
        raise ValueError("invalid diagnostic record")
    return value


def observe(runtime, profile, frame, handles):
    startup = subprocess.STARTUPINFO()
    startup.lpAttributeList = {"handle_list": handles}
    cmd = [runtime / "worker.exe", "--pipe", profile] if profile else [runtime / "engine.exe"]
    with subprocess.Popen(cmd, cwd=runtime, env=dict(cpu.environment(), CHARIS_TEST_SECRET="synthetic"),
                          creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=startup,
                          stdin=-1, stdout=-1, stderr=-1) as host:
        try:
            # EOF on the production control pipe means cancellation. Keep it open.
            host.stdin.write(struct.pack("<I", len(frame)) + frame)
            host.stdin.flush()
            if host.wait(timeout=60):
                raise RuntimeError(f"diagnostic failed with exit {host.returncode}")
            raw = host.stdout.read(1025)
            if len(raw) > 1024:
                raise ValueError("oversize diagnostic record")
            return parse_observation(raw)
        finally:
            if host.poll() is None:
                host.kill()
                host.wait(timeout=5)


def denial_checks(model, manifest, address, port):
    import msvcrt
    from charis import windows_security as security
    from charis.keyvault import KeyVault

    name = "Charis.Test." + uuid.uuid4().hex
    root = Path(tempfile.gettempdir()) / ("charis-probe-" + uuid.uuid4().hex)
    runtime = root / "runtime"
    with security.parent_handles(root), ExitStack() as stack:
        security.create_directory(root)
        stack.callback(shutil.rmtree, root)
        stack.enter_context(cpu.pinned_directory(root))
        security.create_directory(runtime)
        stack.enter_context(cpu.pinned_directory(runtime))
        for leaf in ("canary", "core.db"):
            with os.fdopen(security.create_file(root / leaf), "wb") as f:
                f.write(os.urandom(32))
        sources = cpu.source_files(BUILD, model)
        sources["engine.exe"] = BUILD / "denial.exe"
        expected = dict(manifest["runtime_files"])
        expected["engine.exe"] = digest(sources["engine.exe"])
        for leaf, source in sources.items():
            cpu.require_plain_file(source)
            shutil.copyfile(source, runtime / leaf)
        (runtime / "policy").write_bytes(json.dumps(cpu.POLICY, sort_keys=True).encode())
        # Pin executable inputs even for the unconfined control. Policy and
        # weights must still permit a successful write-open before sealing.
        for leaf in ("engine.exe", "worker.exe"):
            stack.enter_context(cpu.locked(runtime / leaf))
        if cpu.hash_files({key: runtime / key for key in expected}) != expected:
            raise ValueError("diagnostic runtime changed")
        endpoint = cpu.PREFIX + cpu.fingerprint(cpu.binding(expected))
        adapter = cpu.Contained(runtime, endpoint)
        vault = KeyVault()
        vault.put(name, os.urandom(32))
        stack.callback(vault.delete, name)
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen(3)
        def accepted(timeout):
            if not select.select([listener], [], [], timeout)[0]:
                return False
            listener.accept()[0].close()
            return True

        handles = []
        sentinels = os.pipe()
        for fd in sentinels:
            stack.callback(os.close, fd)
        for fd in sentinels:
            handle = msvcrt.get_osfhandle(fd)
            os.set_handle_inheritable(handle, True)
            handles.append(handle)
        frame = " ".join(map(str, (name, listener.getsockname()[1], address, port, *handles))).encode("utf-16le")
        before = observe(runtime, None, frame, handles)
        first = accepted(1)
        stack.callback(cpu.runtime_acl, adapter.paths, writable=True)
        cpu.runtime_acl(adapter.paths)
        with adapter.request_runtime(uuid.uuid4().hex, threading.Event()) as profile:
            confined = observe(runtime, profile, frame, handles)
        during = accepted(0.25)
        after = observe(runtime, None, frame, handles)
        return classify(before, confined, after, (first, during, accepted(1))), expected["engine.exe"]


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
    if args.report.exists():
        raise FileExistsError("Choose a fresh report path")
    manifest = cpu.inspect(BUILD, args.model)
    if manifest["host"]["kind"] != "windows-zipapp-v1":
        raise ValueError("Qualification requires the packaged Windows Relay")
    endpoint = cpu.PREFIX + cpu.fingerprint(manifest)
    probes = classify({}, {}, {}, (False, False, False))
    diagnostic = None
    if args.peer:
        probes, diagnostic = denial_checks(args.model, manifest, *args.peer)
        print("Denial checks", probes, flush=True)
    with cpu.managed(BUILD, args.model, endpoint) as adapter:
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
        report = dict(v=1, platform="windows", scope="synthetic lifecycle and separate diagnostic engine"
                      if diagnostic else "synthetic lifecycle only", private_eligible=False, probes=probes,
                      diagnostic_engine_sha256=diagnostic,
                      packaged_relay_sha256=manifest["host"]["archive_sha256"],
                      completed_at=datetime.now(timezone.utc).isoformat(), manifest=manifest,
                      policy=cpu.POLICY, validator_sha256=digest(Path(__file__)),
                      binding=dict(executable_sha256=files["engine.exe"], model_sha256=files["model.gguf"],
                                   policy_sha256=manifest["policy_sha256"], os_version=manifest["os_version"],
                                   launch_sha256=cpu.fingerprint(manifest)))
    with args.report.open("x", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if any(p["status"] == "fail" for p in probes.values()):
        return 1
    if all(probes[k]["status"] == "pass" for k in ("inference", "cancellation", "host_death")):
        print("Synthetic-only pairing fingerprint:", endpoint)
    return 0 if all(p["status"] == "pass" for p in probes.values()) else 2


def lan_peer(value):
    host, _, port = value.partition(":")
    ip = ipaddress.IPv4Address(host)
    if (not any(ip in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
            or not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535):
        raise ValueError("expected a private LAN IPv4 address and TCP port")
    return str(ip), int(port)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--peer", type=lan_peer, help="Authorized LAN IPv4:port for diagnostic TCP controls")
    p.add_argument("--adapter", required=True, action="store_true", help="Use the synthetic managed CPU adapter")
    args = p.parse_args()
    if os.name != "nt":
        p.error("Requires Windows")
    return validate_adapter(args)


if __name__ == "__main__":
    if os.name != "nt" or "--help" in sys.argv or "-h" in sys.argv:
        raise SystemExit(main())
    package = BUILD.parent / "charis-relay.pyz"
    builder = runpy.run_path(str(ROOT / "scripts/build-relay.py"))
    # The parent checks all bytes before import and pins the archive through
    # child exit. Use a fresh interpreter so no checkout module is cached.
    with builder["verified_archive"](package):
        raise SystemExit(subprocess.call([
            builder["interpreter"](), "-I", "-S", "-c",
            "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); sys.argv.pop(0); "
            "runpy.run_path(sys.argv[0],run_name='__qualified__')",
            str(package), str(Path(__file__).resolve()), *sys.argv[1:]]))
elif __name__ == "__qualified__":
    raise SystemExit(main())
