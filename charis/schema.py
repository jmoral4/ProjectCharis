"""Versioned Core schema migrations, preserving canonical records."""

import os
import sqlite3
import uuid

from .errors import StoreError


def validate_schema(connection, version):
    """Check the application-visible v3+ schema before migrating or serving it."""
    columns = {
        "metadata": "key value",
        "tasks": "id session_id objective state revision active_turn_id checkpoint_event_id",
        "sessions": "id owner history_cursor provider model device title mode fixture_id",
        "queue_items": "id task_id command question new_turn script provider model device state request_id reason created_at",
        "turns": "id task_id number input state remaining_calls deadline active_request_id",
        "requests": "id task_id turn_id revision provider model scenario deadline status outcome context_refs created_at device stream_sequence stream_bytes",
        "events": "id session_id task_id sequence turn_id request_id origin kind content time",
        "audit": "id task_id event_id request_id operation outcome reason_code time",
    }
    if version >= 4:
        columns.update(devices="id label fingerprint certificate state created_at last_seen model inventory_revision",
                       invitations="digest expires_at consumed_by")
    if version >= 5:
        columns["tasks"] += " parent_task_id parent_turn_id"
        columns.update(delegations="id parent_task_id parent_turn_id child_task_id state provider model device excerpt criteria instructions result_event_id continuation_queue_id parent_answer_event_id revision",
                       review_settings="session_id provider model device excerpt criteria main_instructions reviewer_instructions")
    if version >= 7:
        columns["disclosures"] = "request_id fingerprint runtime role scope expires state"
    tables = {row[0] for row in connection.execute(
        "SELECT name FROM pragma_table_list WHERE schema='main' AND type='table' AND strict=1")}
    for table, names in columns.items():
        present = {row[1] for row in connection.execute(f"PRAGMA main.table_info({table})")}
        if table not in tables or present != set(names.split()):
            raise StoreError(f"Incompatible schema: expected the {table} table and its versioned columns.")
    ids = connection.execute("""SELECT CASE WHEN length(CAST(value AS BLOB))<=128 THEN value END
                                FROM metadata WHERE key='store_id' LIMIT 2""").fetchall()
    if (len(ids) != 1 or not isinstance(ids[0][0], str) or len(ids[0][0]) != 32
            or any(c not in "0123456789abcdef" for c in ids[0][0])):
        raise StoreError("Invalid or missing store identity.")
    if version >= 6:
        links = {}
        for key, seq, table, source, target, *_ in connection.execute("PRAGMA main.foreign_key_list(tasks)"):
            links.setdefault(key, set()).add((seq, table, source, target))
        if {(0, "turns", "parent_task_id", "task_id"), (1, "turns", "parent_turn_id", "id")} not in links.values():
            raise StoreError("Incomplete schema: missing task/parent-turn constraint.")


def owner_id():
    if os.name == "nt":
        from .windows_security import api, user_sid
        return user_sid(*api())
    return str(os.getuid())


def migrate_to_v2(connection):
    """Called inside the store's transaction with foreign keys enabled."""
    statements = (
        """CREATE TABLE sessions (
            id INTEGER PRIMARY KEY,
            owner TEXT NOT NULL,
            history_cursor INTEGER NOT NULL DEFAULT 0 CHECK (history_cursor >= 0),
            provider TEXT NOT NULL DEFAULT 'scripted' CHECK (provider = 'scripted'),
            model TEXT NOT NULL DEFAULT 'scripted-v1' CHECK (model = 'scripted-v1')
        ) STRICT""",
        """CREATE TABLE tasks_new (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES sessions(id),
            objective TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('ready','running','waiting','paused','cancelled')),
            revision INTEGER NOT NULL CHECK (revision > 0),
            active_turn_id INTEGER,
            checkpoint_event_id INTEGER,
            UNIQUE (session_id, id),
            FOREIGN KEY (id, active_turn_id) REFERENCES turns(task_id, id)
                DEFERRABLE INITIALLY DEFERRED,
            FOREIGN KEY (id, checkpoint_event_id) REFERENCES events_new(task_id, id)
                DEFERRABLE INITIALLY DEFERRED
        ) STRICT""",
        """CREATE TABLE turns (
            id INTEGER PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES tasks_new(id),
            number INTEGER NOT NULL CHECK (number > 0),
            input TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('running','waiting','paused','cancelled','superseded')),
            remaining_calls INTEGER NOT NULL CHECK (remaining_calls BETWEEN 0 AND 12),
            deadline REAL NOT NULL,
            active_request_id TEXT,
            UNIQUE (task_id, number),
            UNIQUE (task_id, id),
            FOREIGN KEY (task_id, id, active_request_id) REFERENCES requests(task_id, turn_id, id)
                DEFERRABLE INITIALLY DEFERRED
        ) STRICT""",
        """CREATE TABLE requests (
            id TEXT PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES tasks_new(id),
            turn_id INTEGER NOT NULL,
            revision INTEGER NOT NULL CHECK (revision > 0),
            provider TEXT NOT NULL CHECK (provider = 'scripted'),
            model TEXT NOT NULL CHECK (model = 'scripted-v1'),
            scenario TEXT NOT NULL,
            deadline REAL NOT NULL,
            status TEXT NOT NULL CHECK (status IN
                ('in_flight','accepted','invalidated','failed','rejected','timed_out')),
            outcome TEXT,
            context_refs TEXT NOT NULL,
            created_at REAL NOT NULL,
            UNIQUE (task_id, id),
            UNIQUE (task_id, turn_id, id),
            FOREIGN KEY (task_id, turn_id) REFERENCES turns(task_id, id)
        ) STRICT""",
        """CREATE TABLE events_new (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES sessions(id),
            task_id INTEGER NOT NULL,
            sequence INTEGER NOT NULL CHECK (sequence > 0),
            turn_id INTEGER,
            request_id TEXT,
            origin TEXT NOT NULL CHECK (origin IN ('owner','core','provider')),
            kind TEXT NOT NULL,
            content TEXT NOT NULL,
            time TEXT NOT NULL,
            UNIQUE (session_id, sequence),
            UNIQUE (task_id, id),
            FOREIGN KEY (session_id, task_id) REFERENCES tasks_new(session_id, id),
            FOREIGN KEY (task_id, turn_id) REFERENCES turns(task_id, id),
            FOREIGN KEY (task_id, request_id) REFERENCES requests(task_id, id)
        ) STRICT""",
        """CREATE UNIQUE INDEX one_answer_per_request
           ON events_new(request_id) WHERE kind = 'answered'""",
        """CREATE TABLE audit_new (
            id INTEGER PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES tasks_new(id),
            event_id INTEGER UNIQUE,
            request_id TEXT,
            operation TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('accepted','denied')),
            reason_code TEXT NOT NULL,
            time TEXT NOT NULL,
            FOREIGN KEY (task_id, event_id) REFERENCES events_new(task_id, id),
            FOREIGN KEY (task_id, request_id) REFERENCES requests(task_id, id)
        ) STRICT""",
    )
    for statement in statements:
        connection.execute(statement)
    connection.execute("INSERT INTO sessions (id, owner) SELECT id, ? FROM tasks", (owner_id(),))
    connection.execute("""INSERT INTO tasks_new (id, session_id, objective, state, revision)
                          SELECT id, id, objective, state, revision FROM tasks""")
    connection.execute("""INSERT INTO events_new
        (id, session_id, task_id, sequence, origin, kind, content, time)
        SELECT id, task_id, task_id, sequence, origin, kind, content, time FROM events""")
    connection.execute("""INSERT INTO audit_new
        (id, task_id, event_id, operation, outcome, reason_code, time)
        SELECT id, task_id, event_id, operation, outcome, reason_code, time FROM audit""")
    connection.execute("""UPDATE sessions SET history_cursor = coalesce(
        (SELECT max(sequence) FROM events_new WHERE session_id = sessions.id), 0)""")
    for statement in (
        "DROP TABLE audit", "DROP TABLE events", "DROP TABLE tasks",
        "ALTER TABLE tasks_new RENAME TO tasks",
        "ALTER TABLE events_new RENAME TO events",
        "ALTER TABLE audit_new RENAME TO audit",
        "PRAGMA user_version = 2",
    ):
        connection.execute(statement)
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Migration violated foreign key constraints.")


def migrate_to_v3(connection):
    """Rebuild two constrained tables using SQLite's FK-off migration protocol.

    The caller owns the transaction and restores FK enforcement in finally.
    Existing child references keep their original table names throughout.
    """
    connection.execute("""CREATE TABLE sessions_v3 (
        id INTEGER PRIMARY KEY, owner TEXT NOT NULL, history_cursor INTEGER NOT NULL CHECK(history_cursor >= 0),
        provider TEXT NOT NULL DEFAULT 'scripted', model TEXT NOT NULL DEFAULT 'scripted-v1',
        device TEXT NOT NULL DEFAULT 'local' CHECK(device = 'local'), title TEXT NOT NULL DEFAULT '',
        mode TEXT NOT NULL DEFAULT 'regular' CHECK(mode IN ('regular','synthetic')),
        fixture_id TEXT
    ) STRICT""")
    connection.execute("""INSERT INTO sessions_v3 (id,owner,history_cursor,provider,model,title)
        SELECT s.id,s.owner,s.history_cursor,s.provider,s.model,
            coalesce((SELECT substr(objective,1,80) FROM tasks WHERE session_id=s.id ORDER BY id LIMIT 1),'Chat')
        FROM sessions s""")
    connection.execute("""CREATE TABLE requests_v3 (
        id TEXT PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id), turn_id INTEGER NOT NULL,
        revision INTEGER NOT NULL CHECK(revision > 0), provider TEXT NOT NULL, model TEXT NOT NULL,
        scenario TEXT NOT NULL, deadline REAL NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('in_flight','accepted','invalidated','failed','rejected','timed_out')),
        outcome TEXT, context_refs TEXT NOT NULL, created_at REAL NOT NULL,
        device TEXT NOT NULL DEFAULT 'local' CHECK(device='local'),
        stream_sequence INTEGER NOT NULL DEFAULT 0 CHECK(stream_sequence >= 0),
        stream_bytes INTEGER NOT NULL DEFAULT 0 CHECK(stream_bytes BETWEEN 0 AND 65536),
        UNIQUE(task_id,id), UNIQUE(task_id,turn_id,id),
        FOREIGN KEY(task_id,turn_id) REFERENCES turns(task_id,id)
    ) STRICT""")
    connection.execute("""INSERT INTO requests_v3
        (id,task_id,turn_id,revision,provider,model,scenario,deadline,status,outcome,context_refs,created_at)
        SELECT id,task_id,turn_id,revision,provider,model,scenario,deadline,status,outcome,context_refs,created_at FROM requests""")
    for statement in ("DROP TABLE sessions", "ALTER TABLE sessions_v3 RENAME TO sessions",
                      "DROP TABLE requests", "ALTER TABLE requests_v3 RENAME TO requests"):
        connection.execute(statement)
    connection.execute("""CREATE TABLE queue_items (
        id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
        command TEXT NOT NULL CHECK(command IN ('run','ask','resume')),
        question TEXT, new_turn INTEGER NOT NULL CHECK(new_turn IN (0,1)), script TEXT NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, device TEXT NOT NULL CHECK(device='local'),
        state TEXT NOT NULL CHECK(state IN ('pending','dispatched','cancelled','interrupted','failed')),
        request_id TEXT REFERENCES requests(id), reason TEXT, created_at REAL NOT NULL
    ) STRICT""")
    connection.execute("CREATE INDEX pending_chat_queue ON queue_items(task_id,state,id)")
    connection.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT")
    connection.execute("INSERT INTO metadata VALUES ('store_id', ?)", (uuid.uuid4().hex,))
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Migration violated foreign key constraints.")
    connection.execute("PRAGMA user_version = 3")


def migrate_to_v4(connection):
    """Remove local-only placement constraints while preserving IDs and FKs."""
    for table in ("sessions", "requests", "queue_items"):
        sql = connection.execute("SELECT sql FROM sqlite_schema WHERE name=?", (table,)).fetchone()[0]
        sql = sql.replace("CREATE TABLE " + table, "CREATE TABLE " + table + "_v4", 1)
        sql = sql.replace('CREATE TABLE "' + table + '"', 'CREATE TABLE "' + table + '_v4"', 1)
        sql = sql.replace("CHECK(device = 'local')", "").replace("CHECK(device='local')", "")
        connection.execute(sql)
        connection.execute(f"INSERT INTO {table}_v4 SELECT * FROM {table}")
        connection.execute(f"DROP TABLE {table}")
        connection.execute(f"ALTER TABLE {table}_v4 RENAME TO {table}")
    connection.execute("CREATE INDEX pending_chat_queue ON queue_items(task_id,state,id)")
    create_mesh_tables(connection)
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Migration violated foreign key constraints.")
    connection.execute("PRAGMA user_version = 4")


def create_mesh_tables(connection):
    connection.execute("""CREATE TABLE devices (
        id TEXT PRIMARY KEY, label TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
        certificate TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','approved','revoked')),
        created_at REAL NOT NULL, last_seen REAL, model TEXT,
        inventory_revision INTEGER NOT NULL DEFAULT 0
    ) STRICT""")
    connection.execute("""CREATE TABLE invitations (
        digest TEXT PRIMARY KEY, expires_at REAL NOT NULL, consumed_by TEXT REFERENCES devices(id)
    ) STRICT""")


def migrate_to_v5(connection):
    for table in ("tasks", "turns"):
        sql = connection.execute("SELECT sql FROM sqlite_schema WHERE name=?", (table,)).fetchone()[0]
        sql = sql.replace("CREATE TABLE " + table, "CREATE TABLE " + table + "_v5", 1)
        sql = sql.replace('CREATE TABLE "' + table + '"', 'CREATE TABLE "' + table + '_v5"', 1)
        sql = sql.replace("'paused','cancelled'", "'paused','cancelled','blocked','completed'")
        connection.execute(sql)
        connection.execute(f"INSERT INTO {table}_v5 SELECT * FROM {table}")
        connection.execute(f"DROP TABLE {table}")
        connection.execute(f"ALTER TABLE {table}_v5 RENAME TO {table}")
    connection.execute("ALTER TABLE tasks ADD COLUMN parent_task_id INTEGER REFERENCES tasks(id)")
    connection.execute("ALTER TABLE tasks ADD COLUMN parent_turn_id INTEGER REFERENCES turns(id)")
    connection.execute("""CREATE TABLE review_settings (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id),
        provider TEXT NOT NULL, model TEXT NOT NULL, device TEXT NOT NULL,
        excerpt TEXT NOT NULL, criteria TEXT NOT NULL, main_instructions TEXT NOT NULL,
        reviewer_instructions TEXT NOT NULL
    ) STRICT""")
    connection.execute("""CREATE TABLE delegations (
        id TEXT PRIMARY KEY, parent_task_id INTEGER NOT NULL REFERENCES tasks(id),
        parent_turn_id INTEGER NOT NULL UNIQUE, child_task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id),
        state TEXT NOT NULL CHECK(state IN ('approval','queued','running','interrupted','completed','skipped','cancelled')),
        provider TEXT NOT NULL, model TEXT NOT NULL, device TEXT NOT NULL,
        excerpt TEXT NOT NULL, criteria TEXT NOT NULL, instructions TEXT NOT NULL,
        result_event_id INTEGER REFERENCES events(id), continuation_queue_id INTEGER UNIQUE REFERENCES queue_items(id),
        parent_answer_event_id INTEGER REFERENCES events(id),
        revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
        FOREIGN KEY(parent_task_id,parent_turn_id) REFERENCES turns(task_id,id)
    ) STRICT""")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Migration violated foreign key constraints.")
    connection.execute("PRAGMA user_version = 5")


def migrate_to_v6(connection):
    """Bind review children to a turn of their declared parent, including existing rows."""
    connection.execute("""CREATE TABLE tasks_v6 (
        id INTEGER PRIMARY KEY,
        session_id INTEGER NOT NULL REFERENCES sessions(id),
        objective TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('ready','running','waiting','paused','cancelled','blocked','completed')),
        revision INTEGER NOT NULL CHECK(revision > 0),
        active_turn_id INTEGER,
        checkpoint_event_id INTEGER,
        parent_task_id INTEGER REFERENCES tasks(id),
        parent_turn_id INTEGER,
        UNIQUE(session_id,id),
        CHECK((parent_task_id IS NULL) = (parent_turn_id IS NULL)),
        FOREIGN KEY(id,active_turn_id) REFERENCES turns(task_id,id) DEFERRABLE INITIALLY DEFERRED,
        FOREIGN KEY(id,checkpoint_event_id) REFERENCES events(task_id,id) DEFERRABLE INITIALLY DEFERRED,
        FOREIGN KEY(parent_task_id,parent_turn_id) REFERENCES turns(task_id,id)
    ) STRICT""")
    connection.execute("""INSERT INTO tasks_v6
        SELECT id,session_id,objective,state,revision,active_turn_id,checkpoint_event_id,parent_task_id,parent_turn_id
        FROM tasks""")
    connection.execute("DROP TABLE tasks")
    connection.execute("ALTER TABLE tasks_v6 RENAME TO tasks")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Migration violated foreign key constraints.")
    connection.execute("PRAGMA user_version = 6")


def migrate_to_v7(connection):
    connection.execute("""CREATE TABLE disclosures (
        request_id TEXT PRIMARY KEY REFERENCES requests(id),
        fingerprint TEXT NOT NULL, runtime TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('answer','reviewer')),
        scope TEXT NOT NULL, expires REAL NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('approved','consumed','invalidated'))
    ) STRICT""")
    connection.execute("PRAGMA user_version = 7")
