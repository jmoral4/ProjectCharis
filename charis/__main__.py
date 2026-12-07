"""Offline CLI for creating and recovering durable assignments."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .store import MAX_OBJECTIVE_BYTES, Store, StoreError, validate_objective
from .core import Core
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
    commands.add_parser("new", help="read an objective from UTF-8 stdin; print its ID")
    show = commands.add_parser("show", help="print a saved assignment as JSON")
    show.add_argument("task_id", type=_task_id)
    status = commands.add_parser("status", help="summarize one assignment or all sessions")
    status.add_argument("task_id", type=_task_id, nargs="?")
    cancel = commands.add_parser("cancel", help="terminally cancel an assignment")
    cancel.add_argument("task_id", type=_task_id)
    for name, help_text in (("run", "run a ready assignment with the offline scripted provider"),
                            ("ask", "read a follow-up from UTF-8 stdin and start a new turn"),
                            ("resume", "explicitly retry a paused turn with a fresh request ID")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("task_id", type=_task_id)
        command.add_argument("--script", choices=SCRIPT_SCENARIOS, default="answer",
                             help="offline fixture (default: answer; no model is called)")
        if name == "resume":
            command.add_argument("--new-turn", action="store_true", help="renew an exhausted turn's budget")
    args = parser.parse_args(argv)
    try:
        if args.command in ("new", "ask"):
            raw = sys.stdin.buffer.read(MAX_OBJECTIVE_BYTES + 1)
            if len(raw) > MAX_OBJECTIVE_BYTES:
                raise StoreError("The objective exceeds the 64 KiB limit.")
            try:
                objective = raw.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                raise StoreError("The objective must be valid UTF-8.") from None
            validate_objective(objective)
        with Store(args.state_dir) as store:
            core = Core(store)
            if args.command == "new":
                result = core.new(objective)
            elif args.command == "ask":
                result = core.ask(args.task_id, objective, script=args.script)
            elif args.command == "run":
                result = core.run(args.task_id, script=args.script)
            elif args.command == "resume":
                result = core.resume(args.task_id, new_turn=args.new_turn, script=args.script)
            else:
                result = getattr(core, args.command)(args.task_id)
            # ASCII JSON escapes terminal controls and preserves exact input.
            print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except StoreError as error:
        print(f"charis: {error}", file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("charis: Cannot access private state; check ownership, permissions, disk space and database integrity.", file=sys.stderr)
    except KeyboardInterrupt:
        print("charis: Interrupted. Inspect status before explicitly retrying or resuming.", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
