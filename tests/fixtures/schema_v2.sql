-- Frozen schema-2 store with a committed synthetic answer.
PRAGMA foreign_keys=OFF;
BEGIN TRANSACTION;
CREATE TABLE "audit" (
            id INTEGER PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES "tasks"(id),
            event_id INTEGER UNIQUE,
            request_id TEXT,
            operation TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('accepted','denied')),
            reason_code TEXT NOT NULL,
            time TEXT NOT NULL,
            FOREIGN KEY (task_id, event_id) REFERENCES "events"(task_id, id),
            FOREIGN KEY (task_id, request_id) REFERENCES requests(task_id, id)
        ) STRICT;
INSERT INTO "audit" VALUES(1,1,1,NULL,'new','accepted','owner_command','2026-12-07T00:00:00+00:00');
INSERT INTO "audit" VALUES(2,1,2,'11111111111111111111111111111111','answer','accepted','validated_answer','2026-12-07T00:01:00+00:00');
CREATE TABLE "events" (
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
            FOREIGN KEY (session_id, task_id) REFERENCES "tasks"(session_id, id),
            FOREIGN KEY (task_id, turn_id) REFERENCES turns(task_id, id),
            FOREIGN KEY (task_id, request_id) REFERENCES requests(task_id, id)
        ) STRICT;
INSERT INTO "events" VALUES(1,1,1,1,NULL,NULL,'owner','created','{"state":"ready","revision":1}','2026-12-07T00:00:00+00:00');
INSERT INTO "events" VALUES(2,1,1,2,1,'11111111111111111111111111111111','provider','answered','{"text":"Legacy accepted answer","refs":[]}','2026-12-07T00:01:00+00:00');
CREATE TABLE requests (
            id TEXT PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES "tasks"(id),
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
        ) STRICT;
INSERT INTO "requests" VALUES('11111111111111111111111111111111',1,1,2,'scripted','scripted-v1','answer',1090.0,'accepted','answered','[]',1000.0);
CREATE TABLE sessions (
            id INTEGER PRIMARY KEY,
            owner TEXT NOT NULL,
            history_cursor INTEGER NOT NULL DEFAULT 0 CHECK (history_cursor >= 0),
            provider TEXT NOT NULL DEFAULT 'scripted' CHECK (provider = 'scripted'),
            model TEXT NOT NULL DEFAULT 'scripted-v1' CHECK (model = 'scripted-v1')
        ) STRICT;
INSERT INTO "sessions" VALUES(1,'501',2,'scripted','scripted-v1');
CREATE TABLE "tasks" (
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
            FOREIGN KEY (id, checkpoint_event_id) REFERENCES "events"(task_id, id)
                DEFERRABLE INITIALLY DEFERRED
        ) STRICT;
INSERT INTO "tasks" VALUES(1,1,'Preserve this synthetic objective exactly.','waiting',3,1,2);
CREATE TABLE turns (
            id INTEGER PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES "tasks"(id),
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
        ) STRICT;
INSERT INTO "turns" VALUES(1,1,1,'Legacy synthetic objective','waiting',11,3000.0,NULL);
CREATE UNIQUE INDEX one_answer_per_request
           ON "events"(request_id) WHERE kind = 'answered';
COMMIT;
PRAGMA user_version=2;
PRAGMA foreign_keys=ON;
