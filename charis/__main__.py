"""Offline CLI for creating and recovering durable assignments."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .store import MAX_OBJECTIVE_BYTES, Store, StoreError, validate_objective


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
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            raw = sys.stdin.buffer.read(MAX_OBJECTIVE_BYTES + 1)
            if len(raw) > MAX_OBJECTIVE_BYTES:
                raise StoreError("The objective exceeds the 64 KiB limit.")
            try:
                objective = raw.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                raise StoreError("The objective must be valid UTF-8.") from None
            validate_objective(objective)
        with Store(args.state_dir) as store:
            if args.command == "new":
                print(store.new(objective))
            else:
                # ASCII JSON escapes terminal controls, including embedded ANSI,
                # while preserving the exact UTF-8 objective when decoded.
                print(json.dumps(store.show(args.task_id), ensure_ascii=True, indent=2))
        return 0
    except StoreError as error:
        print(f"charis: {error}", file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("charis: Cannot access private state; check ownership, permissions, disk space and database integrity.", file=sys.stderr)
    except KeyboardInterrupt:
        print("charis: Interrupted. Use show to check whether creation committed before retrying.", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
