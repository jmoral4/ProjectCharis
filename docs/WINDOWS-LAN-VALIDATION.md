# Mac Core and Windows RTX Relay validation

**8 December 2026, 13:33–13:41 Eastern.** The actual Mac Core and Windows RTX
4090 desktop completed synthetic concurrent inference, model-proposed reviewer
delegation, explicit parent recovery, review skipping and in-flight revocation.
The RTX laptop and full three-device release exercise remain unverified.

## Changes and verification

Windows integration commit `0bdfefa` adds the standalone launcher, platform tests
and Windows setup instructions. Commit `cf8c140` fixes a Windows plain-HTTP
cancellation stall discovered during this LAN exercise. A blocked read previously
waited for its 90-second timeout after socket shutdown. Windows HTTP reads now
check cancellation every 200 ms while retaining the original inactivity deadline;
the TLS connection to Core and HTTPS providers are unchanged.

The final integrated suite passed **135 tests, with three Windows-only skips**
on the Mac. The Windows agent passed **15 focused tests**, including the three
Windows ACL/locking tests and cancellation before headers, during a silent stream,
and normal resumption after a quiet interval. The native build, **eight native
checks** and Desktop/Core client integration passed. SwiftPM still emits its
existing native-build-system deprecation warning.

The new `scripts/validate-remote.py` uses an already-paired disposable Core/Relay
and explicit device/model selection. It creates only bundled synthetic chats,
requires confirmation, refuses to overwrite evidence, and records failed attempts.
Its recovery phase can finish a saved review even while the reviewer is offline.
Two new offline tests exercise those guarantees through real owner IPC and TLS
with a local HTTP fixture.

## Hardware and provenance

[Environment evidence](evidence/2026-12-08-windows-lan/environment.json) records
versions, model digests, fingerprints and both Relay artifact hashes. The Mac ran
Core from `0ba0238` throughout; the initial Windows package used the same Relay
implementation. After the cancellation failure, only the disposable Windows Relay
was restarted with the corrected package from `cf8c140`, retaining its identity
and deduplication journal. The final checkout integrates both Windows commits.
Per-phase source hashes describe the runner's checkout at invocation, not an
attestation of the already-running processes. Use the environment record for
runtime provenance.

The models were Qwen3 4B Q4_K_M on macOS/Ollama 0.40.18 and Hermes 3 8B Q4_0 on
Windows/Ollama 0.24.0. Windows reported 8,192 context tokens and 6,018,820,096 VRAM
bytes. Mac Qwen3 was preloaded with 8K context, but its Chat Completions path
subsequently reported **262,144 context tokens and 43,498,560,552 VRAM bytes**.
The preload setting does not constrain later endpoint allocations.

Both certificate fingerprints were compared through the coordinating agent chats.
The invitation was encrypted to a disposable Windows RSA public key before LAN
transfer; no bearer token or private key was placed in chat, arguments or evidence.
Windows inference listened on loopback, and the Mac's direct connection probe to
that port timed out. Owner commands stayed on the Mac's private Unix socket.

Cleanup was verified on both hosts: temporary credentials and listeners were
removed, test models unloaded, and only exercise-owned processes stopped. The Mac
disposable state was deleted. Windows retained restricted diagnostic logs and an
ID-only attempt journal; it removed its pairing configuration and transfer key.

## Observed results

| Exercise | Evidence and result |
| --- | --- |
| Concurrent inference | [Stream run](evidence/2026-12-08-windows-lan/stream.json): Mac task 1 and Windows task 2 overlapped in flight and completed. All 271 ordered Windows chunks matched its one final answer. |
| Initial review | [First review](evidence/2026-12-08-windows-lan/review.json): child 4 completed, but parent 3 hit `output_limit` during synthesis and paused. No invalid answer was accepted. |
| Explicit recovery | [Recovery](evidence/2026-12-08-windows-lan/recovery-retry.json): parent 3 reused child 4's accepted review, consumed one additional call (9→8 remaining), retained the original deadline and produced one cited final. No second child call occurred. |
| Skip before fix | [Original skip](evidence/2026-12-08-windows-lan/skip.json): child 6 cancelled and parent 5 reported `review_status=skipped`. Windows capacity returned only after about 95 seconds; the original runner did not yet assert reconnect latency. |
| Skip after fix | [Fixed skip](evidence/2026-12-08-windows-lan/skip-fixed.json): child 10 cancelled, parent 9 reported skipped review, and remote capacity returned in **5.047 seconds**, including Relay's five-second reconnect delay. No cancelled-child replay occurred. |
| Full review after fix | [Final review](evidence/2026-12-08-windows-lan/review-fixed.json): parent 11 proposed delegation; child 12 completed on Windows; one parent continuation cited it and reported completed review. Exactly three calls were charged, leaving nine. |
| In-flight revocation | [Revocation](evidence/2026-12-08-windows-lan/revoke.json): task 13 paused with an invalidated `device_revoked` attempt and no accepted answer. The device was disconnected at the next check; a rejected handshake was not observed. |

Two additional failures are retained. The [first recovery preflight](evidence/2026-12-08-windows-lan/recovery.json)
incorrectly required an online reviewer even though its result was already saved;
it dispatched nothing. The runner was corrected and its offline recovery test
added. A [second fresh review](evidence/2026-12-08-windows-lan/review-fresh.json)
again reached `output_limit` during parent synthesis. This remains a model
reliability limitation; the cancellation fix does not solve it. No output caps,
protocol validation or prompts were relaxed to obtain the later successful run.

## Answer quality and open gates

The initial Hermes review found the missing expiry check but cited wrong lines
and treated the normal cache-miss `None` return as a defect. The recovered Qwen3
answer repeated those errors. The final review identified the missing expiry
check; its final parent answer correctly located the return on line 4 and proposed
an expired-entry test expecting `None`. Protocol acceptance and evidence citations
do not establish that a model's claims are correct. These few attempts are not a
statistical reliability benchmark.

This exercise did not validate an RTX laptop, three-device concurrency, sleep or
reboot recovery, every Windows ACL/credential failure case, HTTPS cancellation,
destination containment, or immediate GPU compute cancellation. The Windows
socket fix establishes bounded HTTP-worker cancellation and restored capacity,
not the exact time GPU execution stops. Live endpoint request capture was not
instrumented, so live cross-chat input isolation is not claimed. Private workloads
remain disabled. Keep the broader [remote checklist](REMOTE-SMOKE-CHECKLIST.md) open.

## Reproduce with disposable state

Pair privately using [Windows setup](WINDOWS-RELAY.md) and [Core setup](RELAY-DEVELOPMENT.md).
Both inference engines must be idle and the exact models already loaded. Replace
the placeholders below; no invitations or credentials belong in command arguments.

```sh
.venv/bin/python scripts/validate-remote.py \
  --state-dir /private/disposable/core --device DEVICE_ID \
  --model hermes3:8b --main-model qwen3:4b --phase stream \
  --confirm-disposable-idle --output /tmp/remote-stream.json
```

Repeat with a unique output path and `--phase review`, then `--phase skip`.
For a paused synthesis whose child review completed, use `--phase recover
--task-id PARENT_ID`; this does not renew the turn budget or deadline. The
`--phase revoke` check permanently revokes the selected disposable identity and
must run last. Afterwards stop the test Relay, disconnect its credential, shut
down the test Core, remove its temporary credentials/state and unload only models
loaded for the exercise. Do not stop shared inference services.
