from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from charis.core import Core
from charis.store import Store, StoreError


class SnapshotLimitTests(unittest.TestCase):
    def test_row_byte_and_query_budgets_leave_pagination_and_commands_available(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            core = Core(store)
            task_id = core.new("Bounded snapshot")
            with store._transaction():
                for _ in range(100):
                    store.event(task_id, "fixture", {"text": "\u2603" * 1000})
            complete = core.show(task_id)
            for budget, limit in (("MAX_SNAPSHOT_ROWS", 5), ("MAX_SNAPSHOT_BYTES", 10000),
                                  ("MAX_SNAPSHOT_STEPS", 1000)):
                with self.subTest(budget=budget), patch("charis.store." + budget, limit):
                    with self.assertRaisesRegex(StoreError, "paginated events"):
                        core.show(task_id)
                    self.assertEqual(len(core.events(task_id, limit=5)["events"]), 5)
                    self.assertEqual(core.status(task_id)["state"], "ready")
            self.assertEqual(core.show(task_id), complete)
            self.assertEqual(core.cancel(task_id)["state"], "cancelled")

    def test_snapshot_stops_materializing_at_row_budget(self):
        with tempfile.TemporaryDirectory() as directory, Store(Path(directory) / "state") as store:
            core = Core(store)
            task_id = core.new("Many events")
            with store._transaction():
                for _ in range(200):
                    store.event(task_id, "fixture", {"text": "bounded"})
            import json
            with patch("charis.store.MAX_SNAPSHOT_ROWS", 10), patch("charis.store.json.dumps", wraps=json.dumps) as encode:
                with self.assertRaises(StoreError):
                    core.show(task_id)
                self.assertLessEqual(encode.call_count, 11)
