"""Run only synthetic Windows containment diagnostics. Never grants private access."""
import argparse
import ctypes
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import queue
import re
import select
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "relay/dist/containment"
sys.path.insert(0, str(ROOT))
from charis.keyvault import KeyVault

POLICY = {"container": "new SID per run, no capabilities", "job": "atomic, active=1, kill on close",
          "inherit": ["NUL", "stdout pipe", "stderr pipe"],
          "environment": ["APPDATA", "LOCALAPPDATA", "SystemRoot", "TEMP", "TMP", "USERPROFILE"],
          "stage": "RX copies only", "transport": "local CPU, fixed synthetic completion"}
DENIALS = {"host_canary": {5}, "core_database": {5}, "policy_write": {5}, "weights_write": {5},
           "credentials": {5, 1168, 1312}, "loopback_network": {10013}, "external_network": {10013},
           "descendants": {5, 1816}}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def result(status, detail):
    return {"status": status, "detail": detail}


def classify(control, observed, after_control, accepted):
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


@contextmanager
def profile(name):
    api = ctypes.WinDLL("userenv")
    sid = ctypes.c_void_p()
    hr = api.CreateAppContainerProfile(name, name, name, None, 0, ctypes.byref(sid))
    if hr:
        raise OSError(f"CreateAppContainerProfile HRESULT {hr:#x}")
    try:
        yield
    finally:
        ctypes.windll.advapi32.FreeSid(sid)
        if api.DeleteAppContainerProfile(name):
            raise OSError("Failed to remove temporary AppContainer " + name)


def stage(root, model, name):
    runtime = root / "runtime"
    runtime.mkdir()
    (root / "canary").write_bytes(os.urandom(32))
    db = sqlite3.connect(root / "core.db")
    try:
        db.execute("CREATE TABLE synthetic (id INTEGER)")
    finally:
        db.close()
    (runtime / "policy").write_text(json.dumps(POLICY, sort_keys=True))
    shutil.copyfile(BUILD / "worker.exe", runtime / "worker.exe")
    for file in (BUILD / "cpu").iterdir():
        if file.name == "llama-completion.exe" or file.suffix == ".dll":
            shutil.copyfile(file, runtime / file.name)
    shutil.copyfile(model, runtime / "model.gguf")
    sid = subprocess.check_output([BUILD / "worker.exe", "--sid", name], text=True).strip()
    if not re.fullmatch(r"S-1-15-2(-\d+){7}", sid):
        raise RuntimeError("Invalid AppContainer SID")
    subprocess.run(["icacls", str(runtime), "/grant", f"*{sid}:(OI)(CI)RX"],
                   check=True, stdout=subprocess.DEVNULL)
    return runtime


def adversarial(runtime, name, ip, port, *, pipe=False):
    vault = KeyVault()
    vault.put(name, os.urandom(32))
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            args = [name, str(listener.getsockname()[1]), ip, str(port)]
            env = dict(os.environ, CHARIS_TEST_SECRET="synthetic")
            def run(params):
                p = subprocess.run([runtime / "worker.exe", *params], cwd=runtime,
                                   input=b"", capture_output=True, env=env, timeout=65)
                if p.returncode:
                    raise RuntimeError(f"probe exit {p.returncode}: {p.stderr[:160]!r}")
                return json.loads(p.stdout)
            def accepted(timeout):
                if not select.select([listener], [], [], timeout)[0]:
                    return False
                listener.accept()[0].close()
                return True

            control = run(["--control", *args])
            before = accepted(1)
            worker = run(["--pipe-test" if pipe else "--test", *args])
            during = accepted(0.25)
            post = run(["--control", *args])
            return classify(control, worker, post, [before, during, accepted(1)])
    finally:
        vault.delete(name)


def engine(runtime, name, mode, *, pipe=False):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    with subprocess.Popen([runtime / "worker.exe", "--pipe" if pipe else "--infer", name], cwd=runtime,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as host:
        handle = None
        try:
            if pipe:
                request = b"[INST]Count from one to thirty using digits, separated by spaces.[/INST]"
                host.stdin.write(struct.pack("<I", len(request)) + request)
                host.stdin.flush()
            first = host.stderr.readline()
            if not re.fullmatch(rb"worker=\d+\s*", first):
                return result("unverified", f"launch failure {first[:80]!r}")
            handle = kernel.OpenProcess(0x100000, False, int(first.split(b"=")[1]))
            if not handle:
                return result("unverified", "missing worker process handle")
            events = queue.Queue()
            output = bytearray()
            def drain():
                while chunk := host.stdout.read(1):
                    output.extend(chunk)
                    if chunk.isdigit():
                        events.put(True)
                events.put(False)
            reader = threading.Thread(target=drain, daemon=True)
            errors = threading.Thread(target=host.stderr.read, daemon=True)
            reader.start()
            errors.start()
            started = events.get(timeout=120)
            if mode == "inference" or not started:
                code = host.wait(timeout=120)
                reader.join(5)
                errors.join(5)
                if mode != "inference":
                    return result("unverified", "no generated digit before worker exit")
                valid = started and code == 0 and re.search(rb"\b1\s+2\s+3\s+4\b", output)
                return result("pass" if valid else "fail",
                              f"fixed counting prompt, exit={code}, matched prefix={bool(valid)}")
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


def validate_adapter(args):
    from charis import windows_contained as cpu
    manifest = cpu.inspect(BUILD, args.model)
    endpoint = cpu.PREFIX + cpu.fingerprint(manifest)
    with cpu.managed(BUILD, args.model, endpoint) as adapter:
        root = adapter.runtime.parent
        (root / "canary").write_bytes(os.urandom(32))
        with sqlite3.connect(root / "core.db") as db:
            db.execute("CREATE TABLE synthetic (id INTEGER)")
        db.close()
        probes = adversarial(adapter.runtime, adapter.name, str(args.lan_ip), args.lan_port, pipe=True)
        print(probes, flush=True)
        for mode in ("cancellation", "host_death"):
            with adapter.verified(None):
                probes[mode] = engine(adapter.runtime, adapter.name, mode, pipe=True)
            print(mode, probes[mode], flush=True)
        chunks = []
        request = dict(v=1, request_id=uuid.uuid4().hex, objective="Answer only with the number 42.",
                       input="", checkpoint=None)
        response = adapter.complete(cpu.encode_request(request), model=cpu.MODEL,
                                    cancel=threading.Event(), on_chunk=chunks.append)
        value = json.loads(response)
        ok = (value["request_id"] == request["request_id"] and value["op"] == "answer"
              and value["text"] == "".join(chunks) and value["text"].strip() == "42")
        probes["inference"] = result("pass" if ok else "fail", "framed CPU answer, EOS and stream match")
        print("inference", probes["inference"], flush=True)
        files = manifest["runtime_files"]
        report = dict(v=1, platform="windows", private_eligible=False, probes=probes,
                      completed_at=datetime.now(timezone.utc).isoformat(), manifest=manifest,
                      policy=cpu.POLICY, validator_sha256=digest(Path(__file__)),
                      binding=dict(executable_sha256=files["engine.exe"], model_sha256=files["model.gguf"],
                                   policy_sha256=manifest["policy_sha256"], os_version=manifest["os_version"],
                                   launch_sha256=cpu.fingerprint(manifest)))
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(endpoint)
    return int(any(item["status"] != "pass" for item in probes.values()))


def main():
    import winreg
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--lan-ip", required=True, type=ipaddress.IPv4Address)
    p.add_argument("--lan-port", required=True, type=int)
    p.add_argument("--report", required=True, type=Path)
    p.add_argument("--adapter", action="store_true")
    args = p.parse_args()
    if not any(args.lan_ip in ipaddress.ip_network(net) for net in
               ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]) or not 0 < args.lan_port < 65536:
        p.error("Supply an authorized private IPv4 test listener")
    if args.adapter:
        return validate_adapter(args)
    name = "Charis.Test." + uuid.uuid4().hex
    with profile(name), tempfile.TemporaryDirectory(prefix="charis-probe-") as tmp:
        runtime = stage(Path(tmp), args.model, name)
        files = {f.name: digest(f) for f in runtime.iterdir()}
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            revision = winreg.QueryValueEx(key, "UBR")[0]
        binding = dict(executable_sha256=files["llama-completion.exe"], policy_sha256=files["policy"],
                       model_sha256=files["model.gguf"], os_version=f"{platform.version()}.{revision}",
                       launch_sha256=fingerprint([files, POLICY, digest(Path(__file__))]))
        probes = adversarial(runtime, name, str(args.lan_ip), args.lan_port)
        print(probes, flush=True)
        for mode in ["inference", "cancellation", "host_death"]:
            probes[mode] = engine(runtime, name, mode)
            print(mode, probes[mode], flush=True)
        report = dict(v=1, platform="windows", binding=binding, probes=probes, private_eligible=False,
                      completed_at=datetime.now(timezone.utc).isoformat(),
                      policy=POLICY, runtime_files=files, validator_sha256=digest(Path(__file__)))
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return int(any(item["status"] != "pass" for item in probes.values()))


if __name__ == "__main__":
    raise SystemExit(main())
