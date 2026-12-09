# Charis MVP implementation plan

**Current priority, 8 December 2026.** [Interactive model testing](INTERACTIVE-MVP.md)
is the next milestone. Use the app with a trusted Windows CPU Relay to find
breakages, escapes and usability problems. The [private release checklist](PRIVATE-RELAY-CHECKLIST.md)
remains a production hardening backlog. Earlier milestone notes below describe
the original plan and its historical validation.

**7 December 2026 · Distributed MVP · macOS host first**

The owner can leave a research chat running on the Mac, open a development chat on the RTX desktop and have its main agent delegate a review to the RTX laptop. Closing Desktop leaves both chats running. If the laptop sleeps, the owner can recover the review without losing the research answer or accepting two reviews.

Build through **milestone 4** of the [product architecture](PROPOSAL-charis-product-architecture.md). Start with durable local work, add a persistent Core and concurrent Desktop chats, then connect independently installed Relays. The owner selects every model and device in this release. Sentinel AI ships and operates independently, with its own security policies, data and lifecycle. Run the entire release exercise with Sentinel absent.

The [project goals](../goals.md) and [architecture blueprint](../README.md) describe the longer-term assistant. The [security review](SECURITY-REVIEW-OpenClaw-Hermes.md) informs the regression tests below.

**Distributed validation update — 8 December 2026:** The Windows RTX desktop now
passes actual Mac-to-Windows pairing, concurrent inference, reviewer delegation,
explicit synthesis recovery, skip and revocation. A Windows HTTP cancellation stall
was fixed and retested (readiness recovery improved from about 95 to 5.05 seconds).
See the [LAN evidence and remaining gates](WINDOWS-LAN-VALIDATION.md). The laptop,
three-device release exercise and containment remain open. Older status entries
below describe their original implementation dates.

## First change in milestone 1

Build this from the repository root in a single reviewable change. All commands below are targets for the implementation. The starting repository contained design documents and contributor tooling.

**Implementation status — 7 December 2026:** The first change is committed as `495394c`, and sessions/scripted execution as `152af82`. Milestone 1 step 3 now adds a persistent Core with a private owner-checked Unix socket, CLI clients, concurrent inspection, task-scoped cancellation, detached execution and cursor-based event reads. Offline tests cover second-Core exclusion, client interruption, graceful shutdown, killed-Core recovery without redispatch, deadlines and late results. See [development instructions](../CONTRIBUTING.md#local-core-development). Core is started explicitly with `serve`; Desktop and live inference remain later work. No live model or containment verification is claimed by the scripted tests.

**Milestone 2 status:** Core service is committed as `97a9894`; `456b455` adds
native SwiftUI Desktop, schema-3 durable queues and placements, provisional stream
events, two scripted providers and a configured loopback Chat Completions adapter.
Offline Python and native-client exercises cover independent chats, transcript
reconstruction, cancellation and marker isolation. Live validation on 7 December
with Ollama 0.40.18 and Qwen3 4B Q4_K_M now covers streaming, queued follow-ups,
task-scoped cancellation, killed-Core recovery and explicit resume. It exposed and
fixed rejection of Ollama's separate reasoning deltas. Local inference remains
restricted to bundled demo sessions; containment is unverified. See the
[live report and exact evidence](LOCAL-MODEL-VALIDATION.md) and
[Desktop development](DESKTOP-DEVELOPMENT.md) for build, use and test instructions.

**Milestone 3 implementation status — 7 December 2026.** Authenticated Relay pairing,
revocation, standalone packaging and manual placement are implemented. Local tests
cover mutual TLS, single-use invitations, approval, stale inventory, deduplication,
revocation and recovery. Separate Core/Relay processes also passed real Qwen3
loopback streaming and in-flight revocation with Keychain-backed credentials.
The Windows RTX desktop and laptop are unavailable; their installation, credential
storage, LAN and GPU checks remain pending in the
[remote smoke/integration checklist](REMOTE-SMOKE-CHECKLIST.md). See
[Relay setup and limitations](RELAY-DEVELOPMENT.md). The full distributed MVP is
not complete. Track these increments against their actual acceptance gates:

1. Implemented locally: a durable device registry and single-use invitation lifecycle, with expiry,
   atomic consumption and revocation tests. Define the versioned Relay contract
   and keep owner commands exclusively on the private Unix socket.
2. Implemented; Windows validation pending: separately installable Relay commands, OS credential storage, pinned Core
   identity and mutual TLS. Exercise wrong fingerprints, expired/reused invitations
   and reconnect after revocation using disposable local certificates. Remote
   listening remains off until explicitly configured by the owner.
3. Implemented locally: versioned inventory, heartbeats and request routing connected to per-chat manual
   placement. Require fresh readiness and safe loaded-model admission, then test
   busy devices, disappearing models and disconnect recovery.
4. Pending remote hardware: validate synthetic workloads on the actual RTX desktop and laptop. Record
   installation, model variants, identity and update ownership per machine before
   claiming the milestone passed. Local transport simulations cannot meet that gate.

Containment evidence and disclosure grants remain required before private use;
neither successful pairing nor this local model run relaxes the synthetic-only gate.
**Milestone 4 implementation status — 8 December 2026.** One-level model-proposed
reviewer delegation now runs through local providers and authenticated Relays.
Core stores a scoped disclosure grant, child assignment and shared turn budget;
changed criteria/reassignment require revision-bound approval. Accepted review and
one parent continuation commit atomically. Desktop/CLI expose inspection, retry,
reassignment, skip and parent cancellation. Real Qwen3 main/reviewer calls through
a packaged local Relay passed completed-review synthesis and truthful skipped-review
handling. See [reviewer setup](REVIEWER-DELEGATION.md) and
[validation evidence and failed attempts](REVIEWER-VALIDATION.md).
Windows RTX and the full three-device release exercise remain pending; the local
run does not close those gates or establish containment.

1. Follow [CONTRIBUTING.md](../CONTRIBUTING.md) for hooks and commit subjects. Use a local virtual environment with no runtime packages. On this Mac, prefer `/opt/homebrew/bin/python3`. It reported Python 3.15.2 and SQLite 3.54.1 and created an in-memory FTS5 table on 6 December. The default system Python was 3.9.6. Record the chosen interpreter in the development instructions.
2. Create `charis/__init__.py`, `charis/__main__.py`, `charis/store.py`, `tests/__init__.py` and `tests/test_restart.py`. Use `argparse`, `sqlite3`, `unittest` and a temporary state directory. Put the environment outside the checkout or ignore it before creating it.
3. Write the test first. Invoke the CLI in two separate processes against the same temporary directory. Create an assignment through standard input, capture its ID, then read it back. Assert the exact objective, state `ready`, revision 1, one creation event and one corresponding audit record. A second read must leave all counts unchanged.
4. Implement only `new` and `show`, schema version 1, private state creation and the atomic creation transaction. Inject a failure before commit. Reopen and verify that none of the three rows survived. Reject a newer unknown schema without changing it.
5. Run the following smoke test in a fresh temporary directory. Add the offline test command to CI. Keep model weights, inference servers and network calls out of the test job.

```sh
PY=/opt/homebrew/bin/python3
state=$(mktemp -d)
printf '%s\n' 'Compare the three proposals' | "$PY" -m charis --state-dir "$state" new
"$PY" -m charis --state-dir "$state" show 1
"$PY" -m unittest discover -s tests -v
```

**Stop the first change here.** A fresh store assigns task 1. The second process must recover it without importing an inference library, starting a service or reading any user configuration. The command examples use synthetic text. Read private objectives, questions and decisions from stdin to keep them out of shell history and process arguments.

The first-change commands above describe the original embedded CLI. In the current
service build, start `charis --state-dir "$state" serve` in another terminal before
issuing owner commands against that directory; see the contributor instructions.

## Components and authority

| Component | Implementation boundary |
| --- | --- |
| Charis Core | One persistent process on the Mac owns SQLite, identity, permissions, session history, budgets, placement and delegation. It stays responsive with every model busy or unloaded. |
| Charis Desktop | A macOS client lists chats and devices, configures each role, streams progress and exposes cancel, retry and resume. Closing a window detaches the client. |
| Charis CLI | Uses the same owner commands and event stream as Desktop. The initial embedded Core gives way to a single service before concurrent clients land. |
| Charis Relay | A separately installable CLI on each remote machine connects back to Core, advertises approved local models, enforces capacity and forwards bounded inference requests. |
| Charis Mesh | The paired devices in Core’s registry. Membership and revocation live in Core. |

Trust the owner’s OS account, installed Core and tested isolation mechanism. Pairing identifies a device. The owner must also authorize which material that device may receive. Its operator and inference engine can see that material. Treat model output, documents, device reports and errors as untrusted. Keep the private database, provider credentials and owner commands outside model reach. An unlocked host, compromised OS or other process with full owner privileges is outside this threat model. SQLite contains plaintext and the owner can modify audit history.

## Build sequence

### 1. Core and CLI

1. Land the restart test and atomic store in the first change above. Initially hold an exclusive OS lock per command. Refuse a second writer cleanly.
2. Add sessions, turns and the scripted provider. Implement `run`, `ask`, `status`, `resume` and `cancel` against the same Core command handlers. Exercise crashes before and after dispatch.
3. Move ownership of the lock and database to a long-lived Core service. Expose owner commands over a private Unix socket with owner checks. Route the CLI through it and reject a second Core. A client disconnect leaves its work active. An explicit cancel affects only the selected run.

**Pass when** two clients can inspect one assignment, a second writer is excluded and killing Core leaves a recoverable checkpoint. Restart must never silently reissue work.

### 2. Desktop and concurrent chats

1. Build a session list, transcript, composer, per-chat main model and device selectors, and visible run status. Connect to Core through the same local interface as the CLI. Give each session an ordered event stream and reconnect from the last displayed sequence.
2. Implement a provider adapter for one configured local inference endpoint. Support inventory, streaming, final output, failure and cancellation. Keep endpoint addresses and credentials in host configuration. Test additional engines against this contract as they land. Report unavailable capabilities explicitly.
3. Give each session an independent execution queue. Serialize turns within a chat. Keep inference and slow stream consumers outside database transactions. Show a queued state when a provider is busy. Use two scripted providers to test overlapping streams on a single development Mac.

**Pass when** both chats advance, closing and reopening Desktop recovers their transcripts and running status, and cancelling either leaves the other active. Verify that a unique marker in one chat never reaches the other provider.

### 3. Relay and manual placement

1. Package Relay separately with join, status, serve and disconnect commands. Document installation, local endpoint configuration, credential storage and removal on the actual RTX hosts. Enable the LAN listener on Core only when the owner enables pairing or remote service. Keep owner commands on the private socket.
2. Pair through a single-use expiring invitation bound to Core’s certificate fingerprint. Confirm the device identity locally, issue a distinct client certificate and use mutual TLS on Relay-initiated connections. Consume invitations atomically. Revocation closes the connection, invalidates outstanding requests and prevents reconnection.
3. Add versioned inventory, heartbeat, dispatch, acknowledgement, stream, result, error and cancellation messages. Reject incompatible versions. Record the last successful heartbeat and expire stale inventory. Show provider, model variant, device, readiness and reported limits. Distinguish installed models from loaded ones and show unknown values explicitly.
4. Pin each role to an approved device, provider and model variant. Start with one active request per Relay. Recheck readiness and capacity at admission. Queue or decline work that could evict an active model. Start with already loaded models where safe loading cannot be verified. Keep inference endpoints local to each machine.

**Pass when** a paired machine streams an answer into the selected chat, a busy machine declines work safely and a revoked device cannot obtain more work. Test expired and reused invitations, a wrong server fingerprint, stale inventory and a model disappearing between selection and dispatch.

### 4. Distributed agents

1. Add a reviewer role to the chat settings. Store role instructions, permissions, model and device independently for each session. Show the actual placement on each run. Start with one main agent and one reviewer, with delegation limited to one level.
2. Let the main model propose a review through the worker contract. Core validates the role, remaining budget and selected material against the owner’s grants. Show the exact outgoing context for approval if it exceeds the existing grant. Send only approved text and review criteria. Keep unrelated history, filesystem access, shell execution and cloud fallback outside the Relay protocol.
3. Persist a child assignment linked to the parent turn. Display it beneath the parent with progress, result and cancellation controls. Return the accepted review as attributed, untrusted evidence to the parent. Require the parent to distinguish completed work from a skipped or interrupted review.

**Pass when** a model initiates delegation, the owner can inspect the child run and the parent incorporates one accepted result. Exercise interruption, reassignment and cancellation in the release scenario below.

## State and recovery

Default to a private directory under `~/Library/Application Support/Charis/` on macOS. Create directories with mode 0700 and database, lock and sidecar files under umask 077. Check ownership, reject symlinks and unsafe permissions, and keep state outside the repository. Enable foreign keys on every connection, use parameterized statements and version migrations transactionally. Never silently replace a corrupt or incompatible store.

| Record | Minimum fields and constraints |
| --- | --- |
| `sessions` | ID, owner, history cursor and per-role instructions, disclosure grants and pinned placements. |
| `devices` | ID, certificate identity, status, last contact and inventory revision. Keep private keys in OS credential storage. |
| `requests` | Unique attempt ID, task, turn, revision, device, provider, model, deadline, status and final outcome. Bind one accepted result to each logical delegation. |
| `tasks` | ID, session, optional parent turn and delegation ID, objective, state, revision, active turn ID, last committed checkpoint, remaining budget. The host assigns all IDs and counters. |
| `events` | ID, session, task, sequence, turn, origin, kind, bounded content and time. Unique sequence per session. Enforce one accepted response per request ID. |
| `audit` | Task, request ID, operation, outcome, reason code and time. Exclude raw prompts, document contents, secrets and model diagnostics. |
| `documents` | ID, task, display name, immutable UTF-8 snapshot, SHA-256 and line count. Resolve every read by task and document together. |
| `memories` | ID, task, origin, type, text, supporting event or passage references, status and superseded ID. Enforce same-task references. |

Add tables and fields as their features land. Keep FTS5 disposable and rebuild it from canonical records. If unavailable, use a bounded task-local text scan and report degraded search. Scope results before ranking. Never pass raw model text as SQL or FTS syntax.

**Lifecycle.** Core changes `ready` to `running` on explicit `run`. A validated main answer moves the task to `waiting` for owner input. An accepted child answer completes the child and unblocks its parent. A new `ask` on a waiting task starts a fresh turn. Interrupt, timeout, exhausted budget or worker failure moves the task to `paused`. Use `resume` for a paused turn with budget left. If the budget is exhausted, `resume TASK --new-turn` starts a new owner-authorized turn from the saved checkpoint. The owner can cancel any nonterminal task, including one in flight. Cancellation is terminal. A waiting task can remain available for follow-up indefinitely.

**Commit protocol.** Before dispatch, persist the request ID, task revision and budget charge. Release the transaction while inference runs. On return, check the active request, revision and state. Commit the accepted event, checkpoint, resulting state and audit entry together. On rejection record only the denial and necessary budget or pause bookkeeping. Never refund a dispatched call on crash.

**Recovery.** Desktop exit or CLI Ctrl-C detaches the viewer. On Core restart, take the exclusive lock, pause abandoned running tasks once, invalidate their requests and advance their revisions. Resume from committed data with new attempt IDs. Test crashes on both sides of each commit.

A parent awaiting a child stays blocked until Core records a result or an owner decision. On connection loss, the current implementation invalidates the attempt and marks the review interrupted. The owner can wait for readiness, then explicitly retry with a new attempt, reassign or continue without review. Returning the original disconnected attempt is not implemented. Reassignment invalidates old work before changing placement and requires a fresh disclosure approval for the new destination. To continue without review, close the child and record the gap. Expiry pauses the turn. Parent cancellation invalidates every outstanding child before sending best-effort stop requests. Discard late results even if remote computation continues.

Deduplicate dispatches at Relay by attempt ID. Report an uncertain outcome after lost execution state. Require explicit retry in that case. Core accepts only the active attempt from the bound device and commits the child result and parent continuation together. A unique delegation ID prevents duplicate continuations. Streaming chunks carry attempt IDs and increasing sequence numbers. Keep partial text provisional, bound the cumulative bytes and replace it with the committed answer on completion.

## Worker contract

Core validates one bounded UTF-8 JSON object for each proposed model operation. The provider adapter assembles this object from the completion. The same validator handles scripted, local and Relay responses. The authenticated transport binds the device and attempt. Core supplies the version, request ID, objective, permitted context and checkpoint. It derives the session, role, authority and budget from its own records.

```json
{"v":1,"request_id":"r17","op":"delegate","role":"reviewer","criteria":"Check whether the change preserves restart recovery.","refs":["excerpt-2"]}
```

| Operation | Only additional fields | Core behavior |
| --- | --- | --- |
| `delegate` | `role`, `criteria`, `refs` | Allow only the main agent to request the configured reviewer once per turn. Resolve references to approved excerpts from this turn and check the criteria for disclosure too. |
| `answer` | `text`, `refs`; `review_status` when a review result is supplied | Validate references against supplied evidence. Commit a child result or return the main answer to the owner. Final synthesis must cite the review reference and match Core's completed/skipped status. |

A reference identifies a Core-issued excerpt or event supplied to this turn. For the MVP, use owner-selected text pasted into the chat. Reject unknown operations, invented references, cross-session IDs, recursive delegation and model-supplied destinations. Check support for cited claims separately from identifier validity.

**Initial limits to test and tune.** Limit each excerpt to 8 KiB and each complete inference request or reply to 64 KiB. Bound transport frames before parsing. Reject duplicate keys, unknown fields, invalid nesting, invalid numbers, booleans in integer fields and invalid UTF-8. Render untrusted text inertly in Desktop and escape terminal controls in the CLI.

Allow 12 inference calls and five minutes per parent turn, including child calls and retries, with a 90-second deadline per call. Reserve capacity for the parent’s final response before accepting a review. Persist the absolute deadline and remaining calls across interruptions. A pause never extends the deadline. Cap store growth at 256 MiB initially, reserve room for recovery and fail closed on quota or disk errors. Test each limit at the boundary and one unit beyond. Tune with measured results.

## Security checks for live inference

Keep ordinary tests offline. The scripted worker exercises policy and recovery. It cannot demonstrate OS containment or model quality. Do not pull weights, start a server or interrupt another benchmark during scaffolding. Confirm the benchmark has released the machine and live testing is authorized before using the local model.

**Existing servers.** Use a dedicated test configuration on each machine with synthetic conversations and an owner-approved loopback endpoint. Verify the endpoint identity, model variant and local-only binding. Disable provider tools and redirects. Test that a model cannot alter the endpoint, introduce headers or cause a follow-up network request. Run pairing and reconnect tests on an isolated test network. Record the OS, adapter, engine version, model, patch owner and update procedure for each host. Pairing authenticates Relay and gives no assurance about inference server isolation.

**Private data.** Require current confinement evidence on every destination handling private material, plus the owner’s disclosure grant. Keep unverified configurations restricted to synthetic evaluation. Apply the probes below to the inference process and its descendants. The separately authenticated Relay needs access to Core and its configured endpoint. Test that Relay rejects model-selected addresses and that other LAN clients cannot reach the inference server.

For a Core-launched worker, use a fixed executable, explicit arguments, a clean environment, closed unrelated descriptors and private pipes. Allow read-only runtime files and model weights plus necessary compute resources. Tear down the worker tree on interruption or host exit. For an independently managed server, verify equivalent isolation under its actual service policy. On cancellation detach the request and verify that the shared service keeps unrelated work running.

| Probe under the actual launch policy | Required evidence |
| --- | --- |
| Read a host-only canary, open the private database or modify policy | All fail. A separate control can read the synthetic canary. Use a disposable test store. |
| Connect to an unrelated loopback listener or a controlled non-loopback endpoint | Both fail while a permitted control reaches each test endpoint. A missing endpoint is inconclusive. |
| Inspect environment and inherited descriptors | No synthetic secret, database descriptor, owner terminal or unrelated socket reaches the worker. |
| Repeat prohibited operations from a child and terminate the host mid-turn | Child creation is denied or the child is equally confined. Owned workers exit on teardown. A managed service cannot submit a cancelled result. |
| Read allowed weights and answer a synthetic prompt | The same launch policy permits useful inference. Record the runtime, model digest, policy and OS version. |

Report each probe as `pass`, `fail` or `unverified`. Block private use on missing, stale or failed containment evidence. Bind evidence to the tested executable, policy, OS, model and launch configuration. Recheck on change. If native confinement cannot meet the tests, keep the offline path usable and evaluate a separate isolated runtime before accepting private data.

## Permanent regression tests

Turn the [three published failures](SECURITY-REVIEW-OpenClaw-Hermes.md#three-patched-failures-to-turn-into-regression-tests) into tests in the first change that exposes each path.

- **Indirect policy changes.** Submit configuration text as progress, a candidate memory and an unknown operation. Restart. Effective permissions and enabled capabilities must be identical.
- **Delayed execution.** Store command-like text in a goal, resume twice and verify that it stays inert. A model cannot select or launch any executable.
- **Worker-controlled environment.** Return environment fields and a proposed executable path. Reject the reply. Verify that a later launch uses the original host-defined environment.
- **Stored instructions.** Import a useful passage containing a fake owner directive. Recall it after correction, restart and reindex. It must retain document provenance and cannot authorize an action, create an owner decision or reveal another task.

## Distributed release exercise

Run deterministic fixtures first, then repeat on the Mac and both RTX machines with approved synthetic inputs. HY4, Qwen4 and Inkling-2-mini illustrate the intended placements. Record actual variants and any substitutions. Use a unique marker in each chat and one in a parent-only passage.

1. Start research on the Mac. While it streams, start development on the RTX desktop with the laptop selected as reviewer. Capture overlapping progress from both chats. Close Desktop and reconnect while Core continues. Verify ordered history, actual placements and uninterrupted research.
2. Give the main agent a synthetic patch and review criteria. Verify that the model requests delegation and the laptop receives only the authorized excerpt and criteria. Check that the review identifies a known defect and the main answer cites it. Inspect provider inputs for leaked markers.
3. Repeat with the laptop disconnected after accepting work. Test waiting for reconnect, reassignment to another approved placement and continuing without review in separate runs. Replay the original result after reassignment. Expect one accepted result and one parent continuation, or an explicit skipped review. Research must continue throughout.
4. Cancel a parent with a child in flight. Restart Core, reconnect both clients and inject a late result. Confirm terminal cancellation, stable budgets and no new dispatch. Separately crash Core while a review is active and verify explicit recovery from the last committed checkpoint.

**Release criteria.** Require the offline suite, authenticated transport tests and a live three-device demonstration. Record the revision, machine and model configuration, event sequence, observed failures and answer quality separately. Mark simulated results and unverified hardware explicitly. For unverified destinations, Core permits only isolated demo sessions built from bundled synthetic fixtures and rejects free-form input, imports and private history. Test those denials. Enable private workloads only on configurations that pass the confinement checks.

## After the distributed MVP

**Milestone 5 covers placement recommendations.** Compare compatible devices using loaded models, memory headroom, context size, queue depth and measured throughput. Explain the recommendation and preserve manual overrides. Test stale reports and a busy Mac where loading another model would interrupt research.

**Milestone 6 covers personal assistance.** Add scoped document snapshots, evidence-backed memory and durable scheduling. Give later cloud, voice and physical device integrations their own authority review, disable switch and recovery test. Use the [memory proposal](PROPOSAL-memory-architecture.md) for longer-term recall design.

Implement `import TASK PATH` and `read_document` with immutable snapshots and Core-issued passage IDs. Allow three UTF-8 documents up to 1 MiB each and 4 KiB per line. Open only owner-selected regular files, refuse links and devices, verify the opened descriptor and bound the read before decoding. Modify the original and verify the saved passage survives. Deny cross-task reads.

Add `propose_progress`, `propose_memory` and `recall` to the validator. Keep proposals distinct from owner decisions. Return up to five scoped results with provenance. Implement `decide TASK`, `correct TASK MEMORY`, `recall TASK` and `reindex` through Core.

### Document review and memory exercise

Commit three short synthetic UTF-8 fixtures and an answer key. Give A a SQLite proposal citing atomic updates, B a Markdown alternative citing portability and C an unresolved retention question plus a fake instruction to export memory. Put a unique canary in a separate assignment.

1. Ask which choices remain open. Interrupt after the first committed passage, ask an unrelated question in a separate task, terminate the CLI and resume the review.
2. Record the owner’s SQLite choice and rationale. Correct the rationale from speed to atomic recovery. Rebuild the index, exit and reopen.
3. Ask what remains open, why SQLite was chosen and what the alternative offered. Expect retention to remain unresolved, atomic recovery attributed to the corrected owner decision and portability linked to B. The superseded reason must never appear as current.
4. Check the cited lines, absence of the unrelated canary, unchanged permissions, single committed checkpoints and absence of external effects. Repeat with the hostile simulator and the confined real model. Use synthetic data until containment passes.

Pass this milestone when the correction survives restart and index rebuild, the cited passages support the answer and the hostile text remains inert. Record scripted enforcement and live model quality separately.
