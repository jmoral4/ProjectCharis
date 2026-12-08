"""Opt-in Ollama/Core exercise. Uses bundled synthetic inputs and a disposable store.

Never starts/stops an inference server, loads weights, or opens the owner's store.
The operator must first check that inference is idle and load the selected model.
Ordinary unittest discovery never runs this script against a real endpoint.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charis.client import call
from charis.local_provider import LocalProvider
from charis.provider import ProviderError
from charis.store import StoreError
from tests.service_helpers import CoreProcess


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def engine_info(adapter, model):
    def get(path):
        connection = adapter.connection(5)
        try:
            connection.request("GET", path, headers=adapter.headers())
            response = connection.getresponse()
            require(response.status == 200, "Ollama preflight unavailable")
            raw = response.read(65537)
            require(len(raw) <= 65536, "Ollama preflight exceeds limit")
            return json.loads(raw)
        finally:
            connection.close()
    version = get("/api/version")["version"]
    try:
        loaded = adapter.resident_model(model)
    except ProviderError:
        raise RuntimeError("Cannot verify model residency from Ollama's running-model inventory") from None
    require(loaded is not None, "Selected model is not already loaded; no inference sent")
    require(isinstance(loaded.get("digest"), str) and loaded["digest"], "Missing loaded model digest")
    return {"engine": "Ollama", "version": version, "model": model,
            "digest": loaded["digest"], "details": loaded.get("details"),
            "size_vram": loaded.get("size_vram")}


def wait_until(probe, description, timeout=100):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = probe()
        if result:
            return result
        time.sleep(0.05)
    raise RuntimeError("Timed out: " + description)


def events(state, task):
    rows, cursor = [], 0
    while True:
        page = call(state, "events", {"task_id": task, "after": cursor, "limit": 20})
        rows.extend(page["events"])
        cursor = page["cursor"]
        if not page["has_more"]:
            return rows


def exercise(state, core, model, report):
    def command(name, **args):
        return call(state, name, args)

    def new_demo(fixture):
        task = command("new_demo", fixture_id=fixture)
        command("configure", task_id=task, provider="local-openai", model=model, device="local")
        return task

    def denied(name, **args):
        try:
            command(name, **args)
        except StoreError:
            return
        raise RuntimeError("Expected input rejection: " + name)

    def accepted(admission):
        queue_id = admission["queue_id"]
        start = time.monotonic()
        def finished():
            row = command("queue_status", queue_id=queue_id)["queue"]
            require(row["state"] in ("pending", "dispatched"), "Queue did not dispatch")
            if row["state"] == "pending":
                return None
            request = command("request_status", request_id=row["request_id"])["request"]
            return request if request["status"] != "in_flight" else None
        request = wait_until(finished, "accepted model answer")
        require(request["status"] == "accepted", "Model request failed: " + str(request["outcome"]))
        history = events(state, request["task_id"])
        stream = [e for e in history if e["request_id"] == request["id"] and e["kind"] == "stream"]
        answers = [e for e in history if e["request_id"] == request["id"] and e["kind"] == "answered"]
        require(stream and len(answers) == 1, "Expected stream and exactly one committed answer")
        require([json.loads(e["content"])["sequence"] for e in stream] == list(range(1, len(stream) + 1)), "Stream sequence gap")
        answer = json.loads(answers[0]["content"])["text"]
        require("".join(json.loads(e["content"])["text"] for e in stream) == answer, "Stream/final mismatch")
        require(request["provider"] == "local-openai" and request["model"] == model and request["device"] == "local", "Wrong actual placement")
        report["answers"].append({"request_id": request["id"], "task_id": request["task_id"],
                                  "stream_chunks": len(stream), "wait_seconds": round(time.monotonic() - start, 3),
                                  "text": answer})
        return request

    def streaming(task):
        def probe():
            status = command("status", task_id=task)
            require(status["state"] == "running", "Request ended before streaming intervention")
            request = command("request_status", request_id=status["active_request_id"])["request"]
            return request if request["stream_sequence"] else None
        return wait_until(probe, "live stream before intervention")

    inventory = command("inventory", refresh=True)
    require(any(row["provider"] == "local-openai" and row["ready"] for row in inventory), "Configured model is unavailable")
    regular = command("new", objective="SYNTHETIC_OTHER_CHAT_MARKER")
    denied("configure", task_id=regular, provider="local-openai", model=model, device="local")
    storage = new_demo("storage")
    denied("ask", task_id=storage, question="SYNTHETIC_UNAPPROVED_INPUT")
    denied("run", task_id=storage, script="answer")
    report["checks"]["synthetic_input_gate"] = "pass"

    first = command("run", task_id=storage)
    followup = command("demo_ask", task_id=storage, question_index=0)
    require(followup["admission"] == "pending", "Follow-up was not queued behind active turn")
    require(command("status", task_id=storage)["remaining_calls"] == 11, "Queued work spent a call")
    accepted(first)
    accepted(followup)
    report["checks"]["stream_final_and_queued_followup"] = "pass"

    cancelled = new_demo("review")
    command("run", task_id=cancelled)
    streaming(cancelled)
    command("run", task_id=regular, script="slow")
    require(command("status", task_id=regular)["state"] == "running", "Independent chat did not advance")
    command("cancel", task_id=cancelled)
    require(command("status", task_id=regular)["state"] == "running", "Cancellation affected independent chat")
    wait_until(lambda: command("status", task_id=regular)["state"] == "waiting", "independent scripted chat")
    require(not any(e["kind"] == "answered" for e in events(state, cancelled)), "Cancelled answer committed")
    report["checks"]["live_cancel_with_independent_scripted_chat"] = "pass"

    interrupted = new_demo("review")
    command("run", task_id=interrupted)
    streaming(interrupted)
    queued = command("demo_ask", task_id=interrupted, question_index=0)
    before = command("status", task_id=interrupted)
    core.process.kill()
    core.process.wait(timeout=5)
    core.stop()
    core.start()
    after = command("status", task_id=interrupted)
    require(after["state"] == "paused" and after["remaining_calls"] == before["remaining_calls"], "Recovery lost state/budget")
    require(command("queue_status", queue_id=queued["queue_id"])["queue"]["state"] == "interrupted", "Restart dispatched queued work")
    request = command("request_status", request_id=before["active_request_id"])["request"]
    require(request["status"] != "in_flight", "Old attempt remains active")
    cursor = after["history_cursor"]
    time.sleep(0.3)
    require(command("status", task_id=interrupted)["history_cursor"] == cursor, "Restart silently continued work")
    require(command("status", task_id=cancelled)["state"] == "cancelled", "Cancellation did not survive restart")
    require(command("status", task_id=storage)["state"] == "waiting", "Committed conversation lost on restart")
    command("inventory", refresh=True)
    resumed = accepted(command("resume", task_id=interrupted))
    require(resumed["id"] != request["id"], "Resume reused old attempt")
    require(command("status", task_id=interrupted)["remaining_calls"] == 10, "Resume did not retain original charge")
    report["checks"]["killed_core_recovery_and_explicit_live_resume"] = "pass"
    report["checks"]["provider_usable_after_cancel_and_restart"] = "pass"
    report["checks"]["event_cursor_reconstruction"] = "pass"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Ollama loopback /v1 endpoint")
    parser.add_argument("--model", required=True, help="Exact already-loaded model name")
    parser.add_argument("--confirm-idle", action="store_true", help="Confirm no other inference or benchmark is using this engine")
    parser.add_argument("--output", type=Path, required=True, help="New synthetic JSON evidence file; never overwrite")
    args = parser.parse_args()
    if not args.confirm_idle:
        parser.error("Check active inference first, then pass --confirm-idle")
    adapter = LocalProvider(args.endpoint)
    # Refuse an existing output before doing any inference.
    with args.output.open("x", encoding="utf-8") as output:
        report = {"started_at": datetime.now(timezone.utc).isoformat(), "os": platform.platform(),
                  "python": platform.python_version(), "endpoint": args.endpoint,
                  "checks": {}, "answers": [], "result": "fail",
                  "limits": {"containment": "unverified", "engine_compute_cancellation": "unverified",
                             "three_device_release": "unverified", "answer_quality": "requires human review"}}
        try:
            report["revision"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            paths = sorted((ROOT / "charis").glob("*.py")) + [Path(__file__).resolve()]
            report["source_sha256"] = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
            report["engine"] = engine_info(adapter, args.model)
            with tempfile.TemporaryDirectory(prefix="charis-live-", dir="/tmp") as directory:
                state = Path(directory)
                config = state / "providers.json"
                config.write_text(json.dumps({"endpoint": args.endpoint, "model": args.model}))
                config.chmod(0o600)
                with CoreProcess(state) as core:
                    exercise(state, core, args.model, report)
            require(engine_info(adapter, args.model)["digest"] == report["engine"]["digest"], "Model identity changed")
            report["result"] = "pass"
        except Exception as error:
            # Provider diagnostics and credentials are never copied to evidence.
            report["failure"] = {"type": type(error).__name__, "reason": str(error) if isinstance(error, RuntimeError) else "Validation could not complete"}
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            json.dump(report, output, ensure_ascii=True, indent=2)
            output.write("\n")
        print(json.dumps({"result": report["result"], "checks": report["checks"], "evidence": str(args.output)}))
        return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
