from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from charis.core import Core
from charis.relay_files import directory, write_new
from charis.schema import migrate_to_v2, migrate_to_v3, migrate_to_v4, migrate_to_v5, migrate_to_v6, migrate_to_v7
from charis.store import Store, StoreError, MAX_OBJECTIVE_BYTES, RECOVERY_RESERVE_BYTES


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = directory(Path(self.temp.name) / "state")

    def legacy(self):
        path = self.state / "charis.sqlite3"
        write_new(path, b"")
        with closing(sqlite3.connect(path)) as db:
            db.executescript((Path(__file__).parent / "fixtures/schema_v1.sql").read_text())
        return path

    def test_schema_one_migration_preserves_ids_content_and_audit(self):
        self.legacy()
        with Store(self.state) as store:
            task = store.show(1)
            self.assertEqual(task["objective"], "Preserve this synthetic objective exactly.")
            self.assertEqual((task["state"], task["revision"]), ("ready", 1))
            self.assertEqual(task["events"][0]["id"], 1)
            self.assertEqual(task["events"][0]["time"], "2026-12-07T00:00:00+00:00")
            self.assertEqual(task["audit"][0]["event_id"], 1)
            self.assertEqual(task["session"]["history_cursor"], 1)
            self.assertEqual(task["turns"], [])
            core = Core(store)
            self.assertEqual(core.run(1)["state"], "waiting")
            self.assertEqual(store.new("New session"), 2)
            self.assertEqual(store.connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(store.connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_migration_failure_rolls_back_schema_and_records(self):
        path = self.legacy()
        before = path.read_bytes()
        def fail(connection):
            migrate_to_v2(connection)
            raise RuntimeError("migration interrupted")
        with patch("charis.store.migrate_to_v2", fail), self.assertRaises(RuntimeError):
            with Store(self.state):
                pass
        self.assertEqual(path.read_bytes(), before)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'sessions'").fetchone())
        with Store(self.state) as store:
            self.assertEqual(store.show(1)["state"], "ready")

    def test_cross_task_checkpoint_and_request_links_are_rejected(self):
        with Store(self.state) as store:
            core = Core(store)
            first, second = core.new("First"), core.new("Second")
            core.run(first)
            core.run(second)
            checkpoint = store.task(second)["checkpoint_event_id"]
            with self.assertRaises(sqlite3.IntegrityError):
                with store._transaction():
                    store.connection.execute("UPDATE tasks SET checkpoint_event_id = ? WHERE id = ?", (checkpoint, first))
            turn = store.task(first)["active_turn_id"]
            request = store.show(second)["requests"][0]["id"]
            with self.assertRaises(sqlite3.IntegrityError):
                with store._transaction():
                    store.connection.execute("UPDATE turns SET active_request_id = ? WHERE id = ?", (request, turn))

    def test_commit_failure_leaves_no_partial_turn_or_budget_charge(self):
        with Store(self.state) as store:
            core = Core(store)
            task_id = core.new("Synthetic commit failure")
            before = core.show(task_id)
            def deny_commit(action, first, second, database, source):
                return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_TRANSACTION and first == "COMMIT" else sqlite3.SQLITE_OK
            store.connection.set_authorizer(deny_commit)
            with self.assertRaises(sqlite3.DatabaseError):
                core.run(task_id)
            store.connection.set_authorizer(None)
            self.assertEqual(core.show(task_id), before)

    def test_capacity_boundary_reserves_recovery_space(self):
        with Store(self.state) as store:
            db = store.connection
            used = (db.execute("PRAGMA page_count").fetchone()[0] - db.execute("PRAGMA freelist_count").fetchone()[0]) * db.execute("PRAGMA page_size").fetchone()[0]
            boundary = used + 4 * MAX_OBJECTIVE_BYTES + RECOVERY_RESERVE_BYTES
            with patch("charis.store.MAX_DATABASE_BYTES", boundary):
                store.check_capacity()
            with patch("charis.store.MAX_DATABASE_BYTES", boundary - 1):
                with self.assertRaises(StoreError):
                    store.new("Must not fit")
            self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0], 0)

    def legacy_v2(self):
        path = self.state / "charis.sqlite3"
        write_new(path, b"")
        with closing(sqlite3.connect(path)) as db:
            db.executescript((Path(__file__).parent / "fixtures/schema_v2.sql").read_text())
        return path

    def test_v2_checkpoint_and_requests_survive_v3_migration(self):
        self.legacy_v2()
        with Store(self.state) as store:
            task = store.show(1)
            self.assertEqual(task["checkpoint_event_id"], 2)
            self.assertEqual(task["requests"][0]["status"], "accepted")
            self.assertEqual(task["requests"][0]["stream_sequence"], 0)
            self.assertEqual(task["session"]["mode"], "regular")
            self.assertEqual(Core(store).ask(1, "Follow up")["state"], "waiting")
            self.assertEqual(store.connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_failed_v3_migration_leaves_v2_bytes_and_links_intact(self):
        path = self.legacy_v2(); before = path.read_bytes()
        def fail(db):
            migrate_to_v3(db)
            raise RuntimeError("v3 failure")
        with patch("charis.store.migrate_to_v3", fail), self.assertRaises(RuntimeError):
            with Store(self.state): pass
        self.assertEqual(path.read_bytes(), before)
        with Store(self.state) as store:
            self.assertEqual(store.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(store.show(1)["checkpoint_event_id"], 2)

    def legacy_v3(self):
        path = self.legacy_v2()
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("BEGIN IMMEDIATE")
            migrate_to_v3(db)
            db.execute("COMMIT")
        return path

    def test_v3_migration_preserves_history_and_records_remote_placement(self):
        self.legacy_v3()
        with Store(self.state) as store:
            self.assertEqual(store.show(1)["checkpoint_event_id"], 2)
            self.assertEqual(store.show(1)["requests"][0]["device"], "local")
            core = Core(store)
            device = "a" * 32
            core.configure(1, "relay:" + device, "synthetic-remote", device)
            request_id, _ = core.prepare(1, "ask", question="Synthetic follow-up")
            self.assertEqual(core.request_status(request_id)["request"]["device"], device)
            self.assertEqual(store.connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(store.connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_failed_v4_migration_preserves_v3_database_bytes(self):
        path = self.legacy_v3(); before = path.read_bytes()
        def fail(db):
            migrate_to_v4(db)
            raise RuntimeError("v4 interrupted")
        with patch("charis.store.migrate_to_v4", fail), self.assertRaises(RuntimeError):
            with Store(self.state): pass
        self.assertEqual(path.read_bytes(), before)
        with Store(self.state) as store:
            self.assertEqual(store.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def legacy_v4(self):
        path = self.legacy_v3()
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF"); db.execute("BEGIN IMMEDIATE")
            migrate_to_v4(db); db.execute("COMMIT")
        return path

    def test_v4_review_migration_preserves_checkpoints_and_rolls_back_failure(self):
        path = self.legacy_v4(); before = path.read_bytes()
        def fail(db):
            migrate_to_v5(db)
            raise RuntimeError("v5 interrupted")
        with patch("charis.store.migrate_to_v5", fail), self.assertRaises(RuntimeError):
            with Store(self.state): pass
        self.assertEqual(path.read_bytes(), before)
        with Store(self.state) as store:
            self.assertEqual(store.show(1)["checkpoint_event_id"], 2)
            self.assertIsNone(store.task(1)["parent_task_id"])
            self.assertEqual(Core(store).ask(1, "After migration")["state"], "waiting")
            self.assertEqual(store.connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_v5_parent_turn_migration_preserves_valid_pairs_and_rolls_back_invalid_ones(self):
        path = self.legacy_v4()
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("BEGIN")
            migrate_to_v5(db)
            db.execute("COMMIT")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("INSERT INTO tasks(id,session_id,objective,state,revision) VALUES(2,1,'Other','ready',1)")
            db.execute("""INSERT INTO tasks(id,session_id,objective,state,revision,parent_task_id,parent_turn_id)
                          VALUES(3,1,'Child','ready',1,2,1)""")
        before = path.read_bytes()
        with self.assertRaises(sqlite3.IntegrityError), Store(self.state):
            self.fail("Mismatched legacy parent and turn were accepted")
        self.assertEqual(path.read_bytes(), before)
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
            db.execute("UPDATE tasks SET parent_task_id=1 WHERE id=3")
        with Store(self.state) as store:
            self.assertEqual((store.task(3)["parent_task_id"], store.task(3)["parent_turn_id"]), (1, 1))
            for parent, turn in ((2, 1), (None, 1), (1, None)):
                with self.subTest(parent=parent, turn=turn), self.assertRaises(sqlite3.IntegrityError):
                    store.connection.execute("UPDATE tasks SET parent_task_id=?, parent_turn_id=? WHERE id=3",
                                             (parent, turn))

    def test_failed_v7_migration_preserves_v6_store_and_checkpoint(self):
        path = self.legacy_v4()
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            for migrate in (migrate_to_v5, migrate_to_v6):
                db.execute("BEGIN IMMEDIATE")
                migrate(db)
                db.execute("COMMIT")
        before = path.read_bytes()

        def fail(db):
            migrate_to_v7(db)
            raise RuntimeError("v7 interrupted")

        with patch("charis.store.migrate_to_v7", fail), self.assertRaisesRegex(RuntimeError, "v7 interrupted"):
            with Store(self.state):
                self.fail("Interrupted migration committed")
        self.assertEqual(path.read_bytes(), before)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='disclosures'").fetchone())
        with Store(self.state) as store:
            self.assertEqual(store.show(1)["checkpoint_event_id"], 2)
            self.assertEqual(store.connection.execute("SELECT count(*) FROM disclosures").fetchone()[0], 0)
            self.assertEqual(store.connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_incomplete_current_schema_and_invalid_identity_refused_on_reopen(self):
        for index, change in enumerate(("DELETE FROM metadata WHERE key='store_id'",
                       "UPDATE metadata SET value='not-an-identity' WHERE key='store_id'",
                       "ALTER TABLE requests RENAME COLUMN stream_bytes TO obsolete",
                       "DROP TABLE disclosures",
                       "ALTER TABLE disclosures RENAME COLUMN scope TO obsolete",
                       "ALTER TABLE delegations RENAME COLUMN revision TO obsolete")):
            with self.subTest(change=change):
                state = self.state / str(index)
                with Store(state) as store:
                    store.connection.execute(change)
                path = state / "charis.sqlite3"
                before = path.read_bytes()
                with self.assertRaisesRegex(StoreError, "identity|schema"), Store(state):
                    self.fail("Invalid versioned store was accepted")
                self.assertEqual(path.read_bytes(), before)
from contextlib import closing
