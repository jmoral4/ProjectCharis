"""Durable Core storage. A single Core exclusively owns the private store.

No providers, configuration loading, or background work belong in this layer.
The owner account is trusted; other users must not be able to access the state.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

from . import posix_state
from .errors import CapacityExceeded, StoreError
from .relay_files import open_database, posix_directory_fd, state_path
from .schema import owner_id, migrate_to_v2, migrate_to_v3, migrate_to_v4, migrate_to_v5, migrate_to_v6, migrate_to_v7, validate_schema


SCHEMA_VERSION = 7
MAX_OBJECTIVE_BYTES = 64 * 1024
MAX_DATABASE_BYTES = 256 * 1024 * 1024
MAX_SNAPSHOT_ROWS = 2000
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_STEPS = 100_000
RECOVERY_RESERVE_BYTES = 1024 * 1024
DATABASE = "charis.sqlite3"
STATE_FILES = (DATABASE, "core.lock", DATABASE + "-journal", DATABASE + "-wal", DATABASE + "-shm")


def validate_objective(objective):
    if not isinstance(objective, str) or not objective.strip():
        raise StoreError("Provide a nonempty UTF-8 objective on stdin.")
    try:
        size = len(objective.encode("utf-8"))
    except UnicodeEncodeError:
        raise StoreError("The objective must be valid UTF-8.") from None
    if size > MAX_OBJECTIVE_BYTES:
        raise StoreError("The objective exceeds the 64 KiB limit.")


class Store:
    def __init__(self, state_dir):
        self.path = state_path(state_dir)
        self.connection = None
        self._lock_fd = None
        self._directory_fd = None
        self._old_umask = None

    def __enter__(self):
        try:
            checkout = Path(__file__).resolve().parents[1]
            if (checkout / ".git").exists():
                root = checkout.stat()
                # Identity, not spelling: Windows also exposes short and extended paths.
                for component in (*reversed(self.path.parents), self.path):
                    try:
                        info = component.lstat()
                    except FileNotFoundError:
                        break
                    if os.path.samestat(info, root):
                        raise StoreError("Keep private state outside the source checkout.")
            if os.name == "nt":
                from .windows_store import acquire
                self._lock_fd = acquire(self.path, STATE_FILES)
            else:
                self._lock_posix()
            database = self.path / DATABASE
            self.connection = open_database(database, self._directory_fd)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in range(SCHEMA_VERSION + 1):
                raise StoreError(f"Unsupported schema version {version}; this Charis supports version {SCHEMA_VERSION}.")
            page_size = self.connection.execute("PRAGMA page_size").fetchone()[0]
            pages = self.connection.execute("PRAGMA page_count").fetchone()[0]
            if pages * page_size > MAX_DATABASE_BYTES:
                raise StoreError("Database exceeds the 256 MiB limit; refusing to grow it.")
            self.connection.execute(f"PRAGMA max_page_count = {MAX_DATABASE_BYTES // page_size}")
            if version >= 3:
                validate_schema(self.connection, version)
            if version == 0:
                if self.connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                    raise StoreError("Unversioned nonempty database; refusing to change its schema.")
                self._initialize_schema()
            if version in (0, 1):
                with self._transaction():
                    migrate_to_v2(self.connection)
            for target, migrate in ((3, migrate_to_v3), (4, migrate_to_v4), (5, migrate_to_v5), (6, migrate_to_v6), (7, migrate_to_v7)):
                if version >= target:
                    continue
                self.connection.execute("PRAGMA foreign_keys = OFF")
                try:
                    with self._transaction():
                        migrate(self.connection)
                        if target == SCHEMA_VERSION:
                            validate_schema(self.connection, target)
                finally:
                    self.connection.execute("PRAGMA foreign_keys = ON")
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def _lock_posix(self):
        import fcntl
        self._old_umask = os.umask(0o077)
        self._directory_fd = posix_directory_fd(self.path, create=True)
        self._lock_fd = posix_state.open_private("core.lock", os.O_RDWR | os.O_CREAT, dir_fd=self._directory_fd)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StoreError("The state directory is in use by another Charis Core or command.") from None
        if sys.platform == "darwin":
            for name in ("providers.json", "mesh.json"):
                try:
                    posix_state.check_private(name, dir_fd=self._directory_fd)
                except FileNotFoundError:
                    pass

    def __exit__(self, exc_type, exc, traceback):
        try:
            if self.connection is not None:
                self.connection.close()
                self.connection = None
        finally:
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None
            if self._directory_fd is not None:
                os.close(self._directory_fd)
                self._directory_fd = None
            if self._old_umask is not None:
                os.umask(self._old_umask)
                self._old_umask = None

    @contextmanager
    def _transaction(self):
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.connection.execute("COMMIT")
        except BaseException:
            if self.connection.in_transaction:
                self.connection.execute("ROLLBACK")
            raise

    def _initialize_schema(self):
        # execute(), not executescript(): DDL and version advance share one commit.
        statements = (
            """CREATE TABLE tasks (
                id INTEGER PRIMARY KEY,
                objective TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state = 'ready'),
                revision INTEGER NOT NULL CHECK (revision = 1)
            ) STRICT""",
            """CREATE TABLE events (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL REFERENCES tasks(id),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                origin TEXT NOT NULL CHECK (origin = 'owner'),
                kind TEXT NOT NULL CHECK (kind = 'created'),
                content TEXT NOT NULL,
                time TEXT NOT NULL,
                UNIQUE (task_id, sequence),
                UNIQUE (task_id, id)
            ) STRICT""",
            """CREATE TABLE audit (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL REFERENCES tasks(id),
                event_id INTEGER NOT NULL UNIQUE,
                operation TEXT NOT NULL CHECK (operation = 'new'),
                outcome TEXT NOT NULL CHECK (outcome = 'accepted'),
                reason_code TEXT NOT NULL CHECK (reason_code = 'owner_command'),
                time TEXT NOT NULL,
                FOREIGN KEY (task_id, event_id) REFERENCES events(task_id, id)
            ) STRICT""",
            "PRAGMA user_version = 1",
        )
        with self._transaction():
            for statement in statements:
                self.connection.execute(statement)

    def new(self, objective, *, _before_commit=None, mode="regular", fixture_id=None, placement=None):
        """Atomically create a task, event and audit entry; return the host-assigned ID.

        _before_commit is an internal test seam, never a CLI/configuration option.
        """
        validate_objective(objective)
        with self._transaction():
            self.check_capacity()
            session_id = self.connection.execute(
                "INSERT INTO sessions (owner, history_cursor, title, mode, fixture_id) VALUES (?, 0, ?, ?, ?)",
                (owner_id(), objective.strip().splitlines()[0][:80], mode, fixture_id),
            ).lastrowid
            if placement is not None:
                self.connection.execute("UPDATE sessions SET provider=?,model=?,device=? WHERE id=?",
                                        (*placement, session_id))
            task_id = self.connection.execute(
                "INSERT INTO tasks (session_id, objective, state, revision) VALUES (?, ?, 'ready', 1)",
                (session_id, objective),
            ).lastrowid
            self.event(task_id, "created", {"state": "ready", "revision": 1},
                       origin="owner", operation="new")
            if _before_commit is not None:
                _before_commit()
        return task_id

    def check_capacity(self):
        page_size = self.connection.execute("PRAGMA page_size").fetchone()[0]
        pages = self.connection.execute("PRAGMA page_count").fetchone()[0]
        free = self.connection.execute("PRAGMA freelist_count").fetchone()[0]
        # Leave room for recovery and bounded result commits. SQLite also enforces
        # a hard main-database cap; filesystem/journal disk failures roll back.
        if (pages - free) * page_size + 4 * MAX_OBJECTIVE_BYTES > MAX_DATABASE_BYTES - RECOVERY_RESERVE_BYTES:
            raise CapacityExceeded("Store capacity exhausted; no new work was dispatched.")

    def task(self, task_id):
        row = self.connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise StoreError("Assignment not found.")
        return dict(row)

    def event(self, task_id, kind, content, *, origin="core", turn_id=None,
              request_id=None, operation=None, outcome="accepted", reason="owner_command"):
        """Append ordered history and its metadata-only audit inside a transaction."""
        if not self.connection.in_transaction:
            raise RuntimeError("Events require a transaction.")
        task = self.task(task_id)
        sequence = self.connection.execute(
            "UPDATE sessions SET history_cursor = history_cursor + 1 WHERE id = ? RETURNING history_cursor",
            (task["session_id"],),
        ).fetchone()[0]
        event_id = self.connection.execute(
            """INSERT INTO events (session_id, task_id, sequence, turn_id, request_id, origin, kind, content, time)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (task["session_id"], task_id, sequence, turn_id, request_id, origin, kind,
             json.dumps(content, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
        ).lastrowid
        self.audit(task_id, operation or kind, outcome, reason, event_id=event_id, request_id=request_id)
        return event_id

    def audit(self, task_id, operation, outcome, reason, *, event_id=None, request_id=None):
        if not self.connection.in_transaction:
            raise RuntimeError("Audit entries require a transaction.")
        self.connection.execute(
            """INSERT INTO audit (task_id, event_id, request_id, operation, outcome, reason_code, time)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (task_id, event_id, request_id, operation, outcome, reason, datetime.now(timezone.utc).isoformat()),
        )

    def show(self, task_id):
        task = self.task(task_id)
        task["session"] = dict(self.connection.execute(
            "SELECT * FROM sessions WHERE id = ?", (task["session_id"],),
        ).fetchone())
        # Bound both materialization and SQLite work (including scans/sorts).
        # Leave ample headroom for the IPC envelope and collection punctuation.
        size = len(json.dumps(task, ensure_ascii=True).encode("utf-8"))
        count = 0
        steps = 0
        message = "Snapshot exceeds its read budget; use paginated events for large histories."

        def progress():
            nonlocal steps
            steps += 1000
            return steps >= MAX_SNAPSHOT_STEPS

        self.connection.set_progress_handler(progress, 1000)
        try:
            for table, order in (("events", "sequence"), ("audit", "id"),
                                 ("turns", "number"), ("requests", "rowid"), ("queue_items", "id")):
                key = "queue" if table == "queue_items" else table
                task[key] = []
                cursor = self.connection.execute(
                    f"SELECT * FROM {table} WHERE task_id = ? ORDER BY {order} LIMIT ?",
                    (task_id, MAX_SNAPSHOT_ROWS - count + 1),
                )
                try:
                    for row in cursor:
                        count += 1
                        if count > MAX_SNAPSHOT_ROWS:
                            raise StoreError(message)
                        item = dict(row)
                        size += len(json.dumps(item, ensure_ascii=True).encode("utf-8")) + 2
                        if size > MAX_SNAPSHOT_BYTES:
                            raise StoreError(message)
                        task[key].append(item)
                finally:
                    cursor.close()
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                raise StoreError(message) from None
            raise
        finally:
            self.connection.set_progress_handler(None, 0)
        return task
