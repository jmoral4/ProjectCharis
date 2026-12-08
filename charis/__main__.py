"""Owner CLI for the persistent local Core."""

import argparse
import json
import ipaddress
from pathlib import Path
import sqlite3
import sys

from .store import MAX_OBJECTIVE_BYTES, StoreError, validate_objective
from .client import call, wait_for_queue
from .provider import SCRIPT_SCENARIOS


def _task_id(value):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use a positive assignment ID.") from None
    if not 0 < number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("Use a positive 64-bit assignment ID.")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description="Charis durable local assignments")
    parser.add_argument("--state-dir", type=Path,
                        default=Path.home() / "Library" / "Application Support" / "Charis",
                        help="private state directory outside the checkout")
    commands = parser.add_subparsers(dest="command", required=True)
    serving = commands.add_parser("serve", help="run the persistent Core in the foreground")
    serving.add_argument("--relay-bind", type=ipaddress.ip_address, help="Explicit IP on which to enable Relay TLS")
    serving.add_argument("--relay-port", type=int, default=7443)
    commands.add_parser("mesh-init", help="create Mesh identity in the OS credential store; Core must be stopped")
    commands.add_parser("invite", help="print a five-minute single-use invitation; transfer privately")
    commands.add_parser("devices", help="list pending, approved and revoked devices")
    approve = commands.add_parser("approve-device", help="approve the fingerprint shown on the Relay machine")
    approve.add_argument("device")
    approve.add_argument("fingerprint")
    revoke = commands.add_parser("revoke-device", help="revoke device and invalidate its outstanding work")
    revoke.add_argument("device")
    trust = commands.add_parser("trust-host", help="trust this Relay operator and host for synthetic work for 15 minutes")
    for key in ("device", "fingerprint", "runtime"):
        trust.add_argument(key)
    commands.add_parser("host-status", help="inspect the current owner trust decision").add_argument("device")
    commands.add_parser("untrust-host", help="remove host trust and interrupt managed work").add_argument("device")
    private = commands.add_parser("pin-private", help="authorize a reviewed answer runtime on this connection")
    for key in ("device", "fingerprint", "runtime", "host_decision", "report"):
        private.add_argument(key)
    approve_private = commands.add_parser("approve-private", help="disclose one exact private answer request")
    approve_private.add_argument("request_id")
    approve_private.add_argument("scope")
    pin = commands.add_parser("pin-runtime", help="pin an independently checked synthetic runtime for 15 minutes")
    for key in ("device", "fingerprint", "runtime"):
        pin.add_argument(key)
    pin.add_argument("role", choices=("answer", "reviewer"))
    commands.add_parser("disclosure", help="inspect exact pending material or a prior decision").add_argument("request_id")
    grant = commands.add_parser("approve-disclosure", help="approve one displayed synthetic attempt")
    grant.add_argument("request_id")
    grant.add_argument("scope")
    commands.add_parser("ping", help="check the running Core")
    commands.add_parser("shutdown", help="stop Core, pausing unfinished work")
    inventory = commands.add_parser("inventory", help="list approved models and current capabilities")
    inventory.add_argument("--refresh", action="store_true")
    commands.add_parser("fixtures", help="list bundled synthetic demo conversations")
    demo = commands.add_parser("new-demo", help="create a bundled demo chat for local inference")
    from .fixtures import SYNTHETIC_FIXTURES
    demo.add_argument("fixture_id", choices=tuple(SYNTHETIC_FIXTURES))
    reviewer = commands.add_parser("configure-reviewer", help="pin reviewer and grant selected review material")
    reviewer.add_argument("task_id", type=_task_id)
    reviewer.add_argument("--provider", required=True)
    reviewer.add_argument("--model", required=True)
    reviewer.add_argument("--device", default="local")
    reviewer.add_argument("--material-stdin", action="store_true", help="read JSON excerpt, criteria, main_instructions, reviewer_instructions for a regular scripted chat")
    review = commands.add_parser("review", help="inspect reviewer, exact outgoing material and child progress/result")
    review.add_argument("task_id", type=_task_id)
    clear_reviewer = commands.add_parser("clear-reviewer", help="disable reviewer for future turns on an idle parent")
    clear_reviewer.add_argument("task_id", type=_task_id)
    decision = commands.add_parser("review-decision", help="approve, retry, reassign or skip the displayed review")
    decision.add_argument("task_id", type=_task_id)
    decision.add_argument("delegation_id")
    decision.add_argument("decision", choices=("approve", "retry", "reassign", "skip"))
    decision.add_argument("--revision", required=True, type=_task_id)
    decision.add_argument("--provider")
    decision.add_argument("--model")
    decision.add_argument("--device")
    configure = commands.add_parser("configure", help="pin this chat to an approved model on this Mac")
    configure.add_argument("task_id", type=_task_id)
    configure.add_argument("--provider", required=True)
    configure.add_argument("--model", required=True)
    configure.add_argument("--device", default="local")
    demo_ask = commands.add_parser("demo-ask", help="queue a bundled demo follow-up")
    demo_ask.add_argument("task_id", type=_task_id)
    demo_ask.add_argument("question_index", type=int, choices=(0, 1))
    demo_ask.add_argument("--detach", action="store_true")
    retry = commands.add_parser("retry-queue", help="explicitly retry interrupted queued work")
    retry.add_argument("queue_id", type=_task_id)
    retry.add_argument("--detach", action="store_true")
    withdraw = commands.add_parser("withdraw-queue", help="withdraw one undispatched follow-up without cancelling the chat")
    withdraw.add_argument("queue_id", type=_task_id)
    commands.add_parser("new", help="read an objective from UTF-8 stdin; print its ID")
    show = commands.add_parser("show", help="print a saved assignment as JSON")
    show.add_argument("task_id", type=_task_id)
    status = commands.add_parser("status", help="summarize one assignment or all sessions")
    status.add_argument("task_id", type=_task_id, nargs="?")
    cancel = commands.add_parser("cancel", help="terminally cancel an assignment")
    cancel.add_argument("task_id", type=_task_id)
    events = commands.add_parser("events", help="read a page of committed events after a cursor")
    events.add_argument("task_id", type=_task_id)
    events.add_argument("--after", type=int, default=0)
    events.add_argument("--limit", type=int, default=20)
    for name, help_text in (("run", "run a ready assignment on its configured provider"),
                            ("ask", "read a follow-up from UTF-8 stdin and start a new turn"),
                            ("resume", "explicitly retry a paused turn with a fresh request ID")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("task_id", type=_task_id)
        command.add_argument("--detach", action="store_true", help="return after queue admission; report immediate failure")
        command.add_argument("--script", choices=SCRIPT_SCENARIOS, default=None,
                             help="offline fixture for scripted providers only; otherwise use the configured provider")
        if name == "resume":
            command.add_argument("--new-turn", action="store_true", help="renew an exhausted turn's budget")
    args = parser.parse_args(argv)
    try:
        if args.command == "mesh-init":
            from .certificates import initialize
            from .store import Store
            with Store(args.state_dir) as store:
                identity = initialize(store.path)
            print(json.dumps({"fingerprint": identity["fingerprint"]}))
            return 0
        if args.command == "serve":
            from .service import serve
            from .relay_protocol import bind_address
            if not 0 <= args.relay_port <= 65535:
                raise StoreError("Relay port must be between 0 (automatic) and 65535")
            serve(args.state_dir, relay_bind=(bind_address(args.relay_bind), args.relay_port) if args.relay_bind else None)
            return 0
        if args.command in ("new", "ask"):
            raw = sys.stdin.buffer.read(MAX_OBJECTIVE_BYTES + 1)
            if len(raw) > MAX_OBJECTIVE_BYTES:
                raise StoreError("The objective exceeds the 64 KiB limit.")
            try:
                objective = raw.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                raise StoreError("The objective must be valid UTF-8.") from None
            validate_objective(objective)
        command_args = {}
        if args.command == "trust-host":
            command_args.update(device=args.device, fingerprint=args.fingerprint, runtime=args.runtime)
        if args.command in ("untrust-host", "host-status"):
            command_args["device"] = args.device
        if args.command == "pin-private":
            command_args.update(device=args.device, fingerprint=args.fingerprint, runtime=args.runtime,
                                host_decision=args.host_decision, report=args.report)
        if args.command == "pin-runtime":
            command_args.update(device=args.device, fingerprint=args.fingerprint, runtime=args.runtime, role=args.role)
        if args.command in ("disclosure", "approve-disclosure", "approve-private"):
            command_args["request_id"] = args.request_id
        if args.command in ("approve-disclosure", "approve-private"):
            command_args["scope"] = args.scope
        if getattr(args, "task_id", None) is not None:
            command_args["task_id"] = args.task_id
        if args.command == "new":
            command_args["objective"] = objective
        if args.command == "ask":
            command_args["question"] = objective
        if args.command in ("run", "ask", "resume") and args.script is not None:
            command_args["script"] = args.script
        if args.command == "resume":
            command_args["new_turn"] = args.new_turn
        if args.command == "events":
            command_args.update(after=args.after, limit=args.limit)
        if args.command == "inventory":
            command_args["refresh"] = args.refresh
        if args.command == "new-demo":
            command_args["fixture_id"] = args.fixture_id
        if args.command in ("configure", "configure-reviewer"):
            command_args.update(provider=args.provider, model=args.model, device=args.device)
        if args.command == "configure-reviewer" and args.material_stdin:
            from .wire import decode
            raw = sys.stdin.buffer.read(65537)
            if len(raw) > 65536: raise StoreError("Review material exceeds input limit")
            command_args["material"] = decode(raw)
        if args.command == "review-decision":
            command_args.update(delegation_id=args.delegation_id, revision=args.revision, decision=args.decision)
            for key in ("provider", "model", "device"):
                if getattr(args, key) is not None: command_args[key] = getattr(args, key)
        if args.command == "demo-ask":
            command_args["question_index"] = args.question_index
        if args.command in ("retry-queue", "withdraw-queue"):
            command_args["queue_id"] = args.queue_id
        if args.command in ("approve-device", "revoke-device"):
            command_args["device"] = args.device
        if args.command == "approve-device":
            command_args["fingerprint"] = args.fingerprint
        result = call(args.state_dir, args.command.replace("-", "_"), command_args)
        if isinstance(result, dict) and result.get("admission") == "failed":
            print(json.dumps(result, ensure_ascii=True, indent=2))
            raise StoreError(f"Queue {result['queue_id']} failed: {result['reason']}; no request was dispatched.")
        if args.command in ("run", "ask", "resume", "demo-ask", "retry-queue") and not args.detach:
            result = wait_for_queue(args.state_dir, result["queue_id"])
        # ASCII JSON escapes terminal controls and preserves exact input.
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except StoreError as error:
        print(f"charis: {error}", file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("charis: Cannot access private state; check ownership, permissions, disk space and database integrity.", file=sys.stderr)
    except KeyboardInterrupt:
        print("charis: Viewer detached; Core work continues. Inspect status before retrying.", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
