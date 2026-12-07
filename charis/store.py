"""Schema 1 embedded Core. Each command exclusively owns the private store.

No providers, configuration loading, or background work belong in this layer.
The owner account is trusted; other users must not be able to access the state.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import sqlite3
import stat


SCHEMA_VERSION = 1
MAX_OBJECTIVE_BYTES = 64 * 1024
DATABASE = "charis.sqlite3"
STATE_FILES = (DATABASE, "core.lock", DATABASE + "-journal", DATABASE + "-wal", DATABASE + "-shm")


class StoreError(Exception):
    """An actionable error safe to display without private input or diagnostics."""


def validate_objective(objective):
    if not isinstance(objective, str) or not objective.strip():
        raise StoreError("Provide a nonempty UTF-8 objective on stdin.")
    try:
        size = len(objective.encode("utf-8"))
    except UnicodeEncodeError:
        raise StoreError("The objective must be valid UTF-8.") from None
    if size > MAX_OBJECTIVE_BYTES:
        raise StoreError("The objective exceeds the 64 KiB limit.")


def _check_private(info, *, directory=False):
    expected = 0o700 if directory else 0o600
    correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if (not correct_type or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != expected
            or (not directory and info.st_nlink != 1)):
        raise StoreError("State must be owner-owned, with mode 0700 directories and 0600 regular files; links are forbidden.")


def _make_parents(path):
    """Create any missing parent directories privately, without chmod of existing paths."""
    if not path.exists():
        _make_parents(path.parent)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass


class Store:
    def __init__(self, state_dir):
        # Resolve platform aliases in parents (e.g. macOS /var -> /private/var),
        # but retain the final component so a linked state directory is rejected.
        supplied = Path(state_dir).expanduser().absolute()
        self.path = supplied.parent.resolve() / supplied.name
        self.connection = None
        self._lock_fd = None
        self._directory_fd = None
        self._old_umask = None

    def __enter__(self):
        try:
            checkout = Path(__file__).resolve().parents[1]
            if (checkout / ".git").exists() and self.path.is_relative_to(checkout):
                raise StoreError("Keep private state outside the source checkout.")
            self._old_umask = os.umask(0o077)
            _make_parents(self.path.parent)
            try:
                self.path.mkdir(mode=0o700)
            except FileExistsError:
                pass
            _check_private(self.path.lstat(), directory=True)
            self._directory_fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            _check_private(os.fstat(self._directory_fd), directory=True)
            for name in STATE_FILES:
                try:
                    info = os.stat(name, dir_fd=self._directory_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                _check_private(info)
            self._lock_fd = os.open(
                "core.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600, dir_fd=self._directory_fd,
            )
            _check_private(os.fstat(self._lock_fd))
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StoreError("The state directory is in use by another Charis command. Retry after it finishes.") from None
            database = self.path / DATABASE
            mode = "rw" if database.exists() else "rwc"
            self.connection = sqlite3.connect(database.as_uri() + "?mode=" + mode, uri=True, isolation_level=None)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise StoreError(f"Unsupported schema version {version}; this Charis supports version {SCHEMA_VERSION}.")
            if version == 0:
                if self.connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                    raise StoreError("Unversioned nonempty database; refusing to change its schema.")
                self._initialize_schema()
            # Detect incomplete/foreign version-1 stores before accepting commands.
            for table, columns in (
                ("tasks", "id, objective, state, revision"),
                ("events", "id, task_id, sequence, origin, kind, content, time"),
                ("audit", "id, task_id, event_id, operation, outcome, reason_code, time"),
            ):
                self.connection.execute(f"SELECT {columns} FROM {table} LIMIT 0")
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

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

    def new(self, objective, *, _before_commit=None):
        """Atomically create a task, event and audit entry; return the host-assigned ID.

        _before_commit is an internal test seam, never a CLI/configuration option.
        """
        validate_objective(objective)
        timestamp = datetime.now(timezone.utc).isoformat()
        with self._transaction():
            task_id = self.connection.execute(
                "INSERT INTO tasks (objective, state, revision) VALUES (?, 'ready', 1)",
                (objective,),
            ).lastrowid
            event_id = self.connection.execute(
                """INSERT INTO events (task_id, sequence, origin, kind, content, time)
                   VALUES (?, 1, 'owner', 'created', ?, ?)""",
                (task_id, '{"state":"ready","revision":1}', timestamp),
            ).lastrowid
            self.connection.execute(
                """INSERT INTO audit (task_id, event_id, operation, outcome, reason_code, time)
                   VALUES (?, ?, 'new', 'accepted', 'owner_command', ?)""",
                (task_id, event_id, timestamp),
            )
            if _before_commit is not None:
                _before_commit()
        return task_id

    def show(self, task_id):
        row = self.connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise StoreError("Assignment not found.")
        task = dict(row)
        task["events"] = [dict(row) for row in self.connection.execute(
            "SELECT * FROM events WHERE task_id = ? ORDER BY sequence", (task_id,),
        )]
        task["audit"] = [dict(row) for row in self.connection.execute(
            "SELECT * FROM audit WHERE task_id = ? ORDER BY id", (task_id,),
        )]
        return task
