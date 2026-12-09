"""Exercise the standalone Windows agent against a disposable loopback Mesh."""
import argparse
import asyncio
from contextlib import AsyncExitStack
import json
import os
import runpy
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charis.certificates import initialize
from charis.errors import StoreError
from charis.keyvault import KeyVault
from charis.service import CoreService
from charis.store import Store
from charis import windows_contained as cpu
from charis.relay_files import directory, read_json, check
from tests.service_helpers import MemoryVault
from scripts.synthetic_disclosure import check_material

builder = runpy.run_path(str(ROOT / "scripts/build-relay.py"))


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


async def stop_server(server):
    if server.returncode is not None:
        return
    try:
        server.stdin.close()
        await asyncio.wait_for(server.wait(), 30)
    finally:
        if server.returncode is None:
            server.kill()
            await asyncio.wait_for(server.wait(), 5)


async def smoke(root, store, vault, args, *, canary=None):
    # Core runs in process with a disposable test vault. The zipapp uses
    # the current Windows account's Credential Manager in separate processes.
    state = root / "agent"
    agent = root / "charis-relay.pyz"
    shutil.copyfile(ROOT / "relay/dist/charis-relay.pyz", agent)
    command = [builder["interpreter"](), "-I", "-S", str(agent), "--state-dir", str(state)]

    async def run(*argv, data=b"", success=True):
        proc = await asyncio.create_subprocess_exec(*command, *argv, cwd=root,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(data), 35)
            require(proc.returncode == (0 if success else 1), f"{argv[0]} failed expectation")
            return json.loads(out) if out and success else None
        finally:
            if proc.returncode is None:
                proc.kill()
                await asyncio.wait_for(proc.communicate(), 5)

    service = CoreService(store, vault=vault)
    mesh = service.mesh
    def command_core(name, **kwargs):
        return service.dispatch(name, kwargs)

    async def until(probe, seconds=95):
        async with asyncio.timeout(seconds):
            while not (value := probe()):
                require(not service.failed, "Core failed")
                await asyncio.sleep(.05)
            return value

    async def stop_jobs():
        service.stopping = True
        jobs = list(service.jobs.values())
        for task, cancel in jobs:
            cancel.set()
            task.cancel()
        await asyncio.gather(*(task for task, _ in jobs), return_exceptions=True)

    async def disconnect():
        config = state / "relay.json"
        if config.exists():
            key = read_json(config)["key"]
            try:
                await run("disconnect")
            except (OSError, RuntimeError, TimeoutError, ValueError):
                # If the packaged cleanup could not run, still retire this test key.
                KeyVault().delete(key)
                raise
            require(not config.exists(), "Test pairing was not removed")

    async with AsyncExitStack() as cleanup:
        cleanup.enter_context(builder["verified_archive"](agent))
        cleanup.push_async_callback(disconnect)
        cleanup.push_async_callback(mesh.close)
        cleanup.push_async_callback(stop_jobs)
        await mesh.start("127.0.0.1", 0)
        invitation = mesh.invite()
        join = ["join", "--core", "127.0.0.1", "--label", "Windows smoke",
                "--endpoint", args.contained or f"http://127.0.0.1:{args.port}/v1", "--model", args.model]
        bad = dict(invitation, fingerprint="0" * 64)
        print("Expect one pairing rejection for a mismatched pin", flush=True)
        await run(*join, data=json.dumps(bad).encode(), success=False)
        require(not mesh.devices(), "Unpinned device registered")
        joined = await run(*join, data=json.dumps(invitation).encode())
        device = joined["device"]
        require(mesh.devices()[0]["state"] == "pending", "Unexpected approval")
        require((await run("status"))["device"] == device, "Status mismatch")
        mesh.approve(device, joined["fingerprint"])
        extra = (["--runtime", str(ROOT / "relay/dist/containment"), "--gguf", str(args.gguf.resolve())]
                 if args.contained else [])
        server = await asyncio.create_subprocess_exec(*command, "serve", "--stop-on-eof", *extra,
                                                      stdin=asyncio.subprocess.PIPE, cwd=root)
        cleanup.push_async_callback(stop_server, server)
        provider = "relay:" + device
        def inventory():
            require(server.returncode is None, "Packaged Relay exited")
            return next((e for e in command_core("inventory") if e["provider"] == provider
                         and e["reason"] in (None, "model_unavailable")), None)
        entry = await until(inventory, 90 if args.contained else 15)
        require(entry["model"] == args.model, "Inventory mismatch")
        require(entry["loaded"] == args.loaded, "Unexpected model load state")
        expected_roles = {"answer", "reviewer"} if args.contained else {"answer", "main", "reviewer"}
        require(set(entry["roles"]) == expected_roles and entry["synthetic_only"], "Wrong adapter roles or scope")
        placement = dict(provider=provider, model=args.model, device=device)
        def finished(task):
            status = command_core("status", task_id=task)
            require(status["state"] not in ("paused", "cancelled"), "Unexpected terminal state")
            return status["state"] == "waiting"

        async def approve(task, role):
            await until(lambda: mesh.disclosures.pending)
            rid, = mesh.disclosures.pending
            scope = command_core("disclosure", request_id=rid)
            require(scope["task_id"] == task and scope["role"] == role and scope["state"] == "pending"
                    and scope["host_decision"] == trust["host_decision"]
                    and scope["runtime"] == pin and scope["fingerprint"] == joined["fingerprint"]
                    and scope["request_id"] == rid and scope["model"] == args.model
                    and scope["device"] == device and scope["synthetic_only"] is True, "Incorrect disclosure scope")
            check_material(scope, role, rid)
            command_core("approve_disclosure", request_id=rid, scope=scope["scope"])
            try:
                command_core("approve_disclosure", request_id=rid, scope=scope["scope"])
            except StoreError:
                pass
            else:
                raise RuntimeError("Replayed disclosure accepted")
            return rid

        chunks = []
        if args.contained or args.loaded:
            task = command_core("new_demo", fixture_id="containment" if args.contained else "storage")
            command_core("configure", task_id=task, **placement)
            if args.contained:
                require(entry["ready"] and entry["context_tokens"] == 8192, "Cold start unavailable")
                pin = args.contained.removeprefix(cpu.PREFIX)
                trust = command_core("trust_host", device=device, fingerprint=joined["fingerprint"], runtime=pin)
                wrong = ("0" if pin[0] != "0" else "1") + pin[1:]
                command_core("pin_runtime", device=device, fingerprint=joined["fingerprint"],
                             runtime=wrong, role="answer")
                try:
                    command_core("run", task_id=task)
                except StoreError:
                    saved = command_core("show", task_id=task)
                    require(not saved["queue"] and not saved["requests"] and not saved["turns"],
                            "Mismatched runtime queued or charged work")
                else:
                    raise RuntimeError("Mismatched runtime admitted")
                for role in ("answer", "reviewer"):
                    command_core("pin_runtime", device=device, fingerprint=joined["fingerprint"],
                                 runtime=pin, role=role)
            command_core("run", task_id=task)
            if args.contained:
                rid = await approve(task, "answer")
            await until(lambda: finished(task))
            events = command_core("show", task_id=task)["events"]
            chunks = [json.loads(e["content"])["text"] for e in events if e["kind"] == "stream"]
            answers = [json.loads(e["content"])["text"] for e in events if e["kind"] == "answered"]
            require(chunks and answers == ["".join(chunks)], "Stream mismatch")
        if args.contained:
            require(answers[0].strip() == "42" and command_core("disclosure", request_id=rid)["state"]
                    == "consumed", "Wrong marker or missing grant consumption")
            print("Cold-start answer, stream and one-use grant verified", flush=True)
            command_core("demo_ask", task_id=task, question_index=0)
            rid = await approve(task, "answer")
            previous = mesh.peers[device]
            def streaming():
                row = command_core("request_status", request_id=rid)["request"]
                require(row["status"] == "in_flight" and rid in service.jobs, "Missed cancellation window")
                return row["stream_sequence"] > 0
            await until(streaming)
            command_core("cancel", task_id=task)
            row = command_core("request_status", request_id=rid)["request"]
            require(row["status"] == "invalidated" and row["outcome"] == "cancelled",
                    "Cancellation did not invalidate the active attempt")
            await until(lambda: (inventory() or {}).get("ready") and rid not in service.jobs
                        and device in mesh.peers and mesh.peers[device] is not previous, 25)
            require(command_core("status", task_id=task)["state"] == "cancelled", "Cancellation lost")
            print("In-flight cancellation and reconnect verified", flush=True)
            parent = command_core("new_demo", fixture_id="delegation")
            command_core("configure_reviewer", task_id=parent, **placement)
            command_core("run", task_id=parent)
            await until(lambda: mesh.disclosures.pending)
            child = command_core("review", task_id=parent)["child"]["id"]
            rid = await approve(child, "reviewer")
            await until(lambda: rid not in service.jobs)
            require(command_core("disclosure", request_id=rid)["state"] == "consumed"
                    and command_core("status", task_id=child)["state"] == "completed",
                    "Reviewer did not complete with a consumed grant")
            await until(lambda: finished(parent), 10)
            review = command_core("review", task_id=parent)
            require(review["delegation"]["state"] == "completed", "Review failed")
            require(not any(e["kind"] == "stream" for e in command_core("show", task_id=child)["events"]),
                    "Provisional reviewer JSON leaked")
            print("Reviewer scope and answer verified", flush=True)
            if canary:
                await canary(command_core, placement, joined["fingerprint"], pin, until)
        for path in state.iterdir():
            check(path)
        mesh.revoke(device)
        require(not mesh.devices()[0]["connected"], "Revoked device still connected")
    print(json.dumps(dict(loaded=entry["loaded"], roles=entry["roles"], chunks=len(chunks),
                          context_tokens=entry["context_tokens"], revoked=True)))


def main(*, canary=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--model", required=True)
    parser.add_argument("--contained", help="Pinned windows-contained endpoint from local validation")
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--loaded", action="store_true", help="Expect loaded and run storage fixture")
    options = parser.parse_args()
    if options.contained or options.gguf:
        if not options.contained or not options.gguf or options.loaded or options.model != cpu.MODEL:
            parser.error("Use --contained with --gguf, contained CPU model and no --loaded")
    if os.name != "nt" or not 1 <= options.port <= 65535:
        parser.error("Requires Windows and a valid loopback port")
    with tempfile.TemporaryDirectory() as temp:
        state = directory(Path(temp) / "peer")
        vault = MemoryVault()
        initialize(state, vault)
        with builder["verified_archive"](ROOT / "relay/dist/charis-relay.pyz"), Store(state) as store:
            asyncio.run(smoke(Path(temp), store, vault, options, canary=canary))


if __name__ == "__main__":
    main()
