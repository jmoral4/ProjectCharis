"""Opt-in disposable Windows loopback test. No user material or production record."""
import hashlib
import json
from pathlib import Path
import runpy
import time
from unittest.mock import Mock, patch

from charis import release
from charis.errors import StoreError
from charis.fixtures import SYNTHETIC_FIXTURES
from scripts.synthetic_disclosure import check_material, require

ROOT = Path(__file__).resolve().parents[1]
REPORT = "e63da74b28e8254efb3ac711a61dbf959347199193ee6fed6934b7b519ab8ddb"


async def canary(command, placement, fingerprint, pin, until):
    path = ROOT / "docs/evidence/2026-12-08-containment/windows-bound.json"
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == REPORT, "Unexpected qualification report")
    require(json.loads(raw)["binding"]["launch_sha256"] == pin, "Unexpected launch digest")
    host = dict(device=placement["device"], fingerprint=fingerprint, runtime=pin)
    decision = command("trust_host", **host)["host_decision"]
    args = dict(**host, host_decision=decision, report=REPORT)
    try:
        command("pin_private", **args)
    except StoreError:
        pass
    else:
        raise RuntimeError("Unreviewed build admitted")
    now = int(time.time())
    record = release.Release(pin, REPORT, now - 1, now + 300)
    # Only this in-process disposable Core sees a simulated Mac release.
    with patch.object(release, "sys", Mock(platform="darwin")), patch.object(release, "APPROVED", (record,)):
        command("pin_private", **args)
        task = command("new", objective=SYNTHETIC_FIXTURES["containment"]["objective"])
        command("configure", task_id=task, **placement)
        rid = command("run", task_id=task)["request_id"]
        def preview():
            try:
                return command("disclosure", request_id=rid)
            except StoreError:
                return None
        scope = await until(preview)
        require(scope["synthetic_only"] is False and scope["role"] == "answer"
                and scope["task_id"] == task and scope["request_id"] == rid
                and scope["model"] == placement["model"] and scope["release_expires"] == record.expires
                and all(scope[key] == value for key, value in args.items()), "Wrong canary scope")
        check_material(scope, "answer", rid)
        require(json.loads(scope["payload"])["input"] == "", "Expected first turn")
        command("approve_private", request_id=rid, scope=scope["scope"])
        await until(lambda: command("status", task_id=task)["state"] == "waiting")
        events = command("show", task_id=task)["events"]
        answers = [json.loads(e["content"])["text"].strip() for e in events if e["kind"] == "answered"]
        require(answers == ["42"] and preview()["state"] == "consumed", "Canary delivery failed")
        command("untrust_host", device=placement["device"])
    require(not release.APPROVED, "Test release escaped its scope")
    print("Regular-session synthetic answer and test-only release verified", flush=True)


if __name__ == "__main__":
    runpy.run_path(str(ROOT / "scripts/smoke-windows-relay.py"))["main"](canary=canary)
