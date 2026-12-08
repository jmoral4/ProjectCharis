# Windows RTX smoke and integration work

The [CPU containment update](CONTAINMENT-STATUS.md) records native Mac/Windows
probes and actual managed-Relay LAN validation. It does not close GPU, laptop,
private disclosure or three-device gates below.

**8 December 2026** — [Windows desktop setup](WINDOWS-RELAY.md) and the
[actual Mac–Windows LAN report](WINDOWS-LAN-VALIDATION.md) now cover pairing,
concurrent inference, reviewer completion/recovery, skip and revocation on the
RTX desktop. The cancellation defect found during that run is fixed and retested.
The aggregate checkboxes below remain open where laptop coverage or additional
subchecks are missing; the desktop results are itemized in the report.

Use only bundled synthetic conversations until destination-specific containment
evidence and owner disclosure grants exist. Follow [Relay setup](RELAY-DEVELOPMENT.md).
Record command outcomes, timestamps, actual model variants and failures separately
from answer quality. Do not put invitations, keys or private material in evidence.

| Required record | RTX desktop | RTX laptop |
| --- | --- | --- |
| Windows build, architecture and account type | 26300 x64, account type pending | Pending |
| GPU model, VRAM, driver and available headroom | RTX 4090, 24564 MiB, 621.14, 21751 MiB free after unload | Pending |
| Python, SQLite, OpenSSL and Ollama versions | 3.12.11, 3.49.1, 3.5.9, 0.24.0 | Pending |
| Relay artifact SHA-256 and source commit | [Both archive hashes](WINDOWS-LAN-VALIDATION.md), 0ba0238 / cf8c140 | Pending |
| Exact model, quantization, digest and context allocation | hermes3:8b Q4_0, [digest/context](WINDOWS-LAN-VALIDATION.md), 8192 for LAN run | Pending |
| Device ID/client fingerprint and pinned Core fingerprint | [Retired test identity](evidence/2026-12-08-windows-lan/environment.json) | Pending |
| Patch/update owner and update procedure | Pending | Pending |

## Per-host smoke tests

- [ ] Copy the independently built `.pyz`; run `--help` without the Charis checkout.
      Verify it imports no Core/Unix-only modules and needs no pip packages.
- [ ] Verify OpenSSL discovery and encrypted named-curve key generation on Windows.
      Record the specific OpenSSL distribution/version; check no password is in argv.
- [ ] Join using a private stdin invitation. Verify Windows Credential Manager stores
      the new key, a fresh process can retrieve it, and no plaintext key/password is
      left in state or temporary files. Test locked/unavailable credential storage:
      expect failure, with no file-based fallback.
- [ ] Verify new directory ACLs and inherited file ACLs. Test wrong owner, an added
      untrusted-user grant, junction/reparse point and hardlink: expect rejection.
      Use disposable directories and avoid changing real user-profile permissions.
- [ ] Compare both fingerprints out of band. Verify no work before local approval,
      and that wrong fingerprint, expired/reused invitation and unknown protocol fail.
- [ ] Confirm only Relay connects to the Mac. Inference stays on Windows loopback;
      prove another LAN client cannot reach that engine. Document Windows Firewall
      behavior and the explicitly enabled Core listener. Owner commands remain local.
- [ ] Load the chosen model deliberately on an idle dedicated engine. Verify inventory
      shows the exact loaded variant and known/unknown context values accurately.
      Test absent model and disappearance before admission without a load or eviction.
- [ ] Select this device in Desktop and CLI. Stream a bundled answer; verify actual
      placement, ordered events, final replacement of partial text and answer quality.
- [ ] Queue a second chat to the same device. Verify one active request and no charge
      for waiting work. Try a duplicate Relay process: its state lock must reject it.
- [ ] Run read-only `status` while `serve` is running. Test Ctrl-C, disconnect, deletion
      of the credential/configuration, and pairing again with a new identity/journal.
- [ ] Restart Relay after a dispatched request. Replay its old attempt ID and expect
      `uncertain`, with no duplicate inference. Confirm journal/quota failure is closed.

## Multi-device integration

- [ ] Run Mac research and RTX-desktop development simultaneously. Observe overlapping
      progress and actual placements; close/reopen Desktop and reconstruct both chats.
- [ ] Keep one device busy and cancel the other. Verify unrelated work finishes and
      measure engine-side cancellation separately from transport/result cancellation.
- [ ] Revoke a device during streaming with queued work. Expect invalidated attempt,
      paused task, unchanged spent budget, failed queue and reconnect denial. Replay
      a late result and verify no accepted answer or changed checkpoint.
- [ ] Disconnect Wi-Fi / sleep the laptop during work. Verify stale inventory, pause,
      safe reconnect, explicit resume and a new request ID. No automatic redispatch.
- [ ] Select a different approved device for a paused demo and resume. Verify the new
      actual placement and rejection of the old device's late response.
- [ ] Kill Core mid-stream; restart with remote listening explicitly enabled. Verify
      stable checkpoints and budgets, offline inventory until fresh reports, interrupted
      queues and owner-authorized recovery only.
- [ ] Repeat credential use across Windows logout/reboot and a Relay artifact update.
      Test expired certificates and plan Core certificate replacement before expiry.
- [ ] Verify synthetic-only denials for regular chats and arbitrary demo input on both
      hosts. Capture synthetic provider requests to test cross-chat marker isolation.

## Later release gates

- [ ] Run every confinement probe in the MVP plan on both real inference processes
      and descendants. Pairing alone never permits private workloads.
- [ ] With milestone 4 reviewer delegation implemented locally, execute the full three-device
      scenario: parent/child visibility, interruption, reassignment, skipped review,
      cancellation, one accepted child result and exactly one parent continuation.
- [ ] Save a dated report linked to the tested source commit and artifact hashes,
      distinguishing pass, fail and unverified results. Only then close the applicable
      remote milestone gates.

## Milestone 4 reviewer delegation — added 8 December 2026

The RTX desktop has passed the [two-device LAN exercises](WINDOWS-LAN-VALIDATION.md).
The laptop and full three-device scenario remain untested. Use [reviewer setup](REVIEWER-DELEGATION.md)
and rebuild the standalone Relay and update Core for **Relay protocol 4** before
testing. The dated reports above are historical, not protocol 4 hardware tests.

- [ ] Pair/update both Windows Relays and verify older Relays (including protocol 3) fail closed.
      Record the new artifact hash, exact main/reviewer models and actual placements.
- [ ] Check advertised roles. Managed Windows CPU should allow ordinary answers
      and reviewer work but reject structured main in either configuration order:
      pinning it after reviewer setup, or enabling review after pinning it. Neither
      rejection should create a request, spend a call or change the prior placement.
- [ ] Select one main and one reviewer independently in Desktop. Give the main the
      bundled cache patch. Verify the **model** proposes delegation, the child appears
      under its parent, and one accepted review is cited by the final parent answer.
- [ ] Capture synthetic reviewer inputs at the real endpoint. Confirm they contain
      only the selected excerpt, criteria, role instructions and host IDs; no
      parent-only marker, unrelated chat, full parent history or credentials.
- [ ] Propose changed criteria. Inspect exact outgoing context and verify zero
      reviewer inference until explicit approval. Reassign from another client and
      confirm the stale displayed approval revision is rejected.
- [ ] Keep Mac research running while the RTX desktop delegates to the RTX laptop.
      Verify concurrency, reconnect Desktop during review, inspect the child's
      transcript, and queue a follow-up that waits for parent synthesis.
- [ ] Disconnect/sleep the reviewer laptop mid-request. Parent must stay blocked;
      reconnect alone must not redispatch. Explicit retry must use a new attempt ID,
      retain the spent call and original deadline, and accept only one result.
      Returning the original disconnected attempt is not implemented in this release.
- [ ] Reassign an interrupted/in-flight review to the other approved device. Verify
      invalidation precedes the new grant, no new disclosure before approval, and a
      replayed old result cannot produce a second answer or parent continuation.
- [ ] Continue without review while the laptop is working. Verify terminal child
      cancellation, final `review_status=skipped`, truthful parent wording and
      uninterrupted research. Measure GPU cancellation separately from socket closure.
- [ ] Cancel the parent during review, restart Core and both Relays, and inject a
      late child result. Expect terminal cancellation, stable budgets and no dispatch.
- [ ] Kill Core immediately before and after accepting a child result. Verify the
      result/checkpoint and one continuation commit together; unspent continuation
      requires explicit recovery after restart, with no duplicate parent response.
- [ ] Exercise the reserved final-call boundary and absolute deadline on real engines.
      Retry, reassignment and reconnect must not grant fresh calls/time. Confirm
      output-cap/invalid-operation failures are visible and never treated as answers.
- [ ] Test hostile instructions in the selected patch and reviewer result. No recursive
      delegation, selected endpoint, tool, executable, permission or owner decision
      may come from model output. Repeat free-form/private-input denials for both roles.
- [ ] Grade the reviewer defect finding, regression test, parent citation and skipped
      wording separately from protocol acceptance. Record sampling/output limits and
      all failed attempts rather than reporting only a successful example.
