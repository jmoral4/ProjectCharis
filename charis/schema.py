"""Transactional schema-1 to schema-2 migration, preserving canonical records."""

import os
import sqlite3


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
    connection.execute("INSERT INTO sessions (id, owner) SELECT id, ? FROM tasks", (str(os.getuid()),))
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
