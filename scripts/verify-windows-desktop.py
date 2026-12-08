"""Exercise Desktop's real Windows Core child with local and TLS Relay inference.

Requires an idle, already loaded Ollama model. Sends only bundled examples.
Never starts an engine, opens existing Charis state, or binds beyond loopback.
"""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charis.ipc import MAX_RESPONSE_BYTES
from charis.keyvault import KeyVault
from charis.local_provider import LocalProvider
from charis.errors import StoreError
from charis.openssl_tool import openssl_executable
from charis.relay_files import directory, read_json

HOST = "127.0.0.1"
CORE_BOOTSTRAP = ROOT / "desktop/windows/bin/Debug/net10.0-windows/core_bootstrap.py"
engine_info = runpy.run_path(str(ROOT / "scripts/validate-local-model.py"))["engine_info"]


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


@asynccontextmanager
async def child(module, *args):
    if module == "windows_desktop":
        command = ["-I", "-S", "-B", CORE_BOOTSTRAP]
        cwd = Path(sys.executable).parent
    else:
        command = ["-E", "-s", "-B", "-m", "charis." + module]
        cwd = ROOT
    process = await asyncio.create_subprocess_exec(
        sys.executable, *command, *map(str, args),
        cwd=cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=MAX_RESPONSE_BYTES + 1)
    try:
        yield process
    finally:
        if process.returncode is None:
            process.stdin.close()
            if module == "relay" and args[-1] == "serve":
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 12)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise RuntimeError("Test process failed to exit cleanly") from None


async def wait(probe, description, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := await probe():
            return result
        await asyncio.sleep(0.25)
    raise RuntimeError("Timed out waiting for " + description)


async def infer(call, provider, device, model):
    async def ready():
        return any(row["provider"] == provider and row["device"] == device
                   and row["model"] == model and row["ready"] and "answer" in row["roles"]
                   and row["synthetic_only"] for row in await call("inventory"))

    await wait(ready, "provider readiness")
    task = await call("new_demo", fixture_id="storage")
    placement = {"provider": provider, "device": device, "model": model}
    await call("configure", task_id=task, **placement)
    request = (await call("run", task_id=task))["request_id"]
    require(request, "Core did not dispatch the bundled example")

    async def finished():
        state = (await call("status", task_id=task))["state"]
        if state not in ("running", "waiting"):
            outcome = (await call("request_status", request_id=request))["request"]["outcome"]
            raise RuntimeError(f"{provider.split(':')[0]} turn ended with {outcome}")
        return state == "waiting"

    await wait(finished, "an accepted model answer", 100)
    chunks, answers, dispatches = [], [], []
    cursor = 0
    while True:
        page = await call("events", task_id=task, after=cursor, limit=20)
        for event in page["events"]:
            require(event["task_id"] == task and event["sequence"] == cursor + 1, "History gap")
            cursor += 1
            if event["request_id"] != request:
                continue
            body = json.loads(event["content"])
            if event["kind"] == "stream":
                chunks.append(body["text"])
            elif event["kind"] == "answered":
                answers.append(body["text"])
            elif event["kind"] == "dispatched":
                dispatches.append({key: body[key] for key in placement})
        require(cursor == page["cursor"], "Invalid history cursor")
        if not page["has_more"]:
            break
        require(page["events"], "Empty intermediate event page")
    require(dispatches == [placement], "Incorrect actual model or device")
    require(chunks and answers == ["".join(chunks)] and answers[0].strip(), "Stream/final mismatch")
    return {"chunks": len(chunks), "answer_chars": len(answers[0])}


async def exercise(root, args, report):
    state = directory(root / "core")
    relay = ("--state-dir", root / "relay")
    async with child("windows_desktop", state) as core:
        async def call(command, **fields):
            core.stdin.write(json.dumps({"command": command, "args": fields}).encode() + b"\n")
            await core.stdin.drain()
            line = await asyncio.wait_for(core.stdout.readline(), 30)
            require(line, "Core exited during " + command)
            reply = json.loads(line)
            require("result" in reply, "Core rejected " + command)
            return reply["result"]

        await call("local_setup", endpoint=args.endpoint, model=args.model)
        report["local"] = await infer(call, "local-openai", "local", args.model)
        listener = await call("mesh_start", host=HOST, port=0)
        require(listener["active"] and listener["host"] == HOST, "Unexpected listener binding")
        exported = await call("export_invite", path=str(root / "invite.json"))
        invitation = read_json(root / "invite.json")
        require(set(exported) == {"expires_at"} and exported["expires_at"] == invitation["expires_at"],
                "Unexpected invitation export metadata")
        require(invitation["port"] == listener["port"], "Invitation port mismatch")
        async with child("relay", *relay, "join", "--core", HOST, "--label", "Windows Desktop test",
                         "--endpoint", args.endpoint, "--model", args.model) as joining:
            output, _ = await asyncio.wait_for(joining.communicate(json.dumps(invitation).encode()), 45)
            require(joining.returncode == 0, "TLS pairing failed")
            paired = json.loads(output)
        device = paired["device"]
        pending, = await call("devices")
        require(pending["state"] == "pending" and pending["id"] == device
                and pending["fingerprint"] == paired["fingerprint"], "Pending device identity mismatch")
        await call("approve_device", device=device, fingerprint=paired["fingerprint"])
        async with child("relay", *relay, "serve"):
            report["relay"] = await infer(call, "relay:" + device, device, args.model)
            await call("revoke_device", device=device)
            revoked, = await call("devices")
            require(revoked["state"] == "revoked" and not revoked["connected"], "Revocation failed")
            require(not any(row["device"] == device and row["ready"] for row in await call("inventory")),
                    "Revoked device remains available")
            report["revoked"] = True
        await call("mesh_stop")
        require(not (await call("mesh_status"))["active"], "Listener remained active")


def cleanup_keys(root):
    # Both pairing and Mesh setup persist new key IDs in these disposable files.
    vault = KeyVault()
    failures = []
    for config, fields in (("relay/relay.json", ("key",)), ("core/mesh.json", ("key", "ca_key"))):
        path = root / config
        if not path.exists():
            continue
        try:
            identity = read_json(path)
        except Exception as error:
            failures.append(error)
            continue
        for field in fields:
            try:
                vault.delete(identity[field])
            except Exception as error:
                failures.append(error)
    if failures:
        raise RuntimeError("Test credential cleanup failed") from failures[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--model", required=True)
    parser.add_argument("--confirm-idle", action="store_true")
    args = parser.parse_args()
    if os.name != "nt" or not args.confirm_idle:
        parser.error("Run on Windows after checking inference is idle and pass --confirm-idle")
    if not CORE_BOOTSTRAP.is_file():
        parser.error("Build Windows Desktop in Debug configuration before running the check")
    try:
        openssl_executable()
    except StoreError as error:
        parser.error(str(error))
    report = {"result": "fail", "transport": "Desktop child and loopback TLS"}
    try:
        adapter = LocalProvider(args.endpoint)
        before = engine_info(adapter, args.model)
        report["model"] = before["model"]
        report["engine_version"] = before["version"]
        with tempfile.TemporaryDirectory(prefix="charis-desktop-live-") as temporary:
            root = Path(temporary)
            try:
                asyncio.run(exercise(root, args, report))
            finally:
                cleanup_keys(root)
                report["credential_cleanup"] = True
        require(engine_info(adapter, args.model)["digest"] == before["digest"], "Model digest changed")
        report["result"] = "pass"
    except Exception as error:
        # Do not echo invitation data, credentials, raw model responses or subprocess output.
        report["failure"] = str(error) if type(error) is RuntimeError else type(error).__name__
    print(json.dumps(report))
    return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
