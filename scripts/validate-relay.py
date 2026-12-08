"""Opt-in live Relay smoke: separate Core/Relay processes, real TLS and OS vault.

Creates and removes its own OS credential items. Requires idle, loaded Ollama.
Only bundled synthetic conversations are used; no existing Charis store is opened.
"""
import argparse
import asyncio
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import runpy
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charis.certificates import initialize
from charis.client import call
from charis.keyvault import KeyVault
from charis.local_provider import LocalProvider
from charis.relay import join
from charis.relay_files import read_json
from scripts.validation_support import stop_process
from tests.service_helpers import CoreProcess


def require(value, reason):
    if not value: raise RuntimeError(reason)


def wait(probe):
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        if value := probe(): return value
        time.sleep(0.05)
    raise RuntimeError("Live Relay smoke timed out")


def exercise(args, report):
    engine_info = runpy.run_path(str(ROOT / "scripts/validate-local-model.py"))["engine_info"]
    report["engine"] = engine_info(LocalProvider(args.endpoint), args.model)
    vault = KeyVault()
    with tempfile.TemporaryDirectory(prefix="charis-relay-live-", dir="/tmp") as directory, \
            ExitStack() as credentials:
        root = Path(directory)
        core_state, relay_state = root / "core", root / "relay"
        for path in (core_state, relay_state): path.mkdir(mode=0o700)
        core = CoreProcess(core_state, "--relay-bind", "127.0.0.1", "--relay-port", "0")
        def command(name, **fields): return call(core_state, name, fields)
        with ExitStack() as processes:
            identity = initialize(core_state, vault)
            for field in ("key", "ca_key"):
                credentials.callback(vault.delete, identity[field])
            processes.callback(core.stop)
            core.start()
            paired = asyncio.run(join(relay_state, command("invite"), "127.0.0.1", "Local Relay smoke",
                                      args.endpoint, args.model, vault))
            relay_config = read_json(relay_state / "relay.json")
            credentials.callback(vault.delete, relay_config["key"])
            command("approve_device", device=paired["device"], fingerprint=paired["fingerprint"])
            subprocess.run([sys.executable, "scripts/build-relay.py"], cwd=ROOT, check=True, capture_output=True)
            relay_process = subprocess.Popen([sys.executable, str(ROOT / "relay/dist/charis-relay.pyz"),
                "--state-dir", str(relay_state), "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.callback(stop_process, relay_process)
            provider = "relay:" + paired["device"]
            wait(lambda: any(row["provider"] == provider and row["ready"] and "answer" in row["roles"]
                             and row["synthetic_only"] for row in command("inventory")))
            report["checks"]["pair_approve_packaged_relay_mtls"] = "pass"
            task = command("new_demo", fixture_id="storage")
            command("configure", task_id=task, provider=provider, model=args.model, device=paired["device"])
            request_id = command("run", task_id=task)["request_id"]
            result = wait(lambda: (row if (row := command("request_status", request_id=request_id))["request"]["status"] != "in_flight" else None))
            require(result["request"]["status"] == "accepted", "Model answer was not accepted")
            require(result["request"]["device"] == paired["device"], "Actual device not recorded")
            history, cursor = [], 0
            while True:
                page = command("events", task_id=task, after=cursor, limit=20)
                history.extend(page["events"]); cursor = page["cursor"]
                if not page["has_more"]: break
            streams = [json.loads(e["content"])["text"] for e in history if e["kind"] == "stream"]
            answers = [json.loads(e["content"])["text"] for e in history if e["kind"] == "answered"]
            require(len(answers) == 1 and "".join(streams) == answers[0], "Stream/final mismatch")
            report["answer"] = answers[0]
            report["stream_chunks"] = len(streams)
            report["checks"]["live_routed_stream_and_actual_placement"] = "pass"
            review = command("new_demo", fixture_id="review")
            command("configure", task_id=review, provider=provider, model=args.model, device=paired["device"])
            review_id = command("run", task_id=review)["request_id"]
            wait(lambda: command("request_status", request_id=review_id)["request"]["stream_sequence"] > 0)
            command("revoke_device", device=paired["device"])
            revoked = command("request_status", request_id=review_id)
            require(revoked["request"]["status"] == "invalidated" and revoked["request"]["outcome"] == "device_revoked", "Revocation did not invalidate request")
            time.sleep(6)
            require(not command("devices")[0]["connected"], "Revoked Relay reconnected")
            require(command("status", task_id=review)["state"] == "paused", "Revoked work continued")
            report["checks"]["live_revoke_and_disconnected_at_followup"] = "pass"
            report["reconnect_attempt_denial"] = "unverified: no rejected handshake observed"
            require(engine_info(LocalProvider(args.endpoint), args.model)["digest"] == report["engine"]["digest"], "Model digest changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--confirm-idle", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.confirm_idle: parser.error("Check active inference, then pass --confirm-idle")
    with args.output.open("x") as output:
        report = {"started_at": datetime.now(timezone.utc).isoformat(), "os": platform.platform(),
                  "checks": {}, "result": "fail", "windows_and_remote_hosts": "unverified",
                  "containment": "unverified", "engine_compute_cancellation": "unverified"}
        report["source_sha256"] = [{"path": str(p.relative_to(ROOT)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sorted((ROOT / "charis").glob("*.py")) + [Path(__file__).resolve(),
                ROOT / "scripts/validation_support.py", ROOT / "scripts/validate-local-model.py"]]
        try:
            exercise(args, report)
            report["result"] = "pass"
        except Exception as error:
            report["failure_type"] = type(error).__name__
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            json.dump(report, output, indent=2); output.write("\n")
        print(json.dumps({"result": report["result"], "checks": report["checks"], "evidence": str(args.output)}))
        return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
