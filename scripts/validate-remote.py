"""Validate an explicitly selected, already-paired Relay using bundled demos only.

Run against a disposable Core and idle remote engine after private pairing. This
runner does not transfer invitations, load models, start services or remove keys.
The revoke phase permanently revokes the selected disposable device identity.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charis.client import call


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def wait(probe, timeout=200):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := probe():
            return result
        time.sleep(0.1)
    raise RuntimeError("Remote validation timed out")


def exercise(args, report):
    tasks = []
    provider = "relay:" + args.device

    def command(name, **fields):
        return call(args.state_dir, name, fields)

    def new(fixture, remote=True):
        task = command("new_demo", fixture_id=fixture)
        tasks.append(task)
        command("configure", task_id=task, provider=provider if remote else "local-openai",
                model=args.model if remote else args.main_model,
                device=args.device if remote else "local")
        return task

    def terminal(task):
        state = command("status", task_id=task)
        require(state["state"] not in ("paused", "cancelled"), "Synthetic task paused or cancelled")
        return state if state["state"] == "waiting" else None

    def decision(task, action, proposal):
        return command("review_decision", task_id=task, delegation_id=proposal["id"],
                       revision=proposal["revision"], decision=action)

    def review_state(task):
        state = command("status", task_id=task)
        review = command("review", task_id=task)
        require(state["state"] != "paused", "Main request paused")
        proposal = review["delegation"]
        if proposal:
            require(proposal["state"] != "interrupted", "Remote review interrupted")
            # Changed disclosures need an operator decision; do not auto-approve
            # arbitrary model criteria just because the source fixture is synthetic.
            require(proposal["state"] != "approval", "Review requires explicit disclosure approval")
        return state, review

    try:
        inventory = command("inventory", refresh=True)
        report["inventory_before"] = inventory
        if args.phase != "recover":
            require(any(row["provider"] == provider and row["model"] == args.model and row["ready"]
                        for row in inventory), "Selected remote model is not ready")
        if args.phase in ("review", "skip", "recover"):
            wait(lambda: any(row["provider"] == "local-openai" and row["model"] == args.main_model
                             and row["ready"] for row in command("inventory")), 10)
            if args.phase == "recover":
                task = args.task_id
                before = command("status", task_id=task)
                previous_review = command("review", task_id=task)
                require(before["mode"] == "synthetic" and before["state"] == "paused"
                        and before["provider"] == "local-openai" and before["model"] == args.main_model,
                        "Recovery requires a paused synthetic parent on the selected local model")
                proposal = previous_review["delegation"]
                require(proposal and proposal["state"] == "completed" and proposal["device"] == args.device
                        and proposal["model"] == args.model, "Recovery requires the completed selected remote review")
                tasks.append(task)
                report["before_recovery"] = command("show", task_id=task)
                previous_child = command("show", task_id=previous_review["child"]["id"])
                command("resume", task_id=task)
            else:
                task = new("delegation", remote=False)
                command("configure_reviewer", task_id=task, provider=provider,
                        device=args.device, model=args.model)
                command("run", task_id=task)
            if args.phase == "skip":
                def running():
                    state, review = review_state(task)
                    require(state["state"] != "waiting", "Review finished before skip")
                    return review if review["child"] and review["child"]["state"] == "running" else None
                active = wait(running)
                cancelled_at = time.monotonic()
                decision(task, "skip", active["delegation"])
                wait(lambda: any(row["provider"] == provider and row["ready"]
                                 for row in command("inventory")), 15)
                report["relay_ready_after_skip_seconds"] = time.monotonic() - cancelled_at
                report["checks"]["relay_capacity_recovers_after_skip"] = "pass"
            def finished():
                state, review = review_state(task)
                return review if state["state"] == "waiting" else None
            review = wait(finished)
            expected = "skipped" if args.phase == "skip" else "completed"
            require(review["delegation"] is not None, "Main answered without delegating")
            require(review["delegation"]["state"] == expected, "Wrong review outcome")
            require(review["child"]["state"] == ("cancelled" if expected == "skipped" else "completed"),
                    "Wrong child outcome")
            saved = command("show", task_id=task)
            finals = [json.loads(e["content"]) for e in saved["events"] if e["kind"] == "answered"]
            require(len(finals) == 1 and finals[0]["review_status"] == expected, "Wrong parent continuation")
            if expected == "completed":
                require("review-" + review["delegation"]["id"] in finals[0]["refs"], "Missing reviewer citation")
            child = command("show", task_id=review["child"]["id"])
            require(len(child["requests"]) == 1 and child["requests"][0]["device"] == args.device,
                    "Wrong reviewer placement or duplicate dispatch")
            if args.phase == "recover":
                after = command("status", task_id=task)
                require(after["remaining_calls"] == before["remaining_calls"] - 1
                        and after["deadline"] == before["deadline"], "Recovery changed budget or deadline incorrectly")
                require(child["requests"] == previous_child["requests"], "Recovery repeated the completed review")
                require(len(saved["requests"]) == len(report["before_recovery"]["requests"]) + 1,
                        "Recovery did not use exactly one new parent attempt")
                report["checks"]["explicit_recovery_without_repeating_review"] = "pass"
            else:
                require(len(saved["requests"]) == 2, "Expected exactly one parent continuation")
                require(command("status", task_id=task)["remaining_calls"] == 9, "Wrong shared call charge")
            report["review"] = review
            report["answer"] = finals[0]
            report["checks"]["remote_review_" + expected] = "pass"
        elif args.phase == "stream":
            local = new("review", remote=False) if args.main_model else None
            task = new("storage")
            request = command("run", task_id=task)["request_id"]
            if local:
                local_request = command("run", task_id=local)["request_id"]
                overlap = (command("request_status", request_id=request)["request"]["status"] == "in_flight"
                           and command("request_status", request_id=local_request)["request"]["status"] == "in_flight")
                require(overlap, "Did not observe concurrent local and remote requests")
            wait(lambda: terminal(task))
            if local:
                wait(lambda: terminal(local))
                report["checks"]["overlapping_local_and_remote_inference"] = "pass"
            saved = command("show", task_id=task)
            chunks = [json.loads(e["content"])["text"] for e in saved["events"] if e["kind"] == "stream"]
            answers = [json.loads(e["content"])["text"] for e in saved["events"] if e["kind"] == "answered"]
            require(chunks and len(answers) == 1 and "".join(chunks) == answers[0], "Remote stream/final mismatch")
            require(saved["requests"][0]["device"] == args.device, "Wrong remote placement")
            report.update(answer=answers[0], stream_chunks=len(chunks))
            report["checks"]["remote_stream_and_actual_placement"] = "pass"
        else:
            task = new("review")
            request = command("run", task_id=task)["request_id"]
            wait(lambda: command("request_status", request_id=request)["request"]["stream_sequence"] > 0)
            command("revoke_device", device=args.device)
            result = command("request_status", request_id=request)["request"]
            require(result["status"] == "invalidated" and result["outcome"] == "device_revoked",
                    "Revocation failed to invalidate in-flight work")
            time.sleep(7)
            require(not next(row for row in command("devices") if row["id"] == args.device)["connected"],
                    "Revoked identity reconnected")
            require(command("status", task_id=task)["state"] == "paused", "Revoked task continued")
            require(not any(e["kind"] == "answered" for e in command("show", task_id=task)["events"]),
                    "Revoked result was accepted")
            report["checks"]["remote_revocation_and_reconnect_denial"] = "pass"
    finally:
        report["tasks"] = []
        for task in tasks:
            try:
                saved = command("show", task_id=task)
                report["tasks"].append(saved)
                review = command("review", task_id=task)
                if review["child"]:
                    report["tasks"].append(command("show", task_id=review["child"]["id"]))
            except Exception as error:
                # Preserve the original failure when Core is no longer reachable.
                report.setdefault("snapshot_errors", []).append({"task_id": task, "type": type(error).__name__})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--device", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--main-model")
    parser.add_argument("--phase", required=True, choices=("stream", "review", "skip", "recover", "revoke"))
    parser.add_argument("--task-id", type=int, help="Existing paused synthetic parent for explicit recovery")
    parser.add_argument("--confirm-disposable-idle", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.confirm_disposable_idle:
        parser.error("Confirm disposable Core/Relay identity and idle engines before running")
    if args.phase in ("review", "skip", "recover") and not args.main_model:
        parser.error("Review phases require the configured local --main-model")
    if (args.phase == "recover") != (args.task_id is not None):
        parser.error("Supply --task-id only with the recover phase")
    with args.output.open("x", encoding="utf-8") as output:
        report = {"started_at": datetime.now(timezone.utc).isoformat(), "os": platform.platform(),
                  "phase": args.phase, "checks": {}, "result": "fail", "containment": "unverified",
                  "engine_compute_cancellation": "unverified", "answer_quality": "requires human review"}
        report["base_revision"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        report["source_hash_scope"] = "Runner checkout at invocation; not an attestation of the already-running Core or Relay"
        report["source_sha256"] = [{"path": str(p.relative_to(ROOT)), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in sorted((ROOT / "charis").glob("*.py")) + [Path(__file__).resolve()]]
        try:
            exercise(args, report)
            report["result"] = "pass"
        except Exception as error:
            report["failure"] = {"type": type(error).__name__,
                                 "reason": str(error) if isinstance(error, RuntimeError) else "Validation did not complete"}
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            json.dump(report, output, indent=2)
            output.write("\n")
        print(json.dumps({"result": report["result"], "checks": report["checks"], "evidence": str(args.output)}))
        return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
