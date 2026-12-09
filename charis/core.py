"""Owner command handlers shared by the Core service and offline unit tests.

Only the store owns SQLite. Provider execution happens between transactions;
request IDs, revisions, budgets and all state changes remain host-controlled.
"""

import json
import time
import uuid

from .fixtures import DEVELOPMENT_FIXTURE
from .errors import CapacityExceeded
from .provider import (InvalidReply, MAX_EXCERPT_BYTES, ProviderError, SCRIPT_SCENARIOS,
                       ScriptedProvider, encode_request, validate_answer)
from .store import StoreError, validate_objective
from .reviews import ReviewFlow


TURN_CALLS = 12
TURN_SECONDS = 300
CALL_SECONDS = 90


def _request_body(request_id, objective, question, checkpoint):
    # On a first turn the objective is already the complete input. Keep the
    # durable turn text intact, but don't send the same bytes twice.
    return {"v": 1, "request_id": request_id, "objective": objective,
            "input": "" if checkpoint is None and question == objective else question,
            "checkpoint": checkpoint}


class Core(ReviewFlow):
    def __init__(self, store, *, provider=None, clock=time.time, fault=None):
        self.store = store
        self.db = store.connection
        self.provider = provider
        self.clock = clock
        # Internal test seam, never read from environment, stdin or model output.
        self.fault = fault or (lambda phase: None)
        self.recover()

    def new(self, objective, *, development_device=None):
        validate_objective(objective)
        try:
            # UUID hex IDs have a fixed wire length. Check the actual escaped
            # envelope before persisting a chat that cannot dispatch even once.
            encode_request(_request_body("0" * 32, objective, objective, None))
        except ValueError:
            raise StoreError("Shorten the objective: its first request exceeds the 64 KiB envelope limit.") from None
        if development_device is not None:
            from .windows_contained import MODEL
            return self.store.new(objective, mode="synthetic", fixture_id=DEVELOPMENT_FIXTURE,
                                  placement=("relay:" + development_device, MODEL, development_device))
        return self.store.new(objective)

    def show(self, task_id):
        return self.store.show(task_id)

    def status(self, task_id=None):
        if task_id is not None:
            self.store.task(task_id)
        rows = self.db.execute(
            """SELECT t.id, t.session_id, t.state, t.revision, t.active_turn_id,
                      t.checkpoint_event_id, t.parent_task_id, t.parent_turn_id,
                      coalesce(p.remaining_calls,u.remaining_calls) AS remaining_calls,
                      coalesce(p.deadline,u.deadline) AS deadline,
                      u.active_request_id, s.history_cursor, s.provider, s.model, s.device, s.title, s.mode,
                      (SELECT count(*) FROM queue_items q WHERE q.task_id=t.id AND q.state='pending') AS queued_count
               FROM tasks t JOIN sessions s ON s.id = t.session_id
               LEFT JOIN turns u ON u.id = t.active_turn_id
               LEFT JOIN turns p ON p.id = t.parent_turn_id
               WHERE (? IS NULL OR t.id = ?) ORDER BY t.id""", (task_id, task_id),
        ).fetchall()
        result = [dict(row) for row in rows]
        for row in result:
            row["lifecycle_state"] = row["state"]
            if row["queued_count"] and row["state"] in ("ready", "waiting"):
                row["state"] = "queued"
        return result[0] if task_id is not None else result

    def chat(self, task_id):
        task = self.store.task(task_id)
        session = dict(self.db.execute("SELECT * FROM sessions WHERE id=?", (task["session_id"],)).fetchone())
        queue = [dict(row) for row in self.db.execute(
            "SELECT * FROM queue_items WHERE task_id=? AND state IN ('pending','interrupted','failed') ORDER BY id DESC LIMIT 32", (task_id,))]
        return {"task": task, "session": session, "queue": queue, "review": self.reviews(task_id)}

    def configure(self, task_id, provider, model, device):
        with self.store._transaction():
            self.store.check_capacity()
            task = self.store.task(task_id)
            if task["parent_task_id"] or task["state"] in ("running", "blocked", "completed", "cancelled") or self.db.execute(
                    "SELECT 1 FROM queue_items WHERE task_id=? AND state='pending'", (task_id,)).fetchone():
                raise StoreError("Change placement only when this chat has no active or queued work.")
            self.db.execute("UPDATE sessions SET provider=?, model=?, device=? WHERE id=?",
                            (provider, model, device, task["session_id"]))
            self.store.event(task_id, "configured", {"provider": provider, "model": model, "device": device}, origin="owner")
        return self.status(task_id)

    def enqueue(self, task_id, command, *, question=None, new_turn=False, script="answer", retry_of=None):
        if command == "ask":
            validate_objective(question)
        with self.store._transaction():
            self.store.check_capacity()
            chat = self.chat(task_id)
            task, session = chat["task"], chat["session"]
            if task["parent_task_id"]:
                raise StoreError("Use review decisions on the parent, not independent child turns")
            pending = self.db.execute("SELECT * FROM queue_items WHERE task_id=? AND state='pending' ORDER BY id", (task_id,)).fetchall()
            # One recovery command may accompany a full follow-up queue.
            if len(pending) >= 16 and command != "resume":
                raise StoreError("This chat's queue is full.")
            allowed = ((command == "run" and task["state"] == "ready" and not any(q["command"] in ("run", "resume") for q in pending))
                       or (command == "resume" and task["state"] == "paused" and not any(q["command"] == "resume" for q in pending))
                       or (command == "ask" and (task["state"] in ("running", "waiting", "blocked")
                           or task["state"] == "ready" and any(q["command"] == "run" for q in pending))))
            if not allowed:
                raise StoreError("This command is not valid for the chat's current state.")
            if command == "resume":
                turn = self.db.execute("SELECT * FROM turns WHERE id=?", (task["active_turn_id"],)).fetchone()
                exhausted = turn["remaining_calls"] == 0 or self.clock() >= turn["deadline"]
                if exhausted != bool(new_turn):
                    raise StoreError("Use --new-turn only when the paused turn's budget or deadline is exhausted.")
            queue_id = self.db.execute("""INSERT INTO queue_items
                (task_id,command,question,new_turn,script,provider,model,device,state,created_at)
                VALUES (?,?,?,?,?,?,?,?,'pending',?)""",
                (task_id, command, question, int(new_turn), script, session["provider"], session["model"], session["device"], self.clock())).lastrowid
            self.store.event(task_id, "queued", {"queue_id": queue_id, "command": command}, origin="owner")
            if retry_of is not None:
                changed = self.db.execute("UPDATE queue_items SET state='cancelled', reason='retried' WHERE id=? AND task_id=? AND state IN ('interrupted','failed')",
                                          (retry_of, task_id)).rowcount
                if changed != 1:
                    raise StoreError("This queue entry has already been retried.")
        return queue_id

    def queue_status(self, queue_id):
        row = self.db.execute("SELECT * FROM queue_items WHERE id=?", (queue_id,)).fetchone()
        if row is None:
            raise StoreError("Queue entry not found.")
        return {"queue": dict(row), "task": self.status(row["task_id"])}

    def withdraw_queue(self, queue_id):
        with self.store._transaction():
            row = self.db.execute("""UPDATE queue_items SET state='cancelled',reason='owner_withdrew'
                WHERE id=? AND command='ask' AND state='pending' RETURNING task_id""", (queue_id,)).fetchone()
            if row is None:
                raise StoreError("Only a pending follow-up can be withdrawn.")
            self.store.event(row["task_id"], "queue_withdrawn", {"queue_id": queue_id},
                             origin="owner", reason="owner_withdrew")
        return self.queue_status(queue_id)

    def fail_queue(self, queue_id, reason):
        with self.store._transaction():
            row = self.queue_status(queue_id)["queue"]
            if row["state"] == "pending":
                self.db.execute("UPDATE queue_items SET state='failed', reason=? WHERE id=?", (reason, queue_id))
                self.store.event(row["task_id"], "queue_failed", {"queue_id": queue_id, "reason": reason}, outcome="denied", reason=reason)
                self.review_failed(row["task_id"])

    def request_status(self, request_id):
        request = self._request(request_id)
        return {"request": request, "task": self.status(request["task_id"])}

    def events(self, task_id, *, after=0, limit=20):
        task = self.store.task(task_id)
        rows = self.db.execute(
            "SELECT * FROM events WHERE task_id = ? AND sequence > ? ORDER BY sequence LIMIT ?",
            (task_id, after, limit + 1),
        ).fetchall()
        events = [dict(row) for row in rows[:limit]]
        return {"session_id": task["session_id"], "events": events,
                "cursor": events[-1]["sequence"] if events else after, "has_more": len(rows) > limit}

    def prepare(self, task_id, command, *, question=None, new_turn=False, script="answer", queue_id=None, preflight=None):
        """Commit dispatch before the service schedules any provider work."""
        if command not in ("run", "ask", "resume"):
            raise StoreError("Unknown execution command.")
        if command == "ask":
            validate_objective(question)
        return self._prepare(task_id, command, question=question, new_turn=new_turn, script=script,
                             queue_id=queue_id, preflight=preflight)

    def fail_request(self, request_id, reason, status):
        self._fail(request_id, reason, status)

    def recover(self):
        """The exclusive owner pauses abandoned work once, without dispatching."""
        with self.store._transaction():
            for row in self.db.execute("""SELECT d.request_id, r.task_id FROM disclosures d
                                          JOIN requests r ON r.id=d.request_id WHERE d.state='approved'""").fetchall():
                self.db.execute("UPDATE disclosures SET state='invalidated' WHERE request_id=?", (row["request_id"],))
                self.store.audit(row["task_id"], "disclosure", "denied", "core_restarted", request_id=row["request_id"])
            pending = self.db.execute("SELECT id,task_id FROM queue_items WHERE state='pending'").fetchall()
            for row in pending:
                self.db.execute("UPDATE queue_items SET state='interrupted', reason='core_restarted' WHERE id=?", (row["id"],))
                self.store.event(row["task_id"], "queue_interrupted", {"queue_id": row["id"]}, reason="core_restarted")
            for row in self.db.execute("SELECT * FROM tasks WHERE state = 'running'").fetchall():
                task = dict(row)
                self.db.execute(
                    "UPDATE requests SET status = 'invalidated', outcome = 'interrupted' WHERE task_id = ? AND status = 'in_flight'",
                    (task["id"],),
                )
                self.db.execute(
                    "UPDATE turns SET state = 'paused', active_request_id = NULL WHERE id = ?",
                    (task["active_turn_id"],),
                )
                self.db.execute("UPDATE tasks SET state = 'paused', revision = revision + 1 WHERE id = ?", (task["id"],))
                self.store.event(task["id"], "recovered", {"reason": "interrupted"},
                                 turn_id=task["active_turn_id"], operation="recover", reason="interrupted")
            self.recover_reviews()

    def run(self, task_id, *, script="answer"):
        return self._execute(task_id, "run", script=script)

    def ask(self, task_id, question, *, script="answer"):
        validate_objective(question)
        return self._execute(task_id, "ask", question=question, script=script)

    def resume(self, task_id, *, new_turn=False, script="answer"):
        return self._execute(task_id, "resume", new_turn=new_turn, script=script)

    def _checkpoint(self, task):
        if task["checkpoint_event_id"] is None:
            return None
        row = self.db.execute(
            "SELECT id, content FROM events WHERE task_id = ? AND id = ? AND kind = 'answered'",
            (task["id"], task["checkpoint_event_id"]),
        ).fetchone()
        if row is None:
            raise StoreError("Saved checkpoint is invalid; refusing to dispatch.")
        text = json.loads(row["content"])["text"]
        raw = text.encode("utf-8")
        return {"ref": f"event-{row['id']}",
                "text": raw[:MAX_EXCERPT_BYTES].decode("utf-8", errors="ignore"),
                "truncated": len(raw) > MAX_EXCERPT_BYTES}

    def _prepare(self, task_id, command, *, question=None, new_turn=False, script="answer", queue_id=None, preflight=None):
        if script not in SCRIPT_SCENARIOS:
            raise StoreError("Unknown scripted scenario.")
        now = self.clock()
        with self.store._transaction():
            self.store.check_capacity()
            task = self.store.task(task_id)
            if task["parent_task_id"] and (queue_id is None or new_turn or command == "ask"):
                raise StoreError("Reviewer work requires its parent-authorized queue and budget")
            session = self.db.execute("SELECT * FROM sessions WHERE id=?", (task["session_id"],)).fetchone()
            automated = task["parent_task_id"] is not None or (queue_id is not None and self.db.execute(
                "SELECT 1 FROM delegations WHERE continuation_queue_id=?", (queue_id,)).fetchone() is not None)
            command_origin = "core" if automated else "owner"
            required = {"run": "ready", "ask": "waiting", "resume": "paused"}[command]
            if task["state"] != required:
                raise StoreError(f"{command} requires an assignment in state {required}.")
            turn = None
            if command == "resume":
                turn = dict(self.db.execute("SELECT * FROM turns WHERE id = ?", (task["active_turn_id"],)).fetchone())
                exhausted = turn["remaining_calls"] == 0 or now >= turn["deadline"]
                if new_turn and not exhausted:
                    raise StoreError("The paused turn still has budget; resume it without --new-turn.")
                if exhausted and not new_turn:
                    raise StoreError("Turn budget or deadline exhausted; use resume --new-turn to authorize fresh work.")
                question = turn["input"]
            elif command == "run":
                question = task["objective"]
            if turn is None or new_turn:
                if turn is not None:
                    self.db.execute("UPDATE turns SET state = 'superseded' WHERE id = ?", (turn["id"],))
                number = self.db.execute("SELECT coalesce(max(number), 0) + 1 FROM turns WHERE task_id = ?", (task_id,)).fetchone()[0]
                turn_id = self.db.execute(
                    """INSERT INTO turns (task_id, number, input, state, remaining_calls, deadline)
                       VALUES (?, ?, ?, 'running', ?, ?)""",
                    (task_id, number, question, TURN_CALLS, now + TURN_SECONDS),
                ).lastrowid
                turn = dict(self.db.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone())
                self.store.event(task_id, "turn_started", {"input": question, "queue_id": queue_id}, origin=command_origin,
                                 turn_id=turn_id, operation=command)
            else:
                self.store.event(task_id, "resumed", {}, origin=command_origin, turn_id=turn["id"], operation="resume")
            request_id = uuid.uuid4().hex
            checkpoint = self._checkpoint(task)
            payload_value = _request_body(request_id, task["objective"], question, checkpoint)
            extra_refs = self.review_work(task, turn, payload_value)
            try:
                payload = encode_request(payload_value)
                if preflight:
                    preflight(session["provider"], session["model"], payload)
            except (ValueError, ProviderError):
                raise StoreError("Request exceeds the 64 KiB envelope limit; no work was dispatched.") from None
            refs = ([payload_value["checkpoint"]["ref"]] if payload_value["checkpoint"] else []) + extra_refs
            revision = task["revision"] + 1
            self.db.execute(
                """INSERT INTO requests
                   (id, task_id, turn_id, revision, provider, model, scenario, deadline,
                    status, context_refs, created_at, device)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'in_flight', ?, ?, ?)""",
                (request_id, task_id, turn["id"], revision, session["provider"], session["model"], script,
                 min(turn["deadline"], now + CALL_SECONDS), json.dumps(refs), now, session["device"]),
            )
            self.db.execute(
                "UPDATE turns SET state = 'running', remaining_calls = remaining_calls - 1, active_request_id = ? WHERE id = ?",
                (request_id, turn["id"]),
            )
            self.db.execute(
                "UPDATE tasks SET state = 'running', revision = ?, active_turn_id = ? WHERE id = ?",
                (revision, turn["id"], task_id),
            )
            if queue_id is not None:
                changed = self.db.execute("UPDATE queue_items SET state='dispatched', request_id=? WHERE id=? AND task_id=? AND state='pending'",
                                          (request_id, queue_id, task_id)).rowcount
                if changed != 1:
                    raise StoreError("Queue entry is no longer active.")
            self.store.event(task_id, "dispatched", {"provider": session["provider"], "model": session["model"], "device": session["device"], "scenario": script},
                             turn_id=turn["id"], request_id=request_id, reason="dispatch_committed")
            self.fault("before_dispatch_commit")
        self.fault("after_dispatch_commit")
        return request_id, payload

    def _execute(self, task_id, command, *, question=None, new_turn=False, script="answer"):
        request_id, payload = self.prepare(task_id, command, question=question, new_turn=new_turn, script=script)
        if self.clock() >= self._request(request_id)["deadline"]:
            self._fail(request_id, "deadline_exceeded", "timed_out")
            return self.status(task_id)
        provider = self.provider if self.provider is not None else ScriptedProvider(script)
        try:
            # Only bounded request bytes cross this interface, with no active SQL
            # transaction, host environment or database handles in the request.
            raw = provider.complete(payload)
        except KeyboardInterrupt:
            self._fail(request_id, "interrupted", "invalidated")
            raise
        except Exception:
            self._fail(request_id, "provider_failed", "failed")
        else:
            self.fault("after_provider")
            self.accept_response(request_id, raw)
        return self.status(task_id)

    def _request(self, request_id):
        row = self.db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise StoreError("Unknown request.")
        return dict(row)

    def _is_active(self, request):
        task = self.store.task(request["task_id"])
        turn = self.db.execute("SELECT * FROM turns WHERE id = ?", (request["turn_id"],)).fetchone()
        child = self.review_child(request["task_id"])
        if child:
            parent = self.store.task(child["parent_task_id"])
            if child["state"] != "running" or parent["state"] != "blocked" or parent["active_turn_id"] != child["parent_turn_id"]:
                return False
        return (request["status"] == "in_flight" and task["state"] == "running"
                and task["revision"] == request["revision"] and task["active_turn_id"] == request["turn_id"]
                and turn["state"] == "running" and turn["active_request_id"] == request["id"])

    def _pause(self, request, reason, status):
        self.db.execute("UPDATE requests SET status = ?, outcome = ? WHERE id = ?", (status, reason, request["id"]))
        self.db.execute("UPDATE turns SET state = 'paused', active_request_id = NULL WHERE id = ?", (request["turn_id"],))
        self.db.execute("UPDATE tasks SET state = 'paused', revision = revision + 1 WHERE id = ?", (request["task_id"],))
        self.store.event(request["task_id"], "paused", {"reason": reason}, turn_id=request["turn_id"],
                         request_id=request["id"], operation="answer", outcome="denied", reason=reason)
        self.review_failed(request["task_id"])

    def _fail(self, request_id, reason, status):
        with self.store._transaction():
            request = self._request(request_id)
            if self._is_active(request):
                self._pause(request, reason, status)

    def accept_response(self, request_id, raw):
        """Commit one valid active result, or record a denial without its contents."""
        request = self._request(request_id)
        try:
            answer = validate_answer(raw, request_id, set(json.loads(request["context_refs"])), **self.review_validation(request))
            delegation = self.review_parent(request["task_id"])
            if delegation and delegation["state"] in ("completed", "skipped") and "review-" + delegation["id"] not in answer["refs"]:
                raise InvalidReply()
        except InvalidReply:
            answer = None
        accepted = False
        with self.store._transaction():
            request = self._request(request_id)
            if not self._is_active(request):
                self.store.audit(request["task_id"], "answer", "denied", "stale_result", request_id=request_id)
            elif self.clock() >= request["deadline"]:
                self._pause(request, "deadline_exceeded", "timed_out")
            elif answer is None:
                self._pause(request, "invalid_reply", "rejected")
            elif answer["op"] == "delegate":
                try:
                    self.accept_delegation(request, answer)
                    accepted = True
                except InvalidReply:
                    self._pause(request, "invalid_delegation", "rejected")
                except CapacityExceeded:
                    self._pause(request, "store_capacity", "failed")
            else:
                event_id = self.store.event(
                    request["task_id"], "answered", {"text": answer["text"], "refs": answer["refs"], **({"review_status": answer["review_status"]} if "review_status" in answer else {})},
                    origin="provider", turn_id=request["turn_id"], request_id=request_id,
                    operation="answer", reason="validated_answer",
                )
                self.db.execute("UPDATE requests SET status = 'accepted', outcome = 'answered' WHERE id = ?", (request_id,))
                self.db.execute("UPDATE turns SET state = 'waiting', active_request_id = NULL WHERE id = ?", (request["turn_id"],))
                self.db.execute(
                    "UPDATE tasks SET state = 'waiting', revision = revision + 1, checkpoint_event_id = ? WHERE id = ?",
                    (event_id, request["task_id"]),
                )
                self.finish_review(request, event_id)
                self.fault("before_result_commit")
                accepted = True
        if accepted:
            self.fault("after_result_commit")
        return accepted

    def stream(self, request_id, sequence, text):
        if type(sequence) is not int or not isinstance(text, str):
            raise StoreError("Invalid stream chunk.")
        size = len(text.encode("utf-8"))
        with self.store._transaction():
            request = self._request(request_id)
            if not self._is_active(request):
                return False
            if self.clock() >= request["deadline"]:
                self._pause(request, "deadline_exceeded", "timed_out")
                return False
            if sequence != request["stream_sequence"] + 1 or sequence > 4096 or request["stream_bytes"] + size > 65536:
                raise StoreError("Stream limit or sequence violation.")
            try:
                self.store.check_capacity()
            except CapacityExceeded:
                self._pause(request, "store_capacity", "failed")
                return False
            self.db.execute("UPDATE requests SET stream_sequence=?, stream_bytes=stream_bytes+? WHERE id=?", (sequence, size, request_id))
            self.store.event(request["task_id"], "stream", {"text": text, "sequence": sequence, "provisional": True},
                             origin="provider", turn_id=request["turn_id"], request_id=request_id, reason="provisional_chunk")
        return True

    def cancel(self, task_id):
        self.expire_reviews()
        child = self.review_child(task_id)
        if child and child["state"] not in ("completed", "skipped", "cancelled"):
            self.review_action(child["parent_task_id"], child["id"], child["revision"], "skip")
            return self.status(task_id)
        with self.store._transaction():
            for delegation in self.db.execute("SELECT * FROM delegations WHERE parent_task_id=? AND state IN ('approval','queued','running','interrupted')", (task_id,)).fetchall():
                self._cancel_task(delegation["child_task_id"])
                self.db.execute("UPDATE delegations SET state='cancelled' WHERE id=?", (delegation["id"],))
            self._cancel_task(task_id)
        return self.status(task_id)

    def _cancel_task(self, task_id, *, origin="owner", reason="owner_command"):
        task = self.store.task(task_id)
        if task["state"] not in ("cancelled", "completed"):
            self.db.execute("UPDATE queue_items SET state='cancelled', reason='cancelled' WHERE task_id=? AND state='pending'", (task_id,))
            self.db.execute(
                "UPDATE requests SET status = 'invalidated', outcome = 'cancelled' WHERE task_id = ? AND status = 'in_flight'",
                (task_id,),
            )
            self.db.execute(
                "UPDATE turns SET state = 'cancelled', active_request_id = NULL WHERE task_id = ? AND state IN ('running','paused','blocked')",
                (task_id,),
            )
            self.db.execute("UPDATE tasks SET state = 'cancelled', revision = revision + 1 WHERE id = ?", (task_id,))
            self.store.event(task_id, "cancelled", {}, origin=origin, turn_id=task["active_turn_id"], operation="cancel", reason=reason)
