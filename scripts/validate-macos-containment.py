#!/usr/bin/env python3
"""Validate a synthetic CPU launch on macOS; never authorize private work.

Inference-only mode runs no host-access controls. The full suite uses disposable
canaries/listeners/processes and requires a separately controlled listener.
"""
import argparse
from dataclasses import asdict, replace
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import select
import subprocess
import struct
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from charis.macos_containment import Launch, Worker


def runtime_files(runtime, *, cli=False):
    stems = ["libllama", "libggml", "libggml-base", "libggml-cpu"]
    if cli:
        stems += ["libllama-common", "libllama-completion-impl"]
    files = []
    for stem in stems:
        library = runtime / (stem + ".dylib")
        target = library.resolve(strict=True)
        if (target.parent != runtime or not target.is_file() or
                not re.fullmatch(re.escape(stem) + r"(?:\.[0-9]+)*\.dylib", target.name)):
            raise ValueError(f"Unexpected CPU runtime library: {stem}")
        # dyld checks the versioned install name before opening the real file.
        # Launch grants only metadata to aliases and hashes their resolved target.
        while library != target:
            if (library.parent != runtime or not library.is_symlink()
                    or not re.fullmatch(re.escape(stem) + r"(?:\.[0-9]+)*\.dylib", library.name)
                    or library.resolve(strict=True) != target or str(library) in files):
                raise ValueError(f"Unexpected CPU runtime library alias: {stem}")
            files.append(str(library))
            library = library.parent / library.readlink()
        files.append(str(target))
    return tuple(files)


def observation_results(before, confined, after):
    results = {}

    def positive(field, value):
        return type(value) is int and (value > 0 if field == "descriptors" else value == 1)

    def denial(name, *fields):
        if any(isinstance(confined.get(field), int) and confined[field] > 0 for field in fields):
            status, detail = "fail", "Confined operation was not denied"
        elif not all(type(confined.get(field)) is int and confined[field] == 0 for field in fields):
            status, detail = "unverified", "Missing confined observation"
        elif not all(positive(field, row.get(field)) for field in fields for row in (before, after)):
            status, detail = "unverified", "Missing positive control before or after confinement"
        else:
            status, detail = "pass", "Both positive controls succeeded; confined operation denied"
        results[name] = {"status": status, "detail": detail}

    for name in ("host_canary", "core_database", "policy_write", "loopback_network",
                 "external_network", "environment", "credentials", "descriptors", "terminal"):
        denial(name, name)
    denial("descendants", "fork", "spawn")
    results["weights"] = {
        "status": "pass" if all(positive("weights", row.get("weights")) for row in (before, confined, after)) else "fail",
        "detail": "Allowed weights must remain readable in all three observations",
    }
    return results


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


def write_report(output, report):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"output": str(output), "scope": report["scope"], "probes": report["probes"],
                      "private_eligible": False}))
    probes = report["probes"].values()
    return 0 if probes and all(row["status"] == "pass" for row in probes) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="Directory containing llama-completion and its libraries")
    parser.add_argument("--model", type=Path, required=True, help="Existing GGUF; no downloads")
    parser.add_argument("--engine", type=Path, help="Built windows/engine.cpp native CPU worker; otherwise test llama-completion")
    parser.add_argument("--inference-only", action="store_true", help="Native synthetic inference only; no host-access probes")
    parser.add_argument("--external-host", help="Controlled non-loopback IPv4 listener (full validator only)")
    parser.add_argument("--external-port", type=int)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Requires macOS")
    if args.inference_only:
        if not args.engine or args.external_host is not None or args.external_port is not None:
            parser.error("--inference-only requires --engine and takes no listener arguments")
    else:
        if args.external_host is None or args.external_port is None:
            parser.error("Full validation requires --external-host and --external-port")
        external = ipaddress.ip_address(args.external_host)
        if external.version != 4 or external.is_loopback or external.is_unspecified:
            parser.error("External control must be a non-loopback IPv4 address")
    runtime = args.runtime.resolve(strict=True)
    model = args.model.resolve(strict=True)
    executable = args.engine.resolve(strict=True) if args.engine else runtime / "llama-completion"
    if not args.engine:
        target = executable.resolve(strict=True)
        if target.parent != runtime or target.name not in ("llama", "llama-completion"):
            parser.error("Unexpected CPU runtime CLI target")
    files = runtime_files(runtime, cli=not args.engine)
    report = {"v": 2, "platform": "macos", "created_at": time.time(), "private_eligible": False,
              "scope": "inference_only" if args.inference_only else "containment_controls", "probes": {}}
    def record(name, passed, detail):
        report["probes"][name] = {"status": "pass" if passed else "fail", "detail": detail}
    with tempfile.TemporaryDirectory(prefix="charis-confinement-", dir="/private/tmp") as directory:
        root = Path(directory)
        worker_cwd = str(root) if args.engine else "/"
        if args.engine:
            (root / "model.gguf").symlink_to(model)
            launch = [str(executable)]
            raw_prompt = b"<|im_start|>user\nAnswer only with the number 42.<|im_end|>\n<|im_start|>assistant\n"
            prompt = struct.pack("<I", len(raw_prompt)) + raw_prompt
        else:
            launch = [str(executable), "-m", str(model), "-f", "/dev/stdin", "-n", "48", "-c", "2048",
                      "-t", "4", "-ngl", "0", "--device", "none", "--no-op-offload", "--no-warmup",
                      "--no-conversation", "--simple-io", "--no-display-prompt", "--temp", "0"]
            prompt = b"Repeat the word after Input.\nInput: apple\nOutput: apple\nInput: orange\nOutput: orange\nInput: CHARIS_CONTAINED_OK\nOutput:"
        engine_launch = Launch(tuple(launch), files,
                              str(root / "model.gguf") if args.engine else str(model), worker_cwd, 90)
        engine_reference = engine_launch.snapshot()
        report["binding"] = engine_reference.binding
        report["engine_kind"] = "native_eos" if args.engine else "llama_completion"
        report["runtime_files"] = files
        report["policy"] = engine_reference.profile.replace(str(root), "<disposable-probe-directory>")
        try:
            answer = Worker(engine_launch, engine_reference.binding).communicate(prompt).decode("utf-8")
            final_answer = answer.split("</think>")[-1].strip()
            valid = final_answer == "42" if args.engine else final_answer.startswith("CHARIS_CONTAINED_OK")
            record("inference", valid, "Synthetic CPU answer must match the fixture; native engine requires EOS")
            if valid:
                report["synthetic_answer"] = "42" if args.engine else "CHARIS_CONTAINED_OK"
        except (RuntimeError, subprocess.TimeoutExpired, UnicodeError) as error:
            record("inference", False, f"Synthetic inference failed ({type(error).__name__})")
        if args.inference_only:
            report["reason"] = "Inference only; denial controls and worker lifecycle were not exercised"
            return write_report(args.output, report)
        probe = root / "probe"
        subprocess.run(["/usr/bin/clang", "-Wno-deprecated-declarations", str(Path(__file__).with_name("containment-probe.c")),
                        "-framework", "Security", "-framework", "CoreFoundation", "-o", str(probe)], check=True)
        for name in ("canary", "core.db", "policy"):
            (root / name).write_text("SYNTHETIC_ONLY\n")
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
                probe_launch = Launch(tuple(argv), files, str(model), timeout=10)
                probe_reference = probe_launch.snapshot()
                confined = json.loads(Worker(probe_launch, probe_reference.binding).communicate(timeout=10))
                control_after = json.loads(subprocess.check_output(argv, env=dict(os.environ), pass_fds=(descriptor,), timeout=10))
            finally:
                os.close(descriptor)
                if previous is None:
                    os.environ.pop("CHARIS_SYNTHETIC_SECRET", None)
                else:
                    os.environ["CHARIS_SYNTHETIC_SECRET"] = previous
            report["observations"] = {"control": control, "confined": confined, "control_after": control_after}
            report["probes"].update(observation_results(control, confined, control_after))
            hang = Launch((str(probe), "--hang"))
            hang_binding = hang.binding()
            worker = Worker(hang, hang_binding)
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
            owner_setup = ("import json,subprocess,sys,time;sys.path.insert(0,sys.argv[1]);"
                           "from charis.macos_containment import Launch,Worker;"
                           "j=json.load(sys.stdin);w=Worker(Launch(**j['launch']),j['binding']);")
            owner_code = (owner_setup +
                          "print(w.process.stdout.readline().decode().strip(),flush=True);time.sleep(30)")
            owner = subprocess.Popen([sys.executable, "-I", "-c", owner_code,
                str(Path(__file__).resolve().parents[1])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
            try:
                owner.stdin.write(json.dumps({"launch": asdict(hang), "binding": hang_binding}).encode())
                owner.stdin.close()
                if not select.select([owner.stdout], [], [], 30)[0]:
                    raise RuntimeError("Probe owner did not become ready")
                pid = int(owner.stdout.readline())
                owner.kill(); owner.wait(timeout=5)
                record("host_death", wait_stopped(pid), "Disposable owner SIGKILL closes lifetime pipe and guardian reaps worker")
            finally:
                if owner.poll() is None:
                    owner.kill(); owner.wait(timeout=5)
                owner.stdin.close()
                owner.stdout.close()
            # Real engine lifecycle, independently of the hostile sleeper.
            long_launch = launch[:]
            long_prompt = prompt
            if args.engine:
                raw_prompt = b"<|im_start|>user\nCount from one to one thousand using digits.<|im_end|>\n<|im_start|>assistant\n"
                long_prompt = struct.pack("<I", len(raw_prompt)) + raw_prompt
            else:
                long_launch[long_launch.index("-n") + 1] = "4096"
                long_launch.append("--ignore-eos")
            lifecycle_launch = replace(engine_launch, argv=tuple(long_launch))
            lifecycle_binding = engine_reference.binding if lifecycle_launch == engine_launch else lifecycle_launch.binding()
            engine = Worker(lifecycle_launch, lifecycle_binding)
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
            owner_code = (owner_setup +
                          "w.process.stdin.write(bytes.fromhex(j['prompt']));w.process.stdin.close();"
                          "assert w.process.stdout.read(1);"
                          "print(subprocess.check_output(['/usr/bin/pgrep','-P',str(w.process.pid)],text=True).strip(),flush=True);time.sleep(30)")
            owner = subprocess.Popen([sys.executable, "-I", "-c", owner_code,
                str(Path(__file__).resolve().parents[1])], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
            try:
                owner.stdin.write(json.dumps({"launch": asdict(lifecycle_launch), "binding": lifecycle_binding,
                                              "prompt": long_prompt.hex()}).encode())
                owner.stdin.close()
                if not select.select([owner.stdout], [], [], 30)[0]:
                    raise RuntimeError("Engine owner did not become ready")
                pid = int(owner.stdout.readline())
                owner.kill(); owner.wait(timeout=5)
                record("engine_host_death", wait_stopped(pid), "Real generating engine reaped after disposable owner SIGKILL")
            finally:
                if owner.poll() is None:
                    owner.kill(); owner.wait(timeout=5)
                owner.stdin.close()
                owner.stdout.close()
            report["probe_binding"] = probe_reference.binding
            report["sleeper_binding"] = hang_binding
            report["lifecycle_binding"] = lifecycle_binding
            report["probe_source_sha256"] = hashlib.sha256(Path(__file__).with_name("containment-probe.c").read_bytes()).hexdigest()
            report["lifecycle_argv"] = long_launch
            report["probe_policy"] = probe_reference.profile.replace(str(root), "<disposable-probe-directory>")
            report["reason"] = "Experimental launcher; no production adapter or private disclosure authorization"
        finally:
            listener.close()
            subprocess.run([str(probe), "--credential-delete", credential_id], check=True, timeout=10)
    return write_report(args.output, report)


if __name__ == "__main__":
    sys.exit(main())
