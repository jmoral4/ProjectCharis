-- Frozen first-change schema and synthetic data for forward-migration tests.
PRAGMA foreign_keys = ON;
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY, objective TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state = 'ready'),
    revision INTEGER NOT NULL CHECK (revision = 1)
) STRICT;
CREATE TABLE events (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    origin TEXT NOT NULL CHECK (origin = 'owner'),
    kind TEXT NOT NULL CHECK (kind = 'created'), content TEXT NOT NULL, time TEXT NOT NULL,
    UNIQUE (task_id, sequence), UNIQUE (task_id, id)
) STRICT;
CREATE TABLE audit (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    event_id INTEGER NOT NULL UNIQUE,
    operation TEXT NOT NULL CHECK (operation = 'new'),
    outcome TEXT NOT NULL CHECK (outcome = 'accepted'),
    reason_code TEXT NOT NULL CHECK (reason_code = 'owner_command'), time TEXT NOT NULL,
    FOREIGN KEY (task_id, event_id) REFERENCES events(task_id, id)
) STRICT;
INSERT INTO tasks VALUES (1, 'Preserve this synthetic objective exactly.', 'ready', 1);
INSERT INTO events VALUES (1, 1, 1, 'owner', 'created', '{"state":"ready","revision":1}', '2026-12-07T00:00:00+00:00');
INSERT INTO audit VALUES (1, 1, 1, 'new', 'accepted', 'owner_command', '2026-12-07T00:00:00+00:00');
PRAGMA user_version = 1;
