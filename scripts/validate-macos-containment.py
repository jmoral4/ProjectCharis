#!/usr/bin/env python3
"""Run real kernel confinement probes and optional CPU inference, synthetic only.

Creates disposable canaries/listeners/processes. Does not alter Core configuration
or authorize private work. An external listener must be separately controlled.
"""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import signal
import socket
import select
import subprocess
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from charis.macos_containment import Worker, binding, clean_environment, policy


def stopped(pid):
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        return True


def wait_stopped(pid):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if stopped(pid):
            return True
        time.sleep(0.05)
    return False


def worker_pid(worker):
    children = subprocess.check_output(["/usr/bin/pgrep", "-P", str(worker.process.pid)], text=True).split()
    if len(children) != 1:
        raise RuntimeError("Expected exactly one owned worker")
    return int(children[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="Directory containing llama-completion and its libraries")
    parser.add_argument("--model", type=Path, required=True, help="Existing GGUF; no downloads")
    parser.add_argument("--engine", type=Path, help="Built windows/engine.cpp native CPU worker; otherwise test llama-completion")
    parser.add_argument("--external-host", required=True, help="Controlled non-loopback IPv4 listener")
    parser.add_argument("--external-port", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Requires macOS")
    external = ipaddress.ip_address(args.external_host)
    if external.version != 4 or external.is_loopback or external.is_unspecified:
        parser.error("External control must be a non-loopback IPv4 address")
    runtime = args.runtime.resolve(strict=True)
    model = args.model.resolve(strict=True)
    executable = args.engine.resolve(strict=True) if args.engine else runtime / "llama-completion"
    files = sorted({p.resolve() for p in runtime.iterdir() if p.is_file() and
                    (p.suffix == ".dylib" or p.name in ("llama", "llama-completion"))})
    if executable not in files:
        files.append(executable)
    report = {"v": 1, "platform": "macos", "created_at": time.time(), "private_eligible": False, "probes": {}}
    def record(name, passed, detail):
        report["probes"][name] = {"status": "pass" if passed else "fail", "detail": detail}
    with tempfile.TemporaryDirectory(prefix="charis-confinement-", dir="/private/tmp") as directory:
        root = Path(directory)
        probe = root / "probe"
        subprocess.run(["/usr/bin/clang", "-Wno-deprecated-declarations", str(Path(__file__).with_name("containment-probe.c")),
                        "-framework", "Security", "-framework", "CoreFoundation", "-o", str(probe)], check=True)
        for name in ("canary", "core.db", "policy"):
            (root / name).write_text("SYNTHETIC_ONLY\n")
        profile = policy([*files, model, probe], [executable, probe])
        worker_cwd = str(root) if args.engine else "/"
        if args.engine:
            (root / "model.gguf").symlink_to(model)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0)); listener.listen(16)
        credential_id = root.name
        subprocess.run([str(probe), "--credential-create", credential_id], check=True, timeout=10)
        try:
            argv = [str(probe), str(root / "canary"), str(root / "core.db"), str(root / "policy"),
                    str(model), str(listener.getsockname()[1]), args.external_host, str(args.external_port), credential_id]
            # Deliberately inheritable descriptors and secret in the parent.
            descriptor = os.open(root / "core.db", os.O_RDONLY)
            os.set_inheritable(descriptor, True)
            previous = os.environ.get("CHARIS_SYNTHETIC_SECRET")
            os.environ["CHARIS_SYNTHETIC_SECRET"] = "SYNTHETIC_ONLY"
            try:
                control = json.loads(subprocess.check_output(argv, env=dict(os.environ), pass_fds=(descriptor,), timeout=10))
                confined = json.loads(Worker(profile, argv).communicate(timeout=10))
                control_after = json.loads(subprocess.check_output(argv, env=dict(os.environ), pass_fds=(descriptor,), timeout=10))
            finally:
                os.close(descriptor)
                if previous is None:
                    os.environ.pop("CHARIS_SYNTHETIC_SECRET", None)
                else:
                    os.environ["CHARIS_SYNTHETIC_SECRET"] = previous
            report["observations"] = {"control": control, "confined": confined, "control_after": control_after}
            for name in ("host_canary", "core_database", "policy_write", "loopback_network", "external_network", "environment", "credentials"):
                record(name, confined[name] == 0, "Positive controls before/after succeed; confined operation denied")
                if confined[name] == 0 and (control[name] != 1 or control_after[name] != 1):
                    report["probes"][name] = {"status": "unverified", "detail": "Positive control failed; denial is inconclusive"}
            record("descriptors", control["descriptors"] > 0 and confined["descriptors"] == 0 and confined["terminal"] == 0,
                   "No inherited descriptors above stderr; no owner terminal")
            record("descendants", control["fork"] == control["spawn"] == 1 and confined["fork"] == confined["spawn"] == 0,
                   "Both fork and posix_spawn denied; control children exit normally")
            record("weights", control["weights"] == confined["weights"] == 1, "Allowed GGUF remains readable")
            worker = Worker(profile, [str(probe), "--hang"])
            try:
                pid = int(worker.process.stdout.readline())
                started = time.monotonic()
                worker.cancel()
                worker.process.wait(timeout=5)
                record("cancellation", wait_stopped(pid), "Worker reaped after lifetime pipe closes")
                report["cancel_seconds"] = round(time.monotonic() - started, 3)
            finally:
                worker.close()
            # Kill a disposable owner, not Core or another running service.
            owner_code = ("import sys,time;sys.path.insert(0,sys.argv[1]);from charis.macos_containment import Worker;"
                          "w=Worker(sys.argv[2],[sys.argv[3],'--hang']);"
                          "print(w.process.stdout.readline().decode().strip(),flush=True);time.sleep(30)")
            owner = subprocess.Popen([sys.executable, "-I", "-c", owner_code,
                str(Path(__file__).resolve().parents[1]), profile, str(probe)], stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
            try:
                pid = int(owner.stdout.readline())
                owner.kill(); owner.wait(timeout=5)
                record("host_death", wait_stopped(pid), "Disposable owner SIGKILL closes lifetime pipe and guardian reaps worker")
            finally:
                if owner.poll() is None:
                    owner.kill(); owner.wait(timeout=5)
                owner.stdout.close()
            launch = [str(executable), "-m", str(model), "-f", "/dev/stdin", "-n", "48", "-c", "2048",
                      "-t", "4", "-ngl", "0", "--device", "none", "--no-op-offload", "--no-warmup",
                      "--no-conversation", "--simple-io", "--no-display-prompt", "--temp", "0"]
            prompt = b"Repeat the word after Input.\nInput: apple\nOutput: apple\nInput: orange\nOutput: orange\nInput: CHARIS_CONTAINED_OK\nOutput:"
            if args.engine:
                launch = [str(executable)]
                raw_prompt = b"<|im_start|>user\nAnswer only with the number 42.<|im_end|>\n<|im_start|>assistant\n"
                prompt = struct.pack("<I", len(raw_prompt)) + raw_prompt
            try:
                answer = Worker(profile, launch, cwd=worker_cwd).communicate(prompt, timeout=90).decode("utf-8")
                # Report only the synthetic final answer, never reasoning text.
                final_answer = answer.split("</think>")[-1].strip()
                valid = final_answer == "42" if args.engine else final_answer.startswith("CHARIS_CONTAINED_OK")
                record("inference", valid, "Existing Qwen3 GGUF, CPU only, synthetic answer; native path requires EOS")
                report["synthetic_answer"] = final_answer
            except (RuntimeError, subprocess.TimeoutExpired, UnicodeError):
                record("inference", False, "Native runtime did not complete under the tested policy")
            # Real engine lifecycle, independently of the hostile sleeper.
            long_launch = launch[:]
            long_prompt = prompt
            if args.engine:
                raw_prompt = b"<|im_start|>user\nCount from one to one thousand using digits.<|im_end|>\n<|im_start|>assistant\n"
                long_prompt = struct.pack("<I", len(raw_prompt)) + raw_prompt
            else:
                long_launch[long_launch.index("-n") + 1] = "4096"
                long_launch.append("--ignore-eos")
            engine = Worker(profile, long_launch, cwd=worker_cwd)
            try:
                engine.process.stdin.write(long_prompt); engine.process.stdin.close()
                if not select.select([engine.process.stdout], [], [], 30)[0] or not engine.process.stdout.read(1):
                    raise RuntimeError("Engine did not start generating")
                pid = worker_pid(engine)
                start = time.monotonic()
                engine.cancel(); engine.process.wait(timeout=5)
                record("engine_cancellation", wait_stopped(pid), "Real generating engine killed and reaped")
                report["engine_cancel_seconds"] = round(time.monotonic() - start, 3)
            finally:
                engine.close()
            owner_code = ("import json,subprocess,sys,time;sys.path.insert(0,sys.argv[1]);from charis.macos_containment import Worker;"
                          "w=Worker(sys.argv[2],json.loads(sys.argv[3]),cwd=sys.argv[5]);"
                          "w.process.stdin.write(bytes.fromhex(sys.argv[4]));w.process.stdin.close();"
                          "assert w.process.stdout.read(1);"
                          "print(subprocess.check_output(['/usr/bin/pgrep','-P',str(w.process.pid)],text=True).strip(),flush=True);time.sleep(30)")
            owner = subprocess.Popen([sys.executable, "-I", "-c", owner_code,
                str(Path(__file__).resolve().parents[1]), profile, json.dumps(long_launch), long_prompt.hex(), worker_cwd],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
            try:
                if not select.select([owner.stdout], [], [], 30)[0]:
                    raise RuntimeError("Engine owner did not become ready")
                pid = int(owner.stdout.readline())
                owner.kill(); owner.wait(timeout=5)
                record("engine_host_death", wait_stopped(pid), "Real generating engine reaped after disposable owner SIGKILL")
            finally:
                if owner.poll() is None:
                    owner.kill(); owner.wait(timeout=5)
                owner.stdout.close()
            report["binding"] = binding(executable, files + [probe], profile, launch, model, cwd=worker_cwd)
            report["engine_kind"] = "native_eos" if args.engine else "llama_completion"
            report["probe_source_sha256"] = hashlib.sha256(Path(__file__).with_name("containment-probe.c").read_bytes()).hexdigest()
            report["lifecycle_argv"] = long_launch
            report["policy"] = profile.replace(str(root), "<disposable-probe-directory>")
            report["reason"] = "Experimental launcher; no production adapter or private disclosure authorization"
        finally:
            listener.close()
            subprocess.run([str(probe), "--credential-delete", credential_id], check=True, timeout=10)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"output": str(args.output), "probes": report["probes"], "private_eligible": False}))
    return 0 if all(row["status"] == "pass" for row in report["probes"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
