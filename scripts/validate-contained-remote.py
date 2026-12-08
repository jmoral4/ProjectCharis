"""Exercise a paired contained CPU Relay with bundled synthetic material only.

Requires a disposable Core and disposable approved device. Revokes that device
at the end. Does not transfer credentials or approve identities. Its checks do
not authorize private workloads.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from charis.client import call
from charis.errors import StoreError
from charis.windows_contained import MODEL
from charis.fixtures import SYNTHETIC_FIXTURES


def wait(probe, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(.1)
    raise RuntimeError("Contained Relay check timed out")


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def check_material(item, role, rid):
    payload = json.loads(item["payload"])
    fixture = SYNTHETIC_FIXTURES["containment"]
    material = SYNTHETIC_FIXTURES["delegation"]["material"]
    expected = dict(v=1, request_id=rid, objective=fixture["objective"], input="", checkpoint=None)
    if role == "answer" and payload["input"]:
        checkpoint = payload["checkpoint"]
        require(isinstance(checkpoint, dict) and checkpoint["text"].strip() == "42" and checkpoint["ref"].startswith("event-")
                and checkpoint["ref"][6:].isascii() and checkpoint["ref"][6:].isdigit(),
                "Unexpected checkpoint")
        expected.update(input=fixture["questions"][0], checkpoint={
            "ref": checkpoint["ref"], "text": checkpoint["text"], "truncated": False})
    elif role == "reviewer":
        ref = payload["work"]["excerpt"]["ref"]
        require(ref.startswith("excerpt-") and ref[8:].isascii() and ref[8:].isdigit(), "Unexpected reference")
        expected.update(objective=material["criteria"], input=material["excerpt"], work={
            "role": role, "instructions": material["reviewer_instructions"], "criteria": material["criteria"],
            "excerpt": {"ref": ref, "text": material["excerpt"]}})
    require(payload == expected and role in ("answer", "reviewer"), "Unexpected synthetic material")


def exercise(state, device, model, report, *, fingerprint, runtime):
    def command(name, **args):
        return call(state, name, args)
    provider = "relay:" + device
    def ready():
        return next((r for r in command("inventory") if r["provider"] == provider and r["ready"]), None)
    entry = wait(ready, 30)
    require(entry["model"] == model and entry["loaded"] is False and entry["synthetic_only"], "Wrong contained inventory")
    require(set(entry["roles"]) == {"answer", "reviewer"}, "Wrong contained work roles")
    require(model == MODEL, "Unexpected model")
    for role in ("answer", "reviewer"):
        command("pin_runtime", device=device, fingerprint=fingerprint, runtime=runtime, role=role)
    report["checks"]["managed_inventory"] = "pass"

    def approve(task, role="answer"):
        rid = wait(lambda: command("status", task_id=task)["active_request_id"], 40)
        item = command("disclosure", request_id=rid)
        require(item["synthetic_only"] is True and item["state"] == "pending"
                and item["task_id"] == task and item["request_id"] == rid
                and item["device"] == device and item["model"] == model
                and item["fingerprint"] == fingerprint and item["runtime"] == runtime
                and item["role"] == role, "Unexpected disclosure destination")
        check_material(item, role, rid)
        command("approve_disclosure", request_id=rid, scope=item["scope"])
        try:
            command("approve_disclosure", request_id=rid, scope=item["scope"])
        except StoreError:
            report["checks"]["replay_denied"] = "pass"
        else:
            raise RuntimeError("Duplicate approval was accepted")
    tasks = []
    def new(fixture="containment"):
        task = command("new_demo", fixture_id=fixture)
        tasks.append(task)
        command("configure", task_id=task, provider=provider, model=model, device=device)
        return task
    def finished(task):
        status = command("status", task_id=task)
        if status["state"] in ("paused", "cancelled"):
            raise RuntimeError("Synthetic task did not finish")
        if status["state"] == "ready":
            queues = command("show", task_id=task)["queue"]
            if queues and queues[-1]["state"] in ("failed", "interrupted"):
                raise RuntimeError("Synthetic queued request was not dispatched")
        return status if status["state"] == "waiting" else None
    try:
        private = command("new", objective="SYNTHETIC_PRIVATE_DENIAL_CANARY")
        tasks.append(private)
        try:
            command("configure", task_id=private, provider=provider, model=model, device=device)
        except StoreError:
            report["checks"]["private_denied"] = "pass"
        else:
            raise RuntimeError("Private admission unexpectedly allowed")
        task = new()
        try:
            command("ask", task_id=task, question="ARBITRARY_INPUT_MUST_BE_DENIED")
        except StoreError:
            report["checks"]["arbitrary_demo_input_denied"] = "pass"
        else:
            raise RuntimeError("Arbitrary demo input unexpectedly allowed")
        command("run", task_id=task)
        approve(task)
        wait(lambda: finished(task))
        saved = command("show", task_id=task)
        answers = [json.loads(e["content"])["text"] for e in saved["events"] if e["kind"] == "answered"]
        require(len(answers) == 1 and answers[0].strip() == "42", "Wrong marker answer")
        require(saved["requests"][0]["device"] == device, "Wrong actual placement")
        report["checks"]["real_answer_42"] = "pass"
        running = command("demo_ask", task_id=task, question_index=0)
        approve(task)
        request = running["request_id"]
        wait(lambda: command("request_status", request_id=request)["request"]["stream_sequence"] > 0)
        queued = new()
        admission = command("run", task_id=queued)
        require(admission["admission"] == "pending" and not command("show", task_id=queued)["requests"], "Busy provider charged or dispatched")
        start = time.monotonic()
        command("cancel", task_id=task)
        approve(queued)
        wait(lambda: finished(queued))
        require(command("status", task_id=task)["state"] == "cancelled", "Cancellation was not terminal")
        report["cancel_to_next_answer_seconds"] = round(time.monotonic() - start, 3)
        report["checks"]["cancel_and_queue_recovery"] = "pass"
        parent = new("delegation")
        local = dict(provider="scripted", model="scripted-v1", device="local")
        remote = dict(provider=provider, model=model, device=device)
        def deny_main(command_name, destination):
            try:
                command(command_name, task_id=parent, **destination)
            except StoreError as error:
                require("main role" in str(error), "Unexpected reason for placement denial")
            else:
                raise RuntimeError("Structured main placement unexpectedly allowed")
        deny_main("configure_reviewer", local)
        require(command("review", task_id=parent)["settings"] is None, "Rejected reviewer grant was saved")
        command("configure", task_id=parent, **local)
        command("configure_reviewer", task_id=parent, **remote)
        deny_main("configure", remote)
        require(command("status", task_id=parent)["provider"] == "scripted"
                and not command("show", task_id=parent)["turns"], "Rejected placement changed the parent or charged a call")
        report["checks"]["structured_main_denied_before_dispatch"] = "pass"
        command("run", task_id=parent)
        delegation = wait(lambda: command("review", task_id=parent)["delegation"])
        approve(delegation["child_task_id"], "reviewer")
        wait(lambda: finished(parent))
        review = command("review", task_id=parent)
        require(review["delegation"]["state"] == "completed", "Real reviewer did not complete")
        child = command("show", task_id=review["child"]["id"])
        require(child["requests"][0]["device"] == device, "Wrong reviewer placement")
        require(not any(e["kind"] == "stream" for e in child["events"]), "Raw operation JSON was streamed")
        report["checks"]["real_reviewer_scripted_parent"] = "pass"
        revoke_task = new()
        command("run", task_id=revoke_task)
        approve(revoke_task)
        wait(lambda: finished(revoke_task))
        ongoing = command("demo_ask", task_id=revoke_task, question_index=0)
        approve(revoke_task)
        wait(lambda: command("request_status", request_id=ongoing["request_id"])["request"]["stream_sequence"] > 0)
        command("revoke_device", device=device)
        row = command("request_status", request_id=ongoing["request_id"])["request"]
        require(row["status"] == "invalidated" and row["outcome"] == "device_revoked", "Revocation did not invalidate request")
        selected = next(d for d in command("devices") if d["id"] == device)
        require(not selected["connected"], "Revoked device remains connected")
        report["checks"]["revoke_during_generation"] = "pass"
        report["reconnect_attempt_denial"] = "unverified: no subsequent handshake observed"
    finally:
        for task in tasks:
            try:
                command("cancel", task_id=task)
            except StoreError:
                pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--fingerprint", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--confirm-disposable-synthetic", action="store_true", required=True,
                        help="approve only bundled attempts and revoke this disposable device")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new report path")
    report = {"v": 2, "created_at": datetime.now(timezone.utc).isoformat(), "checks": {}, "private_eligible": False}
    try:
        exercise(args.state_dir, args.device, args.model, report, fingerprint=args.fingerprint, runtime=args.runtime)
    except Exception as error:
        # Never serialize provider diagnostics or exception text into evidence.
        report["failure_type"] = type(error).__name__
        raise
    finally:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x") as output:
            output.write(json.dumps(report, indent=2) + "\n")
        print(json.dumps({"checks": report["checks"], "output": str(args.output)}), flush=True)


if __name__ == "__main__":
    main()
