# Bound remote disclosure candidate

## Work notes before implementation

Base df35e88. SEC-001–006, RES-001–004. Protect owner material, credentials,
checkpoints and authorization records across owner IPC, Core storage, mutual
TLS, Relay and the native launcher. Treat inventory, receipts and model text
as untrusted. Only exercise bundled synthetic data until independent integration
and security reviews pass. No production private runtime is approved.

Core will bind a one-use owner decision to the precise request, role, task,
peer certificate and runtime digest, check separate local evidence, and recheck
after waiting under the sender lock. Relay will verify the expected runtime
before receiving material and again through launch. Use bounded, timed frames
and one attempt per peer. Deny stale evidence, substitutions, replay or loss
of connection. Abort pending attempts on cancellation or revocation, preserve
the checkpoint and require explicit retry after interruption. Test positive
delivery, zero sends on denial, mutation, restart, cancellation and late replies
using disposable peers, then repeat on Windows. Record platform gaps separately.

## Operator procedure

This candidate covers a Mac owner CLI and the [managed Windows CPU Relay](WINDOWS-CONTAINMENT.md).
Native approval views and Windows-hosted owner commands remain outside this
scope. Use a disposable workspace and paired device. Upgrade both ends to
Relay protocol 5. Owner IPC stays at 2. SQLite migrates to schema 7, so back up
stopped state first. Older Core versions reject the upgraded store.

Obtain the device certificate fingerprint independently from the Windows
operator, along with the 64-character suffix of the validated contained endpoint.
Compare them with the intended device and build. Review the
[host trust requirements](RELAY-HOST-TRUST.md) before granting trust. Never copy a digest from
advertised inventory as proof. Run the following with the disposable state
directory, approved device ID and independently obtained values.

```sh
core() { python3 -m charis --state-dir "$state" "$@"; }
core trust-host "$device" "$fingerprint" "$runtime"
core host-status "$device"
core pin-runtime "$device" "$fingerprint" "$runtime" answer
core new-demo containment
# Set task to the returned numeric ID.
core configure "$task" --device "$device" --provider "relay:$device" --model mistral-nemo:contained-cpu
core run "$task" --detach
# Read active_request_id from status once the queue dispatches.
core status "$task"
core disclosure "$request"
# Compare host_decision with the trust-host result.
# Inspect the exact escaped payload, task, role, device, fingerprint and runtime.
core approve-disclosure "$request" "$scope"
core disclosure "$request"
```

Use a separate pin for `reviewer` and inspect the child request ID from
`core review "$parent"`. The scripted parent retains its own material.
Structured main is unsupported. Cancel the task to decline. Each retry,
reassignment or follow-up needs a new review of the outgoing bytes. A pin
lasts 15 minutes in memory and expires on restart. The 90-second call budget
includes approval, verification, cold start and generation. A pending owner
decision occupies one call and provider slot. A missing pin at dispatch
prevents that charge. Restart interrupts work and invalidates unused grants.

The one-use scope hashes the precise UTF-8 envelope and attempt metadata.
SQLite stores decision metadata, never an additional prompt copy. A consumed
grant means delivery was authorized and may have occurred, even if writing
failed. Inspect request status before explicit recovery. A new attempt cannot
reuse the grant. During verification Relay journals the ID, checks the expected
digest and rehashes the runtime without receiving the envelope. Core checks
the matching receipt, live peer, pin, role, task, budget deadline and grant
under the sender lock. Windows holds staged file handles across the session,
rehashes at launch and uses the checked environment. This assumes an honest
Relay and trusted host. The receipt cannot attest a compromised machine.

The [disposable runner](../scripts/validate-contained-remote.py) takes
`--state-dir`, `--device`, `--model`, `--fingerprint`, `--runtime`, a fresh
`--output` and `--confirm-disposable-synthetic`. It exercises bundled inputs
and revokes the test device during generation. On early failure check both
hosts and revoke any remaining pairing. Never run it against a private store.

## PR 4 follow-up

At `75dc6a3`, Relay validates the managed delivery in the TLS session
before releasing it to the waiting attempt. A changed request ID, digest,
role or model, or an invalid inference envelope, terminates the session.
Relay finalizes the journal without acknowledging the delivery or invoking
the adapter for inference. Local verification failures still produce an
attempt error. This addresses SEC-001, SEC-003, SEC-005, RES-001 and RES-004.

The [Win32 feature query](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-isprocessorfeaturepresent)
uses an explicit `DWORD` argument and `BOOL` result. The engine still requires
a positive backend score before AVX2 inference. The adapter source change
invalidates the previous runtime pin. Revalidate and pair afresh. The LAN
results below apply only to the named earlier build.

Combined revision `b3acd44` (tree `dc1a0e7`) includes the request-scoped
cancellation work from `3a5e822`. Both hosts ran 295 tests. Windows passed
230 with 65 skips and macOS passed 272 with 23 skips. A disposable TLS
test substituted the digest after the receipt and observed connection
closure, a paused task, a terminal journal entry and zero inference calls.
Framed session tests also exercised mismatched roles, request IDs, models,
malformed JSON and invalid inner envelopes.

The independent Mac integration and security reviewers passed this tree
for synthetic testing only. Their focused suites respectively passed 81
and 60 checks with one and eight skips. The Windows operator repeated
native inference, cancellation and launcher-death tests with the new
binding. The rebuilt Windows loopback package passed wrong-pin rejection,
one-use approval, answer and stream matching, in-flight cancellation,
fresh reconnection, reviewer isolation and revocation. That run predated
the [ten Windows launcher checks](WINDOWS-CONTAINMENT.md#windows-denial-results-on-8-december-2026).
No new Mac–Windows
LAN test was run on this revision.

Review follow-ups change Core only and leave the runtime pin intact. Core
now audits every unused approval it invalidates, as `invalidated_unused`
when an attempt ends or `core_restarted` during recovery. Approval reports a
cancelled, disconnected or failed attempt as inactive instead of approved.
Any SQLite error during a request, from any provider, stops Core instead of
failing only that request. Recovery then pauses all running work, because
shared storage integrity is uncertain (RES-001, RES-002). Each managed attempt
hashes the full runtime, including weights, at the receipt and again at
launch. Slow storage that exceeds the 45-second receipt bound fails the
attempt before delivery. An AVX2 host whose Haswell backend scores zero
exits with code 3 and cannot run the managed runtime. There is no fallback.

## Verification on 8 December 2026

The integration candidate is `eafb9798c44801d6de203d62a1a99b202a4cd377f2fd9ae8ec460f77585f22e1`,
based on the PR #3 merge `df35e88`. No private material was used. Mac Core used
a disposable store, in-memory signing keys, owner socket and TLS listener.
The Windows operator independently supplied the certificate and runtime
fingerprints. Invitations were encrypted to a temporary Windows RSA key.
No credential, host address, prompt or device identifier is included here.

### Earlier candidate and corrective work

On the baseline x64 backend, the initial Mac Core implementation from
`5ab6241` accepted the bundled answer with two streamed bytes. The three
reviewer attempts each reached the 90-second deadline. Grant consumption took
4.77, 4.90 and 4.60 seconds from dispatch. No reviewer result or provisional
text was accepted. Two runs overlapped Windows tests and the third had
exclusive model access. Core rejected a late approval after cancellation.
Revocation during verification invalidated the active request and approval.
The prior Relay identity was retired. These observations apply only to that
run. The AVX2 change also asks for a shorter review, so it cannot isolate
the performance contribution of either change.

Independent reviewers requested changes on `5ab6241`. Local pin failures
spent a call and closed a healthy peer. A slow commit could outlast a pin,
and a failed grant update could prevent cleanup. The owner could also see an
already spent grant as approved. The corrected path checks before charging,
checks again after committing, clears the transport reservation before
fallible grant cleanup and reads the durable decision. The Windows smoke
runner now uses real Core execution and verifies both request invalidation
and a different live connection after cancellation.

### Independent handoff

Both reviewers assessed the same `eafb979` candidate in separate agent
contexts. Neither authored the candidate. Both passed **disposable synthetic
qualification only**. They reviewed the Windows native path statically.
The reviews do not approve private data, GPU execution, a second Windows
host, Windows-hosted approval UI or an expanded release.

- Integration reviewer `/root/integration` traced CLI, storage, TLS, worker
  binding, recovery and packaged smoke. On macOS, Python unittest modules
  `test_disclosure`, `test_relay_transport`, `test_validation_safeguards`,
  `test_windows_contained_provider`, `test_mesh` and `test_restart` passed
  81 checks with one Windows skip.
- Security reviewer `/root/security` examined dispatch timing, cleanup,
  substitution and native backend selection. The reviewer repeated the
  delayed-commit and denied-update probes on `3037c17` with real SQLite and a
  controlled writer, then inspected the remaining changes through `eafb979`.
  Both denials emitted only the material-free prepare frame. A positive
  control delivered once. The final Mac run of the Windows provider,
  containment, disclosure runner, Relay transport and validation safeguard
  tests passed 44 checks with eight skips.

Production eligibility still needs trusted release evidence for the full
dependency chain, current native isolation and denial probes and an
independently reviewed private admission policy. A local pin and a matching
receipt cannot establish those properties. See the [invariant register](SECURITY-INVARIANTS.md).

### Combined Mac–Windows results

On 8 December 2026 the packaged Windows CPU Relay and Mac owner CLI ran
the reviewed `eafb979` build on separate hosts with fresh identities and
a new AVX2 binding. The [sanitized LAN report](evidence/2026-12-08-bound-disclosure-lan.json)
includes an initial scoped reviewer check and the six remote attempts from
`scripts/validate-contained-remote.py`. All nine runner checks passed.

- A deliberately incorrect pin left the peer connected and created no
  queue, turn or request. Ordinary chat placement, arbitrary demo input,
  structured main placement and duplicate disclosure decisions were denied.
- Three ordinary marker answers completed in 17.1–17.4 seconds. The two
  reviewers completed in 35.6 and 36.0 seconds, with zero provisional bytes.
  The first identified the missing expiry check. Both scripted parents
  resumed. This measures one fixed demo and does not establish model quality.
- Cancellation and revocation each invalidated a streaming attempt after
  one byte. The queued marker completed 22.213 seconds after cancellation.
  Core observed the revoked device disconnected. A subsequent rejected
  handshake was not observed in this LAN exercise.
- The seven distinct decisions were consumed once each. The stopped store
  passed SQLite integrity checking. Core shut down, removing the socket and
  discarding its in-memory keys. Both invitation listeners exited.

The Mac suite on `eafb979` and the test-only follow-up `903200e` ran 288
tests each, with 265 passes and 23 Windows skips. Reproduce on macOS with
`CHARIS_NATIVE_CONTAINMENT_TESTS=1 CHARIS_GITLEAKS=/opt/homebrew/bin/gitleaks /opt/homebrew/bin/python3 -m unittest discover -s tests -v`.
The test-only follow-up isolates Windows environment mocks. It changes no
runtime or packaging source. Review decisions above refer to the exact
runtime candidate. The [Windows procedure](WINDOWS-CONTAINMENT.md) describes
the native checks and outstanding isolation limits.

The [Windows report](evidence/2026-12-08-containment/windows-protocol5.json)
records the matching runtime, package digest and three passing lifecycle
checks. That report left ten isolation checks unverified. Windows confirmed seven
unique terminal journal entries and no active attempt. Both hosts removed
their disposable state and pairing material. Windows verified credential,
profile, worker and staged runtime cleanup.
