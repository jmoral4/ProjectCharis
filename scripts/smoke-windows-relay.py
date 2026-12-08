"""Exercise the standalone Windows agent against a disposable loopback Mesh."""
import argparse
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from charis.certificates import initialize
from charis.errors import StoreError
from charis.fixtures import SYNTHETIC_FIXTURES
from charis.keyvault import KeyVault
from charis.mesh import Mesh
from charis.provider import ProviderError, validate_answer
from charis import windows_contained as cpu
from charis.relay_files import directory, read_json, check
from charis.schema import create_mesh_tables


class EphemeralVault(dict):
    put = dict.__setitem__
    delete = dict.__delitem__


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


async def smoke(root, db, args):
    # Only the peer's scheduler, store and vault are simulated. The zipapp uses
    # the current Windows account's Credential Manager in separate processes.
    state = root / "agent"
    agent = root / "charis-relay.pyz"
    shutil.copyfile(ROOT / "relay/dist/charis-relay.pyz", agent)
    command = [sys.executable, "-I", str(agent), "--state-dir", str(state)]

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
                await proc.wait()

    db.row_factory = sqlite3.Row
    create_mesh_tables(db)
    db.execute("CREATE TABLE requests(device, status)")
    db.execute("CREATE TABLE queue_items(device, state)")
    ready = asyncio.Event()
    chunks = []
    def stream(request, sequence, text):
        if sequence != len(chunks) + 1:
            return False
        chunks.append(text)
        return True

    store = SimpleNamespace(path=directory(root / "peer"), _transaction=lambda: db,
                            check_capacity=lambda: None)
    core = SimpleNamespace(db=db, store=store, stream=stream, fail_request=lambda *_: None)
    registry = SimpleNamespace(entries={}, relay_seen={})
    service = SimpleNamespace(core=core, registry=registry, pump=ready.set, stop=asyncio.Event())
    vault = EphemeralVault()
    initialize(store.path, vault)
    mesh = Mesh(service, vault)
    await mesh.start("127.0.0.1", 0)
    server = None
    try:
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
        extra = (["--runtime", str(ROOT / "relay/dist/containment"), "--gguf", str(args.gguf.resolve()),
                  "--report", str(args.report.resolve())]
                 if args.contained else [])
        if args.contained:
            changed = root / "changed-report.json"
            changed.write_bytes(args.report.read_bytes() + b" ")
            await run("serve", "--stop-on-eof", *extra[:-2], success=False)
            await run("serve", "--stop-on-eof", *extra[:-1], str(changed), success=False)
            require(not mesh.devices()[0]["connected"], "Invalid evidence reached Mesh")
            print("Missing and altered reports rejected before connection", flush=True)
        server = await asyncio.create_subprocess_exec(*command, "serve", "--stop-on-eof", *extra,
                                                      stdin=asyncio.subprocess.PIPE, cwd=root)
        await asyncio.wait_for(ready.wait(), 90 if args.contained else 15)
        entry = registry.entries["relay:" + device].copy()
        require(entry["model"] == args.model, "Inventory mismatch")
        require(entry["loaded"] == args.loaded, "Unexpected model load state")
        if args.contained:
            require(entry["ready"] and entry["context_tokens"] == 8192, "Cold start unavailable")
            def dispatch(objective, work=None):
                chunks.clear()
                rid = uuid.uuid4().hex
                payload = dict(v=1, request_id=rid, objective=objective, input="", checkpoint=None)
                if work:
                    payload["work"] = work
                request = dict(device=device, model=args.model, id=rid, deadline=time.time() + 90)
                return rid, asyncio.create_task(mesh.complete(request, json.dumps(payload).encode()))

            rid, task = dispatch("Synthetic exercise. Answer only with the number 42.")
            answer = validate_answer(await asyncio.wait_for(task, 95), rid, set())
            require(answer["text"] == "".join(chunks) and answer["text"].strip() == "42", "Wrong answer")
            print("Cold-start answer and stream verified", flush=True)
            rid, task = dispatch("Count from 1 through 300, writing each number in order.")
            async with asyncio.timeout(90):
                while not chunks and not task.done():
                    await asyncio.sleep(.02)
            require(chunks and not task.done(), "Missed cancellation window")
            ready.clear()
            mesh.cancel(device, rid)
            try:
                await asyncio.wait_for(task, 5)
            except ProviderError:
                pass
            else:
                raise RuntimeError("Cancelled request produced a result")
            async with asyncio.timeout(20):
                while not registry.entries["relay:" + device]["ready"]:
                    await ready.wait()
                    ready.clear()
            print("In-flight cancellation and reconnect verified", flush=True)
            work = {"role": "reviewer", "excerpt": {"ref": "cache:1",
                    "text": "A cache entry has expires_at and value. The code always returns value."}}
            rid, task = dispatch("Review this synthetic cache bug and suggest a test.", work)
            review = validate_answer(await asyncio.wait_for(task, 95), rid, {"cache:1"})
            require(review["refs"] == ["cache:1"] and not chunks, "Invalid review or leaked JSON")
            print("Reviewer answer and reference verified", flush=True)
        if args.loaded:
            fixture = SYNTHETIC_FIXTURES["storage"]
            rid = uuid.uuid4().hex
            payload = json.dumps(dict(v=1, request_id=rid, objective=fixture["objective"],
                                      input=fixture["questions"][0], checkpoint=None)).encode()
            request = dict(device=device, model=args.model, id=rid, deadline=time.time() + 90)
            raw = await asyncio.wait_for(mesh.complete(request, payload), 95)
            result = validate_answer(raw, rid, set())
            require(result["op"] == "answer" and
                    chunks and "".join(chunks) == result["text"], "Stream mismatch")
        for path in state.iterdir():
            check(path)
        mesh.revoke(device)
        require(not mesh.devices()[0]["connected"], "Revoked device still connected")
        print(json.dumps(dict(loaded=entry["loaded"], chunks=len(chunks),
                              context_tokens=entry["context_tokens"], revoked=True)))
    finally:
        if server and server.returncode is None:
            server.stdin.close()
            await asyncio.wait_for(server.wait(), 30)
        await mesh.close()
        if (state / "relay.json").exists():
            key = read_json(state / "relay.json")["key"]
            await run("disconnect")
            try:
                KeyVault().get(key)
            except StoreError:
                pass
            else:
                raise RuntimeError("Test credential still present")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--model", required=True)
    parser.add_argument("--contained", help="Pinned windows-contained endpoint from local validation")
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--loaded", action="store_true", help="Expect loaded and run storage fixture")
    options = parser.parse_args()
    if options.contained or options.gguf or options.report:
        if not all((options.contained, options.gguf, options.report)) or options.loaded or options.model != cpu.MODEL:
            parser.error("Use --contained with --gguf, --report, contained CPU model and no --loaded")
    if os.name != "nt" or not 1 <= options.port <= 65535:
        parser.error("Requires Windows and a valid loopback port")
    with tempfile.TemporaryDirectory() as temp, closing(sqlite3.connect(":memory:")) as conn:
        asyncio.run(smoke(Path(temp), conn, options))
