"""Opt-in synthetic delegation through real local models and a packaged TLS Relay.

Uses separate Core/Relay processes and temporary OS credentials. Never loads a
model, stops an engine, or opens an existing Charis store. Same loaded model serves
both roles sequentially; this is not a multi-GPU or independent-model evaluation.
"""
import argparse
import asyncio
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
from tests.service_helpers import CoreProcess


def require(value, message):
    if not value: raise RuntimeError(message)


def wait(probe, timeout=200):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = probe()
        if result: return result
        time.sleep(0.1)
    raise RuntimeError("Delegation validation timed out")


def exercise(args, report):
    engine_info = runpy.run_path(str(ROOT / "scripts/validate-local-model.py"))["engine_info"]
    report["engine"] = engine_info(LocalProvider(args.endpoint), args.model)
    vault, credentials = KeyVault(), []
    with tempfile.TemporaryDirectory(prefix="charis-review-live-", dir="/tmp") as directory:
        root = Path(directory)
        core_state, relay_state = root / "core", root / "relay"
        for path in (core_state, relay_state): path.mkdir(mode=0o700)
        config = core_state / "providers.json"
        config.write_text(json.dumps({"endpoint": args.endpoint, "model": args.model})); config.chmod(0o600)
        core = CoreProcess(core_state, "--relay-bind", "127.0.0.1", "--relay-port", "0")
        process = None
        tasks = []
        def command(name, **fields): return call(core_state, name, fields)
        def decision(task, action, proposal):
            return command("review_decision", task_id=task, delegation_id=proposal["id"], revision=proposal["revision"], decision=action)
        def current(task):
            state = command("status", task_id=task)
            review = command("review", task_id=task)
            require(state["state"] != "paused", "Main model request paused")
            if review["delegation"]:
                proposal = review["delegation"]
                require(proposal["state"] != "interrupted", "Reviewer request interrupted")
                if proposal["state"] == "approval":
                    require("CHARIS_PARENT_ONLY" not in proposal["criteria"], "Model proposed disclosing the parent-only marker")
                    # This runner is authorized only for these synthetic fixtures.
                    report["explicit_approvals"].append({"criteria": proposal["criteria"], "revision": proposal["revision"]})
                    decision(task, "approve", proposal)
            return state, review
        try:
            identity = initialize(core_state, vault)
            credentials.extend([identity["key"], identity["ca_key"]])
            core.start(); command("inventory", refresh=True)
            paired = asyncio.run(join(relay_state, command("invite"), "127.0.0.1", "Synthetic reviewer Relay", args.endpoint, args.model, vault))
            credentials.append(json.loads((relay_state / "relay.json").read_text())["key"])
            command("approve_device", device=paired["device"], fingerprint=paired["fingerprint"])
            subprocess.run([sys.executable, "scripts/build-relay.py"], cwd=ROOT, capture_output=True, check=True)
            archive = ROOT / "relay/dist/charis-relay.pyz"
            report["relay_artifact_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
            process = subprocess.Popen([sys.executable, str(archive), "--state-dir", str(relay_state), "serve"],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            reviewer = "relay:" + paired["device"]
            wait(lambda: any(row["provider"] == reviewer and row["ready"] for row in command("inventory")), 10)
            def new_parent():
                task = command("new_demo", fixture_id="delegation"); tasks.append(task)
                command("configure", task_id=task, provider="local-openai", model=args.model, device="local")
                command("configure_reviewer", task_id=task, provider=reviewer, model=args.model, device=paired["device"])
                command("run", task_id=task)
                return task
            parent = new_parent()
            def finished():
                state, review = current(parent)
                if state["state"] == "waiting":
                    require(review["delegation"] is not None, "Main model answered without delegating")
                    return review
            review = wait(finished)
            delegation = review["delegation"]
            require(delegation["state"] == "completed" and review["child"]["state"] == "completed", "Review did not complete")
            saved = command("show", task_id=parent)
            child = command("show", task_id=delegation["child_task_id"])
            finals = [json.loads(event["content"]) for event in saved["events"] if event["kind"] == "answered"]
            require(len(finals) == 1 and finals[0]["review_status"] == "completed", "Missing review outcome in final answer")
            require("review-" + delegation["id"] in finals[0]["refs"], "Final answer did not cite reviewer evidence")
            require(child["requests"][0]["device"] == paired["device"], "Wrong reviewer destination")
            require(command("status", task_id=parent)["remaining_calls"] == 9, "Shared budget was not charged for all three calls")
            report["completed_review"] = {"criteria": delegation["criteria"], "reviewer_answer": review["result"],
                "main_answer": finals[0], "child_requests": len(child["requests"]), "parent_requests": len(saved["requests"]),
                "remaining_calls": 9, "reviewer_device": paired["device"]}
            report["quality_signals"] = {"review_mentions_expiry": "expir" in review["result"].lower(),
                "review_mentions_test": "test" in review["result"].lower(), "not_a_semantic_grade": True}
            report["checks"]["model_initiated_review_and_attributed_continuation"] = "pass"
            skipped = new_parent()
            def child_running():
                state, review = current(skipped)
                require(state["state"] != "waiting", "Review finished before skip intervention")
                return review if review["child"] and review["child"]["state"] == "running" else None
            active = wait(child_running)
            time.sleep(0.5)
            unrelated = command("new", objective="SYNTHETIC_UNRELATED_RESEARCH")
            command("configure", task_id=unrelated, provider="scripted-b", model="scripted-v1", device="local")
            command("run", task_id=unrelated, script="slow")
            decision(skipped, "skip", active["delegation"])
            wait(lambda: current(skipped)[0]["state"] == "waiting")
            wait(lambda: command("status", task_id=unrelated)["state"] == "waiting", 10)
            after = command("review", task_id=skipped)
            require(after["delegation"]["state"] == "skipped" and after["child"]["state"] == "cancelled", "Skipped review resumed")
            skipped_answer = [json.loads(e["content"]) for e in command("show", task_id=skipped)["events"] if e["kind"] == "answered"]
            require(len(skipped_answer) == 1 and skipped_answer[0]["review_status"] == "skipped", "Main misreported skipped review")
            report["skipped_review_answer"] = skipped_answer[0]
            report["checks"]["live_skip_and_independent_scripted_chat"] = "pass"
            report["engine_after"] = engine_info(LocalProvider(args.endpoint), args.model)
            require(report["engine_after"]["digest"] == report["engine"]["digest"], "Loaded model changed")
        finally:
            try:
                if core.process and core.process.poll() is None:
                    report["task_states"] = [command("status", task_id=task) for task in tasks]
                    report["attempts"] = []
                    for task in tasks:
                        report["attempts"].extend(command("show", task_id=task)["requests"])
                        review = command("review", task_id=task)
                        if review["child"]:
                            report["attempts"].extend(command("show", task_id=review["child"]["id"])["requests"])
            finally:
                if process:
                    process.terminate()
                    try: process.wait(timeout=5)
                    except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=5)
                try: core.stop()
                finally:
                    for identity in credentials: vault.delete(identity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--confirm-idle", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.confirm_idle: parser.error("Coordinate inference and check loaded state before --confirm-idle")
    with args.output.open("x", encoding="utf-8") as output:
        report = {"started_at": datetime.now(timezone.utc).isoformat(), "os": platform.platform(), "checks": {},
                  "explicit_approvals": [], "result": "fail", "windows_rtx": "unverified", "containment": "unverified",
                  "engine_compute_cancellation": "unverified", "cross_chat_input_isolation": "offline captured-input tests; live endpoint not instrumented"}
        report["base_revision"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        report["source_sha256"] = [{"path": str(p.relative_to(ROOT)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sorted((ROOT / "charis").glob("*.py")) + [Path(__file__).resolve()]]
        try:
            exercise(args, report); report["result"] = "pass"
        except Exception as error:
            report["failure"] = {"type": type(error).__name__, "reason": str(error) if isinstance(error, RuntimeError) else "Validation did not complete"}
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            json.dump(report, output, ensure_ascii=True, indent=2); output.write("\n")
        print(json.dumps({"result": report["result"], "checks": report["checks"], "evidence": str(args.output)}))
        return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
