"""Durable review authority, isolation, budget and recovery without model inference."""
import asyncio
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from charis.provider import ProviderError, ScriptedProvider
from charis.mesh import Mesh
from charis.reviews import REVIEW_MATERIAL
from charis.service import CoreService
from charis.store import Store, StoreError


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / "core").__enter__()
        self.service = CoreService(self.store)
        self.parent = self.service.dispatch("new_demo", {"fixture_id": "delegation"})
        self.service.dispatch("configure_reviewer", dict(task_id=self.parent, provider="scripted-b", model="scripted-v1", device="local"))
        self.calls = []
        self.hook = None
        self.release = threading.Event()
        self.entered = threading.Event()
        def complete(provider, model, script, payload, cancel, on_chunk):
            request = json.loads(payload)
            self.calls.append((provider, request))
            if self.hook:
                result = self.hook(provider, request, payload)
                if result is not None: return result
            return ScriptedProvider("answer").complete(payload)
        self.service.registry.complete = complete

    async def asyncTearDown(self):
        self.release.set()
        await self.drain()
        self.store.__exit__(None, None, None)
        self.directory.cleanup()

    async def drain(self):
        async with asyncio.timeout(6):
            while self.service.jobs:
                await asyncio.gather(*(job for job, _ in list(self.service.jobs.values())))

    async def wait(self, probe):
        async with asyncio.timeout(4):
            while not probe(): await asyncio.sleep(0.01)

    def decision(self, decision, **placement):
        delegation = self.service.core.review_parent(self.parent)
        return self.service.dispatch("review_decision", dict(task_id=self.parent, delegation_id=delegation["id"],
            revision=delegation["revision"], decision=decision, **placement))

    def run_parent(self): return self.service.dispatch("run", {"task_id": self.parent})

    def test_catalog_lists_exact_material_core_grants(self):
        catalog = self.service.dispatch("fixtures", {})
        delegation = next(f for f in catalog if f["id"] == "delegation")
        settings = self.service.dispatch("review", {"task_id": self.parent})["settings"]
        self.assertEqual(delegation["material"], {k: settings[k] for k in REVIEW_MATERIAL})
        self.assertFalse(any("material" in f for f in catalog if f["id"] != "delegation"))

    def hold_child(self, provider, request, payload):
        if request.get("work", {}).get("role") == "reviewer" and provider == "scripted-b":
            self.entered.set(); self.release.wait(5)

    async def test_plain_relay_placement_does_not_imply_structured_main(self):
        device = "a" * 32
        placement = dict(provider="relay:" + device, model="fixture", device=device)
        entry = Mesh.entry(dict(id=device, label="CPU fixture", model="fixture"), False, 8192, None,
                           ready=True, roles=["answer", "reviewer"])
        self.service.registry.entries[placement["provider"]] = entry
        self.service.registry.relay_seen[placement["provider"]] = time.monotonic()
        with self.assertRaisesRegex(StoreError, "main role"):
            self.service.dispatch("configure", dict(task_id=self.parent, **placement))
        self.service.dispatch("configure_reviewer", dict(task_id=self.parent, **placement))
        scripted_reviewer = dict(task_id=self.parent, provider="scripted-b", model="scripted-v1", device="local")
        self.service.registry.entries["scripted"]["roles"] = ["answer"]
        with self.assertRaisesRegex(StoreError, "main role"):
            self.service.dispatch("configure_reviewer", scripted_reviewer)
        self.assertEqual(self.service.core.review_settings(self.parent)["provider"], placement["provider"])
        self.service.dispatch("clear_reviewer", dict(task_id=self.parent))
        self.service.dispatch("configure", dict(task_id=self.parent, **placement))
        with self.assertRaisesRegex(StoreError, "main role"):
            self.service.dispatch("configure_reviewer", scripted_reviewer)
        self.assertIsNone(self.service.core.review_settings(self.parent))
        self.assertEqual(self.service.core.show(self.parent)["requests"], [])

    async def test_queued_main_rechecks_role_before_first_charge(self):
        self.service.registry.entries["scripted"]["capacity"] = 0
        queue = self.run_parent()["queue_id"]
        self.service.registry.entries["scripted"].update(capacity=1, roles=["answer", "reviewer"])
        self.service.pump()
        self.assertEqual(self.service.core.queue_status(queue)["queue"]["reason"], "unsupported_role")
        self.assertEqual(self.service.core.show(self.parent)["turns"], [])
        with self.assertRaisesRegex(StoreError, "main role"):
            self.service.dispatch("retry_queue", {"queue_id": queue})
        self.assertEqual(self.calls, [])

    async def test_child_role_loss_never_spends_reserved_calls_or_changes_destination(self):
        self.service.registry.entries["scripted-b"]["roles"] = ["answer"]
        self.run_parent(); await self.drain()
        saved = self.service.core.review_parent(self.parent)
        self.assertEqual(saved["state"], "interrupted")
        child = self.service.core.show(saved["child_task_id"])
        self.assertEqual(child["requests"], [])
        self.assertEqual(child["queue"][-1]["reason"], "unsupported_role")
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 11)
        with self.assertRaisesRegex(StoreError, "reviewer role"):
            self.decision("retry")
        with self.assertRaisesRegex(StoreError, "reviewer role"):
            self.decision("reassign", provider="scripted-b", model="scripted-v1", device="local")
        self.assertEqual(self.service.core.review_parent(self.parent), saved)
        self.decision("reassign", provider="scripted", model="scripted-v1", device="local")
        self.service.registry.entries["scripted"]["roles"] = ["main"]
        with self.assertRaisesRegex(StoreError, "reviewer role"):
            self.decision("approve")
        self.assertEqual(len(self.calls), 1)

    async def test_synthesis_rechecks_main_without_spending_another_call(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        self.service.registry.entries["scripted"]["roles"] = ["answer", "reviewer"]
        self.release.set(); await self.drain()
        delegation = self.service.core.review_parent(self.parent)
        self.assertEqual(delegation["state"], "completed")
        queue = self.service.core.queue_status(delegation["continuation_queue_id"])["queue"]
        self.assertEqual((queue["state"], queue["reason"]), ("failed", "unsupported_role"))
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 10)
        self.assertEqual(len(self.calls), 2)

    async def test_scoped_child_shared_budget_and_one_continuation_per_turn(self):
        self.service.core.new("UNRELATED_CHAT_PRIVATE_MARKER")
        self.run_parent(); await self.drain()
        parent = self.service.core.show(self.parent)
        delegation = self.service.core.review_parent(self.parent)
        child = self.service.core.show(delegation["child_task_id"])
        self.assertEqual(parent["state"], "waiting")
        self.assertEqual(child["state"], "completed")
        self.assertFalse(any(event["origin"] == "owner" for event in child["events"]))
        self.assertEqual(next(event["origin"] for event in parent["events"] if event["kind"] == "resumed"), "core")
        self.assertEqual(len(self.calls), 3)
        child_input = self.calls[1][1]
        self.assertEqual(child_input["input"], REVIEW_MATERIAL["excerpt"])
        self.assertEqual(child_input["objective"], REVIEW_MATERIAL["criteria"])
        self.assertIsNone(child_input["checkpoint"])
        self.assertNotIn("CHARIS_PARENT_ONLY", json.dumps(child_input))
        self.assertNotIn("UNRELATED_CHAT_PRIVATE_MARKER", json.dumps(self.calls))
        self.assertEqual(parent["turns"][0]["remaining_calls"], 9)
        self.assertEqual(child["turns"][0]["deadline"], parent["turns"][0]["deadline"])
        self.assertEqual(self.service.core.status(child["id"])["remaining_calls"], 9)
        result = json.loads(parent["events"][-1]["content"])
        self.assertEqual(result["review_status"], "completed")
        self.assertIn("review-" + delegation["id"], result["refs"])
        self.assertTrue(delegation["continuation_queue_id"])
        self.assertTrue(delegation["parent_answer_event_id"])
        self.service.dispatch("demo_ask", {"task_id": self.parent, "question_index": 0})
        await self.drain()
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM delegations").fetchone()[0], 2)
        self.assertNotEqual(self.calls[0][1]["work"]["excerpt"]["ref"], self.calls[3][1]["work"]["excerpt"]["ref"])

    async def test_changed_criteria_require_exact_revision_approval(self):
        def altered(provider, request, payload):
            if request["work"].get("can_delegate"):
                operation = json.loads(ScriptedProvider().complete(payload))
                operation["criteria"] = "Also inspect the synthetic missing-key case."
                return json.dumps(operation).encode()
        self.hook = altered
        self.run_parent(); await self.drain()
        pending = self.service.core.review_parent(self.parent)
        self.assertEqual(pending["state"], "approval")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.service.core.show(pending["child_task_id"])["requests"], [])
        self.assertEqual(self.service.core.status(pending["child_task_id"])["deadline"],
                         self.service.core.status(self.parent)["deadline"])
        self.assertEqual(self.service.core.reviews(self.parent)["delegation"]["criteria"], "Also inspect the synthetic missing-key case.")
        self.decision("reassign", provider="scripted", model="scripted-v1", device="local")
        with self.assertRaises(StoreError):
            self.service.dispatch("review_decision", dict(task_id=self.parent, delegation_id=pending["id"], revision=pending["revision"], decision="approve"))
        self.assertEqual(len(self.calls), 1)
        self.decision("approve"); await self.drain()
        self.assertEqual(self.service.core.status(self.parent)["state"], "waiting")
        self.assertEqual(self.calls[1][1]["objective"], "Also inspect the synthetic missing-key case.")

    async def test_recursive_delegation_and_unapproved_refs_are_rejected(self):
        def recursive(provider, request, payload):
            if request["work"]["role"] == "reviewer":
                return json.dumps({"v": 1, "request_id": request["request_id"], "op": "delegate", "role": "reviewer",
                    "criteria": "Run another review", "refs": [request["work"]["excerpt"]["ref"]]}).encode()
        self.hook = recursive
        self.run_parent(); await self.drain()
        delegation = self.service.core.review_parent(self.parent)
        self.assertEqual(delegation["state"], "interrupted")
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM delegations").fetchone()[0], 1)
        with self.assertRaises(StoreError): self.service.dispatch("resume", {"task_id": self.parent})
        child = delegation["child_task_id"]
        for command in ("run", "resume", "ask"):
            with self.assertRaises(StoreError): self.service.dispatch(command, {"task_id": child, "question": "private"} if command == "ask" else {"task_id": child})
        with self.assertRaises(StoreError): self.service.core.configure(child, "scripted", "scripted-v1", "local")
        self.assertEqual(self.service.core.review_settings(self.parent)["excerpt"], REVIEW_MATERIAL["excerpt"])

    async def test_invented_reference_and_model_selected_destination_fail_closed(self):
        for index, mode in enumerate(("reference", "destination")):
            if index:
                self.parent = self.service.dispatch("new_demo", {"fixture_id": "delegation"})
                self.service.dispatch("configure_reviewer", dict(task_id=self.parent,provider="scripted-b",model="scripted-v1",device="local"))
            def hostile(provider, request, payload):
                reply = json.loads(ScriptedProvider().complete(payload))
                if mode == "reference": reply["refs"] = ["event-from-another-chat"]
                else: reply["device"] = "attacker"
                return json.dumps(reply).encode()
            self.hook = hostile
            self.run_parent(); await self.drain()
            self.assertEqual(self.service.core.status(self.parent)["state"], "paused")
            self.assertIsNone(self.service.core.review_parent(self.parent))
        self.assertEqual(len(self.calls), 2)

    async def test_checkpoint_cannot_be_delegated_even_when_main_can_read_it(self):
        self.run_parent(); await self.drain()
        def export_checkpoint(provider, request, payload):
            reply = json.loads(ScriptedProvider().complete(payload))
            reply["refs"] = [request["checkpoint"]["ref"]]
            return json.dumps(reply).encode()
        self.hook = export_checkpoint
        self.service.dispatch("demo_ask", {"task_id": self.parent, "question_index": 0})
        await self.drain()
        self.assertEqual(self.service.core.status(self.parent)["state"], "paused")
        self.assertIsNone(self.service.core.review_parent(self.parent))
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM delegations").fetchone()[0], 1)
        self.assertEqual(self.service.core.show(self.parent)["requests"][-1]["outcome"], "invalid_delegation")

    async def test_synthetic_grant_cannot_be_replaced_with_freeform_material(self):
        before = self.service.core.review_settings(self.parent)
        with self.assertRaises(StoreError):
            self.service.dispatch("configure_reviewer", dict(task_id=self.parent,provider="scripted-b",model="scripted-v1",device="local",material={**REVIEW_MATERIAL,"excerpt":"PRIVATE_PASTE"}))
        self.assertEqual(self.service.core.review_settings(self.parent), before)
        regular = self.service.core.new("Regular scripted review")
        material = {**REVIEW_MATERIAL, "excerpt": "a" * 8192}
        self.service.dispatch("configure_reviewer", dict(task_id=regular,provider="scripted-b",model="scripted-v1",device="local",material=material))
        with self.assertRaises(StoreError):
            self.service.dispatch("configure_reviewer", dict(task_id=regular,provider="scripted-b",model="scripted-v1",device="local",material={**material,"excerpt":material["excerpt"]+"a"}))
        self.assertEqual(self.service.core.review_settings(regular)["excerpt"], material["excerpt"])

    async def test_reviewer_disable_is_idle_only_and_affects_future_turns(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        with self.assertRaises(StoreError): self.service.dispatch("clear_reviewer", {"task_id": self.parent})
        self.release.set(); await self.drain()
        self.service.dispatch("clear_reviewer", {"task_id": self.parent})
        self.service.dispatch("demo_ask", {"task_id": self.parent, "question_index": 0})
        await self.drain()
        self.assertNotIn("work", self.calls[-1][1])
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM delegations").fetchone()[0], 1)

    async def test_delegation_requires_two_remaining_calls_before_creating_child(self):
        def exhausted(provider, request, payload):
            # Scheduling seam: the main request is already charged and remains active.
            self.entered.set(); self.release.wait(4)
        self.hook = exhausted
        self.run_parent(); await self.wait(self.entered.is_set)
        turn_id = self.service.core.status(self.parent)["active_turn_id"]
        self.store.connection.execute("UPDATE turns SET remaining_calls=1 WHERE id=?", (turn_id,))
        self.release.set(); await self.drain()
        self.assertIsNone(self.service.core.review_parent(self.parent))
        self.assertEqual(self.service.core.status(self.parent)["state"], "paused")
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 1)

    async def test_reassignment_invalidates_old_attempt_and_accepts_one_result(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        before = self.service.core.review_parent(self.parent)
        old_request = self.service.core.show(before["child_task_id"])["requests"][0]["id"]
        self.decision("reassign", provider="scripted", model="scripted-v1", device="local")
        self.assertEqual(self.service.core.request_status(old_request)["request"]["status"], "invalidated")
        self.assertEqual(self.service.core.review_parent(self.parent)["state"], "approval")
        self.decision("approve")
        await self.wait(lambda: self.service.core.status(self.parent)["state"] == "waiting")
        self.release.set(); await self.drain()
        child = self.service.core.show(before["child_task_id"])
        self.assertEqual(sum(r["status"] == "accepted" for r in child["requests"]), 1)
        self.assertEqual(sum(e["kind"] == "answered" for e in child["events"]), 1)
        self.assertEqual(sum(e["kind"] == "review_completed" for e in self.service.core.show(self.parent)["events"]), 1)
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 8)

    async def test_skip_and_parent_cancel_reject_late_child_results(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        delegation = self.service.core.review_parent(self.parent)
        self.decision("skip")
        await self.wait(lambda: self.service.core.status(self.parent)["state"] == "waiting")
        self.release.set(); await self.drain()
        final = self.service.core.show(self.parent)["events"][-1]
        self.assertEqual(json.loads(final["content"])["review_status"], "skipped")
        self.assertEqual(self.service.core.status(delegation["child_task_id"])["state"], "cancelled")
        self.assertFalse(any(e["kind"] == "answered" for e in self.service.core.show(delegation["child_task_id"])["events"]))

    async def test_parent_cancel_cascades_before_late_results_and_survives_recovery(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        child = self.service.core.review_parent(self.parent)["child_task_id"]
        self.service.dispatch("cancel", {"task_id": self.parent})
        self.assertEqual(self.service.core.status(child)["state"], "cancelled")
        self.release.set(); await self.drain()
        self.service.core.recover()
        self.assertEqual(self.service.core.status(self.parent)["state"], "cancelled")
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 10)
        self.assertFalse(any(e["kind"] == "answered" for e in self.service.core.show(self.parent)["events"]))

    async def test_restart_requires_explicit_child_retry_and_preserves_budget(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        self.service.core.recover()
        self.release.set(); await self.drain()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.service.core.review_parent(self.parent)["state"], "interrupted")
        self.assertEqual(self.service.core.status(self.parent)["state"], "blocked")
        self.decision("retry"); await self.drain()
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 8)
        self.assertEqual(self.service.core.status(self.parent)["state"], "waiting")

    async def test_followup_waits_for_blocked_review_and_parent_continuation(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        queued = self.service.dispatch("demo_ask", {"task_id": self.parent, "question_index": 0})
        self.assertEqual(queued["admission"], "pending")
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 10)
        self.assertEqual(len(self.calls), 2)
        self.release.set(); await self.drain()
        self.assertEqual(len(self.calls), 6)
        self.assertEqual(self.service.core.status(self.parent)["state"], "waiting")

    async def test_child_result_and_parent_continuation_rollback_together(self):
        def crash(phase):
            if phase == "before_review_result_commit": raise RuntimeError("Synthetic crash")
        self.service.core.fault = crash
        self.run_parent(); await self.drain()
        delegation = self.service.core.review_parent(self.parent)
        self.assertIsNone(delegation["result_event_id"])
        self.assertIsNone(delegation["continuation_queue_id"])
        self.assertFalse(any(e["kind"] == "answered" for e in self.service.core.show(delegation["child_task_id"])["events"]))
        self.service.core.fault = lambda _: None
        self.service.failed = False
        self.service.core.recover()
        self.decision("retry"); await self.drain()
        self.assertEqual(self.service.core.status(self.parent)["state"], "waiting")

    async def test_deadline_and_last_parent_call_are_preserved(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        turn_id = self.service.core.status(self.parent)["active_turn_id"]
        self.service.core.recover()
        self.release.set(); await self.drain()
        self.store.connection.execute("UPDATE turns SET remaining_calls=1 WHERE id=?", (turn_id,))
        with self.assertRaises(StoreError): self.decision("retry")
        self.decision("skip"); await self.drain()
        self.assertEqual(self.service.core.status(self.parent)["remaining_calls"], 0)

    async def test_absolute_expiry_cancels_child_and_requires_new_parent_turn(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        delegation = self.service.core.review_parent(self.parent)
        deadline = self.service.core.status(self.parent)["deadline"]
        self.service.core.clock = lambda: deadline
        self.service.pump()
        self.assertEqual(self.service.core.status(self.parent)["state"], "paused")
        self.assertEqual(self.service.core.status(delegation["child_task_id"])["state"], "cancelled")
        self.release.set(); await self.drain()
        with self.assertRaises(StoreError): self.service.dispatch("resume", {"task_id": self.parent})
        self.service.dispatch("resume", {"task_id": self.parent, "new_turn": True})
        await self.drain()
        self.assertEqual(self.service.core.status(self.parent)["state"], "waiting")

    async def test_skip_at_deadline_commits_expiry_without_admitting_continuation(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        deadline = self.service.core.status(self.parent)["deadline"]
        self.service.core.clock = lambda: deadline
        with self.assertRaisesRegex(StoreError, "deadline expired"):
            self.decision("skip")
        delegation = self.service.core.review_parent(self.parent)
        self.assertEqual(delegation["state"], "cancelled")
        self.assertIsNone(delegation["continuation_queue_id"])
        self.assertEqual(self.service.core.status(self.parent)["state"], "paused")
        self.assertEqual(self.service.core.show(self.parent)["events"][-1]["kind"], "review_expired")

    async def test_quota_between_dispatch_and_delegation_pauses_only_parent(self):
        def held_main(provider, request, payload):
            self.entered.set()
            self.release.wait(5)
        self.hook = held_main
        self.run_parent(); await self.wait(self.entered.is_set)
        with patch("charis.store.MAX_DATABASE_BYTES", 1):
            self.release.set(); await self.drain()
            self.assertFalse(self.service.failed)
            saved = self.service.core.show(self.parent)
            self.assertEqual((saved["state"], saved["requests"][0]["outcome"]), ("paused", "store_capacity"))
            self.assertIsNone(self.service.core.review_parent(self.parent))
            self.assertEqual(self.store.connection.execute("SELECT count(*) FROM tasks").fetchone()[0], 1)

    async def test_quota_denies_reassignment_but_allows_child_cancellation(self):
        self.hook = self.hold_child
        self.run_parent(); await self.wait(self.entered.is_set)
        child = self.service.core.review_parent(self.parent)["child_task_id"]
        with patch("charis.store.MAX_DATABASE_BYTES", 1):
            with self.assertRaisesRegex(StoreError, "capacity"):
                self.decision("reassign", provider="scripted", model="scripted-v1", device="local")
            self.service.dispatch("cancel", {"task_id": child})
        delegation = self.service.core.review_parent(self.parent)
        self.assertEqual(delegation["state"], "skipped")
        self.assertIsNone(delegation["continuation_queue_id"])
        parent = self.service.core.show(self.parent)
        self.assertEqual(parent["state"], "paused")
        self.assertIn("store_capacity", [a["reason_code"] for a in parent["audit"]])
